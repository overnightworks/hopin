// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AGENT_FIGURE, type AgentFigure, type AgentFigureDrawer, type FeatureCore } from "#lib/call/feature-port.ts";
import { FIGURE_END } from "#lib/features/participation/wire.ts";

type Signal = "drawn" | "unsupported" | "refused" | "lost" | "slow";

interface Mounting {
    canvas: HTMLCanvasElement;
    bytes: Uint8Array;
    gestures: Record<string, Uint8Array> | undefined;
    give: (signal: Signal) => void;
    resolve: () => void;
    dispose: ReturnType<typeof vi.fn>;
    gesture: ReturnType<typeof vi.fn>;
    frame: ReturnType<typeof vi.fn>;
    framing: string | undefined;
    room: Uint8Array | undefined;
    handleRoom: ReturnType<typeof vi.fn>;
    listen: ReturnType<typeof vi.fn>;
    speak: ReturnType<typeof vi.fn>;
    think: ReturnType<typeof vi.fn>;
}

// The package draws with WebGL, which jsdom has none of: a fake `mount` stands in for the drawing code the real look step
// loads, and the test decides what it signals and when it resolves.
const drawing = vi.hoisted(() => ({ loads: 0, mounts: [] as Mounting[] }));

// A state handed to a figure that already has it shows nothing, so the fake figure records only what changes it.
function changes<State>(record: (state: State) => void, rest: State) {
    let current = rest;
    return (state: State) => {
        if (state === current) return;
        current = state;
        record(state);
    };
}

function fakeMount(
    canvas: HTMLCanvasElement,
    bytes: Uint8Array,
    options: {
        onSignal: (signal: Signal) => void;
        gestures?: Record<string, Uint8Array>;
        framing?: string;
        room?: Uint8Array;
    },
) {
    return new Promise((resolve) => {
        const dispose = vi.fn();
        const gesture = vi.fn();
        const frame = vi.fn();
        const handleRoom = vi.fn();
        const listen = vi.fn();
        const speak = vi.fn();
        const think = vi.fn();
        drawing.mounts.push({
            canvas,
            bytes,
            gestures: options.gestures,
            framing: options.framing,
            room: options.room,
            handleRoom,
            give: options.onSignal,
            resolve: () => {
                resolve({
                    signal: "drawn",
                    dispose,
                    gesture,
                    frame,
                    room: changes<Uint8Array | undefined>(handleRoom, options.room),
                    listen: changes<Element | null>(listen, null),
                    speak: changes<object | null>(speak, null),
                    think: changes(think, false),
                });
            },
            dispose,
            gesture,
            frame,
            listen,
            speak,
            think,
        });
    });
}

const FIGURE_PATH = "/api/participation/figures/abc";
const BYTES = new Uint8Array([1, 2, 3]);

// jsdom observes no viewport: the canvas is on screen at once and its frames run at once, so a framing is not held back.
class OnScreenAtOnce {
    constructor(private readonly seen: IntersectionObserverCallback) {}
    observe() {
        this.seen([], this as unknown as IntersectionObserver);
    }
    disconnect() {}
}

beforeEach(() => {
    vi.stubGlobal("IntersectionObserver", OnScreenAtOnce);
    vi.stubGlobal("requestAnimationFrame", (frame: FrameRequestCallback) => {
        frame(0);
        return 0;
    });
});

afterEach(() => {
    vi.unstubAllGlobals();
    vi.doUnmock("overnightworks-figure/draw");
    drawing.loads = 0;
    drawing.mounts.length = 0;
});

function fetched(answer: () => Promise<Response>) {
    const stub = vi.fn<typeof fetch>(() => answer());
    vi.stubGlobal("fetch", stub);
    return stub;
}

function fetchedBytes() {
    return fetched(() => Promise.resolve(new Response(BYTES)));
}

async function installedDrawer(importFails = false): Promise<AgentFigureDrawer> {
    vi.resetModules();
    vi.doMock("overnightworks-figure/draw", () => {
        drawing.loads += 1;
        if (importFails) throw new Error("the chunk did not load");
        return { mount: fakeMount };
    });
    const { install } = await import("./index.ts");
    let drawer: AgentFigureDrawer | undefined;
    await install({
        drawAgentFigures: (given: AgentFigureDrawer) => {
            drawer = given;
        },
    } as unknown as FeatureCore);
    if (drawer === undefined) throw new Error("install registered no drawer");
    return drawer;
}

