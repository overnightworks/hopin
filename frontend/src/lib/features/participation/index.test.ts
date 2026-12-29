// @vitest-environment jsdom
import { mount, unmount } from "svelte";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AGENT_ACTIVITY } from "#lib/call/feature-port.ts";
import { SIGNAL_TYPE } from "#lib/wire.ts";
import { words } from "#lib/words.ts";
import { HopClose, type CaptureOptions } from "overnightworks-speech-browser";
import { fakeCaptures } from "./capture.fixture.ts";
import { install } from "./index.ts";
import { ME, hereRowsOf, installedParticipation, joined, tileActivities } from "./page.fixture.ts";
import {
    FIGURE_END,
    HEARING_CLOSE,
    HEARING_FAILURE,
    HEARING_PATH,
    PARTICIPATION_SIGNAL,
    TURN_OUTCOME,
} from "./wire.ts";

type Page = Awaited<ReturnType<typeof installedParticipation>>;

// The real chat module loads the call sounds, which build an audio context when first imported.
vi.hoisted(() => {
    globalThis.AudioContext = function AudioContextStub() {} as unknown as typeof AudioContext;
});

const captures = fakeCaptures();

// `install(core)` has no seam for the capture, so the package's `startCapture` is the fake one.
vi.mock("overnightworks-speech-browser", async (importActual) => ({
    ...(await importActual<typeof import("overnightworks-speech-browser")>()),
    startCapture: (options: CaptureOptions) => captures.startCapture(options),
}));

