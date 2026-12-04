import { describe, expect, it } from "vitest";
import { fakePlayers } from "./player.fixture.ts";
import { createAgentVoices, type AgentVoices, type VoiceHold } from "./voice.ts";
import { VOICE_PATH } from "./wire.ts";

function voices() {
    const players = fakePlayers();
    const reported: [string, boolean][] = [];
    const agentVoices = createAgentVoices(players.createPlayer, (agentId, sentence) => {
        reported.push([agentId, sentence !== null]);
    });
    return { players, reported, agentVoices };
}

function heldSound(voiceId: string | undefined, playsOut = false, wordEndsMs: readonly number[] = []): VoiceHold {
    return { voiceId, playsOut, wordEndsMs };
}

describe("an agent's voices", () => {
    it("CALL-158: plays an agent's voice from the route of its id through a player of its own", () => {
        const { players, agentVoices } = voices();

        agentVoices.play("a1", "first");

        expect(players.created.map((player) => player.sounds.map(({ sound }) => sound))).toEqual([
            [`${VOICE_PATH}/first`],
        ]);
    });

    it("hands an agent's voices to its player in the order they arrive", () => {
        const { players, agentVoices } = voices();

        agentVoices.play("a1", "first");
        agentVoices.play("a1", "second");

        expect(players.created.map((player) => player.sounds.map(({ sound }) => sound))).toEqual([
            [`${VOICE_PATH}/first`, `${VOICE_PATH}/second`],
        ]);
    });

    it("gives each agent a player of its own", () => {
        const { players, agentVoices } = voices();

        agentVoices.play("a1", "first");
        agentVoices.play("a2", "second");

        expect(players.created.map((player) => player.sounds.map(({ sound }) => sound))).toEqual([
            [`${VOICE_PATH}/first`],
            [`${VOICE_PATH}/second`],
        ]);
    });

    it("creates the player of an agent only when its first voice comes", () => {
        const { players } = voices();

        expect(players.created).toEqual([]);
    });
});

describe("whether an agent is speaking", () => {
    it("reports the agent speaking from the start of its sound to the end of it", async () => {
        const { players, reported, agentVoices } = voices();
        agentVoices.play("a1", "first");
        const [sound] = players.created[0]?.sounds ?? [];

        await sound?.start();
        const whilePlaying = [...reported];
        await sound?.end({ kind: "played", playedSeconds: 1 });

        expect([whilePlaying, reported]).toEqual([
            [["a1", true]],
            [
                ["a1", true],
                ["a1", false],
            ],
        ]);
    });

    it("CALL-159: reports the agent silent where a sound that streams in breaks off", async () => {
        const { players, reported, agentVoices } = voices();
        agentVoices.play("a1", "first");
        const [sound] = players.created[0]?.sounds ?? [];

        await sound?.start();
        await sound?.end({ kind: "failed" });

        expect(reported).toEqual([
            ["a1", true],
            ["a1", false],
        ]);
    });

    it("starts the agent's next sound after a sound that broke off, which then plays", async () => {
        const { players, reported, agentVoices } = voices();
        agentVoices.play("a1", "first");
        agentVoices.play("a1", "second");
        const [first, second] = players.created[0]?.sounds ?? [];
        await first?.start();

        await first?.end({ kind: "failed" });
        await second?.start();

        expect(reported).toEqual([
            ["a1", true],
            ["a1", false],
            ["a1", true],
        ]);
    });

    it("reports nothing for a sound that ends without having started", async () => {
        const { players, reported, agentVoices } = voices();
        agentVoices.play("a1", "first");

        await players.created[0]?.sounds[0]?.end({ kind: "refused" });

        expect(reported).toEqual([]);
    });

    it("reports the agent speaking at each start and never silent while a later sound starts as the one before ends", async () => {
        const { players, reported, agentVoices } = voices();
        agentVoices.play("a1", "first");
        agentVoices.play("a1", "second");
        const [first, second] = players.created[0]?.sounds ?? [];
        await first?.start();

        const next = second?.start();
        await first?.end({ kind: "played", playedSeconds: 1 });
        await next;

        expect(reported).toEqual([
            ["a1", true],
            ["a1", true],
        ]);
    });

    it("reports each agent on its own while two agents' sounds overlap", async () => {
        const { players, reported, agentVoices } = voices();
        agentVoices.play("a1", "first");
        agentVoices.play("a2", "second");
        const [first] = players.created[0]?.sounds ?? [];
        const [second] = players.created[1]?.sounds ?? [];

        await first?.start();
        await second?.start();
        await first?.end({ kind: "played", playedSeconds: 1 });

        expect(reported).toEqual([
            ["a1", true],
            ["a2", true],
            ["a1", false],
        ]);
    });
});

