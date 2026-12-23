import { afterEach, describe, expect, it, vi } from "vitest";
import { heldSound, readOn, soundsLine, soundsRoute, voices } from "./voice.fixture.ts";
import { VOICE_PATH, VOICE_SOUNDS_SEGMENT } from "./wire.ts";

afterEach(() => {
    vi.unstubAllGlobals();
});

// An agent with a figure, one of whose sentences the player has been handed: the read of its sounds is open.
function handedSentence() {
    const reads = soundsRoute();
    const scene = voices();
    scene.agentVoices.play("a1", "first", undefined, true);
    const [player] = scene.players.created;
    const [sound] = player?.sounds ?? [];
    const [read] = reads;
    if (player === undefined || sound === undefined || read === undefined) throw new Error("nothing was handed over");
    return { ...scene, reads, read, player, sound };
}

type Scene = ReturnType<typeof handedSentence>;

// The IPA of the sounds of the sentence the figure was told last, none where it has no sounds.
function toldSounds({ sentences }: Pick<Scene, "sentences">) {
    return sentences.at(-1)?.sounds?.sounds.map(({ ipa }) => ipa);
}

describe("the sounds of an agent's sentence", () => {
    it("CALL-466: reads them at the route of the voice's id", () => {
        const { read } = handedSentence();

        expect(read.url).toBe(`${VOICE_PATH}/first/${VOICE_SOUNDS_SEGMENT}`);
    });

    it("CALL-466: hands the figure the sounds that arrived before the sentence started, with its start", async () => {
        const scene = handedSentence();

        await scene.read.arrives(soundsLine("a"));
        const before = scene.sentences.length;
        await scene.sound.start();

        expect([before, scene.sentences.length, toldSounds(scene)]).toEqual([0, 1, ["a"]]);
    });

    it("CALL-466: hands the figure the longer list when more arrive, with the player's played seconds", async () => {
        const scene = handedSentence();
        await scene.sound.start();

        await scene.read.arrives(soundsLine("a"));
        const first = toldSounds(scene);
        await scene.read.arrives(soundsLine("b"));
        scene.player.playedSeconds = 0.4;

        expect([first, toldSounds(scene), scene.sentences.at(-1)?.sounds?.played()]).toEqual([["a"], ["a", "b"], 0.4]);
    });

    it.each([
        {
            cut: "a line that arrives in two parts",
            parts: [soundsLine("a", "b").slice(0, 9), soundsLine("a", "b").slice(9)],
        },
        { cut: "two lines that arrive together", parts: [soundsLine("a") + soundsLine("b")] },
    ])("CALL-466: hands the figure every sound of $cut", async ({ parts }) => {
        const scene = handedSentence();
        await scene.sound.start();

        for (const part of parts) await scene.read.arrives(part);

        expect(toldSounds(scene)).toEqual(["a", "b"]);
    });

    it("CALL-466: tells a held figure nothing of a line and hands it the longer list when the sentence goes on", async () => {
        const scene = handedSentence();
        await scene.sound.start();
        await scene.read.arrives(soundsLine("a"));
        await scene.agentVoices.hold("a1", heldSound("first"));

        const whileHeld = scene.sentences.length;
        await scene.read.arrives(soundsLine("b"));
        const stillHeld = scene.sentences.length;
        scene.agentVoices.resume("a1");

        expect([stillHeld, toldSounds(scene)]).toEqual([whileHeld, ["a", "b"]]);
    });

    it("CALL-466: changes nothing of the next sentence with a line of the one before", async () => {
        const scene = handedSentence();
        scene.agentVoices.play("a1", "second", undefined, true);
        const [, second] = scene.player.sounds;
        const [, secondRead] = scene.reads;
        await scene.sound.start();
        await secondRead?.arrives(soundsLine("y"));
        const whileFirst = toldSounds(scene);
        await scene.sound.end({ kind: "played", playedSeconds: 1 });
        await second?.start();
        const told = scene.sentences.length;

        await scene.read.arrives(soundsLine("a"));

        expect([whileFirst, scene.sentences.length, toldSounds(scene)]).toEqual([undefined, told, ["y"]]);
    });

    it("CALL-466: reads the sounds of a sentence that plays again from its start again", async () => {
        const scene = handedSentence();
        await scene.sound.start();
        await scene.read.arrives(soundsLine("a"));
        scene.agentVoices.stop("a1");
        await readOn();
        scene.agentVoices.play("a1", "first", undefined, true);
        const [, again] = scene.player.sounds;
        await again?.start();

        await scene.read.arrives(soundsLine("old"));
        const fromTheOldRead = toldSounds(scene);
        await scene.reads[1]?.arrives(soundsLine("a"));

        expect([scene.reads.length, fromTheOldRead, toldSounds(scene)]).toEqual([2, undefined, ["a"]]);
    });

    it("CALL-466: tells a player made after a close nothing of a line the closed one still receives", async () => {
        const scene = handedSentence();
        await scene.sound.start();
        scene.agentVoices.close("a1");
        scene.agentVoices.play("a1", "later", undefined, true);
        await scene.players.created[1]?.sounds[0]?.start();
        const told = scene.sentences.length;

        await scene.read.arrives(soundsLine("a"));

        expect([scene.sentences.length, toldSounds(scene)]).toEqual([told, undefined]);
    });

    it.each<{ end: string; act: (scene: Scene) => unknown; starts: boolean }>([
        {
            end: "a close",
            act: ({ agentVoices }) => {
                agentVoices.close("a1");
            },
            starts: true,
        },
        {
            end: "a mute",
            act: ({ agentVoices }) => {
                agentVoices.setMuted("a1", true);
            },
            starts: true,
        },
        {
            end: "a stop",
            act: ({ agentVoices }) => {
                agentVoices.stop("a1");
            },
            starts: true,
        },
        {
            end: "a close while the sentence still waits",
            act: ({ agentVoices }) => {
                agentVoices.close("a1");
            },
            starts: false,
        },
        { end: "a start the browser refuses", act: ({ sound }) => sound.end({ kind: "refused" }), starts: false },
    ])("CALL-466: ends the read of the sounds at $end", async ({ act, starts }) => {
        const scene = handedSentence();
        if (starts) await scene.sound.start();
        const before = scene.read.signal.aborted;

        await act(scene);
        await readOn();

        expect([before, scene.read.signal.aborted]).toEqual([false, true]);
    });

    it("CALL-467: reads no sounds for a muted agent, and again for the sentence after it is heard", () => {
        const reads = soundsRoute();
        const { agentVoices } = voices();

        agentVoices.setMuted("a1", true);
        agentVoices.play("a1", "first", undefined, true);
        const whileMuted = reads.length;
        agentVoices.setMuted("a1", false);
        agentVoices.play("a1", "second", undefined, true);

        expect([whileMuted, reads.map(({ url }) => url)]).toEqual([
            0,
            [`${VOICE_PATH}/second/${VOICE_SOUNDS_SEGMENT}`],
        ]);
    });
});

