import { VOICE_PATH, VOICE_SOUNDS_SEGMENT, type SpokenSound } from "./wire.ts";

/** The timed sounds of the voice of the route's id as they arrive: every sound read so far, again with each line more. Ends where the answer ends and where the read fails: refused, broken off, aborted by `signal` or sending a line that is no list of sounds. A line cut short is dropped. */
export async function* spokenSounds(voiceId: string, signal: AbortSignal): AsyncGenerator<readonly SpokenSound[]> {
    let sounds: SpokenSound[] = [];
    try {
        const response = await fetch(`${VOICE_PATH}/${voiceId}/${VOICE_SOUNDS_SEGMENT}`, { signal });
        if (!response.ok || response.body === null) return;
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let unread = "";
        for (let read = await reader.read(); !read.done; read = await reader.read()) {
            unread += decoder.decode(read.value, { stream: true });
            for (let end = unread.indexOf("\n"); end >= 0; end = unread.indexOf("\n")) {
                sounds = [...sounds, ...(JSON.parse(unread.slice(0, end)) as SpokenSound[])];
                unread = unread.slice(end + 1);
                yield sounds;
            }
        }
    } catch {
        // The mouth follows the voice's loudness wherever no sound was read.
    }
}