describe("stopping an agent's voice", () => {
    it("CALL-161: ends the playing sound and the waiting ones of the agent and reports it silent", async () => {
        const { players, reported, agentVoices } = voices();
        agentVoices.play("a1", "first");
        agentVoices.play("a1", "second");
        await players.created[0]?.sounds[0]?.start();

        agentVoices.stop("a1");
        await Promise.resolve();
        await Promise.resolve();

        expect(reported).toEqual([
            ["a1", true],
            ["a1", false],
        ]);
    });

    it("stops only the player of the agent it names", async () => {
        const { players, reported, agentVoices } = voices();
        agentVoices.play("a1", "first");
        agentVoices.play("a2", "second");
        await players.created[0]?.sounds[0]?.start();
        await players.created[1]?.sounds[0]?.start();

        agentVoices.stop("a1");
        await Promise.resolve();
        await Promise.resolve();

        expect(reported).toEqual([
            ["a1", true],
            ["a2", true],
            ["a1", false],
        ]);
    });

    it("plays the voices that arrive after the stop", async () => {
        const { players, reported, agentVoices } = voices();
        agentVoices.play("a1", "first");
        await players.created[0]?.sounds[0]?.start();
        agentVoices.stop("a1");

        agentVoices.play("a1", "later");
        await players.created[0]?.sounds[1]?.start();

        expect(reported).toEqual([
            ["a1", true],
            ["a1", false],
            ["a1", true],
        ]);
    });

    it("stops nothing for an agent that never spoke", () => {
        const { players, agentVoices } = voices();

        agentVoices.stop("a1");

        expect(players.created).toEqual([]);
    });
});

describe("holding an agent's voice", () => {
    async function speakingAgent() {
        const scene = voices();
        scene.agentVoices.play("a1", "first");
        const [sound] = scene.players.created[0]?.sounds ?? [];
        await sound?.start();
        return { ...scene, sound };
    }

    it("CALL-164: reports the agent silent at the pause and speaking again at the resume while the same sound plays on", async () => {
        const { players, reported, agentVoices, sound } = await speakingAgent();

        await agentVoices.hold("a1", heldSound("first", false));
        const whilePaused = [...reported];
        agentVoices.resume("a1");
        await Promise.resolve();
        await Promise.resolve();
        await sound?.end({ kind: "played", playedSeconds: 1 });

        expect([players.created[0]?.paused, whilePaused, reported]).toEqual([
            false,
            [
                ["a1", true],
                ["a1", false],
            ],
            [
                ["a1", true],
                ["a1", false],
                ["a1", true],
                ["a1", false],
            ],
        ]);
    });

    it("CALL-163: keeps a sound that arrives during the pause waiting, and reports the agent speaking only once it starts after the resume", async () => {
        const { players, reported, agentVoices } = voices();
        void agentVoices.hold("a1", heldSound(undefined, false));
        agentVoices.play("a1", "first");
        const [sound] = players.created[0]?.sounds ?? [];

        await sound?.start();
        const whilePaused = [...reported];
        agentVoices.resume("a1");
        await Promise.resolve();
        await Promise.resolve();

        expect([whilePaused, reported]).toEqual([[], [["a1", true]]]);
    });

    it("CALL-164: does not report the agent speaking for a sound that starts inside the pause's ramp until the resume", async () => {
        const { players, reported, agentVoices } = voices();
        agentVoices.play("a1", "first");
        const [sound] = players.created[0]?.sounds ?? [];

        const holding = agentVoices.hold("a1", heldSound("first", false));
        await sound?.start({ inRamp: true });
        await holding;
        const whilePaused = [...reported];
        agentVoices.resume("a1");

        expect([whilePaused, reported]).toEqual([[], [["a1", true]]]);
    });

    it("CALL-162: ends the sound of a stop that comes during the pause and leaves the player ready, so the next voice plays", async () => {
        const { players, reported, agentVoices } = await speakingAgent();
        await agentVoices.hold("a1", heldSound("first", false));

        agentVoices.stop("a1");
        await Promise.resolve();
        await Promise.resolve();
        agentVoices.play("a1", "later");
        await players.created[0]?.sounds[1]?.start();

        expect([players.created[0]?.paused, reported]).toEqual([
            false,
            [
                ["a1", true],
                ["a1", false],
                ["a1", true],
            ],
        ]);
    });

    it("leaves the player of an agent whose hold had no sound ready for the next voice after a stop", async () => {
        const { players, reported, agentVoices } = voices();
        void agentVoices.hold("a1", heldSound(undefined, false));

        agentVoices.stop("a1");
        agentVoices.play("a1", "later");
        await players.created[0]?.sounds[0]?.start();

        expect([players.created[0]?.paused, reported]).toEqual([false, [["a1", true]]]);
    });

    it("pauses only the player of the agent it names", () => {
        const { players, agentVoices } = voices();
        agentVoices.play("a1", "first");
        agentVoices.play("a2", "second");

        void agentVoices.hold("a1", heldSound("first", false));

        expect(players.created.map((player) => player.paused)).toEqual([true, false]);
    });

    it("resumes nothing for an agent that never spoke or was never held", () => {
        const { players, agentVoices } = voices();

        agentVoices.resume("a1");

        expect(players.created).toEqual([]);
    });
});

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

