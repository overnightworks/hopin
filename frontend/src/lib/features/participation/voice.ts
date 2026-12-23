import type { Held, Playback, Player } from "overnightworks-speech-browser";
import type { AgentSentence } from "#lib/call/feature-port.ts";
import { spokenSounds } from "./spokenSounds.ts";
import { HOLD_OUTCOME, VOICE_PATH, type FIGURE_MOOD } from "./wire.ts";

export type PlayerFactory = () => Player;

/** How an agent's hold went in this browser, as the server's report states it: the sound held where it stood, or its end met before the hold (also one a mute ended after its start), each with the seconds the sound had played; `overtaken` when no sound of the hold's voice had started playing here by the hold, or when a stop, a resume or a close overtook it. */
export type HoldAnswer =
    | { readonly kind: HOLD_OUTCOME.HELD | HOLD_OUTCOME.HELD_AFTER_END; readonly playedSeconds: number }
    | { readonly kind: HOLD_OUTCOME.OVERTAKEN };

/** The hold of the server that stops an agent's sound: the voice of the sentence it stops, none when no sentence plays; whether that sentence plays to its end; and the milliseconds, ascending, at which the words its marks gave by the hold end. */
export interface VoiceHold {
    readonly voiceId: string | undefined;
    readonly playsOut: boolean;
    readonly wordEndsMs: readonly number[];
}

/** What the person's browser plays of the agents' sentences: each agent's voices go to a player of its own, in the order they arrive, and the agent counts as speaking from the start of one of its sounds to its end, except while its player is paused. A sound plays while its route's body still arrives, and one whose body breaks off ends where it broke. The sentence of a sound carries the timed sounds read for it so far. */
export interface AgentVoices {
    /** Queues the voice of the route's id, spoken with `mood`, behind the agent's earlier ones; the agent's first voice creates its player. Where the agent `drawsFigure` and is not muted, the voice's timed sounds are read for it until its playback ends. */
    play(agentId: string, voiceId: string, mood?: FIGURE_MOOD, drawsFigure?: boolean): void;
    /** Holds the agent's player where the sound of the hold's `voiceId` is, which also holds the sounds that arrive meanwhile, and reports the agent silent until `resume`. The sound holds at the first of the hold's word ends after its played position, and at once when it has none, has not started here or is past the last end. When the sentence `playsOut` the sound ends on this browser's own clock first and the player holds before any next sound. The agent counts as speaking until the hold settles, and paused after it, unless a stop, a mute, a resume or a close came first; a hold at once pauses it from the call. Answers how the hold went: where the sound held, or that the sound had ended (also by a mute after its start) with the seconds it had played, and `overtaken` when no sound of that voice had started playing here by the hold: none was handed over, the agent was stopped or muted before the sound started, the sound ended before a later one ended, it was refused or failed before its start, it still waits behind an earlier sound, or `voiceId` is absent; the player then holds the sounds that start later and sets the pause. */
    hold(agentId: string, hold: VoiceHold): Promise<HoldAnswer>;
    /** Lets the agent's player go on from where it paused, and reports the agent speaking again when a sound plays. */
    resume(agentId: string): void;
    /** Ends the agent's playing sound at once and drops its waiting ones, ends a pause, and reports the agent silent; later sounds play. */
    stop(agentId: string): void;
    /** Mutes or unmutes the agent in this browser alone: muted, its playing sound ends at once, its waiting ones and every later one never play and are not fetched, and the agent is reported silent; unmuted, the agent's next sounds play. The choice lasts until `close`. */
    setMuted(agentId: string, muted: boolean): void;
    isMuted(agentId: string): boolean;
    /** Closes the agent's player, which ends every sound of it, and reports nothing more for the agent. */
    close(agentId: string): void;
}