describe("dialed-in agents", () => {
    it("CALL-50: shows the tile under the name its sponsor gave, with the sponsor's name", async () => {
        const page = await installedParticipation();
        page.seat(false);

        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined());

        expect([...page.tiles.values()].map(({ name, sponsor, activity }) => [name, sponsor, activity])).toEqual([
            ["Claude", "Ada", AGENT_ACTIVITY.PRESENT],
        ]);
    });

    it("CALL-56: hands the path of an agent's figure to its tile, and none for an agent without one", async () => {
        const page = await installedParticipation();
        page.seat(false);

        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, {
            ...joined(),
            figure: "/api/participation/figures/abc",
        });
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined("a2"));

        expect([...page.tiles.values()].map(({ figure }) => figure)).toEqual([
            "/api/participation/figures/abc",
            undefined,
        ]);
    });

    it("CALL-65: hands the paths of an agent's clips to its tile, and none for an agent without", async () => {
        const page = await installedParticipation();
        page.seat(false);

        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, {
            ...joined(),
            figure: "/api/participation/figures/abc",
            gestures: { wave: "/api/participation/clips/def" },
        });
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined("a2"));

        expect([...page.tiles.values()].map(({ gestures }) => gestures)).toEqual([
            { wave: "/api/participation/clips/def" },
            undefined,
        ]);
    });

    it("CALL-486: hands the keep period an agent named to its tile, and none for an agent that named none", async () => {
        const page = await installedParticipation();
        page.seat(false);

        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, { ...joined(), keep_days: 30 });
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined("a2"));

        expect([page.tiles.get("agent-a1")?.keepDays, page.tiles.get("agent-a2")?.keepDays]).toEqual([30, undefined]);
    });

    it("CALL-80: hands the path of an agent's room to its tile, and none for an agent without", async () => {
        const page = await installedParticipation();
        page.seat(false);

        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, {
            ...joined(),
            figure: "/api/participation/figures/abc",
            room: "/api/participation/persona-rooms/ghi",
        });
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined("a2"));

        expect([...page.tiles.values()].map(({ room }) => room)).toEqual([
            "/api/participation/persona-rooms/ghi",
            undefined,
        ]);
    });

    it("CALL-56: reports the closed code a figure ended with, with the id of its agent", async () => {
        const page = await installedParticipation();
        page.seat(false);
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, {
            ...joined(),
            figure: "/api/participation/figures/abc",
        });
        const [key] = [...page.tiles.keys()];

        page.endFigure(key as string, FIGURE_END.SLOW);

        expect(page.sent).toEqual([{ type: PARTICIPATION_SIGNAL.AGENT_FIGURE_ENDED, agent_id: "a1", code: "slow" }]);
    });

    it("CALL-56: reports nothing for a tile no agent of the call holds", async () => {
        const page = await installedParticipation();
        page.seat(false);

        page.endFigure("agent-gone", FIGURE_END.LOST);

        expect(page.sent).toEqual([]);
    });

    it("shows an agent's line in the chat under its name", async () => {
        const page = await installedParticipation();

        page.emit(PARTICIPATION_SIGNAL.AGENT_LINE, { agent_id: "a1", name: "Claude", text: "Hello <b>x</b>" });

        const target = document.createElement("div");
        const [view] = page.lines;
        if (view === undefined) throw new Error("no line was received");
        const mounted = mount(view, { target });
        expect(target.querySelector(".chat-sender")?.textContent).toBe("ClaudeAI");
        expect(target.querySelector(".chat-msg")?.textContent).toBe("ClaudeAIHello <b>x</b>");
        expect(target.querySelector("b")).toBeNull();
        void unmount(mounted);
    });

    it("names the agents it shows to the chat, which sends each line for them through the page's frame", async () => {
        const page = await installedParticipation();

        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined());
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined("a2"));
        page.lineReaders().send("hello");

        expect(page.lineReaders().names).toEqual(["Claude", "Claude"]);
        expect(page.sent).toEqual([{ type: PARTICIPATION_SIGNAL.LINE_FOR_AGENTS, text: "hello" }]);
    });

    it("names no agent to the chat once the last one left", async () => {
        const page = await installedParticipation();
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined());

        page.emit(PARTICIPATION_SIGNAL.AGENT_LEFT, { agent_id: "a1" });

        expect(page.lineReaders().names).toEqual([]);
    });

    it("takes the tile away when its agent leaves, and shows a repeated join once", async () => {
        const page = await installedParticipation();
        page.seat(false);
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined());
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined());
        const whileIn = page.tiles.size;

        page.emit(PARTICIPATION_SIGNAL.AGENT_LEFT, { agent_id: "a1" });

        expect([whileIn, page.tiles.size]).toEqual([1, 0]);
    });

    it("takes every tile away when the call ends", async () => {
        const page = await installedParticipation();
        page.seat(false);
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined("a1"));
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined("a2"));

        page.endCall();

        expect(page.tiles.size).toBe(0);
    });

    it.each([SIGNAL_TYPE.ROOM_CREATED, SIGNAL_TYPE.EXISTING_PARTICIPANTS])(
        "takes the tile of an agent that is not announced again away on a fresh join (%s)",
        async (signal) => {
            const page = await installedParticipation();
            page.seat(false);
            page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined("gone"));

            page.seat(false, signal);

            expect(page.tiles.size).toBe(0);
        },
    );

    it("CALL-84: shows a re-announced agent again, listed as here only once the new seat's offers frame names it", async () => {
        const page = await installedParticipation();
        page.seat(false);
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined("a1"));
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined("a2"));
        page.emit(PARTICIPATION_SIGNAL.AGENT_OFFERS, { shown: true, offers: [], here: hereRowsOf("a1", "a2") });

        page.emit(SIGNAL_TYPE.EXISTING_PARTICIPANTS, { participant_id: "new-seat", is_host: false });
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined("a1"));
        const beforeItsFrame = page.offers().length;
        page.emit(PARTICIPATION_SIGNAL.AGENT_OFFERS, { shown: true, offers: [], here: hereRowsOf("a1") });
        page.buttons()[0]?.click();

        expect([[...page.tiles.keys()], beforeItsFrame, page.offers().length, page.sent]).toEqual([
            ["agent-a1"],
            0,
            1,
            [{ type: PARTICIPATION_SIGNAL.AGENT_REMOVE, agent_id: "a1" }],
        ]);
    });
});

