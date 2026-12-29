import { loadKitWords } from "overnightworks-design";
import { createPlayer as createSpeechPlayer, startCapture } from "overnightworks-speech-browser";
import { mount } from "svelte";
import { AGENT_ACTIVITY, type AgentHearing, type AgentSeeing, type FeatureCore } from "#lib/call/feature-port.ts";
import { featureView } from "#lib/ui/chat.svelte.ts";
import { language } from "#lib/words.ts";
import { SIGNAL_TYPE, type ServerFrameByType } from "#lib/wire.ts";
import "./participation.css";
import { installAllAgents } from "./allAgents.svelte.ts";
import AgentLine from "./AgentLine.svelte";
import AgentOffers from "./AgentOffers.svelte";
import { installEarMarks } from "./earMarks.ts";
import { createHearingCapture, type HearingCapture } from "./hearing.ts";
import { createLooks } from "./looking.ts";
import {
    agentIdOfRow,
    createAgentOffers,
    drawnHereRows,
    drawnRows,
    redrawKeepingFocus,
    turnStateOf,
} from "./offers.svelte.ts";
import { agentOfTile, installAgentVideos } from "./video.ts";
import { createAgentVoices, type AgentVoices, type PlayerFactory } from "./voice.ts";
import {
    HEARING_CAPTURE_PARAMETER,
    HEARING_PATH,
    HOLD_OUTCOME,
    PARTICIPATION_SIGNAL,
    type HereRow,
    type Offer,
    type ParticipationFrameByType,
    type FIGURE_FRAMING,
    type TURN_OUTCOME,
} from "./wire.ts";

/** Holds the player of the agent a hold of the server stops, then tells the server how the hold went here, once for the hold, whatever the outcome: a sound of the hold's voice that had started also says how many seconds of it had played. */
async function holdAndReport(
    core: FeatureCore,
    voices: AgentVoices,
    frame: ParticipationFrameByType[PARTICIPATION_SIGNAL.AGENT_HELD],
) {
    const outcome = await voices.hold(frame.agent_id, {
        voiceId: frame.voice_id,
        playsOut: frame.plays_out,
        wordEndsMs: frame.word_ends_ms,
    });
    core.send({
        type: PARTICIPATION_SIGNAL.AGENT_HOLD_PLAYED,
        agent_id: frame.agent_id,
        hold_id: frame.hold_id,
        outcome: outcome.kind,
        ...(outcome.kind !== HOLD_OUTCOME.OVERTAKEN && {
            voice_id: frame.voice_id,
            played_seconds: outcome.playedSeconds,
        }),
    });
}

interface ShownAgent {
    readonly joined: ParticipationFrameByType[PARTICIPATION_SIGNAL.AGENT_JOINED];
    // The server's record of this seat's switches; absent until its frame comes: every seat gets the hearing one, only the sponsor the seeing one.
    readonly hearing?: boolean;
    readonly seeing?: boolean;
    // A look of the agent was shown lately.
    readonly looking?: boolean;
    // Why the agent's turns do not answer, as it stated it last; absent when it states none.
    readonly turnOutcome?: TURN_OUTCOME;
    // The framing the agent took after it joined; absent until its frame comes, the joined frame carries the one before.
    readonly framing?: FIGURE_FRAMING;
}

// How long the mark of a look stays on the agent's tile.
const LOOK_MARK_MILLISECONDS = 3000;

/** Plays the voice of an agent the page shows; its timed sounds are read for the figure of its tile, if it draws one. */
function playVoice(
    voices: AgentVoices,
    shown: ReadonlyMap<string, ShownAgent>,
    frame: ParticipationFrameByType[PARTICIPATION_SIGNAL.AGENT_VOICE],
) {
    const agent = shown.get(frame.agent_id);
    if (agent === undefined) return;
    voices.play(frame.agent_id, frame.voice_id, frame.mood, agent.joined.figure !== undefined);
}

function tileKey(agentId: string) {
    return `agent-${agentId}`;
}