interface AgentPlayer {
    readonly player: Player;
    /** False once the agent's player is closed. */
    open: boolean;
    playing: number;
    paused: boolean;
    /** The sound that started last. */
    latest: Handed | undefined;
    /** What was last reported: the sentence while one is heard, else null. */
    reported: AgentSentence | null;
    /** The sounds handed over that wait or play, and the last one that ended, by their route's id, until the agent is stopped or muted. */
    readonly playbacks: Map<string, Handed>;
    /** The route's id of the sound that ended last, which stays in `playbacks` until a later one ends. */
    lastEnded: string | undefined;
    /** The sound a mute ended after its start, else the last started one that had ended on its own, which this browser heard to its playback's `playedSeconds()`; kept apart from `playbacks` until a later mute ends another started sound, a stop or the close. */
    heard: Heard | undefined;
}

/** A sound handed to the agent's player, whether it had started playing here, and the sentence it speaks, which a line of its timed sounds replaces. */
interface Handed {
    readonly playback: Playback;
    started: boolean;
    sentence: AgentSentence;
}

interface Heard {
    readonly voiceId: string;
    readonly playback: Playback;
}

function agentPlayer(player: Player): AgentPlayer {
    return {
        player,
        open: true,
        playing: 0,
        paused: false,
        latest: undefined,
        reported: null,
        playbacks: new Map(),
        lastEnded: undefined,
        heard: undefined,
    };
}

// The agent is heard speaking while a sound plays and its player is not paused; a sound that starts inside a pause's ramp is heard only once the player resumes.
function show(report: SentenceReport, agentId: string, held: AgentPlayer) {
    const sounding = held.paused || held.playing === 0 ? undefined : held.latest;
    const heard = sounding?.sentence ?? null;
    if (heard === held.reported) return;
    held.reported = heard;
    report(agentId, heard);
}

// A sound that ended is kept only until a later one ends, so a long call holds no more than the sounds that wait or play and the one that ended last; a hold on a sound forgotten then answers `overtaken`.
function retire(held: AgentPlayer, voiceId: string) {
    if (held.lastEnded !== undefined) held.playbacks.delete(held.lastEnded);
    held.lastEnded = voiceId;
}

// A refused or failed sound never starts, so it neither makes the agent speak nor shows an error.
async function follow(report: SentenceReport, agentId: string, held: AgentPlayer, voiceId: string, handed: Handed) {
    const { playback } = handed;
    const isOpen = () => held.open;
    held.playbacks.set(voiceId, handed);
    const start = await playback.started;
    if (!isOpen()) return;
    if (start.kind !== "playing") {
        retire(held, voiceId);
        return;
    }
    handed.started = true;
    held.playing += 1;
    held.latest = handed;
    show(report, agentId, held);
    await playback.ended;
    if (!isOpen()) return;
    held.playing -= 1;
    retire(held, voiceId);
    show(report, agentId, held);
}

// The sounds are read from the handing over, so a sentence starts with those that are there. The read ends with the playback, also with that of a closed player or of a sound that never started.
async function followSounds(
    report: SentenceReport,
    agentId: string,
    held: AgentPlayer,
    voiceId: string,
    handed: Handed,
) {
    const reading = new AbortController();
    void handed.playback.ended.then(() => {
        reading.abort();
    });
    const played = () => handed.playback.playedSeconds();
    for await (const sounds of spokenSounds(voiceId, reading.signal)) {
        handed.sentence = { ...handed.sentence, sounds: { sounds, played } };
        if (held.open) show(report, agentId, held);
    }
}

// Hands the agent's player the voice of the route's id and follows its sound, and reads its timed sounds where `readsSounds`.
function handOver(report: SentenceReport, agentId: string, held: AgentPlayer, { voiceId, mood, readsSounds }: Voice) {
    const playback = held.player.play(`${VOICE_PATH}/${voiceId}`);
    const handed: Handed = { playback, started: false, sentence: { voice: held.player.tap, mood } };
    void follow(report, agentId, held, voiceId, handed);
    if (readsSounds) void followSounds(report, agentId, held, voiceId, handed);
}

