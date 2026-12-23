import { vi } from "vitest";
import type { AgentSentence } from "#lib/call/feature-port.ts";
import { fakePlayers } from "./player.fixture.ts";
import { createAgentVoices, type VoiceHold } from "./voice.ts";

/** An agent's voices over fake players, what they reported (the agent's id and whether it was heard speaking) and the sentences the reports carried. */
export function voices() {
    const players = fakePlayers();
    const reported: [string, boolean][] = [];
    const sentences: (AgentSentence | null)[] = [];
    const agentVoices = createAgentVoices(players.createPlayer, (agentId, sentence) => {
        reported.push([agentId, sentence !== null]);
        sentences.push(sentence);
    });
    return { players, reported, sentences, agentVoices };
}

/** A line of a sentence's timed sounds, as the route sends it: one sound for each IPA given. */
export const soundsLine = (...ipas: string[]) =>
    `${JSON.stringify(ipas.map((ipa, index) => ({ ipa, start: index, end: index + 1 })))}\n`;

/** Lets what a read has received reach whoever reads it. */
export const readOn = () => new Promise((resolve) => setTimeout(resolve, 0));

/** One read of the sounds route: what was asked, the signal that aborts it, and the body the test writes. A line can arrive after the abort, as one already received does. */
export interface SoundsRead {
    readonly url: string;
    readonly signal: AbortSignal;
    arrives(text: string): Promise<void>;
}

/** Stubs the page's `fetch` with a sounds route whose answers stay open; answers the reads in the order they began. */
export function soundsRoute() {
    const reads: SoundsRead[] = [];
    vi.stubGlobal("fetch", (url: string, { signal }: { signal: AbortSignal }) => {
        const { readable, writable } = new TransformStream<Uint8Array, Uint8Array>();
        const writer = writable.getWriter();
        reads.push({
            url,
            signal,
            arrives: async (text) => {
                void writer.write(new TextEncoder().encode(text));
                await readOn();
            },
        });
        return Promise.resolve(new Response(readable));
    });
    return reads;
}

/** The server's hold of an agent's sound, as the player is asked to carry it out. */
export function heldSound(
    voiceId: string | undefined,
    playsOut = false,
    wordEndsMs: readonly number[] = [],
): VoiceHold {
    return { voiceId, playsOut, wordEndsMs };
}

/** An agent whose first voice sentence plays, the player having played `playedSeconds` of it. */
export async function speakingAgent(playedSeconds = 0) {
    const scene = voices();
    scene.agentVoices.play("a1", "first");
    const [player] = scene.players.created;
    const [sound] = player?.sounds ?? [];
    await sound?.start();
    if (player) player.playedSeconds = playedSeconds;
    return { ...scene, player, sound };
}