describe("closing an agent's player", () => {
    it("closes only the player of the agent that leaves, and the other keeps playing", async () => {
        const { players, reported, agentVoices } = voices();
        agentVoices.play("a1", "first");
        agentVoices.play("a2", "second");
        await players.created[1]?.sounds[0]?.start();

        agentVoices.close("a1");
        await players.created[1]?.sounds[0]?.end({ kind: "played", playedSeconds: 1 });

        expect([players.created.map((player) => player.closed), reported]).toEqual([
            [true, false],
            [
                ["a2", true],
                ["a2", false],
            ],
        ]);
    });

    it("reports nothing of a sound that ends because its player was closed", async () => {
        const { players, reported, agentVoices } = voices();
        agentVoices.play("a1", "first");
        await players.created[0]?.sounds[0]?.start();

        agentVoices.close("a1");
        await players.created[0]?.sounds[0]?.end({ kind: "stopped", playedSeconds: 1 });

        expect(reported).toEqual([["a1", true]]);
    });

    it("reports nothing of a sound that starts as its player closes", async () => {
        const { players, reported, agentVoices } = voices();
        agentVoices.play("a1", "first");

        const starting = players.created[0]?.sounds[0]?.start();
        agentVoices.close("a1");
        await starting;

        expect(reported).toEqual([]);
    });

    it("gives an agent that speaks again after its player closed a new one", () => {
        const { players, agentVoices } = voices();
        agentVoices.play("a1", "first");
        agentVoices.close("a1");

        agentVoices.play("a1", "second");

        expect(players.created.map((player) => [player.closed, player.sounds.length])).toEqual([
            [true, 1],
            [false, 1],
        ]);
    });

    it("closes nothing for an agent that never spoke", () => {
        const { players, agentVoices } = voices();

        agentVoices.close("a1");

        expect(players.created).toEqual([]);
    });
});

describe("muting an agent's voice", () => {
    it("ends the agent's playing sound at once, reports it silent and plays none of its later sounds", async () => {
        const { players, reported, agentVoices } = voices();
        agentVoices.play("a1", "first");
        await players.created[0]?.sounds[0]?.start();

        agentVoices.setMuted("a1", true);
        await Promise.resolve();
        await Promise.resolve();
        agentVoices.play("a1", "second");
        await players.created[0]?.sounds[1]?.start();

        expect([players.created[0]?.muted, reported]).toEqual([
            true,
            [
                ["a1", true],
                ["a1", false],
            ],
        ]);
    });

    it("plays the agent's sounds that arrive after it is unmuted", async () => {
        const { players, reported, agentVoices } = voices();
        agentVoices.play("a1", "first");
        agentVoices.setMuted("a1", true);
        agentVoices.setMuted("a1", false);
        agentVoices.play("a1", "second");

        await players.created[0]?.sounds[1]?.start();

        expect([players.created[0]?.muted, reported]).toEqual([false, [["a1", true]]]);
    });

    it("leaves the other agents' players unmuted", () => {
        const { players, agentVoices } = voices();
        agentVoices.play("a1", "first");
        agentVoices.play("a2", "second");

        agentVoices.setMuted("a1", true);

        expect(players.created.map((player) => player.muted)).toEqual([true, false]);
    });

    it("mutes the player of an agent that has not spoken yet when it is made", () => {
        const { players, agentVoices } = voices();
        agentVoices.setMuted("a1", true);

        agentVoices.play("a1", "first");

        expect(players.created.map((player) => player.muted)).toEqual([true]);
    });

    it("shows the agent speaking once it is unmuted after a hold the mute cleared", async () => {
        const { players, reported, agentVoices } = voices();
        agentVoices.play("a1", "first");
        await players.created[0]?.sounds[0]?.start();
        await agentVoices.hold("a1", heldSound("first", false));

        agentVoices.setMuted("a1", true);
        await Promise.resolve();
        await Promise.resolve();
        agentVoices.setMuted("a1", false);
        agentVoices.play("a1", "second");
        await players.created[0]?.sounds[1]?.start();

        expect(reported.at(-1)).toEqual(["a1", true]);
    });

    it("tells whether an agent is muted, and forgets the mute when its player closes", () => {
        const { agentVoices } = voices();
        agentVoices.setMuted("a1", true);
        const whileMuted = agentVoices.isMuted("a1");

        agentVoices.close("a1");

        expect([whileMuted, agentVoices.isMuted("a1")]).toEqual([true, false]);
    });
});