// A stop ends the player's pause and every sound handed over so far, and what this browser heard of them.
function clearHold(held: AgentPlayer) {
    held.paused = false;
    held.playbacks.clear();
    held.lastEnded = undefined;
    held.heard = undefined;
}

// A mute ends the player's pause and every sound handed over so far. The sound it ended after its start, else the last started sound that ended on its own, stays as what this browser heard, so a hold that comes later reports how far.
function muteHold(held: AgentPlayer) {
    const playing = [...held.playbacks].find(([voiceId, handed]) => handed.started && voiceId !== held.lastEnded);
    const voiceId = playing?.[0] ?? held.lastEnded;
    const handed = voiceId === undefined ? undefined : held.playbacks.get(voiceId);
    if (voiceId !== undefined && handed?.started) held.heard = { voiceId, playback: handed.playback };
    held.paused = false;
    held.playbacks.clear();
    held.lastEnded = undefined;
}

// The player holds the sound at a position ahead, or lets it end and holds before the next one (`Infinity`); the agent counts as paused once that hold has settled, unless a stop, a mute, a resume or a close overtook it, which already ended the pause.
async function holdAhead(
    report: SentenceReport,
    agentId: string,
    held: AgentPlayer,
    playback: Playback,
    seconds: number,
): Promise<Held> {
    const outcome = await held.player.pauseAt(playback, seconds);
    if (HOLD_OUTCOME_OF[outcome.kind] !== HOLD_OUTCOME.OVERTAKEN) {
        held.paused = true;
        show(report, agentId, held);
    }
    return outcome;
}

// The speech library's hold kinds carry the wire's tokens; this names each as the wire's `HOLD_OUTCOME`.
const HOLD_OUTCOME_OF: Record<Held["kind"], HOLD_OUTCOME> = {
    [HOLD_OUTCOME.HELD]: HOLD_OUTCOME.HELD,
    [HOLD_OUTCOME.HELD_AFTER_END]: HOLD_OUTCOME.HELD_AFTER_END,
    [HOLD_OUTCOME.OVERTAKEN]: HOLD_OUTCOME.OVERTAKEN,
};

const OVERTAKEN: HoldAnswer = { kind: HOLD_OUTCOME.OVERTAKEN };

function heardTo(playback: Playback): HoldAnswer {
    return { kind: HOLD_OUTCOME.HELD_AFTER_END, playedSeconds: playback.playedSeconds() };
}

// How the player's hold went, as the seat reports it: a sound that had not started playing by the hold, or one a stop, a resume or a close overtook, is `overtaken`; one a mute overtook after its start played to its mute point.
async function answered(held: AgentPlayer, handed: Handed, started: boolean, hold: Promise<Held>): Promise<HoldAnswer> {
    const outcome = await hold;
    if (HOLD_OUTCOME_OF[outcome.kind] === HOLD_OUTCOME.OVERTAKEN)
        return held.heard?.playback === handed.playback ? heardTo(handed.playback) : OVERTAKEN;
    if (!started) return OVERTAKEN;
    return "playedSeconds" in outcome
        ? { kind: HOLD_OUTCOME.HELD, playedSeconds: outcome.playedSeconds }
        : heardTo(handed.playback);
}

// A player that has no sound of the voice holds the sounds that start later instead; a sound a mute ended after its start, or one that ended on its own before a mute, was heard to where `held.heard` says.
function holdWithoutSound(report: SentenceReport, agentId: string, held: AgentPlayer, voiceId: string | undefined) {
    held.paused = true;
    show(report, agentId, held);
    held.player.pause();
    const heard = held.heard;
    return Promise.resolve(heard !== undefined && heard.voiceId === voiceId ? heardTo(heard.playback) : OVERTAKEN);
}

const MILLISECONDS_PER_SECOND = 1000;