function draw(drawer: AgentFigureDrawer, gestures?: Record<string, string>, framing?: string, room?: string) {
    const host = document.createElement("div");
    const shown: AgentFigure[] = [];
    // The reason each report gave, undefined for none.
    const reasons: (string | undefined)[] = [];
    const { stop, gesture, frame, listen, speak, think } = drawer(
        host,
        FIGURE_PATH,
        (figure, reason) => {
            shown.push(figure);
            reasons.push(reason);
        },
        gestures,
        framing,
        room,
    );
    return { host, shown, reasons, stop, gesture, frame, listen, speak, think };
}

const settled = () => new Promise((resolve) => setTimeout(resolve, 0));

async function mounted(drawer: AgentFigureDrawer, gestures?: Record<string, string>, framing?: string, room?: string) {
    const drawn = draw(drawer, gestures, framing, room);
    await vi.waitFor(() => {
        expect(drawing.mounts).toHaveLength(1);
    });
    const [mounting] = drawing.mounts;
    if (mounting === undefined) throw new Error("nothing was mounted");
    return { ...drawn, mounting };
}

describe("a figure on an agent's tile", () => {
    it("loads the drawing code when the feature is installed, before any figure is drawn", async () => {
        await installedDrawer();

        await vi.waitFor(() => {
            expect(drawing.loads).toBe(1);
        });
    });

    it("CALL-56: mounts the fetched bytes on a canvas in an element of its own below the symbol", async () => {
        const fetchStub = fetchedBytes();
        const drawer = await installedDrawer();
        const videoLayer = document.createElement("div");
        const symbol = document.createElement("span");
        videoLayer.append(symbol);

        drawer(videoLayer, FIGURE_PATH, () => undefined);
        await vi.waitFor(() => {
            expect(drawing.mounts).toHaveLength(1);
        });

        const [mounting] = drawing.mounts;
        expect(fetchStub.mock.calls[0]?.[0]).toBe(FIGURE_PATH);
        expect([...(videoLayer.firstElementChild?.children ?? [])]).toEqual([mounting?.canvas]);
        expect(videoLayer.lastElementChild).toBe(symbol);
        expect([...(mounting?.bytes ?? [])]).toEqual([...BYTES]);
    });

    it("CALL-56: reports drawn once the figure says drawn and keeps the canvas", async () => {
        fetchedBytes();
        const { host, shown, mounting } = await mounted(await installedDrawer());

        mounting.give("drawn");
        mounting.resolve();
        await settled();

        expect([shown, host.querySelectorAll("canvas").length]).toEqual([[AGENT_FIGURE.DRAWN], 1]);
    });

    it.each([
        ["unsupported", FIGURE_END.UNSUPPORTED],
        ["refused", FIGURE_END.REFUSED],
        ["lost", FIGURE_END.LOST],
        ["slow", FIGURE_END.SLOW],
    ] as const)(
        "CALL-56: ends the figure on %s: reports it with that reason, disposes it once and takes the canvas off the page",
        async (signal, reason) => {
            fetchedBytes();
            const { host, shown, reasons, mounting, stop } = await mounted(await installedDrawer());
            mounting.resolve();
            await settled();
            mounting.give("drawn");

            mounting.give(signal);
            stop();
            mounting.give("drawn");

            expect(shown).toEqual([AGENT_FIGURE.DRAWN, AGENT_FIGURE.ENDED]);
            expect(reasons).toEqual([undefined, reason]);
            expect(mounting.dispose).toHaveBeenCalledTimes(1);
            expect(host.querySelector("canvas")).toBeNull();
        },
    );

    it("CALL-56: stop takes the canvas off the page, disposes the figure once and is safe to call twice", async () => {
        fetchedBytes();
        const { host, shown, mounting, stop } = await mounted(await installedDrawer());
        mounting.resolve();
        await settled();

        stop();
        stop();
        mounting.give("drawn");
        mounting.give("slow");

        expect(shown).toEqual([AGENT_FIGURE.DRAWN]);
        expect(mounting.dispose).toHaveBeenCalledTimes(1);
        expect(host.querySelector("canvas")).toBeNull();
    });

    it("CALL-56: mounts nothing and creates no canvas when stopped before the bytes are there", async () => {
        let deliver: (response: Response) => void = () => undefined;
        const fetchStub = fetched(
            () =>
                new Promise((resolve) => {
                    deliver = resolve;
                }),
        );
        const { host, shown, stop } = draw(await installedDrawer());
        await vi.waitFor(() => {
            expect(fetchStub).toHaveBeenCalledTimes(1);
        });
        const signal = fetchStub.mock.calls[0]?.[1]?.signal;

        stop();
        deliver(new Response(BYTES));
        await settled();

        expect(signal?.aborted).toBe(true);
        expect([drawing.mounts.length, shown, host.querySelector("canvas")]).toEqual([0, [], null]);
    });

    it.each([
        ["a fetch that fails", () => Promise.reject(new TypeError("offline"))],
        ["a figure the server does not hold", () => Promise.resolve(new Response("no", { status: 404 }))],
    ])("CALL-56: ends the figure with no canvas on %s", async (_name, answer) => {
        fetched(answer);
        const { host, shown, reasons, stop } = draw(await installedDrawer());
        await vi.waitFor(() => {
            expect(shown).toEqual([AGENT_FIGURE.ENDED]);
        });
        stop();

        expect([drawing.mounts.length, shown, reasons, host.querySelector("canvas")]).toEqual([
            0,
            [AGENT_FIGURE.ENDED],
            [FIGURE_END.UNLOADED],
            null,
        ]);
    });

    it("CALL-56: ends the figure with no canvas when the figure's chunk fails to load", async () => {
        fetchedBytes();
        const { host, shown, reasons } = draw(await installedDrawer(true));
        await vi.waitFor(() => {
            expect(shown).toEqual([AGENT_FIGURE.ENDED]);
        });

        expect([reasons, host.querySelector("canvas")]).toEqual([[FIGURE_END.UNLOADED], null]);
    });

    it("CALL-64: plays a gesture through the mounted figure's handle", async () => {
        fetchedBytes();
        const { gesture, mounting } = await mounted(await installedDrawer());
        mounting.resolve();
        await settled();

        gesture("wave");

        expect(mounting.gesture.mock.calls).toEqual([["wave"]]);
    });

    it("CALL-77: takes a framing through the mounted figure's handle", async () => {
        fetchedBytes();
        const { frame, mounting } = await mounted(await installedDrawer());
        mounting.resolve();
        await settled();

        frame("fullBody");

        expect(mounting.frame.mock.calls).toEqual([["fullBody"]]);
    });

    it("CALL-78: mounts the figure in the framing the tile carried", async () => {
        fetchedBytes();

        const { mounting } = await mounted(await installedDrawer(), undefined, "upperBody");

        expect(mounting.framing).toBe("upperBody");
    });

    it("CALL-77: shows a framing taken while the figure loads once it is drawn", async () => {
        fetchedBytes();
        const { frame, mounting } = await mounted(await installedDrawer(), undefined, "face");

        frame("fullBody");
        mounting.resolve();
        await settled();

        expect(mounting.frame.mock.calls).toEqual([["fullBody"]]);
    });

    it("CALL-64: drops a gesture while the figure is still loading", async () => {
        fetchedBytes();
        const { gesture, mounting } = await mounted(await installedDrawer());

        gesture("wave");
        mounting.resolve();
        await settled();

        expect(mounting.gesture).not.toHaveBeenCalled();
    });

    it("CALL-66: turns the mounted figure toward each speaker it is given, and toward nobody", async () => {
        fetchedBytes();
        const { listen, mounting } = await mounted(await installedDrawer());
        mounting.resolve();
        await settled();
        const speaker = document.createElement("div");

        listen(speaker);
        listen(null);

        expect(mounting.listen.mock.calls).toEqual([[speaker], [null]]);
    });

    it("CALL-66: turns a figure toward the speaker it was given while it loaded once it is drawn", async () => {
        fetchedBytes();
        const { listen, mounting } = await mounted(await installedDrawer());
        const speaker = document.createElement("div");

        listen(speaker);
        mounting.resolve();
        await settled();

        expect(mounting.listen.mock.calls).toEqual([[speaker]]);
    });

    it("CALL-67: hands the mounted figure each sentence with its voice and mood, and its end", async () => {
        fetchedBytes();
        const { speak, mounting } = await mounted(await installedDrawer());
        mounting.resolve();
        await settled();
        const voice = {} as AudioNode;

        speak({ voice, mood: "happy" });
        speak({ voice });
        speak(null);

        expect(mounting.speak.mock.calls).toEqual([[{ voice, mood: "happy" }], [{ voice }], [null]]);
    });

    it("CALL-466: hands the mounted figure the sounds of a sentence with the read of its played seconds", async () => {
        fetchedBytes();
        const { speak, mounting } = await mounted(await installedDrawer());
        mounting.resolve();
        await settled();
        const sounds = { sounds: [{ ipa: "a", start: 0, end: 1 }], played: () => 0.5 };

        speak({ voice: {} as AudioNode, sounds });

        expect(mounting.speak.mock.calls[0]?.[0]).toHaveProperty("sounds", sounds);
    });

    it.each([
        { given: "a sentence", sentences: [{ voice: {} as AudioNode, mood: "sad" }], told: [[{ mood: "sad" }]] },
        { given: "a sentence and its end", sentences: [{ voice: {} as AudioNode }, null], told: [] },
        {
            given: "a sentence with its sounds",
            sentences: [{ sounds: { sounds: [{ ipa: "a", start: 0, end: 1 }], played: () => 0 } }],
            told: [[{ sounds: { sounds: [{ ipa: "a", start: 0, end: 1 }] } }]],
        },
    ])(
        "CALL-67, CALL-466: hands a figure $given given while it loaded once it is drawn",
        async ({ sentences, told }) => {
            fetchedBytes();
            const { speak, mounting } = await mounted(await installedDrawer());

            for (const sentence of sentences) speak(sentence);
            mounting.resolve();
            await settled();

            expect(mounting.speak.mock.calls).toMatchObject(told);
        },
    );

    it("CALL-68: shows through the mounted figure that its agent thinks, and that it stopped", async () => {
        fetchedBytes();
        const { think, mounting } = await mounted(await installedDrawer());
        mounting.resolve();
        await settled();

        think(true);
        think(false);

        expect(mounting.think.mock.calls).toEqual([[true], [false]]);
    });

    it("CALL-68: a figure whose agent began thinking while it loaded thinks once it is drawn", async () => {
        fetchedBytes();
        const { think, mounting } = await mounted(await installedDrawer());

        think(true);
        mounting.resolve();
        await settled();

        expect(mounting.think.mock.calls).toEqual([[true]]);
    });
});

