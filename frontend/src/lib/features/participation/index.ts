import { loadKitWords } from "overnightworks-design";
import { createPlayer as createSpeechPlayer, startCapture } from "overnightworks-speech-browser";
import { mount } from "svelte";
import { AGENT_ACTIVITY, type FeatureCore, type HearingMark } from "#lib/call/feature-port.ts";
import { featureView } from "#lib/ui/chat.svelte.ts";
import { language } from "#lib/words.ts";
import { SIGNAL_TYPE, type ServerFrameByType } from "#lib/wire.ts";
import "./participation.css";
import AgentLine from "./AgentLine.svelte";
import AgentOffers from "./AgentOffers.svelte";
import { createHearingCapture } from "./hearing.ts";
import { createLooks } from "./looking.ts";
import {
    createAgentOffers,
    dropLapsedEnding,
    hereRowOf,
    keepStandingEndings,
    outcomeOf,
    redrawKeepingFocus,
    refusalOf,
    rowsOf,
    turnStateOf,
    type Ending,
} from "./offers.svelte.ts";
import { createAgentVoices, type AgentVoices, type PlayerFactory } from "./voice.ts";
import {
    HEARING_PATH,
    HOLD_OUTCOME,
    PARTICIPATION_SIGNAL,
    type HeardSeat,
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
    // The server's record of the sponsor's switches; absent until its frame comes, which only the sponsor gets.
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

function tileKey(agentId: string) {
    return `agent-${agentId}`;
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
    // The ids of the agents the last offers frame says this seat may send away: the control lists only them as here.
    let sendAway = new Set<string>();
    const capture = createHearingCapture(
        () => `${location.protocol.replace("http", "ws")}//${location.host}${HEARING_PATH}/${seatId}`,
        startCapture,
    );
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
    // Agents whose switch the person pressed off and whose record has not answered yet: until it does, the capture
    // stays closed, for no sound sent after the press may reach them, whichever other agents still hear the person.
    const pressedOff = new Set<string>();

    function hearingAgents() {
        if (pressedOff.size > 0) return 0;
        return [...shown.values()].filter((agent) => agent.hearing === true).length;
    }

    // The seats some agent hears, as the server's last snapshot says, and the participants (null is the own tile)
    // whose tile shows marks of it now.
    let heardSeats: readonly HeardSeat[] = [];
    let marked = new Set<string | null>();

    // The marks of a seat are the agents shown that hear it, in the order they were shown.
    function drawEarMarks() {
        const next = new Map<string | null, HearingMark[]>();
        for (const { seat, agent_ids: agentIds } of heardSeats) {
            const marks = [...shown.values()]
                .filter(({ joined }) => agentIds.includes(joined.agent_id))
                .map(({ joined }) => ({ key: tileKey(joined.agent_id), agent: joined.name }));
            if (marks.length > 0) next.set(seat === seatId ? null : seat, marks);
        }
        for (const participant of marked) if (!next.has(participant)) core.showHearingMarks(participant, []);
        for (const [participant, marks] of next) core.showHearingMarks(participant, marks);
        marked = new Set(next.keys());
    }

    function showHeardSeats(seats: readonly HeardSeat[]) {
        heardSeats = seats;
        drawEarMarks();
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
                figure: frame.figure,
                gestures: frame.gestures,
                room: frame.room,
                framing: framing ?? frame.framing,
                hearing:
                    hearing === undefined
                        ? undefined
                        : {
                              on: hearing,
                              onChange: (on: boolean) => {
                                  if (!on) {
                                      pressedOff.add(frame.agent_id);
                                      capture.setHearers(hearingAgents());
                                  }
                                  core.send({ type: PARTICIPATION_SIGNAL.AGENT_HEARING, agent_id: frame.agent_id, on });
                              },
                          },
                listening: {
                    on: !voices.isMuted(frame.agent_id),
                    onChange: (on: boolean) => {
                        voices.setMuted(frame.agent_id, !on);
                        draw(shown.get(frame.agent_id) as ShownAgent);
                    },
                },
                seeing:
                    seeing === undefined
                        ? undefined
                        : {
                              on: seeing,
                              onChange: (on: boolean) => {
                                  core.send({ type: PARTICIPATION_SIGNAL.AGENT_SEEING, agent_id: frame.agent_id, on });
                              },
                          },
                looking,
                turnState: turnStateOf(turnOutcome),
            },
            tileKey(frame.agent_id),
        );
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
        drawEarMarks();
    }

    function showHearing(frame: ParticipationFrameByType[PARTICIPATION_SIGNAL.AGENT_HEARING]) {
        const agent = shown.get(frame.agent_id);
        if (agent === undefined) return;
        pressedOff.delete(frame.agent_id);
        const recorded = { ...agent, hearing: frame.on };
        shown.set(frame.agent_id, recorded);
        draw(recorded);
        capture.setHearers(hearingAgents());
    }

    function showSeeing(frame: ParticipationFrameByType[PARTICIPATION_SIGNAL.AGENT_SEEING]) {
        const agent = shown.get(frame.agent_id);
        if (agent === undefined) return;
        const recorded = { ...agent, seeing: frame.on };
        shown.set(frame.agent_id, recorded);
        draw(recorded);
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
    // The last offers frame and how each agent's last invitation ended, which the row shows until a new call.
    let offered: Offer[] = [];
    const endings = new Map<string, Ending>();
    mount(AgentOffers, {
        target: offers,
        props: {
            view: offersView,
            words: kitWords,
            onOutcomeEnd: (agentKey: string) => {
                dropLapsedEnding(endings, offered, agentKey);
                drawOffers();
            },
            onCall: (agentKey: string) => {
                clearRefusal();
                core.send({ type: PARTICIPATION_SIGNAL.AGENT_ADD, agent_key: agentKey });
            },
            onSendAway: (agentId: string) => {
                clearRefusal();
                core.send({ type: PARTICIPATION_SIGNAL.AGENT_REMOVE, agent_id: agentId });
            },
        },
    });
    core.addMoreItems(offers);
    // A refusal leaves with the next offers frame (the server sends an add's own offers frame before its refusal) and
    // when the person closes More, for the server sends no frame when the person only lost the right. Every ended row
    // leaves with the control too.
    offers.closest("dialog")?.addEventListener("close", () => {
        clearRefusal();
        endings.clear();
        drawOffers();
    });

    function clearRefusal() {
        offersView.refusal = undefined;
    }

    function clearOffers() {
        offersView.shown = false;
        offersView.full = false;
        offersView.rows = [];
        offered = [];
        sendAway = new Set();
        endings.clear();
        clearRefusal();
    }

    function drawOffers() {
        offersView.rows = rowsOf(
            [...shown.values()]
                .filter(({ joined }) => sendAway.has(joined.agent_id))
                .map(({ joined, turnOutcome }) => hereRowOf(joined.agent_id, joined.name, turnOutcome)),
            offered,
            endings,
        );
    }

    function showOffers(frame: ParticipationFrameByType[PARTICIPATION_SIGNAL.AGENT_OFFERS]) {
        clearRefusal();
        offered = frame.offers;
        keepStandingEndings(endings, offered);
        offersView.shown = frame.shown;
        offersView.full = frame.full;
        sendAway = new Set(frame.send_away);
        redrawKeepingFocus(offers, drawOffers);
    }

    function showEnding(frame: ParticipationFrameByType[PARTICIPATION_SIGNAL.AGENT_INVITATION_ENDED]) {
        endings.set(frame.agent_key, { name: frame.name, outcome: outcomeOf(frame.outcome) });
        drawOffers();
    }

    function hide(agentId: string) {
        shown.delete(agentId);
        pressedOff.delete(agentId);
        speaking.delete(agentId);
        thinking.delete(agentId);
        clearTimeout(markTimers.get(agentId));
        markTimers.delete(agentId);
        voices.close(agentId);
        core.showAgentTile(null, tileKey(agentId));
        redrawKeepingFocus(offers, drawOffers);
        capture.setHearers(hearingAgents());
        readLines();
        drawEarMarks();
    }

    const seated = (
        frame: ServerFrameByType[SIGNAL_TYPE.ROOM_CREATED] | ServerFrameByType[SIGNAL_TYPE.EXISTING_PARTICIPANTS],
    ) => {
        seatId = frame.participant_id;
        // The server announces every agent still in the room to a new seat; one it does not announce has left.
        for (const agentId of shown.keys()) hide(agentId);
        clearOffers();
        showHeardSeats([]);
    };
    core.on(SIGNAL_TYPE.ROOM_CREATED, seated);
    core.on(SIGNAL_TYPE.EXISTING_PARTICIPANTS, seated);
    core.on(PARTICIPATION_SIGNAL.AGENT_JOINED, show);
    core.on(PARTICIPATION_SIGNAL.AGENT_LEFT, (frame) => {
        hide(frame.agent_id);
    });
    core.on(PARTICIPATION_SIGNAL.AGENT_HEARING, showHearing);
    core.on(PARTICIPATION_SIGNAL.HEARD_SEATS, (frame) => {
        showHeardSeats(frame.seats);
    });
    core.on(SIGNAL_TYPE.PARTICIPANT_LEFT, (frame) => {
        showHeardSeats(heardSeats.filter(({ seat }) => seat !== frame.participant_id));
    });
    core.on(PARTICIPATION_SIGNAL.AGENT_SEEING, showSeeing);
    core.on(PARTICIPATION_SIGNAL.AGENT_LOOK_REQUEST, (frame) => {
        void looks.answer(frame.request_id);
    });
    core.on(PARTICIPATION_SIGNAL.AGENT_LOOKED, showLooked);
    core.on(PARTICIPATION_SIGNAL.AGENT_VOICE, (frame) => {
        if (shown.has(frame.agent_id)) voices.play(frame.agent_id, frame.voice_id, frame.mood);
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
        const agent = shown.get(frame.agent_id);
        if (agent === undefined) return;
        const recorded = { ...agent, framing: frame.framing };
        shown.set(frame.agent_id, recorded);
        draw(recorded);
        core.frameAgentFigure(tileKey(frame.agent_id), frame.framing);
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
        const agent = shown.get(frame.agent_id);
        if (agent === undefined) return;
        const stated = { ...agent, turnOutcome: frame.outcome ?? undefined };
        shown.set(frame.agent_id, stated);
        draw(stated);
        drawOffers();
    });
    core.on(PARTICIPATION_SIGNAL.AGENT_OFFERS, showOffers);
    core.on(PARTICIPATION_SIGNAL.AGENT_INVITATION_ENDED, showEnding);
    core.on(PARTICIPATION_SIGNAL.AGENT_LINE, (frame) => {
        core.receiveChatLine(featureView(AgentLine, { name: frame.name, text: frame.text }));
    });
    core.on(PARTICIPATION_SIGNAL.AGENT_REFUSED, (frame) => {
        offersView.refusal = refusalOf(frame.reason);
    });
    core.onAgentFigureEnded((key, code) => {
        const agentId = [...shown.keys()].find((id) => tileKey(id) === key);
        if (agentId === undefined) return;
        core.send({ type: PARTICIPATION_SIGNAL.AGENT_FIGURE_ENDED, agent_id: agentId, code });
    });
    core.onMicrophone((stream) => {
        capture.setStream(stream);
    });
    core.onCallEnded(() => {
        looks.end();
        for (const agentId of shown.keys()) hide(agentId);
        clearOffers();
        showHeardSeats([]);
    });
}