describe("a person's hearing switch on an agent's tile", () => {
    const hearingOf = (page: Awaited<ReturnType<typeof installedParticipation>>, agentId = "a1") =>
        page.tiles.get(`agent-${agentId}`)?.hearing;

    it("CALL-295: keeps the tile's other fields when the record arrives", async () => {
        const page = await installedParticipation();
        page.seat(false);
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, { ...joined(), figure: "/api/participation/figures/abc" });
        page.emit(PARTICIPATION_SIGNAL.AGENT_TURN_STATE, { agent_id: "a1", outcome: TURN_OUTCOME.BUSY });

        page.emit(PARTICIPATION_SIGNAL.AGENT_HEARING, { agent_id: "a1", on: true });

        const tile = page.tiles.get("agent-a1");
        expect([tile?.name, tile?.sponsor, tile?.figure, tile?.turnState]).toEqual([
            "Claude",
            "Ada",
            "/api/participation/figures/abc",
            "busy",
        ]);
    });

    it("CALL-285: sends the new value on a press and shows what the server answers, never its own flip", async () => {
        const page = await installedParticipation();
        page.seat(false);
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined());
        page.emit(PARTICIPATION_SIGNAL.AGENT_HEARING, { agent_id: "a1", on: true });

        hearingOf(page)?.onChange(false);
        const beforeTheAnswer = hearingOf(page)?.on;
        page.emit(PARTICIPATION_SIGNAL.AGENT_HEARING, { agent_id: "a1", on: false });

        expect([page.sent, beforeTheAnswer, hearingOf(page)?.on]).toEqual([
            [{ type: PARTICIPATION_SIGNAL.AGENT_HEARING, agent_id: "a1", on: false }],
            true,
            false,
        ]);
    });

    it("CALL-295: gives each agent its own record", async () => {
        const page = await installedParticipation();
        page.seat(false);
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined("a1"));
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined("a2"));

        page.emit(PARTICIPATION_SIGNAL.AGENT_HEARING, { agent_id: "a1", on: true });

        expect([hearingOf(page, "a1")?.on, hearingOf(page, "a2")]).toEqual([true, undefined]);
    });

    it("CALL-295: keeps the record when the same agent is announced again", async () => {
        const page = await installedParticipation();
        page.seat(false);
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined());
        page.emit(PARTICIPATION_SIGNAL.AGENT_HEARING, { agent_id: "a1", on: true });

        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined());

        expect(hearingOf(page)?.on).toBe(true);
    });

    it("CALL-295: shows no switch for an agent that is no longer on the stage", async () => {
        const page = await installedParticipation();
        page.seat(false);
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined());
        page.emit(PARTICIPATION_SIGNAL.AGENT_LEFT, { agent_id: "a1" });

        page.emit(PARTICIPATION_SIGNAL.AGENT_HEARING, { agent_id: "a1", on: true });

        expect(page.tiles.size).toBe(0);
    });

    it("CALL-295: shows no switch on an agent announced again to a new seat until that seat's record comes", async () => {
        const page = await installedParticipation();
        page.seat(false);
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined());
        page.emit(PARTICIPATION_SIGNAL.AGENT_HEARING, { agent_id: "a1", on: true });

        page.seat(false, SIGNAL_TYPE.EXISTING_PARTICIPANTS);
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined());

        expect(hearingOf(page)).toBeUndefined();
    });
});

