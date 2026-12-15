// @vitest-environment jsdom
import { flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import type { FeatureCore, TilePlacement } from "#lib/call/feature-port.ts";
import type { FeatureView } from "#lib/ui/chat.svelte.ts";
import type { StartLink } from "#lib/ui/navigation.ts";
import { words } from "#lib/words.ts";
import { TOAST_KIND } from "#lib/ui/toast.svelte.ts";
import { SIGNAL_TYPE } from "#lib/wire.ts";
import { install } from "./index.ts";
import { STAGE_REFUSAL, STAGE_SIGNAL } from "./wire.ts";

// The real chat module loads the call sounds, which build an audio context when first imported.
vi.hoisted(() => {
    globalThis.AudioContext = function AudioContextStub() {} as unknown as typeof AudioContext;
});

const APPS = {
    apps: [
        { name: "skat", title: "Skat" },
        { name: "chess", title: "Schach" },
    ],
};

interface Recorded {
    handlers: Map<string, (frame: never) => void>;
    sent: unknown[];
    toasts: string[];
    stage: (FeatureView | null)[];
    closed: boolean[];
    moreItems: Element[];
    callEndedHooks: (() => void)[];
    placements: TilePlacement[];
    transientSent: unknown[];
    sessionLiveHooks: (() => void)[];
    connected: boolean;
}

function recordingCore(recorded: Recorded, startLink: StartLink | null): FeatureCore {
    return {
        on: (type, handler) => void recorded.handlers.set(type, handler),
        send: (frame, options) =>
            void (options?.transient === true ? recorded.transientSent : recorded.sent).push(frame),
        isConnected: () => recorded.connected,
        showToast: (text) => void recorded.toasts.push(text),
        toastKind: TOAST_KIND,
        showAgentTile: () => undefined,
        showHearingMarks: () => undefined,
        showStage: (view) => void recorded.stage.push(view),
        placeTiles: (placement) => {
            recorded.placements.push(placement);
            return placement.spots.map((spot) => spot.participantId);
        },
        drawAgentFigures: () => undefined,
        onAgentFigureEnded: () => undefined,
        gestureAgentFigure: () => undefined,
        frameAgentFigure: () => undefined,
        speakAgentFigure: () => undefined,
        thinkAgentFigure: () => undefined,
        closeMore: () => void recorded.closed.push(true),
        addMoreItems: (...items) => void recorded.moreItems.push(...items),
        receiveChatLine: () => undefined,
        pinLastChatLine: () => undefined,
        showChatCard: () => undefined,
        setLineReaders: () => undefined,
        onCallEnded: (hook) => void recorded.callEndedHooks.push(hook),
        onSessionLive: (hook) => void recorded.sessionLiveHooks.push(hook),
        startLink,
        onMicrophone: () => undefined,
        takePicture: () => Promise.resolve(null),
    };
}

async function installedStage(startLink: StartLink | null = null) {
    const recorded: Recorded = {
        handlers: new Map(),
        sent: [],
        toasts: [],
        stage: [],
        closed: [],
        moreItems: [],
        callEndedHooks: [],
        placements: [],
        transientSent: [],
        sessionLiveHooks: [],
        connected: true,
    };
    const { handlers, sent, toasts, stage, closed, moreItems, callEndedHooks, placements, transientSent } = recorded;
    const core = recordingCore(recorded, startLink);
    await install(core);
    const [item] = moreItems as [HTMLElement];
    const emit = (type: string, frame: object) => {
        const handler = handlers.get(type);
        if (handler === undefined) throw new Error(`no handler for ${type}`);
        (handler as (frame: object) => void)(frame);
    };
    emit(STAGE_SIGNAL.STAGE_APPS, APPS);
    const query = (selector: string) => {
        const found = item.querySelector(selector);
        if (found === null) throw new Error(`no ${selector}`);
        return found;
    };
    let app = "skat";
    const button = () => query(`#stageShowBtn-${app}`) as HTMLButtonElement;
    const form = () => query(`#stageForm-${app}`) as HTMLFormElement;
    const input = () => query(`#stageLink-${app}`) as HTMLInputElement;
    return {
        item,
        sent,
        toasts,
        stage,
        placements,
        transientSent,
        closed,
        emit,
        button,
        form,
        input,
        sessionLive: () => {
            recorded.sessionLiveHooks.forEach((hook) => {
                hook();
            });
        },
        disconnect: () => {
            recorded.connected = false;
        },
        endCall: () => {
            callEndedHooks.forEach((hook) => {
                hook();
            });
        },
        use: (name: string) => {
            app = name;
        },
        paste: (link: string) => {
            button().click();
            input().value = ` ${link} `;
            form().dispatchEvent(new Event("submit", { cancelable: true }));
        },
    };
}

const SHOWN = {
    revision: 2,
    attachment: 2,
    app: "skat",
    table: "a".repeat(32),
    src: "https://skat.example/t/a?mode=call",
    opener_id: "me",
};
const NONE = { revision: 3, attachment: null, app: null, table: null, src: null, opener_id: null };

const FRAME_ORIGIN = "https://skat.example";
const TABLE = SHOWN.table;
const KEY_ME = "a".repeat(64);
const KEY_OTHER = "b".repeat(64);

// The table framed on a page seated as "me", brought by `openerId`, with the keys of "me" and "other"; messages come from the
// frame.
async function framedTable(openerId = "me") {
    vi.stubGlobal(
        "ResizeObserver",
        class {
            observe() {}
            unobserve() {}
            disconnect() {}
        },
    );
    const page = await installedStage();
    page.emit(SIGNAL_TYPE.ROOM_CREATED, { participant_id: "me", is_host: false });
    page.emit(STAGE_SIGNAL.STAGE_TABLE, { ...SHOWN, opener_id: openerId });
    const keys = (attachment: number, ...seats: [string, string][]) => {
        page.emit(STAGE_SIGNAL.STAGE_KEYS, {
            attachment,
            seats: seats.map(([participant_id, key]) => ({ participant_id, key })),
            agents: [],
        });
        flushSync();
    };
    keys(2, ["me", KEY_ME], ["other", KEY_OTHER]);
    const target = document.createElement("div");
    document.body.append(target);
    const mounted = mount(page.stage[0] as FeatureView, { target });
    const frameWindow = (target.querySelector("iframe") as HTMLIFrameElement).contentWindow as Window;
    const posted = vi.spyOn(frameWindow, "postMessage");
    const fromFrame = (data: unknown, origin = FRAME_ORIGIN) =>
        window.dispatchEvent(new MessageEvent("message", { origin, source: frameWindow, data }));
    const greet = () => fromFrame({ v: 1, type: "ready", table: TABLE });
    onTestFinished(() => {
        void unmount(mounted);
        target.remove();
        vi.unstubAllGlobals();
    });
    return { ...page, keys, posted, fromFrame, greet };
}

describe("the entries in More", () => {
    it("ST-01: offers one entry per registered app, named by its title", async () => {
        const page = await installedStage();

        const labels = [...page.item.querySelectorAll("button.mi .grow")].map((label) => label.firstChild?.textContent);

        expect(labels).toEqual([
            words["stage.menuTitle"]({ title: "Skat" }),
            words["stage.menuTitle"]({ title: "Schach" }),
        ]);
    });

    it("ST-01: takes a title for text, never for markup", async () => {
        const page = await installedStage();

        page.emit(STAGE_SIGNAL.STAGE_APPS, { apps: [{ name: "odd", title: "<img src=x>" }] });

        expect(page.item.querySelector("img")).toBeNull();
    });

    it("opens a link field on a tap, and a second tap closes it", async () => {
        const page = await installedStage();
        page.button().click();
        const opened = [page.form().hidden, page.button().getAttribute("aria-expanded")];
        page.button().click();

        expect([opened, page.form().hidden]).toEqual([[false, "true"], true]);
    });

    it("sends the pasted link without its blanks and closes the field", async () => {
        const page = await installedStage();

        page.paste("https://skat.example/t/a");

        expect(page.sent).toEqual([{ type: STAGE_SIGNAL.STAGE_ATTACH, link: "https://skat.example/t/a" }]);
        expect(page.form().hidden).toBe(true);
        expect(page.input().value).toBe("");
        expect(page.closed).toEqual([true]);
    });

    it("is hidden while a table is shown and comes back when it is removed", async () => {
        const page = await installedStage();

        page.emit(STAGE_SIGNAL.STAGE_TABLE, SHOWN);
        const whileShown = page.item.hidden;
        page.emit(STAGE_SIGNAL.STAGE_TABLE, NONE);

        expect([whileShown, page.item.hidden]).toEqual([true, false]);
    });
});

describe("an open link field", () => {
    const closedAndEmpty = (page: Awaited<ReturnType<typeof installedStage>>) => [
        page.form().hidden,
        page.button().getAttribute("aria-expanded"),
        page.input().value,
    ];
    const openWithText = (page: Awaited<ReturnType<typeof installedStage>>) => {
        page.button().click();
        page.input().value = "https://skat.example/t/a";
    };

    it("is closed and emptied when a table is shown by another seat", async () => {
        const page = await installedStage();
        openWithText(page);

        page.emit(STAGE_SIGNAL.STAGE_TABLE, SHOWN);
        page.emit(STAGE_SIGNAL.STAGE_TABLE, NONE);

        expect(closedAndEmpty(page)).toEqual([true, "false", ""]);
    });

    it("is closed and emptied when the call ends", async () => {
        const page = await installedStage();
        openWithText(page);

        page.endCall();

        expect(closedAndEmpty(page)).toEqual([true, "false", ""]);
    });
});

describe("the stage", () => {
    it("shows a view for a table and takes it away when the table goes", async () => {
        const page = await installedStage();
        page.emit(SIGNAL_TYPE.ROOM_CREATED, { participant_id: "me", is_host: false });

        page.emit(STAGE_SIGNAL.STAGE_TABLE, SHOWN);
        page.emit(STAGE_SIGNAL.STAGE_TABLE, NONE);

        expect(page.stage.map((view) => view !== null)).toEqual([true, false]);
    });

    it("frames the table in the agreed sandbox and sends its removal from the opener's button", async () => {
        const page = await installedStage();
        page.emit(SIGNAL_TYPE.ROOM_CREATED, { participant_id: "me", is_host: false });
        page.emit(STAGE_SIGNAL.STAGE_TABLE, SHOWN);
        const [view] = page.stage;
        const target = document.createElement("div");
        const mounted = mount(view as FeatureView, { target });

        const frame = target.querySelector("iframe");
        target.querySelector("button")?.click();
        void unmount(mounted);

        expect([
            frame?.getAttribute("sandbox"),
            frame?.getAttribute("allow"),
            frame?.getAttribute("src"),
            frame?.getAttribute("title"),
        ]).toEqual([
            "allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox",
            "",
            SHOWN.src,
            words["stage.frameTitle"]({ title: "Skat" }),
        ]);
        expect(frame?.getAttribute("referrerpolicy")).toBe("no-referrer");
        expect(page.sent).toEqual([{ type: STAGE_SIGNAL.STAGE_DETACH, attachment: 2 }]);
    });

    it("offers no removal to a seat that may not remove the table", async () => {
        const page = await installedStage();
        page.emit(SIGNAL_TYPE.ROOM_CREATED, { participant_id: "me", is_host: false });
        page.emit(STAGE_SIGNAL.STAGE_TABLE, { ...SHOWN, opener_id: "someone" });
        const [view] = page.stage;
        const target = document.createElement("div");

        const mounted = mount(view as FeatureView, { target });
        const offered = target.querySelector("button");
        void unmount(mounted);

        expect(offered).toBeNull();
    });

    it("ST-06: is cleared when the call ends", async () => {
        const page = await installedStage();
        page.emit(SIGNAL_TYPE.EXISTING_PARTICIPANTS, { participant_id: "me", is_host: true });
        page.emit(STAGE_SIGNAL.STAGE_TABLE, SHOWN);

        page.endCall();

        expect(page.stage.map((view) => view !== null)).toEqual([true, false]);
        expect(page.item.hidden).toBe(false);
    });
});

describe("the chairs of a table on the stage", () => {
    const CHAIR = { x: 5, y: 6, w: 70, h: 80 };
    const SEATS = {
        v: 1,
        type: "seats",
        table: TABLE,
        seats: [
            { key: KEY_ME, box: CHAIR, shape: "round" },
            { key: KEY_OTHER, box: CHAIR, shape: "rect", radius: { tl: 1, tr: 1, br: 1, bl: 1 } },
        ],
    };

    const placed = (page: { posted: { mock: { calls: unknown[][] } } }) =>
        page.posted.mock.calls.filter(([message]) => (message as { type: string }).type === "placed");

    it("ST-24: places each seat's tile at its chair once the frame has said hello and sent seats, the own seat as null", async () => {
        const page = await framedTable();
        page.greet();

        page.fromFrame(SEATS);

        expect(page.placements.at(-1)?.spots.map((spot) => [spot.participantId, spot.radius])).toEqual([
            [null, null],
            ["other", { tl: 1, tr: 1, br: 1, bl: 1 }],
        ]);
    });

    it("ST-27: answers the seats with the placed keys, aimed at the frame's exact origin", async () => {
        const page = await framedTable();
        page.greet();

        page.fromFrame(SEATS);

        expect(placed(page)).toEqual([
            [{ v: 1, type: "placed", table: TABLE, keys: [KEY_ME, KEY_OTHER] }, FRAME_ORIGIN],
        ]);
    });

    it.each([
        [
            "from another origin",
            (page: Awaited<ReturnType<typeof framedTable>>) => page.fromFrame(SEATS, "https://other.example"),
        ],
        [
            "for another table",
            (page: Awaited<ReturnType<typeof framedTable>>) => page.fromFrame({ ...SEATS, table: "f".repeat(32) }),
        ],
    ])("ST-20: ignores seats %s", async (_name, send) => {
        const page = await framedTable();
        page.greet();

        send(page);

        expect(page.placements.filter((placement) => placement.spots.length > 0)).toEqual([]);
    });

    it("ST-20: ignores seats sent before any hello", async () => {
        const page = await framedTable();

        page.fromFrame(SEATS);

        expect([page.placements.length, placed(page)]).toEqual([0, []]);
    });

    it("ST-23: takes every tile back to the strip when the frame greets again, and places none until it sends seats", async () => {
        const page = await framedTable();
        page.greet();
        page.fromFrame(SEATS);

        page.greet();
        page.keys(2, ["me", KEY_ME]);

        expect(page.placements.at(-1)?.spots).toEqual([]);
    });

    it("ST-19: ignores the keys of another attachment", async () => {
        const page = await framedTable();
        page.keys(1, ["other", KEY_OTHER]);
        page.greet();

        page.fromFrame(SEATS);

        expect(page.placements.at(-1)?.spots.map((spot) => spot.participantId)).toEqual([null, "other"]);
    });

    it("ST-19: places a seat that joins after the seats were sent and tells so", async () => {
        const page = await framedTable();
        page.keys(2, ["me", KEY_ME]);
        page.greet();
        page.fromFrame(SEATS);

        page.keys(2, ["me", KEY_ME], ["other", KEY_OTHER]);

        expect(placed(page).map(([message]) => (message as { keys: string[] }).keys)).toEqual([
            [KEY_ME],
            [KEY_ME, KEY_OTHER],
        ]);
    });
});

describe("a refusal", () => {
    it("of a link is told with the title of the app whose field it was pasted into", async () => {
        const page = await installedStage();
        page.use("chess");
        page.paste("https://skat.example/t/a");

        page.emit(STAGE_SIGNAL.STAGE_REFUSED, { reason: STAGE_REFUSAL.BAD_LINK });

        expect(page.toasts).toEqual([words["stage.badLinkToast"]({ title: "Schach" })]);
    });

    it("of a second table is told with the title of the app on the stage", async () => {
        const page = await installedStage();
        page.emit(STAGE_SIGNAL.STAGE_TABLE, SHOWN);

        page.emit(STAGE_SIGNAL.STAGE_REFUSED, { reason: STAGE_REFUSAL.BUSY });

        expect(page.toasts).toEqual([words["stage.busyToast"]({ title: "Skat" })]);
    });

    it("of a second table names an app the page was not told of by its name", async () => {
        const page = await installedStage();
        page.emit(STAGE_SIGNAL.STAGE_TABLE, { ...SHOWN, app: "other" });

        page.emit(STAGE_SIGNAL.STAGE_REFUSED, { reason: STAGE_REFUSAL.BUSY });

        expect(page.toasts).toEqual([words["stage.busyToast"]({ title: "other" })]);
    });

    it("of a removal by a seat that may not is told", async () => {
        const page = await installedStage();

        page.emit(STAGE_SIGNAL.STAGE_REFUSED, { reason: STAGE_REFUSAL.NOT_OPENER_OR_HOST });

        expect(page.toasts).toEqual([words["stage.notRemovedToast"]]);
    });

    it("of a kind this page does not know is not toasted", async () => {
        const page = await installedStage();

        page.emit(STAGE_SIGNAL.STAGE_REFUSED, { reason: "something_new" });

        expect(page.toasts).toEqual([]);
    });
});

describe("the start link", () => {
    const START_LINK = { app: "skat", context: "a".repeat(32) };
    const CREATED = { participant_id: "me", is_host: true };

    it("ST-14: attaches its table to the call the page starts, by app and key", async () => {
        const page = await installedStage(START_LINK);

        page.emit(SIGNAL_TYPE.ROOM_CREATED, CREATED);

        expect(page.sent).toEqual([{ type: STAGE_SIGNAL.STAGE_ATTACH, ...START_LINK }]);
    });

    it("ST-14: attaches once, however often a room is created afterwards", async () => {
        const page = await installedStage(START_LINK);

        page.emit(SIGNAL_TYPE.ROOM_CREATED, CREATED);
        page.emit(SIGNAL_TYPE.ROOM_CREATED, CREATED);

        expect(page.sent).toHaveLength(1);
    });

    it("ST-14: attaches nothing before a room is created", async () => {
        const page = await installedStage(START_LINK);

        page.emit(SIGNAL_TYPE.EXISTING_PARTICIPANTS, { participant_id: "me", is_host: false });

        expect(page.sent).toEqual([]);
    });

    it("ST-14: attaches nothing at any other address", async () => {
        const page = await installedStage();

        page.emit(SIGNAL_TYPE.ROOM_CREATED, CREATED);

        expect(page.sent).toEqual([]);
    });
});

describe("the state of a table on the stage", () => {
    const STATE_FROM_FRAME = { v: 1, type: "state", table: TABLE, state: "song 3 playing" };
    const RELAYED = { type: STAGE_SIGNAL.STAGE_STATE, attachment: 2, state: "song 3 playing", age_ms: 1500 };

    beforeEach(() => {
        vi.useFakeTimers();
    });
    afterEach(() => {
        vi.useRealTimers();
    });

    interface PostedToFrame {
        type: string;
        drives?: boolean;
        state?: string;
        age_ms?: number;
    }
    type FramedTable = Awaited<ReturnType<typeof framedTable>>;
    // The page's effects, which hand a held state to the poster, run on the flush.
    const relay = (page: FramedTable, frame: object) => {
        page.emit(STAGE_SIGNAL.STAGE_STATE, frame);
        flushSync();
    };
    const callsToFrame = (page: FramedTable) => page.posted.mock.calls as [PostedToFrame, string][];
    const toFrame = (page: FramedTable, type: string) =>
        callsToFrame(page).filter(([message]) => message.type === type);
    const messagesToFrame = (page: FramedTable, type: string) => toFrame(page, type).map(([message]) => message);
    const typesToFrame = (page: FramedTable) =>
        callsToFrame(page)
            .map(([message]) => message.type)
            .filter((type) => ["hello", "role", "state"].includes(type));

    describe("the frame in the seat that brought the table", () => {
        it("ST-35: is told it drives after each hello, before any state, aimed at the frame's exact origin", async () => {
            const page = await framedTable();

            page.greet();
            page.greet();

            expect(typesToFrame(page)).toEqual(["hello", "role", "hello", "role"]);
            expect(toFrame(page, "role")[0]).toEqual([
                { v: 1, type: "role", table: TABLE, drives: true },
                FRAME_ORIGIN,
            ]);
        });

        it("ST-35: is told nothing before its hello", async () => {
            const page = await framedTable();

            page.fromFrame(STATE_FROM_FRAME);
            page.keys(2, ["me", KEY_ME]);

            expect(typesToFrame(page)).toEqual([]);
        });

        it("ST-35: is told it drives no more once a refused resume gave the page another seat", async () => {
            const page = await framedTable();
            page.greet();

            page.emit(SIGNAL_TYPE.EXISTING_PARTICIPANTS, { participant_id: "a-new-seat", is_host: false });
            flushSync();

            expect(messagesToFrame(page, "role").map((message) => message.drives)).toEqual([true, false]);
        });

        it("ST-35: is told its role once when it changes after a hello and not when it stays", async () => {
            const page = await framedTable();
            page.greet();

            page.emit(SIGNAL_TYPE.EXISTING_PARTICIPANTS, { participant_id: "me", is_host: true });
            flushSync();

            expect(toFrame(page, "role")).toHaveLength(1);
        });

        it("ST-30, ST-31: sends the state it posts, with its age, once and in no log", async () => {
            const page = await framedTable();
            page.greet();

            page.fromFrame(STATE_FROM_FRAME);

            expect(page.transientSent).toEqual([
                { type: STAGE_SIGNAL.STAGE_STATE, attachment: 2, state: "song 3 playing", age_ms: 0 },
            ]);
            expect(page.sent).toEqual([]);
        });

        it("ST-31: sends the state again with its age each time the session turns live, also when the socket died unnoticed after the write", async () => {
            const page = await framedTable();
            page.greet();
            page.fromFrame(STATE_FROM_FRAME);

            vi.advanceTimersByTime(3000);
            page.sessionLive();

            expect(page.transientSent).toEqual([
                { type: STAGE_SIGNAL.STAGE_STATE, attachment: 2, state: "song 3 playing", age_ms: 0 },
                { type: STAGE_SIGNAL.STAGE_STATE, attachment: 2, state: "song 3 playing", age_ms: 3000 },
            ]);
        });

        it("ST-31: sends nothing while the page has no socket", async () => {
            const page = await framedTable();
            page.greet();
            page.disconnect();

            page.fromFrame(STATE_FROM_FRAME);

            expect(page.transientSent).toEqual([]);
        });

        it.each<[string, (page: FramedTable) => void]>([
            ["from another origin", (page) => page.fromFrame(STATE_FROM_FRAME, "https://other.example")],
            ["with an age", (page) => page.fromFrame({ ...STATE_FROM_FRAME, age_ms: 0 })],
            ["for another table", (page) => page.fromFrame({ ...STATE_FROM_FRAME, table: "f".repeat(32) })],
            ["of no bytes", (page) => page.fromFrame({ ...STATE_FROM_FRAME, state: "" })],
            ["over the bound", (page) => page.fromFrame({ ...STATE_FROM_FRAME, state: "x".repeat(1025) })],
            ["of a lone surrogate", (page) => page.fromFrame({ ...STATE_FROM_FRAME, state: "\ud800" })],
        ])("ST-30: sends a state posted %s to no seat", async (_name, post) => {
            const page = await framedTable();
            page.greet();

            post(page);
            page.fromFrame(STATE_FROM_FRAME);

            expect(page.transientSent).toHaveLength(1);
        });
    });

    describe("the frame in another seat", () => {
        it("ST-35: is told it does not drive", async () => {
            const page = await framedTable("other");

            page.greet();

            expect(messagesToFrame(page, "role")).toEqual([{ v: 1, type: "role", table: TABLE, drives: false }]);
        });

        it("ST-30: has its posted state ignored", async () => {
            const page = await framedTable("other");
            page.greet();

            page.fromFrame(STATE_FROM_FRAME);
            page.sessionLive();

            expect(page.transientSent).toEqual([]);
        });

        it("ST-33: is told the relayed state with its age after its hello and its role, aimed at the frame's exact origin", async () => {
            const page = await framedTable("other");
            relay(page, RELAYED);
            vi.advanceTimersByTime(200);
            const beforeHello = typesToFrame(page);

            page.greet();

            expect(beforeHello).toEqual([]);
            expect(typesToFrame(page)).toEqual(["hello", "role", "state"]);
            expect(toFrame(page, "state")).toEqual([
                [{ v: 1, type: "state", table: TABLE, state: "song 3 playing", age_ms: 1700 }, FRAME_ORIGIN],
            ]);
        });

        it("ST-33: is told the state again after a later hello, older by the time that went by", async () => {
            const page = await framedTable("other");
            page.greet();
            relay(page, RELAYED);

            vi.advanceTimersByTime(2000);
            page.greet();

            expect(messagesToFrame(page, "state").map((message) => message.age_ms)).toEqual([1500, 3500]);
        });

        it("ST-33: is told a burst of states as fewer ending with the newest", async () => {
            const page = await framedTable("other");
            page.greet();

            for (const state of ["a", "b", "c"]) {
                relay(page, { ...RELAYED, state, age_ms: 0 });
                vi.advanceTimersByTime(10);
            }
            vi.advanceTimersByTime(100);

            expect(messagesToFrame(page, "state").map((message) => message.state)).toEqual(["a", "c"]);
        });

        it("ST-33: is told the state of the attachment it shows only", async () => {
            const page = await framedTable("other");
            page.greet();

            relay(page, { ...RELAYED, attachment: 3 });

            expect(toFrame(page, "state")).toEqual([]);
        });

        it("ST-36: is told no state once the call ended, and none that was held", async () => {
            const page = await framedTable("other");
            page.greet();
            relay(page, RELAYED);
            relay(page, { ...RELAYED, state: "waiting" });

            page.endCall();
            vi.advanceTimersByTime(500);
            page.greet();

            expect(toFrame(page, "state")).toHaveLength(1);
        });
    });

    it("ST-33: gives the frame of the seat that drives no state", async () => {
        const page = await framedTable();
        page.greet();

        relay(page, RELAYED);
        page.greet();

        expect(toFrame(page, "state")).toEqual([]);
    });
});
