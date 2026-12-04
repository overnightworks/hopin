import { describe, expect, it } from "vitest";
import { heldSound, voices } from "./voice.fixture.ts";
import type { AgentVoices } from "./voice.ts";

describe("holding an agent's voice that plays out", () => {
    async function speakingAgent() {
        const scene = voices();
        scene.agentVoices.play("a1", "first");
        const [player] = scene.players.created;
        const [sound] = player?.sounds ?? [];
        await sound?.start();
        return { ...scene, player, sound };
    }

    it("CALL-225: lets the sound end, shows the agent speaking until then and silent after, and answers that the player holds after the end", async () => {
        const { reported, agentVoices, player, sound } = await speakingAgent();

        const holding = agentVoices.hold("a1", heldSound("first", true));
        const duringTheSound = [player?.paused, [...reported]];
        await sound?.end({ kind: "played", playedSeconds: 1 });
        const outcome = await holding;

        expect([outcome, duringTheSound, player?.paused, reported]).toEqual([
            { kind: "held_after_end", playedSeconds: 1 },
            [false, [["a1", true]]],
            true,
            [
                ["a1", true],
                ["a1", false],
            ],
        ]);
    });

    it("CALL-225: holds the sound of a seat that is ahead, which ended already, at once and answers held after the end", async () => {
        const { agentVoices, player, sound } = await speakingAgent();
        await sound?.end({ kind: "played", playedSeconds: 1 });

        const outcome = await agentVoices.hold("a1", heldSound("first", true));

        expect([outcome, player?.paused]).toEqual([{ kind: "held_after_end", playedSeconds: 1 }, true]);
    });

    it("CALL-225: holds a seat that has no sound of the voice at once and answers overtaken", async () => {
        const { agentVoices, players } = voices();

        const outcome = await agentVoices.hold("a1", heldSound("first", true));

        expect([outcome, players.created[0]?.paused]).toEqual([{ kind: "overtaken" }, true]);
    });

    it.each([
        {
            case: "a stop",
            answer: { kind: "overtaken" },
            overtakes: (agentVoices: AgentVoices) => {
                agentVoices.stop("a1");
            },
        },
        {
            case: "a mute",
            answer: { kind: "held_after_end", playedSeconds: 0 },
            overtakes: (agentVoices: AgentVoices) => {
                agentVoices.setMuted("a1", true);
            },
        },
        {
            case: "a resume",
            answer: { kind: "overtaken" },
            overtakes: (agentVoices: AgentVoices) => {
                agentVoices.resume("a1");
            },
        },
    ])(
        "CALL-166, CALL-225: sets no paused mark when $case came before the sound ended, so the next voice shows the agent speaking",
        async ({ answer, overtakes }) => {
            const { reported, agentVoices, players } = await speakingAgent();
            const holding = agentVoices.hold("a1", heldSound("first", true));

            overtakes(agentVoices);
            const outcome = await holding;
            agentVoices.setMuted("a1", false);
            agentVoices.play("a1", "later");
            await players.created[0]?.sounds[1]?.start();

            expect([outcome, reported.at(-1)]).toEqual([answer, ["a1", true]]);
        },
    );
});

describe("holding an agent's voice at its next word end", () => {
    const WORD_ENDS_MS = [400, 800, 1200];

    async function speakingAgent(playedSeconds: number) {
        const scene = voices();
        scene.agentVoices.play("a1", "first");
        const [player] = scene.players.created;
        const [sound] = player?.sounds ?? [];
        await sound?.start();
        if (player) player.playedSeconds = playedSeconds;
        return { ...scene, player, sound };
    }

    it.each([
        { case: "between two ends", playedSeconds: 0.5, heldAt: 0.8 },
        { case: "at an end", playedSeconds: 0.4, heldAt: 0.8 },
        { case: "before the first end", playedSeconds: 0, heldAt: 0.4 },
    ])(
        "CALL-163, CALL-241: holds the sound at the first word end after its position, $case, and answers where it held",
        async ({ playedSeconds, heldAt }) => {
            const { agentVoices, player } = await speakingAgent(playedSeconds);

            const outcome = await agentVoices.hold("a1", heldSound("first", false, WORD_ENDS_MS));

            expect([outcome, player?.paused]).toEqual([{ kind: "held", playedSeconds: heldAt }, true]);
        },
    );

    it("CALL-242: shows the agent speaking until the hold settles and silent after", async () => {
        const { reported, agentVoices } = await speakingAgent(0.5);

        const holding = agentVoices.hold("a1", heldSound("first", false, WORD_ENDS_MS));
        const whileHolding = [...reported];
        await holding;

        expect([whileHolding, reported]).toEqual([
            [["a1", true]],
            [
                ["a1", true],
                ["a1", false],
            ],
        ]);
    });

    it("CALL-242: holds at once a sound that has passed the last end named, where it stands", async () => {
        const { agentVoices, reported } = await speakingAgent(1.5);

        const outcome = await agentVoices.hold("a1", heldSound("first", false, WORD_ENDS_MS));

        expect([outcome, reported.at(-1)]).toEqual([{ kind: "held", playedSeconds: 1.5 }, ["a1", false]]);
    });

    it("CALL-242: holds at once a sound that had not started here and answers overtaken", async () => {
        const { players, agentVoices, reported } = voices();
        agentVoices.play("a1", "first");

        const holding = agentVoices.hold("a1", heldSound("first", false, WORD_ENDS_MS));
        const player = players.created[0];
        const pausedAtOnce = player?.paused;
        const outcome = await holding;

        expect([outcome, pausedAtOnce, reported]).toEqual([{ kind: "overtaken" }, true, []]);
    });

    it.each([
        {
            case: "a stop",
            answer: { kind: "overtaken" },
            overtakes: (agentVoices: AgentVoices) => {
                agentVoices.stop("a1");
            },
        },
        {
            case: "a mute",
            answer: { kind: "held_after_end", playedSeconds: 0.5 },
            overtakes: (agentVoices: AgentVoices) => {
                agentVoices.setMuted("a1", true);
            },
        },
        {
            case: "a resume",
            answer: { kind: "overtaken" },
            overtakes: (agentVoices: AgentVoices) => {
                agentVoices.resume("a1");
            },
        },
    ])("CALL-242: sets no pause when $case came before the hold settled", async ({ answer, overtakes }) => {
        const { agentVoices, players } = await speakingAgent(0.5);
        const holding = agentVoices.hold("a1", heldSound("first", false, WORD_ENDS_MS));

        overtakes(agentVoices);
        const outcome = await holding;
        agentVoices.setMuted("a1", false);
        agentVoices.play("a1", "later");
        await players.created[0]?.sounds[1]?.start();

        expect([outcome, players.created[0]?.paused]).toEqual([answer, false]);
    });
});