describe("a person's microphone capture", () => {
    const MICROPHONE = "microphone" as unknown as MediaStream;
    const joinedAgent = async (agentId = "a1") => {
        const page = await installedParticipation();
        page.seat(false);
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined(agentId));
        return page;
    };
    const record = (page: Awaited<ReturnType<typeof installedParticipation>>, on: boolean, agentId = "a1") => {
        page.emit(PARTICIPATION_SIGNAL.AGENT_HEARING, { agent_id: agentId, on });
    };
    const { live } = captures;

    beforeEach(captures.clear);

    it("CALL-59: captures the microphone into the hop of the seat while the record is on and the microphone is held", async () => {
        const page = await joinedAgent();

        record(page, true);
        page.hear(MICROPHONE);

        expect(live().map((capture) => [capture.options.stream, capture.options.hopUrl])).toEqual([
            [MICROPHONE, `ws://${location.host}${HEARING_PATH}/${ME}?capture=1`],
        ]);
    });

    it("CALL-59, CALL-412: starts no capture for a seat that gets no record, however its microphone is", async () => {
        const page = await installedParticipation();
        page.seat(false);
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined());

        page.hear(MICROPHONE);

        expect(captures.started).toHaveLength(0);
    });

    it("CALL-59: starts no capture while the record is off or the microphone is not held", async () => {
        const page = await joinedAgent();
        record(page, false);
        page.hear(MICROPHONE);
        page.hear(null);
        record(page, true);

        expect(captures.started).toHaveLength(0);
    });

    it("CALL-380, CALL-381: tells the server that its capture gave up, and that the next one streams", async () => {
        const page = await joinedAgent();
        record(page, true);
        page.hear(MICROPHONE);

        await captures.started[0]?.end({ kind: "local", failure: "no-audio-track" });
        page.hear(null);
        page.hear(MICROPHONE);
        await captures.started[1]?.stream();

        expect(page.sent).toEqual([
            { type: PARTICIPATION_SIGNAL.HEARING_CAPTURE, closed: true, capture: 1 },
            { type: PARTICIPATION_SIGNAL.HEARING_CAPTURE, closed: false, capture: 1 },
        ]);
    });

    it("CALL-380, CALL-469: takes its give-up back when the person mutes, so a muted seat is not told failed", async () => {
        const page = await joinedAgent();
        record(page, true);
        page.hear(MICROPHONE);
        page.turnDown();
        await captures.started[0]?.end({ kind: "socket", code: 1006 });

        page.hear(null);

        expect(page.sent.map((frame) => (frame as { closed: boolean }).closed)).toEqual([true, false]);
    });

    it("CALL-380, CALL-469: sends nothing when the microphone goes away after the session has ended", async () => {
        const page = await joinedAgent();
        record(page, true);
        page.hear(MICROPHONE);
        await captures.started[0]?.end({ kind: "local", failure: "context-failed" });

        page.endSession();
        page.hear(null);

        expect(page.sent.map((frame) => (frame as { closed: boolean }).closed)).toEqual([true]);
    });

    it.each([1, 2])(
        "CALL-470: opens no hop to the seat a refused resume lost, nor to the new one, with %i hearing agents",
        async (agents) => {
            const page = await joinedAgent();
            record(page, true);
            if (agents === 2) {
                page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined("a2"));
                record(page, true, "a2");
            }
            page.hear(MICROPHONE);
            page.turnDown();
            await captures.started[0]?.end({ kind: "socket", code: HEARING_CLOSE.SEAT_AWAY });
            const opened = captures.started.length;

            page.loseSeat();
            page.turnLive();
            page.emit(SIGNAL_TYPE.EXISTING_PARTICIPANTS, { participant_id: "new-seat", is_host: false });

            expect([captures.started.length - opened, page.sent]).toEqual([0, []]);
        },
    );

    it("CALL-443, CALL-445: opens the hop again when the session turns live after one refused as away, and reports nothing", async () => {
        const page = await joinedAgent();
        record(page, true);
        page.hear(MICROPHONE);
        await captures.started[0]?.end({ kind: "socket", code: HEARING_CLOSE.SEAT_AWAY });

        page.turnLive();

        expect([live().map((capture) => capture.options.hopUrl), page.sent]).toEqual([
            [`ws://${location.host}${HEARING_PATH}/${ME}?capture=2`],
            [],
        ]);
        expect(captures.started).toHaveLength(2);
    });

    it("CALL-59, CALL-419: stops the capture on the person's own press of the switch, before the server answers", async () => {
        const page = await joinedAgent();
        record(page, true);
        page.hear(MICROPHONE);

        page.tiles.get("agent-a1")?.hearing?.onChange(false);

        expect(live()).toHaveLength(0);
    });

    it("CALL-59, CALL-420: starts a capture again when the server answers a press of the switch off with the record still on", async () => {
        const page = await joinedAgent();
        record(page, true);
        page.hear(MICROPHONE);
        page.tiles.get("agent-a1")?.hearing?.onChange(false);

        record(page, true);

        expect(live()).toHaveLength(1);
    });

    const press = (page: Page, on: boolean) => page.tiles.get("agent-a1")?.hearing?.onChange(on);

    it("CALL-420: keeps the capture closed when the answer to a press on arrives while a later press off still waits", async () => {
        const page = await joinedAgent();
        record(page, false);
        page.hear(MICROPHONE);
        press(page, true);
        press(page, false);

        record(page, true);
        const afterTheAnswerToOn = live().length;
        record(page, false);

        expect([afterTheAnswerToOn, captures.started.length]).toEqual([0, 0]);
    });

    it("CALL-420: opens the capture once a record says on after a press on, though the press off before it was never answered", async () => {
        const page = await joinedAgent();
        record(page, true);
        page.hear(MICROPHONE);
        press(page, false);
        press(page, true);

        record(page, true);

        expect(live()).toHaveLength(1);
    });

    it("CALL-59: starts no capture on the person's own press of the switch on, only when the server's record says on", async () => {
        const page = await joinedAgent();
        record(page, false);
        page.hear(MICROPHONE);

        page.tiles.get("agent-a1")?.hearing?.onChange(true);
        const startedByThePress = captures.started.length;
        record(page, true);

        expect([page.sent, startedByThePress, live().length]).toEqual([
            [{ type: PARTICIPATION_SIGNAL.AGENT_HEARING, agent_id: "a1", on: true }],
            0,
            1,
        ]);
    });

    it("CALL-59, CALL-419: keeps a pressed-off switch's capture stopped when another agent leaves before the server answers", async () => {
        const page = await joinedAgent("a1");
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined("a2"));
        record(page, true, "a1");
        page.hear(MICROPHONE);
        page.tiles.get("agent-a1")?.hearing?.onChange(false);

        page.emit(PARTICIPATION_SIGNAL.AGENT_LEFT, { agent_id: "a2" });

        expect([captures.started.length, live().length]).toEqual([1, 0]);
    });

    it("CALL-59, CALL-420: stops the capture on a press of one switch before the server answers and resumes it for the agent that still hears", async () => {
        const page = await joinedAgent("a1");
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined("a2"));
        record(page, true, "a1");
        record(page, true, "a2");
        page.hear(MICROPHONE);

        page.tiles.get("agent-a1")?.hearing?.onChange(false);
        const beforeTheAnswer = live().length;
        record(page, false, "a1");
        const afterTheAnswer = live().length;
        record(page, false, "a2");

        expect([beforeTheAnswer, afterTheAnswer, live().length]).toEqual([0, 1, 0]);
    });

    it("CALL-59, CALL-417: two agents that hear the person share one capture", async () => {
        const page = await joinedAgent("a1");
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined("a2"));
        page.hear(MICROPHONE);

        record(page, true, "a1");
        record(page, true, "a2");

        expect(live()).toHaveLength(1);
    });

    it("CALL-59, CALL-412, CALL-421: stops the capture when the agent that hears the person leaves", async () => {
        const page = await joinedAgent();
        record(page, true);
        page.hear(MICROPHONE);

        page.emit(PARTICIPATION_SIGNAL.AGENT_LEFT, { agent_id: "a1" });

        expect(live()).toHaveLength(0);
    });

    it("CALL-59, CALL-412, CALL-421: stops the capture when the call ends", async () => {
        const page = await joinedAgent();
        record(page, true);
        page.hear(MICROPHONE);

        page.endCall();

        expect(live()).toHaveLength(0);
    });

    it("CALL-59, CALL-412, CALL-421: stops the capture when a new seat is announced, and starts none until that seat's record", async () => {
        const page = await joinedAgent();
        record(page, true);
        page.hear(MICROPHONE);

        page.seat(false, SIGNAL_TYPE.EXISTING_PARTICIPANTS);
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined());

        expect([live(), captures.started]).toEqual([[], [expect.anything()]]);
    });
});