describe("how an agent's hold went in its player", () => {
    async function startedSound() {
        const scene = voices();
        scene.agentVoices.play("a1", "first");
        const [player] = scene.players.created;
        await player?.sounds[0]?.start();
        return { ...scene, player };
    }

    it("CALL-69, CALL-163: holds at once where the named sound stands and answers the seconds it had played", async () => {
        const { agentVoices, player } = await startedSound();
        if (player) player.playedSeconds = 0.75;

        const outcome = await agentVoices.hold("a1", heldSound("first", false));

        expect([outcome, player?.paused]).toEqual([{ kind: "held", playedSeconds: 0.75 }, true]);
    });

    it("CALL-69, CALL-204: holds a named sound that is queued and not started yet and answers overtaken, for no sound of it had started", async () => {
        const { agentVoices, players } = voices();
        agentVoices.play("a1", "first");

        const outcome = await agentVoices.hold("a1", heldSound("first", false));

        expect([outcome, players.created[0]?.paused]).toEqual([{ kind: "overtaken" }, true]);
    });

    it("CALL-69, CALL-203: answers that the player holds after a named sound that had played out, with the seconds it played", async () => {
        const { agentVoices, players } = await startedSound();
        await players.created[0]?.sounds[0]?.end({ kind: "played", playedSeconds: 1 });

        const outcome = await agentVoices.hold("a1", heldSound("first", false));

        expect([outcome, players.created[0]?.paused]).toEqual([{ kind: "held_after_end", playedSeconds: 1 }, true]);
    });

    it("CALL-69: forgets a sound that played out once a later one played out, and keeps the one that ended last", async () => {
        const { agentVoices, players } = await startedSound();
        const [player] = players.created;
        agentVoices.play("a1", "second");
        await player?.sounds[0]?.end({ kind: "played", playedSeconds: 1 });
        await player?.sounds[1]?.start();
        await player?.sounds[1]?.end({ kind: "played", playedSeconds: 1 });

        const outcomes = [
            await agentVoices.hold("a1", heldSound("first", false)),
            await agentVoices.hold("a1", heldSound("second", false)),
        ];

        expect(outcomes).toEqual([{ kind: "overtaken" }, { kind: "held_after_end", playedSeconds: 1 }]);
    });

    it("CALL-69, CALL-204: leaves the player unpaused for a hold that is overtaken", async () => {
        const { agentVoices, players } = voices();
        agentVoices.setMuted("a1", true);
        agentVoices.play("a1", "first");

        const outcome = await agentVoices.hold("a1", heldSound("first", false));

        expect([outcome, players.created[0]?.paused]).toEqual([{ kind: "overtaken" }, false]);
    });

    it.each([
        { case: "the agent has not spoken", prepare: () => voices() },
        {
            case: "the frame names no voice",
            voice: undefined,
            prepare: () => {
                const scene = voices();
                scene.agentVoices.play("a1", "first");
                return scene;
            },
        },
        {
            case: "the agent's sound was stopped",
            prepare: () => {
                const scene = voices();
                scene.agentVoices.play("a1", "first");
                scene.agentVoices.stop("a1");
                return scene;
            },
        },
        {
            case: "the named voice was not handed over yet",
            voice: "other",
            prepare: () => {
                const scene = voices();
                scene.agentVoices.play("a1", "first");
                return scene;
            },
        },
    ])(
        "CALL-69: pauses the player and answers overtaken where $case, so a voice that comes later waits",
        async ({ prepare, ...options }) => {
            const { agentVoices, players } = prepare();

            const outcome = await agentVoices.hold(
                "a1",
                heldSound("voice" in options ? options.voice : "first", false),
            );
            agentVoices.play("a1", "later");

            expect([outcome, players.created[0]?.paused]).toEqual([{ kind: "overtaken" }, true]);
        },
    );
});

