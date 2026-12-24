import type { Held, Playback, Player, PlaybackEnd, PlaybackStart, Sound } from "overnightworks-speech-browser";
import { HOLD_OUTCOME } from "./wire.ts";

/** A sound the player was handed; the test starts it and ends it by hand. */
export interface FakeSound {
    readonly sound: Sound;
    readonly ended: Promise<PlaybackEnd>;
    /** Starts the sound; while the player pauses it waits for the resume, unless it starts inside the pause's ramp. */
    start(options?: { inRamp?: boolean }): Promise<void>;
    end(end: PlaybackEnd): Promise<void>;
}

export interface FakePlayer {
    readonly tap: AudioNode;
    readonly sounds: FakeSound[];
    readonly stoppers: (() => Promise<void>)[];
    readonly mutes: (() => Promise<void>)[];
    /** What a pause holds back: a sound's start, or the end of one that plays on, until `resume`. */
    readonly held: (() => Promise<void>)[];
    closed: boolean;
    muted: boolean;
    paused: boolean;
    /** What the player's playbacks read as played seconds; the test sets it. */
    playedSeconds: number;
}

// The feature reads a playback one promise turn after it resolves.
async function settled() {
    await Promise.resolve();
    await Promise.resolve();
}

// How each playback of a fake player ended, until it does.
const endings = new WeakMap<Playback, PlaybackEnd>();

// Like the player: a sound that ended reads what its end says (0 for a refused one), a failed one and one still going what the test set.
function playedBy(fake: FakePlayer, end: PlaybackEnd | undefined) {
    if (end === undefined || end.kind === "failed") return fake.playedSeconds;
    return end.kind === "refused" ? 0 : end.playedSeconds;
}

/** The playback a fake player hands over for a sound; its start and end are the test's. */
function playOn(fake: FakePlayer, sound: Sound): Playback {
    const started = Promise.withResolvers<PlaybackStart>();
    const ended = Promise.withResolvers<PlaybackEnd>();
    const playback: Playback = {
        started: started.promise,
        ended: ended.promise,
        playedSeconds: () => playedBy(fake, endings.get(playback)),
    };
    const end = async (how: PlaybackEnd) => {
        if (endings.has(playback)) return;
        endings.set(playback, how);
        started.resolve({ kind: "ended" });
        ended.resolve(how);
        await settled();
    };
    const whenRunning = async (step: () => Promise<void>) => {
        if (fake.paused) fake.held.push(step);
        else await step();
    };
    fake.sounds.push({
        sound,
        ended: ended.promise,
        start: (options) => {
            const begin = async () => {
                started.resolve({ kind: "playing", contextTime: 0, context: {} as AudioContext });
                await settled();
            };
            return options?.inRamp ? begin() : whenRunning(begin);
        },
        end: (how) => whenRunning(() => end(how)),
    });
    fake.stoppers.push(() => end({ kind: "stopped", playedSeconds: fake.playedSeconds }));
    fake.mutes.push(() => end({ kind: "muted", playedSeconds: fake.playedSeconds }));
    if (fake.muted) void end({ kind: "muted", playedSeconds: 0 });
    return playback;
}

/** The settling of a fake player's pending `pauseAt`, which each of the calls that overtake it ends. */
function pauseAtOf(fake: FakePlayer) {
    let overtakeable: ((held: Held) => void) | undefined;
    const overtake = () => {
        overtakeable?.({ kind: HOLD_OUTCOME.OVERTAKEN });
        overtakeable = undefined;
    };
    const pauseAt = (playback: Playback, seconds: number): Promise<Held> => {
        const ending = endings.get(playback)?.kind;
        if (ending === "stopped" || ending === "muted") return Promise.resolve({ kind: HOLD_OUTCOME.OVERTAKEN });
        return new Promise<Held>((resolve) => {
            overtake();
            overtakeable = resolve;
            const settle = (held: Held) => {
                if (overtakeable !== resolve) return;
                overtakeable = undefined;
                fake.paused = true;
                resolve(held);
            };
            if (seconds === Infinity && ending === undefined) {
                void playback.ended.then(() => {
                    settle({ kind: HOLD_OUTCOME.HELD_AFTER_END });
                });
                return;
            }
            // A position at or behind the played one pauses at once, one ahead lets the sound run until the hold settles a turn later; a mute, a stop or a resume that follows the call overtakes it.
            if (seconds <= playback.playedSeconds()) fake.paused = true;
            queueMicrotask(() => {
                if (ending === undefined && seconds > playback.playedSeconds()) fake.playedSeconds = seconds;
                settle(
                    ending === undefined
                        ? { kind: HOLD_OUTCOME.HELD, playedSeconds: playback.playedSeconds() }
                        : { kind: HOLD_OUTCOME.HELD_AFTER_END },
                );
            });
        });
    };
    return { overtake, pauseAt };
}

/** The players a feature created, in order, and the `createPlayer` that creates them. Like the player, a pause holds every sound where it is: a sound handed over meanwhile starts only at `resume`, one that plays does not play out, and a stop ends them at once and leaves the pause standing. `pauseAt` at a finite position holds like a pause, at once for a position the sound has reached and when it settles, a turn later, for one ahead, as the player does: `held` at that position when the playback's sound has not reached it, else where the sound stands, `held_after_end` for one that played out or failed, `overtaken` for one a stop or a mute ended. At `Infinity` it lets the sound end and then holds, settling `held_after_end`; a stop, a mute, a resume or a close that comes first settles it `overtaken`. */
export function fakePlayers() {
    const created: FakePlayer[] = [];
    const createPlayer = (): Player => {
        const fake: FakePlayer = {
            tap: {} as AudioNode,
            sounds: [],
            stoppers: [],
            mutes: [],
            held: [],
            closed: false,
            muted: false,
            paused: false,
            playedSeconds: 0,
        };
        created.push(fake);
        const { overtake, pauseAt } = pauseAtOf(fake);
        return {
            tap: fake.tap,
            play: (sound) => playOn(fake, sound),
            // Like the player: every sound handed over so far ends stopped, one already ended staying as it ended.
            stop: () => {
                overtake();
                for (const stopSound of fake.stoppers.splice(0)) void stopSound();
            },
            // Like the player: muting ends every sound handed over so far muted, clears a pause, and a sound handed over while muted ends muted at once.
            setMuted: (muted) => {
                fake.muted = muted;
                if (!muted) return;
                overtake();
                fake.paused = false;
                fake.held.length = 0;
                for (const muteSound of fake.mutes.splice(0)) void muteSound();
            },
            pauseAt,
            pause: () => {
                fake.paused = true;
            },
            // Like the player: the switch silences the output only, so the playbacks go on as when heard; the fake has no output.
            setHeard: () => {},
            // Like the player: the sounds the pause held back go on, in the order they were held.
            resume: () => {
                overtake();
                fake.paused = false;
                for (const step of fake.held.splice(0)) void step();
            },
            // Like the player: closing ends every sound handed over so far stopped.
            close: () => {
                overtake();
                fake.closed = true;
                for (const stopSound of fake.stoppers.splice(0)) void stopSound();
            },
        };
    };
    return { created, createPlayer };
}