// A body that sends `text`, then ends or breaks off.
function body(text: string, breaks: boolean) {
    let sent = false;
    return new ReadableStream<Uint8Array>({
        pull(controller) {
            if (!sent) {
                sent = true;
                controller.enqueue(new TextEncoder().encode(text));
            } else if (breaks) controller.error(new TypeError("the connection broke"));
            else controller.close();
        },
    });
}

describe("the mouth without sounds", () => {
    const answer = (response: Response) => () => Promise.resolve(response);

    it.each([
        { read: "an empty body", answered: answer(new Response(null)), kept: undefined },
        { read: "a 404", answered: answer(new Response(soundsLine("a"), { status: 404 })), kept: undefined },
        { read: "a rejected fetch", answered: () => Promise.reject(new TypeError("offline")), kept: undefined },
        {
            read: "a body that errors after one line",
            answered: answer(new Response(body(soundsLine("a"), true))),
            kept: ["a"],
        },
        {
            read: "a body that ends inside a line",
            answered: answer(new Response(body(`${soundsLine("a")}[{"ipa":"b"`, false))),
            kept: ["a"],
        },
        {
            read: "a complete line that is no JSON",
            answered: answer(new Response(body(`${soundsLine("a")}<html>\n${soundsLine("b")}`, false))),
            kept: ["a"],
        },
    ])("CALL-467: the sentence keeps the lines read before $read and nothing fails", async ({ answered, kept }) => {
        vi.stubGlobal("fetch", answered);
        const { players, sentences, reported, agentVoices } = voices();

        agentVoices.play("a1", "first", undefined, true);
        await readOn();
        await players.created[0]?.sounds[0]?.start();

        expect([reported, toldSounds({ sentences })]).toEqual([[["a1", true]], kept]);
    });
});