describe("the ear mark on a heard person's tile", () => {
    const PEER = "peer";

    async function hearingPage() {
        const page = await installedParticipation();
        page.seat(false);
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined("a1"));
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, { ...joined("a2"), name: "Hal" });
        return page;
    }

    const heardSeats = (...seats: { seat: string; agent_ids: string[]; not_hearing?: HEARING_FAILURE }[]) => ({
        seats: seats.map((seat) => ({ not_hearing: null, ...seat })),
    });

    it("CALL-359: shows each agent's mark with its name on the tile of the person it hears, the own tile included", async () => {
        const page = await hearingPage();

        page.emit(
            PARTICIPATION_SIGNAL.HEARD_SEATS,
            heardSeats({ seat: ME, agent_ids: ["a1"] }, { seat: PEER, agent_ids: ["a2"] }),
        );

        expect(page.hearingMarks).toEqual(
            new Map([
                [null, [{ key: "agent-a1", agent: "Claude" }]],
                [PEER, [{ key: "agent-a2", agent: "Hal" }]],
            ]),
        );
    });

    it("CALL-368: shows a failed seat's reason on every mark of the seat and on the own switch that is on", async () => {
        const page = await hearingPage();
        page.emit(PARTICIPATION_SIGNAL.AGENT_HEARING, { agent_id: "a1", on: true });

        page.emit(
            PARTICIPATION_SIGNAL.HEARD_SEATS,
            heardSeats(
                { seat: ME, agent_ids: ["a1"], not_hearing: HEARING_FAILURE.FAILED },
                { seat: PEER, agent_ids: ["a1", "a2"] },
            ),
        );

        const reason = words["tile.notHearingFailed"];
        const switchOf = page.tiles.get("agent-a1")?.hearing;
        expect([
            page.hearingMarks.get(null)?.map((mark) => mark.notHearingReason),
            page.hearingMarks.get(PEER)?.map((mark) => mark.notHearingReason),
            switchOf?.on ? switchOf.notHearingReason : undefined,
        ]).toEqual([[reason], [undefined, undefined], reason]);
    });

    describe("a capture that a busy service ended", () => {
        const MICROPHONE = "microphone" as unknown as MediaStream;

        beforeEach(captures.clear);

        async function busyEndedPage() {
            const page = await hearingPage();
            page.emit(PARTICIPATION_SIGNAL.AGENT_HEARING, { agent_id: "a1", on: true });
            page.hear(MICROPHONE);
            await captures.started[0]?.end({ kind: "hop", close: HopClose.BUSY });
            return page;
        }

        it("CALL-372: opens once more at the snapshot that lists the own seat heard again", async () => {
            const page = await busyEndedPage();
            page.emit(
                PARTICIPATION_SIGNAL.HEARD_SEATS,
                heardSeats({ seat: ME, agent_ids: ["a1"], not_hearing: HEARING_FAILURE.BUSY }),
            );
            const whileBusy = captures.started.length;

            page.emit(PARTICIPATION_SIGNAL.HEARD_SEATS, heardSeats({ seat: ME, agent_ids: ["a1"] }));

            expect([whileBusy, captures.started.length]).toEqual([1, 2]);
        });

        it("CALL-372: stays closed for a snapshot that leaves the own seat out or lists another seat heard", async () => {
            const page = await busyEndedPage();

            page.emit(PARTICIPATION_SIGNAL.HEARD_SEATS, heardSeats());
            page.emit(PARTICIPATION_SIGNAL.HEARD_SEATS, heardSeats({ seat: PEER, agent_ids: ["a1"] }));

            expect(captures.started).toHaveLength(1);
        });
    });

    it("CALL-362, CALL-471: shows no mark on the own tile while the page's session is not live", async () => {
        const page = await hearingPage();
        page.emit(
            PARTICIPATION_SIGNAL.HEARD_SEATS,
            heardSeats({ seat: ME, agent_ids: ["a1"] }, { seat: PEER, agent_ids: ["a1"] }),
        );

        page.turnDown();
        const whileDown = [...page.hearingMarks.keys()];
        page.turnLive();

        expect([whileDown, new Set(page.hearingMarks.keys())]).toEqual([[PEER], new Set([null, PEER])]);
    });

    it("CALL-470, CALL-471: shows no mark of a lost seat when the session turns live again", async () => {
        const page = await hearingPage();
        page.emit(PARTICIPATION_SIGNAL.HEARD_SEATS, heardSeats({ seat: ME, agent_ids: ["a1"] }));

        page.turnDown();
        page.loseSeat();
        page.turnLive();

        expect(page.hearingMarks.size).toBe(0);
    });

    it("CALL-363: stacks the marks in the order the agents joined, whatever order the frame names them", async () => {
        const page = await hearingPage();

        page.emit(PARTICIPATION_SIGNAL.HEARD_SEATS, heardSeats({ seat: PEER, agent_ids: ["a2", "a1"] }));

        expect(page.hearingMarks.get(PEER)?.map(({ agent }) => agent)).toEqual(["Claude", "Hal"]);
    });

    it("CALL-359: leaves out an agent the page does not show, and a seat then heard by none", async () => {
        const page = await hearingPage();

        page.emit(PARTICIPATION_SIGNAL.HEARD_SEATS, heardSeats({ seat: PEER, agent_ids: ["unknown"] }));

        expect(page.hearingMarks.size).toBe(0);
    });

    it("CALL-362: takes a mark away at the next frame that no longer names its seat", async () => {
        const page = await hearingPage();
        page.emit(PARTICIPATION_SIGNAL.HEARD_SEATS, heardSeats({ seat: ME, agent_ids: ["a1"] }));

        page.emit(PARTICIPATION_SIGNAL.HEARD_SEATS, heardSeats());

        expect(page.hearingMarks.size).toBe(0);
    });

    it.each([
        [
            "an agent's leave",
            (page: Page) => {
                page.emit(PARTICIPATION_SIGNAL.AGENT_LEFT, { agent_id: "a1" });
            },
        ],
        [
            "a new seat announcement",
            (page: Page) => {
                page.seat(false, SIGNAL_TYPE.EXISTING_PARTICIPANTS);
            },
        ],
        [
            "the call's end",
            (page: Page) => {
                page.endCall();
            },
        ],
    ])("CALL-362: %s takes the marks away, the own tile's included", async (_cause, act) => {
        const page = await hearingPage();
        page.emit(
            PARTICIPATION_SIGNAL.HEARD_SEATS,
            heardSeats({ seat: ME, agent_ids: ["a1"] }, { seat: PEER, agent_ids: ["a1"] }),
        );

        act(page);

        expect(page.hearingMarks.size).toBe(0);
    });

    it("CALL-362: a participant's leave takes the marks of its seat away and keeps the others", async () => {
        const page = await hearingPage();
        page.emit(
            PARTICIPATION_SIGNAL.HEARD_SEATS,
            heardSeats({ seat: ME, agent_ids: ["a1"] }, { seat: PEER, agent_ids: ["a1"] }),
        );

        page.emit(SIGNAL_TYPE.PARTICIPANT_LEFT, { participant_id: PEER });

        expect([...page.hearingMarks.keys()]).toEqual([null]);
    });
});

describe("the page's installation", () => {
    it("shows an announced agent through the module the page installs", async () => {
        const page = await installedParticipation(install);
        page.seat(false);

        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined());

        expect(tileActivities(page)).toEqual([AGENT_ACTIVITY.PRESENT]);
    });
});
