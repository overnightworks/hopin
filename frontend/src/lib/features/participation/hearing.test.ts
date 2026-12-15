import { beforeEach, describe, expect, it } from "vitest";
import { HopClose } from "overnightworks-speech-browser";
import { fakeCaptures } from "./capture.fixture.ts";
import { createHearingCapture } from "./hearing.ts";
import { HEARING_CLOSE } from "./wire.ts";

const captures = fakeCaptures();
const { live } = captures;

const stream = (name: string) => name as unknown as MediaStream;
const streamsOf = () => live().map((started) => started.options.stream);
const freshCapture = () => createHearingCapture(() => "ws://page/hop", captures.startCapture);
const PAST_DEADLINE = { kind: "hop", close: HopClose.PAST_DEADLINE } as const;
const ENDED_IN_ORDER = { kind: "hop", close: HopClose.NORMAL } as const;
const BUSY = { kind: "hop", close: HopClose.BUSY } as const;
const SERVICE_FAILED = { kind: "hop", close: HopClose.SERVICE_FAILED } as const;
const OVER_THE_HOLD = { kind: "hop", close: HopClose.OVER_CAP } as const;
const CONTEXT_STOPPED = { kind: "local", failure: "context-stopped" } as const;
const ENDS_THAT_REOPEN = [
    { how: HopClose.PAST_DEADLINE, end: PAST_DEADLINE },
    { how: HopClose.NORMAL, end: ENDED_IN_ORDER },
    { how: HopClose.OVER_CAP, end: OVER_THE_HOLD },
    { how: "with its audio context stopped", end: CONTEXT_STOPPED },
] as const;

beforeEach(captures.clear);

describe("capturing a person's microphone", () => {
    it.each([
        { heard: false, microphone: false },
        { heard: true, microphone: false },
        { heard: false, microphone: true },
    ])(
        "CALL-59: runs no capture while the switch is $heard and the microphone is $microphone",
        ({ heard, microphone }) => {
            const capture = freshCapture();

            capture.setHearers(heard ? 1 : 0);
            capture.setStream(microphone ? stream("microphone") : null);

            expect(captures.started).toHaveLength(0);
        },
    );

    it.each([
        { last: "the switch", order: ["stream", "heard"] },
        { last: "the microphone", order: ["heard", "stream"] },
    ] as const)(
        "CALL-59, CALL-417: starts one capture of the microphone's stream into the seat's hop when $last comes last",
        ({ order }) => {
            const capture = freshCapture();
            const arrivals = {
                stream: () => {
                    capture.setStream(stream("microphone"));
                },
                heard: () => {
                    capture.setHearers(1);
                },
            };

            for (const arrival of order) arrivals[arrival]();

            expect(live().map((started) => started.options)).toEqual([
                {
                    stream: "microphone",
                    hopUrl: "ws://page/hop",
                    workletUrl: expect.stringContaining("capture-worklet") as string,
                },
            ]);
        },
    );

    it("CALL-59, CALL-417: starts the hop's capture once however often it is told the same", () => {
        const capture = freshCapture();

        capture.setHearers(1);
        capture.setStream(stream("microphone"));
        capture.setHearers(1);
        capture.setStream(stream("microphone"));

        expect(captures.started).toHaveLength(1);
    });

    it("CALL-59, CALL-422: keeps its capture running while one of two agents stops hearing the person, and stops with the last", () => {
        const capture = freshCapture();
        capture.setStream(stream("microphone"));
        capture.setHearers(2);

        capture.setHearers(1);
        const afterOneStopped = [live().length, captures.started.length];
        capture.setHearers(0);

        expect([afterOneStopped, live().length]).toEqual([[1, 1], 0]);
    });

    it("CALL-59, CALL-421: moves to a replaced stream by stopping the first capture", () => {
        const capture = freshCapture();
        capture.setHearers(1);
        capture.setStream(stream("first"));

        capture.setStream(stream("second"));

        expect(captures.started.map((started) => [started.options.stream, started.stopped])).toEqual([
            ["first", true],
            ["second", false],
        ]);
    });
});