/** Tells the server the closed code the figure of an agent's tile ended with. */
function reportFigureEnds(core: FeatureCore<ParticipationFrameByType>, shown: ReadonlyMap<string, ShownAgent>) {
    core.onAgentFigureEnded((key, code) => {
        const agentId = agentOfTile(shown, tileKey, key);
        if (agentId === undefined) return;
        core.send({ type: PARTICIPATION_SIGNAL.AGENT_FIGURE_ENDED, agent_id: agentId, code });
    });
}

/** The hearing switch of an agent's tile, absent until the server's record of it came; the reason shows only on a switch that is on. */
function hearingSwitch(
    on: boolean | undefined,
    notHearingReason: string | undefined,
    onChange: (on: boolean) => void,
): AgentHearing | undefined {
    if (on === undefined) return undefined;
    if (!on) return { on, onChange };
    return { on, onChange, ...(notHearingReason !== undefined && { notHearingReason }) };
}

/** The seeing switch of an agent's tile, absent until the server's record of it came. */
function seeingSwitch(on: boolean | undefined, onChange: (on: boolean) => void): AgentSeeing | undefined {
    return on === undefined ? undefined : { on, onChange };
}

function hearingUrlOf(seatId: string, capture: number): string {
    const hop = `${location.protocol.replace("http", "ws")}//${location.host}${HEARING_PATH}/${seatId}`;
    return `${hop}?${HEARING_CAPTURE_PARAMETER}=${String(capture)}`;
}

/** What the page tells the server of its microphone capture: that it gave up, and that it takes that back. Once the call has ended there is no seat left to tell. */
function captureClosedReporter(core: FeatureCore): (closed: boolean, capture: number) => void {
    return (closed, capture) => {
        if (!core.isConnected()) return;
        core.send({ type: PARTICIPATION_SIGNAL.HEARING_CAPTURE, closed, capture });
    };
}

/** The capture of the person's microphone into the hop of the seat `seatId` reads, which tells the server through `core`. */
function seatCapture(core: FeatureCore, seatId: () => string): HearingCapture {
    return createHearingCapture((number) => hearingUrlOf(seatId(), number), startCapture, captureClosedReporter(core));
}

/** The capture follows the person's microphone and is told each time the session turns live; a lost seat takes with it who hears it, in `shown` and in the capture, and `recordsLost` hears of it. */
function followCore(
    core: FeatureCore,
    capture: HearingCapture,
    shown: Map<string, ShownAgent>,
    recordsLost: () => void,
) {
    core.onMicrophone((stream) => {
        capture.setStream(stream);
    });
    core.onSessionLive(() => {
        capture.sessionLive();
    });
    // Who hears a seat is that seat's record: a lost seat takes it along, so no capture opens to it.
    core.onSessionLost(() => {
        for (const [agentId, agent] of shown) shown.set(agentId, { ...agent, hearing: undefined });
        capture.seatLost();
        recordsLost();
    });
}

/** What a press of one of this seat's switches for an agent does, from the agent's tile and from the block for all
 * agents alike, and how many agents the capture may reach. A hearing press counts until the server answers it: while an
 * agent's last press is off and one of its presses still waits, no sound may reach any agent, and a last press on holds
 * nothing closed. */
function createSwitchPresses(
    core: FeatureCore,
    capture: HearingCapture,
    voices: AgentVoices,
    shown: ReadonlyMap<string, ShownAgent>,
    redraw: (agent: ShownAgent) => void,
) {
    // Per agent the hearing value pressed last and how many presses of that switch the server has yet to answer.
    const unanswered = new Map<string, { readonly on: boolean; readonly waiting: number }>();

    function setHearers() {
        const isHeld = [...unanswered.values()].some(({ on }) => !on);
        capture.setHearers(isHeld ? 0 : [...shown.values()].filter((agent) => agent.hearing === true).length);
    }

    return {
        setHearers,
        hearing(agentId: string, on: boolean) {
            unanswered.set(agentId, { on, waiting: (unanswered.get(agentId)?.waiting ?? 0) + 1 });
            setHearers();
            core.send({ type: PARTICIPATION_SIGNAL.AGENT_HEARING, agent_id: agentId, on });
        },
        listening(agentId: string, on: boolean) {
            voices.setMuted(agentId, !on);
            redraw(shown.get(agentId) as ShownAgent);
        },
        seeing(agentId: string, on: boolean) {
            core.send({ type: PARTICIPATION_SIGNAL.AGENT_SEEING, agent_id: agentId, on });
        },
        /** The server's record of the agent's hearing switch came, the answer to a press if one waits. */
        answered(agentId: string) {
            const press = unanswered.get(agentId);
            if (press !== undefined && press.waiting > 1) {
                unanswered.set(agentId, { ...press, waiting: press.waiting - 1 });
            } else unanswered.delete(agentId);
            setHearers();
        },
        /** The agent is gone, and with it what of its presses waits. */
        forget(agentId: string) {
            unanswered.delete(agentId);
            setHearers();
        },
    };
}