describe("how far this browser heard the sentence a hold names", () => {
    async function startedSound() {
        const scene = voices();
        scene.agentVoices.play("a1", "first");
        const [player] = scene.players.created;
        const [sound] = player?.sounds ?? [];
        await sound?.start();
        return { ...scene, player, sound };
    }

    it.each([
        { case: "the autoplay rule refused it", ending: { kind: "refused" } as const },
        { case: "it failed before its start", ending: { kind: "failed" } as const },
    ])("CALL-204: answers overtaken for a sound that never started because $case", async ({ ending }) => {
        const { agentVoices, players } = voices();
        agentVoices.play("a1", "first");
        await players.created[0]?.sounds[0]?.end(ending);

        const outcome = await agentVoices.hold("a1", heldSound("first", false));

        expect(outcome).toEqual({ kind: "overtaken" });
    });

    it("CALL-204: answers overtaken for a sound that still waits behind an earlier one, and holds it once it starts", async () => {
        const { agentVoices, players } = await startedSound();
        agentVoices.play("a1", "second");

        const outcome = await agentVoices.hold("a1", heldSound("second", false));

        expect([outcome, players.created[0]?.paused]).toEqual([{ kind: "overtaken" }, true]);
    });

    it("CALL-203: answers where a sound broke that failed after its start", async () => {
        const { agentVoices, player, sound } = await startedSound();
        if (player) player.playedSeconds = 0.4;
        await sound?.end({ kind: "failed" });

        const outcome = await agentVoices.hold("a1", heldSound("first", false));

        expect(outcome).toEqual({ kind: "held_after_end", playedSeconds: 0.4 });
    });

    describe("a mute", () => {
        const MUTE_POINT_SECONDS = 0.6;

        async function mutedAt() {
            const scene = await startedSound();
            if (scene.player) scene.player.playedSeconds = MUTE_POINT_SECONDS;
            return scene;
        }

        it("CALL-204: after the sound started and before the hold answers held after the end at the mute point and pauses the player", async () => {
            const { agentVoices, player } = await mutedAt();
            agentVoices.setMuted("a1", true);

            const outcome = await agentVoices.hold("a1", heldSound("first", false));

            expect([outcome, player?.paused]).toEqual([
                { kind: "held_after_end", playedSeconds: MUTE_POINT_SECONDS },
                true,
            ]);
        });

        it.each([
            { case: "a hold at once", playsOut: false },
            { case: "a hold that lets the sound play out", playsOut: true },
        ])(
            "CALL-204, CALL-225: while $case is pending answers held after the end at the mute point",
            async ({ playsOut }) => {
                const { agentVoices, player } = await mutedAt();
                const holding = agentVoices.hold("a1", heldSound("first", playsOut));

                agentVoices.setMuted("a1", true);

                expect([await holding, player?.paused]).toEqual([
                    { kind: "held_after_end", playedSeconds: MUTE_POINT_SECONDS },
                    false,
                ]);
            },
        );

        it("CALL-204: before the sound started answers overtaken", async () => {
            const { agentVoices, players } = voices();
            agentVoices.play("a1", "first");
            agentVoices.setMuted("a1", true);

            const outcome = await agentVoices.hold("a1", heldSound("first", false));

            expect([outcome, players.created[0]?.paused]).toEqual([{ kind: "overtaken" }, true]);
        });

        it("CALL-204: keeps the point of the muted sound when a later sound ends", async () => {
            const { agentVoices, players } = await mutedAt();
            agentVoices.setMuted("a1", true);
            agentVoices.setMuted("a1", false);
            agentVoices.play("a1", "second");
            await players.created[0]?.sounds[1]?.start();
            await players.created[0]?.sounds[1]?.end({ kind: "played", playedSeconds: 2 });

            const outcome = await agentVoices.hold("a1", heldSound("first", false));

            expect(outcome).toEqual({ kind: "held_after_end", playedSeconds: MUTE_POINT_SECONDS });
        });

        it("CALL-204: forgets the muted sound at a stop", async () => {
            const { agentVoices } = await mutedAt();
            agentVoices.setMuted("a1", true);
            agentVoices.stop("a1");

            const outcome = await agentVoices.hold("a1", heldSound("first", false));

            expect(outcome).toEqual({ kind: "overtaken" });
        });

        it("CALL-204: answers the whole seconds of a sound that ended on its own and was muted afterwards", async () => {
            const { agentVoices, sound } = await startedSound();
            await sound?.end({ kind: "played", playedSeconds: 1.5 });
            agentVoices.setMuted("a1", true);

            const outcome = await agentVoices.hold("a1", heldSound("first", false));

            expect(outcome).toEqual({ kind: "held_after_end", playedSeconds: 1.5 });
        });
    });
});
