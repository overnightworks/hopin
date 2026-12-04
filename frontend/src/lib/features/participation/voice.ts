import type { Held, Playback, Player } from "overnightworks-speech-browser";
import type { AgentSentence } from "#lib/call/feature-port.ts";
import { VOICE_PATH, type FIGURE_MOOD } from "./wire.ts";

export type PlayerFactory = () => Player;

/** What the person's browser plays of the agents' sentences: each agent's voices go to a player of its own, in the order they arrive, and the agent counts as speaking from the start of one of its sounds to its end, except while its player is paused. A sound plays while its route's body still arrives, and one whose body breaks off ends where it broke. */
export interface AgentVoices {
    /** Queues the voice of the route's id, spoken with `mood`, behind the agent's earlier ones; the agent's first voice creates its player. */
    play(agentId: string, voiceId: string, mood?: FIGURE_MOOD): void;
    /** Holds the agent's player at once where the sound of the route's `voiceId` is, which also holds the sounds that arrive meanwhile, and reports the agent silent until `resume`. When the sentence `playsOut` the sound ends on this browser's own clock first and the player holds before any next sound, the agent counting as speaking until that end and paused after it, unless a stop, a mute, a resume or a close came first. Answers how the hold went: where the sound stood, that the sound had ended and the player holds after it, or `overtaken` when no hold came: the player has no sound of that voice here (none was handed over, the agent was stopped or muted since, the sound ended before a later one ended, or `voiceId` is absent), so it holds the sounds that start later and sets the pause. */
    hold(agentId: string, voiceId: string | undefined, playsOut: boolean): Promise<Held>;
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
    /** The sentence of the sound that started last, while a sound plays. */
    sentence: AgentSentence | null;
    /** What was last reported: the sentence while one is heard, else null. */
    reported: AgentSentence | null;
    /** The sounds handed over that wait or play, and the last one that ended, by their route's id, until the agent is stopped or muted. */
    readonly playbacks: Map<string, Playback>;
    /** The route's id of the sound that ended last, which stays in `playbacks` until a later one ends. */
    lastEnded: string | undefined;
}

// The agent is heard speaking while a sound plays and its player is not paused; a sound that starts inside a pause's ramp is heard only once the player resumes.
function show(report: SentenceReport, agentId: string, held: AgentPlayer) {
    const heard = held.paused || held.playing === 0 ? null : held.sentence;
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
async function follow(report: SentenceReport, agentId: string, held: AgentPlayer, sound: Sound) {
    const { playback, voiceId, mood } = sound;
    const isOpen = () => held.open;
    held.playbacks.set(voiceId, playback);
    const start = await playback.started;
    if (!isOpen()) return;
    if (start.kind !== "playing") {
        retire(held, voiceId);
        return;
    }
    held.playing += 1;
    held.sentence = { voice: held.player.tap, mood };
    show(report, agentId, held);
    await playback.ended;
    if (!isOpen()) return;
    held.playing -= 1;
    retire(held, voiceId);
    show(report, agentId, held);
}

// A stop or a mute ends the player's pause and every sound handed over so far.
function clearHold(held: AgentPlayer) {
    held.paused = false;
    held.playbacks.clear();
    held.lastEnded = undefined;
}

// The player lets the sound end and holds before the next one; the agent counts as paused once that hold has settled, unless a stop, a mute, a resume or a close overtook it, which already ended the pause.
async function holdAfterEnd(
    report: SentenceReport,
    agentId: string,
    held: AgentPlayer,
    playback: Playback,
): Promise<Held> {
    const outcome = await held.player.pauseAt(playback, Infinity);
    if (outcome.kind !== "overtaken") {
        held.paused = true;
        show(report, agentId, held);
    }
    return outcome;
}

// The player holds at once, where the sound of `voiceId` is, or after its end when it `playsOut`; a player that has no such sound holds the sounds that start later instead. The agent counts as paused from the call, not from its settling, so a sound that starts inside the ramp is not shown; a resume, a stop or a mute that overtakes the hold ends the pause.
function holdPlayer(
    report: SentenceReport,
    agentId: string,
    held: AgentPlayer,
    voiceId: string | undefined,
    playsOut: boolean,
): Promise<Held> {
    const playback = voiceId === undefined ? undefined : held.playbacks.get(voiceId);
    if (playback !== undefined && playsOut) return holdAfterEnd(report, agentId, held, playback);
    held.paused = true;
    show(report, agentId, held);
    if (playback === undefined) {
        held.player.pause();
        return Promise.resolve({ kind: "overtaken" });
    }
    return held.player.pauseAt(playback, 0);
}

type SentenceReport = (agentId: string, sentence: AgentSentence | null) => void;

interface Sound {
    readonly playback: Playback;
    readonly voiceId: string;
    readonly mood: FIGURE_MOOD | undefined;
}

/** `createPlayer` makes one player for each agent, because a player has one audio node; `report` is told, at the start of each of the agent's sounds, the sentence it speaks: the player's node and the sound's mood, and null once the agent is silent. */
export function createAgentVoices(createPlayer: PlayerFactory, report: SentenceReport): AgentVoices {
    const players = new Map<string, AgentPlayer>();
    // The agents this browser muted; an agent's player is made only at its first voice, so the choice is kept here.
    const muted = new Set<string>();

    function playerOf(agentId: string) {
        let held = players.get(agentId);
        if (held === undefined) {
            held = {
                player: createPlayer(),
                open: true,
                playing: 0,
                paused: false,
                sentence: null,
                reported: null,
                playbacks: new Map(),
                lastEnded: undefined,
            };
            held.player.setMuted(muted.has(agentId));
            players.set(agentId, held);
        }
        return held;
    }

    return {
        play(agentId, voiceId, mood) {
            const held = playerOf(agentId);
            const playback = held.player.play(`${VOICE_PATH}/${voiceId}`);
            void follow(report, agentId, held, { playback, voiceId, mood });
        },
        hold: (agentId, voiceId, playsOut) => holdPlayer(report, agentId, playerOf(agentId), voiceId, playsOut),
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
            if (isMuted) clearHold(held);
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