describe("a persona's clips on an agent's figure", () => {
    const WAVE_PATH = "/api/participation/clips/def";
    const CLIP_BYTES = new Uint8Array([9, 8, 7]);

    function fetchedByPath(answers: Record<string, () => Promise<Response>>) {
        const stub = vi.fn<typeof fetch>((input) => {
            const answer = answers[input as string];
            return answer === undefined ? Promise.reject(new TypeError("no answer")) : answer();
        });
        vi.stubGlobal("fetch", stub);
        return stub;
    }

    const served = (bytes: Uint8Array<ArrayBuffer>) => () => Promise.resolve(new Response(bytes));

    it("CALL-65: mounts the figure with the bytes of each clip under the gesture it replaces", async () => {
        const fetchStub = fetchedByPath({ [FIGURE_PATH]: served(BYTES), [WAVE_PATH]: served(CLIP_BYTES) });

        const { mounting } = await mounted(await installedDrawer(), { wave: WAVE_PATH });

        expect(fetchStub.mock.calls.map(([path]) => path).sort()).toEqual([WAVE_PATH, FIGURE_PATH].sort());
        expect(Object.entries(mounting.gestures ?? {}).map(([name, bytes]) => [name, [...bytes]])).toEqual([
            ["wave", [...CLIP_BYTES]],
        ]);
    });

    it("CALL-65: fetches no clip for a figure that brings none", async () => {
        const fetchStub = fetchedBytes();

        const { mounting } = await mounted(await installedDrawer());

        expect([fetchStub.mock.calls.length, Object.keys(mounting.gestures ?? {})]).toEqual([1, []]);
    });

    it.each([
        ["a clip the server does not hold", () => Promise.resolve(new Response("no", { status: 502 }))],
        ["a clip that cannot be fetched", () => Promise.reject(new TypeError("offline"))],
    ])("CALL-65: draws the figure with no clip for %s", async (_name, answer) => {
        fetchedByPath({ [FIGURE_PATH]: served(BYTES), [WAVE_PATH]: answer });

        const { mounting, shown } = await mounted(await installedDrawer(), { wave: WAVE_PATH });
        mounting.resolve();
        await settled();

        expect([Object.keys(mounting.gestures ?? {}), shown]).toEqual([[], [AGENT_FIGURE.DRAWN]]);
    });
});