export function install(core: FeatureCore<ParticipationFrameByType>): Promise<void> {
    return installWith(core, createSpeechPlayer);
}

/** `createPlayer` makes the player of each agent that speaks. */
export async function installWith(
    core: FeatureCore<ParticipationFrameByType>,
    createPlayer: PlayerFactory,
): Promise<void> {
    const kitWords = await loadKitWords(language);
    let seatId = "";
    const shown = new Map<string, ShownAgent>();
    // The agents the last offers frame says this seat may send away, by id, each under the row key the frame gave it.
    let hereRows = new Map<string, HereRow>();
    const videos = installAgentVideos(core, shown, tileKey, () => seatId, record);
    const capture = seatCapture(core, () => seatId);
    const looks = createLooks(
        (bounds) => core.takePicture(bounds),
        (frame, options) => {
            core.send(frame, options);
        },
    );
    // Agents whose sound plays now: their tile shows them speaking.
    const speaking = new Set<string>();
    const voices = createAgentVoices(createPlayer, (agentId, sentence) => {
        core.speakAgentFigure(tileKey(agentId), sentence);
        const wasSpeaking = speaking.has(agentId);
        if (sentence === null) speaking.delete(agentId);
        else speaking.add(agentId);
        // Only a player that is still open reports, and `hide` closes the player of an agent before it leaves `shown`.
        if (speaking.has(agentId) !== wasSpeaking) draw(shown.get(agentId) as ShownAgent);
    });
    // Agents that stated that a turn of theirs runs: their tile is named as thinking while none of their sound plays.
    const thinking = new Set<string>();
    const presses = createSwitchPresses(core, capture, voices, shown, draw);
    let notHearingReason: string | undefined; // why the agents do not hear this seat's person now, if they do not
    const allAgents = installAllAgents({ shown, voices }, () => notHearingReason, presses);

    function showOwnReason(reason: string | undefined) {
        notHearingReason = reason;
        shown.forEach(draw);
    }

    function activityOf(agentId: string) {
        if (speaking.has(agentId)) return AGENT_ACTIVITY.SPEAKING;
        return thinking.has(agentId) ? AGENT_ACTIVITY.THINKING : AGENT_ACTIVITY.PRESENT;
    }

    function draw({ joined: frame, hearing, seeing, looking, framing, turnOutcome }: ShownAgent) {
        core.showAgentTile(
            {
                name: frame.name,
                activity: activityOf(frame.agent_id),
                sponsor: frame.sponsor,
                keepDays: frame.keep_days,
                figure: frame.figure,
                video: videos.of(frame.agent_id),
                gestures: frame.gestures,
                room: frame.room,
                framing: framing ?? frame.framing,
                hearing: hearingSwitch(hearing, notHearingReason, (on: boolean) => {
                    presses.hearing(frame.agent_id, on);
                }),
                listening: {
                    on: !voices.isMuted(frame.agent_id),
                    onChange: (on: boolean) => {
                        presses.listening(frame.agent_id, on);
                    },
                },
                seeing: seeingSwitch(seeing, (on: boolean) => {
                    presses.seeing(frame.agent_id, on);
                }),
                looking,
                turnState: turnStateOf(turnOutcome),
            },
            tileKey(frame.agent_id),
        );
        allAgents.redraw();
    }

    // The chat sends its lines to the agents shown now, and only then; the server holds them for the agents still joined.
    function readLines() {
        core.setLineReaders({
            names: [...shown.values()].map((agent) => agent.joined.name),
            frameType: PARTICIPATION_SIGNAL.LINE_FOR_AGENTS,
            send: (text) => {
                core.send({ type: PARTICIPATION_SIGNAL.LINE_FOR_AGENTS, text });
            },
        });
    }

    function show(frame: ParticipationFrameByType[PARTICIPATION_SIGNAL.AGENT_JOINED]) {
        const agent: ShownAgent = { ...shown.get(frame.agent_id), joined: frame };
        const isNew = !shown.has(frame.agent_id);
        shown.set(frame.agent_id, agent);
        draw(agent);
        drawOffers();
        if (isNew) readLines();
    }

    // What a frame of an agent states is kept with the agent and drawn on its tile; a frame of an agent that left is
    // dropped, and the answer says whether it was kept.
    function record(agentId: string, stated: Partial<ShownAgent> = {}) {
        const agent = shown.get(agentId);
        if (agent === undefined) return false;
        const recorded = { ...agent, ...stated };
        shown.set(agentId, recorded);
        draw(recorded);
        return true;
    }

    function showHearing(frame: ParticipationFrameByType[PARTICIPATION_SIGNAL.AGENT_HEARING]) {
        if (record(frame.agent_id, { hearing: frame.on })) presses.answered(frame.agent_id);
    }

    function showSeeing(frame: ParticipationFrameByType[PARTICIPATION_SIGNAL.AGENT_SEEING]) {
        record(frame.agent_id, { seeing: frame.on });
    }

    // The mark is drawn at each look and leaves after a while; a look in between starts the time over.
    const markTimers = new Map<string, ReturnType<typeof setTimeout>>();

    function showLooked(frame: ParticipationFrameByType[PARTICIPATION_SIGNAL.AGENT_LOOKED]) {
        const agent = shown.get(frame.agent_id);
        if (agent === undefined) return;
        clearTimeout(markTimers.get(frame.agent_id));
        setLooking(agent, true);
        markTimers.set(
            frame.agent_id,
            setTimeout(() => {
                markTimers.delete(frame.agent_id);
                // An agent that left clears the timer, so the agent is still shown.
                setLooking(shown.get(frame.agent_id) as ShownAgent, false);
            }, LOOK_MARK_MILLISECONDS),
        );
    }

    function setLooking(agent: ShownAgent, looking: boolean) {
        const marked = { ...agent, looking };
        shown.set(agent.joined.agent_id, marked);
        draw(marked);
    }

    const offers = document.createElement("div");
    offers.id = "agentOffers";
    offers.tabIndex = -1;
    const offersView = createAgentOffers();
    let offered: Offer[] = [];
    mount(AgentOffers, {
        target: offers,
        props: {
            view: offersView,
            words: kitWords,
            onCall: (agentKey: string) => {
                clearRefusal();
                core.send({ type: PARTICIPATION_SIGNAL.AGENT_ADD, agent_key: agentKey });
            },
            onSendAway: (rowKey: string) => {
                clearRefusal();
                core.send({ type: PARTICIPATION_SIGNAL.AGENT_REMOVE, agent_id: agentIdOfRow(hereRows, rowKey) });
            },
        },
    });
    core.addMoreItems(allAgents.element, offers);
    // A refusal leaves with the next offers frame (the server sends an add's own offers frame before its refusal) and
    // when the person closes More, for the server sends no frame when the person only lost the right.
    offers.closest("dialog")?.addEventListener("close", clearRefusal);

    function clearRefusal() {
        offersView.refusal = undefined;
    }

    function clearOffers() {
        offersView.shown = false;
        offersView.full = false;
        offersView.rows = [];
        offered = [];
        hereRows = new Map();
        clearRefusal();
    }

    function drawOffers() {
        offersView.rows = drawnRows(
            [...shown.values()].flatMap(({ joined, turnOutcome }) =>
                drawnHereRows(hereRows.get(joined.agent_id), joined.name, turnOutcome),
            ),
            offered,
        );
    }

    function showOffers(frame: ParticipationFrameByType[PARTICIPATION_SIGNAL.AGENT_OFFERS]) {
        clearRefusal();
        offered = frame.offers;
        hereRows = new Map(frame.here.map((row) => [row.agent_id, row]));
        offersView.shown = frame.shown;
        offersView.full = frame.full;
        redrawKeepingFocus(offers, drawOffers);
    }

    function hide(agentId: string) {
        shown.delete(agentId);
        speaking.delete(agentId);
        thinking.delete(agentId);
        clearTimeout(markTimers.get(agentId));
        markTimers.delete(agentId);
        voices.close(agentId);
        core.showAgentTile(null, tileKey(agentId));
        redrawKeepingFocus(offers, drawOffers);
        presses.forget(agentId);
        allAgents.redraw();
        readLines();
    }

    const seated = (
        frame: ServerFrameByType[SIGNAL_TYPE.ROOM_CREATED] | ServerFrameByType[SIGNAL_TYPE.EXISTING_PARTICIPANTS],
    ) => {
        seatId = frame.participant_id;
        // The server announces every agent still in the room to a new seat; one it does not announce has left.
        for (const agentId of shown.keys()) hide(agentId);
        clearOffers();
    };
    core.on(SIGNAL_TYPE.ROOM_CREATED, seated);
    core.on(SIGNAL_TYPE.EXISTING_PARTICIPANTS, seated);
    core.on(PARTICIPATION_SIGNAL.AGENT_JOINED, show);
    core.on(PARTICIPATION_SIGNAL.AGENT_LEFT, (frame) => {
        hide(frame.agent_id);
    });
    core.on(PARTICIPATION_SIGNAL.AGENT_HEARING, showHearing);
    core.on(PARTICIPATION_SIGNAL.AGENT_SEEING, showSeeing);
    core.on(PARTICIPATION_SIGNAL.AGENT_LOOK_REQUEST, (frame) => {
        void looks.answer(frame.request_id);
    });
    core.on(PARTICIPATION_SIGNAL.AGENT_LOOKED, showLooked);
    core.on(PARTICIPATION_SIGNAL.AGENT_VOICE, (frame) => {
        playVoice(voices, shown, frame);
    });
    core.on(PARTICIPATION_SIGNAL.AGENT_HELD, (frame) => {
        if (shown.has(frame.agent_id)) void holdAndReport(core, voices, frame);
    });
    core.on(PARTICIPATION_SIGNAL.AGENT_CONTINUED, (frame) => {
        voices.resume(frame.agent_id);
    });
    core.on(PARTICIPATION_SIGNAL.AGENT_STOP, (frame) => {
        voices.stop(frame.agent_id);
    });
    core.on(PARTICIPATION_SIGNAL.AGENT_GESTURE, (frame) => {
        if (shown.has(frame.agent_id)) core.gestureAgentFigure(tileKey(frame.agent_id), frame.gesture);
    });
    core.on(PARTICIPATION_SIGNAL.AGENT_FRAMING, (frame) => {
        if (record(frame.agent_id, { framing: frame.framing })) {
            core.frameAgentFigure(tileKey(frame.agent_id), frame.framing);
        }
    });
    core.on(PARTICIPATION_SIGNAL.AGENT_THINKING, (frame) => {
        const agent = shown.get(frame.agent_id);
        if (agent === undefined) return;
        core.thinkAgentFigure(tileKey(frame.agent_id), frame.on);
        if (frame.on) thinking.add(frame.agent_id);
        else thinking.delete(frame.agent_id);
        draw(agent);
    });
    core.on(PARTICIPATION_SIGNAL.AGENT_TURN_STATE, (frame) => {
        if (record(frame.agent_id, { turnOutcome: frame.outcome ?? undefined })) drawOffers();
    });
    core.on(PARTICIPATION_SIGNAL.AGENT_OFFERS, showOffers);
    core.on(PARTICIPATION_SIGNAL.AGENT_LINE, (frame) => {
        core.receiveChatLine(featureView(AgentLine, { name: frame.name, text: frame.text }));
    });
    core.on(PARTICIPATION_SIGNAL.AGENT_REFUSED, (frame) => {
        offersView.refusal = frame.reason;
    });
    reportFigureEnds(core, shown);
    followCore(core, capture, shown, allAgents.redraw);
    core.onCallEnded(() => {
        looks.end();
        for (const agentId of shown.keys()) hide(agentId);
        clearOffers();
    });
    installEarMarks(core, shown, tileKey, () => seatId, capture, showOwnReason);
}
