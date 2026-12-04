import { fakePlayers } from "./player.fixture.ts";
import { createAgentVoices, type VoiceHold } from "./voice.ts";

/** An agent's voices over fake players, and what they reported: the agent's id and whether it was heard speaking. */
export function voices() {
    const players = fakePlayers();
    const reported: [string, boolean][] = [];
    const agentVoices = createAgentVoices(players.createPlayer, (agentId, sentence) => {
        reported.push([agentId, sentence !== null]);
    });
    return { players, reported, agentVoices };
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
