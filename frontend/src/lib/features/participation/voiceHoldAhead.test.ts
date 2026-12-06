import { describe, expect, it } from "vitest";
import { heldSound, speakingAgent, voices } from "./voice.fixture.ts";
import type { AgentVoices } from "./voice.ts";
import { HOLD_OUTCOME } from "./wire.ts";

const WORD_ENDS_MS = [400, 800, 1200];

describe("holding an agent's voice that plays out", () => {
    it("CALL-225: lets the sound end, shows the agent speaking until then and silent after, and answers that the player holds after the end", async () => {
        const { reported, agentVoices, player, sound } = await speakingAgent();

        const holding = agentVoices.hold("a1", heldSound("first", true));
        const duringTheSound = [player?.paused, [...reported]];
        await sound?.end({ kind: "played", playedSeconds: 1 });
        const outcome = await holding;

        expect([outcome, duringTheSound, player?.paused, reported]).toEqual([
            { kind: HOLD_OUTCOME.HELD_AFTER_END, playedSeconds: 1 },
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

        expect([outcome, player?.paused]).toEqual([{ kind: HOLD_OUTCOME.HELD_AFTER_END, playedSeconds: 1 }, true]);
    });

    it("CALL-225: holds a seat that has no sound of the voice at once and answers overtaken", async () => {
        const { agentVoices, players } = voices();

        const outcome = await agentVoices.hold("a1", heldSound("first", true));

        expect([outcome, players.created[0]?.paused]).toEqual([{ kind: HOLD_OUTCOME.OVERTAKEN }, true]);
    });
});

describe("holding an agent's voice at its next word end", () => {
    it.each([
        { case: "between two ends", playedSeconds: 0.5, heldAt: 0.8 },
        { case: "at an end", playedSeconds: 0.4, heldAt: 0.8 },
        { case: "before the first end", playedSeconds: 0, heldAt: 0.4 },
    ])(
        "CALL-163, CALL-180, CALL-241: holds the sound at the first word end after its position, $case, and answers where it held",
        async ({ playedSeconds, heldAt }) => {
            const { agentVoices, player } = await speakingAgent(playedSeconds);

            const outcome = await agentVoices.hold("a1", heldSound("first", false, WORD_ENDS_MS));

            expect([outcome, player?.paused]).toEqual([{ kind: HOLD_OUTCOME.HELD, playedSeconds: heldAt }, true]);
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

        expect([outcome, reported.at(-1)]).toEqual([{ kind: HOLD_OUTCOME.HELD, playedSeconds: 1.5 }, ["a1", false]]);
    });

    it("CALL-242: holds at once a sound that had not started here and answers overtaken", async () => {
        const { players, agentVoices, reported } = voices();
        agentVoices.play("a1", "first");

        const holding = agentVoices.hold("a1", heldSound("first", false, WORD_ENDS_MS));
        const player = players.created[0];
        const pausedAtOnce = player?.paused;
        const outcome = await holding;

        expect([outcome, pausedAtOnce, reported]).toEqual([{ kind: HOLD_OUTCOME.OVERTAKEN }, true, []]);
    });
});

describe("a hold that a stop, a mute or a resume overtakes before it settles", () => {
    const holds = [
        { sentence: "plays out", playedSeconds: 0, hold: heldSound("first", true) },
        { sentence: "stops at a word end", playedSeconds: 0.5, hold: heldSound("first", false, WORD_ENDS_MS) },
    ];
    const overtakers = [
        {
            case: "a stop",
            answered: () => ({ kind: HOLD_OUTCOME.OVERTAKEN }),
            overtakes: (agentVoices: AgentVoices) => {
                agentVoices.stop("a1");
            },
        },
        {
            case: "a mute",
            answered: (playedSeconds: number) => ({ kind: HOLD_OUTCOME.HELD_AFTER_END, playedSeconds }),
            overtakes: (agentVoices: AgentVoices) => {
                agentVoices.setMuted("a1", true);
            },
        },
        {
            case: "a resume",
            answered: () => ({ kind: HOLD_OUTCOME.OVERTAKEN }),
            overtakes: (agentVoices: AgentVoices) => {
                agentVoices.resume("a1");
            },
        },
    ];

    it.each(holds.flatMap((held) => overtakers.map((overtaker) => ({ ...held, ...overtaker }))))(
        "CALL-166, CALL-225, CALL-242: sets no paused mark when $case came before the hold of a sentence that $sentence settled, so the next voice shows the agent speaking",
        async ({ playedSeconds, hold, answered, overtakes }) => {
            const { reported, agentVoices, players } = await speakingAgent(playedSeconds);
            const holding = agentVoices.hold("a1", hold);

            overtakes(agentVoices);
            const outcome = await holding;
            agentVoices.setMuted("a1", false);
            agentVoices.play("a1", "later");
            await players.created[0]?.sounds[1]?.start();

            expect([outcome, reported.at(-1)]).toEqual([answered(playedSeconds), ["a1", true]]);
        },
    );
});