describe("a hop that ended", () => {
    it("CALL-59, CALL-423: is opened again once when it ended in any way that reopens while an agent still hears the person", async () => {
        for (const { how, end } of ENDS_THAT_REOPEN) {
            captures.clear();
            const capture = freshCapture();
            capture.setStream(stream("microphone"));
            capture.setHearers(1);

            await captures.started[0]?.end(end);

            expect([live().length, captures.started.length], String(how)).toEqual([1, 2]);
        }
    });

    it("CALL-59, CALL-423: is not opened a second time when the reopened hop ends the same way", async () => {
        for (const { how, end } of ENDS_THAT_REOPEN) {
            captures.clear();
            const capture = freshCapture();
            capture.setStream(stream("microphone"));
            capture.setHearers(1);

            await captures.started[0]?.end(end);
            await captures.started[1]?.end(end);

            expect([live().length, captures.started.length], String(how)).toEqual([0, 2]);
        }
    });

    it("CALL-59, CALL-425: gets a new reopening after the switch going off and on, or after one of two agents stopping to hear the person", async () => {
        const changes = [
            { change: "the switch going off and on", counts: [0, 1] },
            { change: "one of two agents stopping to hear the person", counts: [2, 1] },
        ];
        for (const { how, end } of ENDS_THAT_REOPEN) {
            for (const { change, counts } of changes) {
                captures.clear();
                const capture = freshCapture();
                capture.setStream(stream("microphone"));
                capture.setHearers(1);
                await captures.started[0]?.end(end);
                await captures.started[1]?.end(end);

                for (const count of counts) capture.setHearers(count);
                await captures.started[2]?.end(end);

                expect([live().length, captures.started.length], `${String(how)} after ${change}`).toEqual([1, 4]);
            }
        }
    });

    it("CALL-59, CALL-426: gets no new reopening from a notice that changes neither the switch nor the microphone", async () => {
        const capture = freshCapture();
        capture.setStream(stream("microphone"));
        capture.setHearers(1);
        await captures.started[0]?.end(PAST_DEADLINE);

        capture.setHearers(1);
        capture.setStream(stream("microphone"));
        await captures.started[1]?.end(PAST_DEADLINE);

        expect([live().length, captures.started.length]).toEqual([0, 2]);
    });

    it.each([
        { kind: "hop", close: HopClose.BUSY },
        { kind: "hop", close: HopClose.SERVICE_FAILED },
        { kind: "socket", code: HEARING_CLOSE.NO_TOKEN },
        { kind: "local", failure: "worklet-refused" },
    ] as const)("CALL-59, CALL-426: stays closed after %o until the switch or the microphone changes", async (end) => {
        const capture = freshCapture();
        capture.setStream(stream("microphone"));
        capture.setHearers(1);

        await captures.started[0]?.end(end);
        capture.setHearers(1);
        capture.setStream(stream("microphone"));
        expect(captures.started).toHaveLength(1);
        capture.setStream(stream("second"));

        expect(streamsOf()).toEqual(["second"]);
    });

    it("CALL-372: opens once more when the server frees a service that was busy, and only once", async () => {
        const capture = freshCapture();
        capture.setStream(stream("microphone"));
        capture.setHearers(1);
        await captures.started[0]?.end(BUSY);

        capture.serviceFreed();
        capture.serviceFreed();

        expect([live().length, captures.started.length]).toEqual([1, 2]);
    });

    it.each([
        { how: "ended another way", end: SERVICE_FAILED },
        { how: "still runs", end: null },
    ])("CALL-372: is not opened by the server freeing a capture that $how", async ({ end }) => {
        const capture = freshCapture();
        capture.setStream(stream("microphone"));
        capture.setHearers(1);
        if (end !== null) await captures.started[0]?.end(end);

        capture.serviceFreed();

        expect(captures.started).toHaveLength(1);
    });

    it.each(ENDS_THAT_REOPEN)(
        "CALL-59: is not opened again when it ended $how after the last agent stopped hearing the person",
        async ({ end }) => {
            const capture = freshCapture();
            capture.setStream(stream("microphone"));
            capture.setHearers(1);
            const first = captures.started[0];

            capture.setHearers(0);
            await first?.end(end);

            expect(captures.started).toHaveLength(1);
        },
    );

    it("CALL-59: is not mistaken for the running capture when an older one ends late", async () => {
        const capture = freshCapture();
        capture.setStream(stream("first"));
        capture.setHearers(1);
        const first = captures.started[0];
        capture.setStream(stream("second"));

        await first?.end(PAST_DEADLINE);

        expect([streamsOf(), captures.started.length]).toEqual([["second"], 2]);
    });
});