// The first word end after the sound's position, in seconds; 0 holds at once, for a sound past the last end or without ends.
function nextWordEnd(playedSeconds: number, wordEndsMs: readonly number[]): number {
    const end = wordEndsMs.find((endMs) => endMs / MILLISECONDS_PER_SECOND > playedSeconds);
    return end === undefined ? 0 : end / MILLISECONDS_PER_SECOND;
}

// Where the sound is held, in seconds: after its end when it plays out, at its next word end once it has started here, at once otherwise.
function holdPosition(playsOut: boolean, started: boolean, playback: Playback, wordEndsMs: readonly number[]): number {
    if (playsOut) return Infinity;
    return started ? nextWordEnd(playback.playedSeconds(), wordEndsMs) : 0;
}

// The player holds the sound of the hold's voice at its next word end, after its end when it plays out, or at once when it has not started here. An agent held at once counts as paused from the call, not from its settling, so a sound that starts inside the ramp is not shown; a resume, a stop or a mute that overtakes the hold ends the pause.
function holdPlayer(
    report: SentenceReport,
    agentId: string,
    held: AgentPlayer,
    { voiceId, playsOut, wordEndsMs }: VoiceHold,
): Promise<HoldAnswer> {
    const handed = voiceId === undefined ? undefined : held.playbacks.get(voiceId);
    if (handed === undefined) return holdWithoutSound(report, agentId, held, voiceId);
    const { started, playback } = handed;
    const position = holdPosition(playsOut, started, playback, wordEndsMs);
    if (position === 0) {
        held.paused = true;
        show(report, agentId, held);
        return answered(held, handed, started, held.player.pauseAt(playback, 0));
    }
    return answered(held, handed, started, holdAhead(report, agentId, held, playback, position));
}

type SentenceReport = (agentId: string, sentence: AgentSentence | null) => void;

interface Voice {
    readonly voiceId: string;
    readonly mood: FIGURE_MOOD | undefined;
    readonly readsSounds: boolean;
}

/** `createPlayer` makes one player for each agent, because a player has one audio node; `report` is told, at the start of each of the agent's sounds and with each line of its timed sounds, the sentence it speaks: the player's node, the sound's mood and the sounds read so far, and null once the agent is silent. */
export function createAgentVoices(createPlayer: PlayerFactory, report: SentenceReport): AgentVoices {
    const players = new Map<string, AgentPlayer>();
    // The agents this browser muted; an agent's player is made only at its first voice, so the choice is kept here.
    const muted = new Set<string>();

    function playerOf(agentId: string) {
        let held = players.get(agentId);
        if (held === undefined) {
            held = agentPlayer(createPlayer());
            held.player.setMuted(muted.has(agentId));
            players.set(agentId, held);
        }
        return held;
    }

    return {
        play(agentId, voiceId, mood, drawsFigure) {
            const readsSounds = drawsFigure === true && !muted.has(agentId);
            handOver(report, agentId, playerOf(agentId), { voiceId, mood, readsSounds });
        },
        hold: (agentId, hold) => holdPlayer(report, agentId, playerOf(agentId), hold),
        resume(agentId) {
            const held = players.get(agentId);
            if (held === undefined) return;
            held.player.resume();
            held.paused = false;
            show(report, agentId, held);
        },
        // A stop leaves a pause standing, so the player resumes right after it: it is then silent and ready.
        stop(agentId) {
            const held = players.get(agentId);
            if (held === undefined) return;
            held.player.stop();
            held.player.resume();
            clearHold(held);
        },
        // Muting clears the player's pause, so the agent is no longer held here.
        setMuted(agentId, isMuted) {
            if (isMuted) muted.add(agentId);
            else muted.delete(agentId);
            const held = players.get(agentId);
            if (held === undefined) return;
            held.player.setMuted(isMuted);
            if (isMuted) muteHold(held);
            show(report, agentId, held);
        },
        isMuted: (agentId) => muted.has(agentId),
        close(agentId) {
            muted.delete(agentId);
            const held = players.get(agentId);
            held?.player.close();
            if (held) held.open = false;
            players.delete(agentId);
        },
    };
}