describe("a persona's room behind an agent's figure", () => {
    const ROOM_PATH = "/api/participation/persona-rooms/ghi";
    const ROOM_BYTES = new Uint8Array([5, 6, 7]);

    function fetchedRoom(room: (init?: RequestInit) => Promise<Response>, figureGate = Promise.resolve()) {
        const roomSignals: (AbortSignal | null | undefined)[] = [];
        vi.stubGlobal(
            "fetch",
            vi.fn((path: unknown, init?: RequestInit) => {
                if (path === FIGURE_PATH) return figureGate.then(() => new Response(BYTES));
                roomSignals.push(init?.signal);
                return room(init);
            }),
        );
        return roomSignals;
    }

    const roomServed = () => Promise.resolve(new Response(ROOM_BYTES));
    const roomPending = (init?: RequestInit) =>
        new Promise<Response>((_resolve, reject) => {
            init?.signal?.addEventListener("abort", () => {
                reject(new DOMException("aborted", "AbortError"));
            });
        });

    it("CALL-80: mounts the figure with the room's bytes when they arrive before mount is called", async () => {
        let release: () => void = () => undefined;
        fetchedRoom(
            roomServed,
            new Promise((resolve) => {
                release = resolve;
            }),
        );
        const drawer = await installedDrawer();
        draw(drawer, undefined, undefined, ROOM_PATH);
        await settled();
        release();
        await vi.waitFor(() => {
            expect(drawing.mounts).toHaveLength(1);
        });
        const [mounting] = drawing.mounts;
        mounting?.resolve();
        await settled();

        expect([[...(mounting?.room ?? [])], mounting?.handleRoom.mock.calls]).toEqual([[...ROOM_BYTES], []]);
    });

    it.each([
        {
            ending: "the figure ends",
            end: (_figure: { stop: () => void }, mounting: Mounting) => {
                mounting.give("lost");
            },
        },
        {
            ending: "the tile stops it",
            end: (figure: { stop: () => void }) => {
                figure.stop();
            },
        },
    ])(
        "CALL-80: aborts the room's fetch when $ending while it is pending, and hands the figure no room",
        async ({ end }) => {
            const roomSignals = fetchedRoom(roomPending);
            const drawn = await mounted(await installedDrawer(), undefined, undefined, ROOM_PATH);

            end(drawn, drawn.mounting);
            drawn.mounting.resolve();
            await settled();

            expect([roomSignals[0]?.aborted, drawn.mounting.room, drawn.mounting.handleRoom.mock.calls]).toEqual([
                true,
                undefined,
                [],
            ]);
        },
    );

    it("CALL-80: draws the figure with no room and no end signal when the room cannot be fetched", async () => {
        fetchedRoom(() => Promise.resolve(new Response("no", { status: 502 })));

        const { mounting, shown } = await mounted(await installedDrawer(), undefined, undefined, ROOM_PATH);
        mounting.resolve();
        await settled();

        expect([mounting.room, mounting.handleRoom.mock.calls, shown]).toEqual([undefined, [], [AGENT_FIGURE.DRAWN]]);
    });

    it("CALL-80: fetches no room for a figure that is seen in none", async () => {
        const fetchStub = fetchedBytes();

        await mounted(await installedDrawer());

        expect(fetchStub.mock.calls.map(([path]) => path)).toEqual([FIGURE_PATH]);
    });
});
