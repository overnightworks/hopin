import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { OutgoingFrame } from "#lib/call/feature-port.ts";
import { STATE_PACE_MS } from "./paced.ts";
import { Table } from "./table.svelte.ts";
import { AGE_MAX_MS, STAGE_SIGNAL, type StageFrameByType } from "./wire.ts";

const ME = "me";
const SOMEONE = "someone";
const TABLE = "0123456789abcdef0123456789abcdef";

function stateOf(
    revision: number,
    attachment: number | null,
    openerId = SOMEONE,
): StageFrameByType[STAGE_SIGNAL.STAGE_TABLE] {
    if (attachment === null)
        return {
            type: STAGE_SIGNAL.STAGE_TABLE,
            revision,
            attachment,
            app: null,
            table: null,
            src: null,
            opener_id: null,
        };
    return {
        type: STAGE_SIGNAL.STAGE_TABLE,
        revision,
        attachment,
        app: "skat",
        table: TABLE,
        src: `https://skat.example/t/${String(attachment)}?mode=call`,
        opener_id: openerId,
    };
}

// A table on a page seated as `ME`; `frames` collects what the stage was told, in order, `sent` what went out and
// `sentStates` the states sent once and kept by nothing. Its clock is the fake timers' (`vi.advanceTimersByTime`).
function seatedTable({ isHost = false } = {}) {
    const frames: string[] = [];
    const sent: OutgoingFrame[] = [];
    const sentStates: OutgoingFrame[] = [];
    const table = new Table(
        {
            show: (src) => void frames.push(src),
            hide: () => void frames.push("hidden"),
        },
        (frame) => void sent.push(frame),
        (frame) => void sentStates.push(frame),
        () => performance.now(),
    );
    table.seated(ME, isHost);
    return { table, frames, sent, sentStates };
}

beforeEach(() => {
    vi.useFakeTimers();
});

afterEach(() => {
    vi.useRealTimers();
});

describe("a table the server shows", () => {
    it("shows the frame of an attachment once and keeps it while the room's state is sent again", () => {
        const { table, frames } = seatedTable();

        table.receive(stateOf(1, 1));
        table.receive(stateOf(2, 1, ME));
        table.receive(stateOf(2, 1, ME));

        expect(frames).toEqual(["https://skat.example/t/1?mode=call"]);
    });

    it("takes the table away when the state has none, and only if one was shown", () => {
        const { table, frames } = seatedTable();

        table.receive(stateOf(1, null));
        table.receive(stateOf(2, 2));
        table.receive(stateOf(3, null));

        expect(frames).toEqual(["https://skat.example/t/2?mode=call", "hidden"]);
    });

    it("drops a state older than one it has seen", () => {
        const { table, frames } = seatedTable();

        table.receive(stateOf(5, null));
        table.receive(stateOf(3, 3));

        expect(frames).toEqual([]);
    });

    it("loads a new frame for another attachment", () => {
        const { table, frames } = seatedTable();

        table.receive(stateOf(1, 1));
        table.receive(stateOf(2, 2));

        expect(frames).toHaveLength(2);
    });

    it.each([
        ["an attach, a change of state and a detach", [stateOf(1, 1), stateOf(2, 1, ME), stateOf(3, null)]],
        ["the same states in the reverse order", [stateOf(3, null), stateOf(2, 1, ME), stateOf(1, 1)]],
        ["a change of state before the attach", [stateOf(2, 1, ME), stateOf(1, 1), stateOf(3, null)]],
        ["a detach before the earlier states", [stateOf(3, null), stateOf(1, 1), stateOf(2, 1, ME)]],
    ])("ST-05: ends on the latest revision whatever the order of %s", (_name, states) => {
        const { table, frames } = seatedTable();

        for (const state of states) table.receive(state);

        expect(frames.at(-1) ?? "hidden").toBe("hidden");
    });

    it("ST-05: ends on the table of the latest revision when frames arrive out of order", () => {
        const { table, frames } = seatedTable();

        table.receive(stateOf(3, 3));
        table.receive(stateOf(2, null));
        table.receive(stateOf(1, 1));

        expect(frames).toEqual(["https://skat.example/t/3?mode=call"]);
    });

    it("ST-05: clears a stale table when a fresh join says there is none", () => {
        const { table, frames } = seatedTable();
        table.receive(stateOf(4, 4));

        table.receive(stateOf(9, null));

        expect(frames.at(-1)).toBe("hidden");
    });

    it("ST-05: applies a state of the revision it already has, which a fresh join repeats", () => {
        const { table, frames } = seatedTable();
        table.receive(stateOf(4, null));

        table.receive(stateOf(4, 4));

        expect(frames).toHaveLength(1);
    });

    it("tells the stage nothing when the call ends with no table shown", () => {
        const { table, frames } = seatedTable();

        table.reset();

        expect(frames).toEqual([]);
    });

    it("forgets its revisions when the call ends, so the next call starts afresh", () => {
        const { table, frames } = seatedTable();
        table.receive(stateOf(50, 1));

        table.reset();
        table.receive(stateOf(1, 2));

        expect(frames).toEqual(["https://skat.example/t/1?mode=call", "hidden", "https://skat.example/t/2?mode=call"]);
    });
});

describe("the table attached now", () => {
    it("ST-11: is the attachment and the id the server named, and none once the table is gone or the call ended", () => {
        const { table } = seatedTable();

        table.receive(stateOf(1, 4));
        const attached = table.current;
        table.receive(stateOf(2, null));
        const gone = table.current;
        table.receive(stateOf(3, 5));
        table.reset();

        expect([attached, gone, table.current]).toEqual([{ attachment: 4, table: TABLE }, null, null]);
    });
});

describe("who may remove the table", () => {
    it.each([
        ["the opener", ME, false, true],
        ["the host", SOMEONE, true, true],
        ["a seat that is neither the opener nor the host", SOMEONE, false, false],
    ])("%s", (_name, openerId, isHost, mayRemove) => {
        const { table } = seatedTable({ isHost });

        table.receive(stateOf(1, 1, openerId));

        expect(table.mayRemove).toBe(mayRemove);
    });

    it("follows the server's state after a fresh join gave the seat a new id", () => {
        const { table } = seatedTable();
        table.receive(stateOf(1, 1, ME));

        table.seated("a-new-seat", false);

        expect(table.mayRemove).toBe(false);
    });
});

describe("removing the table", () => {
    it("asks the server to detach the attachment it shows", () => {
        const { table, sent } = seatedTable();
        table.receive(stateOf(7, 7, ME));

        table.remove();

        expect(sent).toEqual([{ type: STAGE_SIGNAL.STAGE_DETACH, attachment: 7 }]);
    });

    it("asks for nothing while no table is shown", () => {
        const { table, sent } = seatedTable();

        table.remove();

        expect(sent).toEqual([]);
    });
});

function keysOf(attachment: number, ...participantIds: string[]): StageFrameByType[STAGE_SIGNAL.STAGE_KEYS] {
    return {
        type: STAGE_SIGNAL.STAGE_KEYS,
        attachment,
        seats: participantIds.map((participantId) => ({
            participant_id: participantId,
            key: `key-of-${participantId}`,
        })),
        agents: [],
    };
}

describe("ST-19: the keys of the seats", () => {
    it("holds the keys of the attachment's latest keys frame, in the order given", () => {
        const { table } = seatedTable();
        table.receive(stateOf(1, 3));

        table.receiveKeys(keysOf(3, ME, SOMEONE));
        table.receiveKeys(keysOf(3, SOMEONE, ME, "late"));

        expect(table.keys.map((seat) => seat.participant_id)).toEqual([SOMEONE, ME, "late"]);
    });

    it.each([
        ["an older attachment", 2],
        ["a newer attachment", 4],
    ])("ignores a keys frame of %s", (_name, attachment) => {
        const { table } = seatedTable();
        table.receive(stateOf(1, 3));
        table.receiveKeys(keysOf(3, ME));

        table.receiveKeys(keysOf(attachment, SOMEONE));

        expect(table.keys.map((seat) => seat.participant_id)).toEqual([ME]);
    });

    it("ignores keys while no table is attached", () => {
        const { table } = seatedTable();

        table.receiveKeys(keysOf(1, ME));

        expect(table.keys).toEqual([]);
    });

    it("drops the keys at a detach, for a new attachment and when the call ends", () => {
        const { table } = seatedTable();
        table.receive(stateOf(1, 1));
        table.receiveKeys(keysOf(1, ME));
        table.receive(stateOf(2, null));
        const afterDetach = table.keys;
        table.receive(stateOf(3, 3));
        table.receiveKeys(keysOf(3, ME));
        table.receive(stateOf(4, 4));
        const afterNewAttachment = table.keys;
        table.receiveKeys(keysOf(4, ME));
        table.reset();

        expect([afterDetach, afterNewAttachment, table.keys]).toEqual([[], [], []]);
    });
});

const ages = (states: OutgoingFrame[]) => states.map((frame) => [frame.state, frame.age_ms]);

// The opener's page, with its own keys named once.
function drivingTable() {
    const page = seatedTable();
    page.table.receive(stateOf(1, 1, ME));
    page.table.receiveKeys(keysOf(1, ME));
    return page;
}

describe("the state the frame of the seat that drives posts", () => {
    it("ST-31: goes to the server at once for the attachment, with the age it waited as a whole number", () => {
        const { table, sentStates } = drivingTable();

        table.drive("first");

        expect(sentStates).toEqual([{ type: STAGE_SIGNAL.STAGE_STATE, attachment: 1, state: "first", age_ms: 0 }]);
    });

    it("ST-31: goes on at most once in 100 ms, the newest replacing the one that waits, with the age it waited", () => {
        const { table, sentStates } = drivingTable();

        const step = STATE_PACE_MS / 4;

        table.drive("first");
        vi.advanceTimersByTime(step);
        table.drive("second");
        vi.advanceTimersByTime(step);
        table.drive("third");
        vi.advanceTimersByTime(STATE_PACE_MS - 2 * step);

        expect(ages(sentStates)).toEqual([
            ["first", 0],
            ["third", STATE_PACE_MS - 2 * step],
        ]);
    });

    it("ST-31, ST-38: goes on again with the age since it was posted when the session turns live", () => {
        const { table, sentStates } = drivingTable();
        table.drive("posted");

        vi.advanceTimersByTime(3000);
        table.sessionLive();

        expect(ages(sentStates)).toEqual([
            ["posted", 0],
            ["posted", 3000],
        ]);
    });

    it("ST-31: saturates at the oldest age the server takes", () => {
        const { table, sentStates } = drivingTable();
        table.drive("old");

        vi.advanceTimersByTime(AGE_MAX_MS + 1000);
        table.sessionLive();

        expect(ages(sentStates).at(-1)).toEqual(["old", AGE_MAX_MS]);
    });

    it("ST-38: goes on again only once a state was posted", () => {
        const { table, sentStates } = drivingTable();

        table.sessionLive();

        expect(sentStates).toEqual([]);
    });

    it("ST-30, ST-48: is taken from no seat but the one that brought the table", () => {
        const { table, sentStates } = seatedTable();
        table.receive(stateOf(1, 1, SOMEONE));
        table.receiveKeys(keysOf(1, ME, SOMEONE));

        table.drive("not mine");
        table.sessionLive();

        expect(sentStates).toEqual([]);
    });

    it("ST-35, ST-44: is not sent again by a page whose seat is another since a refused resume", () => {
        const { table, sentStates } = drivingTable();
        table.drive("mine");

        table.seated("a-new-seat", false);
        table.sessionLive();
        vi.advanceTimersByTime(200);

        expect(sentStates).toHaveLength(1);
    });

    it("ST-34: goes on again, with its age, when the keys name a seat this page has not seen", () => {
        const { table, sentStates } = drivingTable();
        table.drive("posted");
        vi.advanceTimersByTime(2000);

        table.receiveKeys(keysOf(1, ME, "late"));
        vi.advanceTimersByTime(500);
        table.receiveKeys(keysOf(1, ME, "late"));
        vi.advanceTimersByTime(500);
        table.receiveKeys(keysOf(1, ME));

        expect(ages(sentStates)).toEqual([
            ["posted", 0],
            ["posted", 2000],
        ]);
    });

    it("ST-34: goes on again for a seat that joins after the seats were named once", () => {
        const { table, sentStates } = drivingTable();
        table.drive("posted");

        vi.advanceTimersByTime(1000);
        table.receiveKeys(keysOf(1, ME, "late"));
        vi.advanceTimersByTime(1000);
        table.receiveKeys(keysOf(1, ME, "late", "later"));

        expect(ages(sentStates)).toEqual([
            ["posted", 0],
            ["posted", 1000],
            ["posted", 2000],
        ]);
    });

    it.each<[string, (page: ReturnType<typeof drivingTable>) => void]>([
        [
            "a detach",
            ({ table }) => {
                table.receive(stateOf(2, null));
            },
        ],
        [
            "another attachment",
            ({ table }) => {
                table.receive(stateOf(2, 2, ME));
            },
        ],
        [
            "the call's end",
            ({ table }) => {
                table.reset();
            },
        ],
        [
            "the opener's seat leaving for good",
            ({ table }) => {
                table.receiveKeys(keysOf(1, "another"));
            },
        ],
    ])("ST-36, ST-45, ST-46: is dropped, with what waits, by %s", (_name, end) => {
        const page = drivingTable();
        page.table.drive("sent");
        page.table.drive("waiting");

        end(page);
        vi.advanceTimersByTime(500);
        page.table.sessionLive();

        expect(ages(page.sentStates)).toEqual([["sent", 0]]);
    });
});

describe("the state a seat that drives relayed", () => {
    function followingTable() {
        const page = seatedTable();
        page.table.receive(stateOf(1, 1, SOMEONE));
        page.table.receiveKeys(keysOf(1, ME, SOMEONE));
        return page;
    }
    const relayed = (state: string, age_ms: number, attachment = 1): StageFrameByType[STAGE_SIGNAL.STAGE_STATE] => ({
        type: STAGE_SIGNAL.STAGE_STATE,
        attachment,
        state,
        age_ms,
    });

    it("ST-33, ST-42: is held with the age it came with and the milliseconds it has been held, newest only", () => {
        const { table } = followingTable();

        table.receiveState(relayed("old", 10));
        table.receiveState(relayed("new", 500));
        vi.advanceTimersByTime(250);

        const held = table.relayed;
        expect(held && [held.state, table.ageOf(held)]).toEqual(["new", 750]);
    });

    it("ST-42: saturates its age at the oldest the server takes", () => {
        const { table } = followingTable();
        table.receiveState(relayed("old", AGE_MAX_MS - 10));

        vi.advanceTimersByTime(1000);

        const held = table.relayed;
        expect(held && table.ageOf(held)).toBe(AGE_MAX_MS);
    });

    it.each([
        ["another attachment", 2],
        ["no attachment", 0],
    ])("ST-49: is dropped for %s", (_name, attachment) => {
        const { table } = followingTable();

        table.receiveState(relayed("elsewhere", 0, attachment));

        expect(table.relayed).toBeNull();
    });

    it("ST-33: is held by no page that drives, whose frame needs none", () => {
        const { table } = drivingTable();

        table.receiveState(relayed("own", 0));

        expect(table.relayed).toBeNull();
    });

    it.each<[string, (page: ReturnType<typeof followingTable>) => void]>([
        [
            "a detach",
            ({ table }) => {
                table.receive(stateOf(2, null));
            },
        ],
        [
            "another attachment",
            ({ table }) => {
                table.receive(stateOf(2, 2));
            },
        ],
        [
            "the call's end",
            ({ table }) => {
                table.reset();
            },
        ],
        [
            "the opener's seat leaving for good",
            ({ table }) => {
                table.receiveKeys(keysOf(1, ME));
            },
        ],
    ])("ST-36, ST-45, ST-46: is dropped by %s", (_name, end) => {
        const page = followingTable();
        page.table.receiveState(relayed("held", 0));

        end(page);

        expect(page.table.relayed).toBeNull();
    });

    it("ST-46: stays while the keys still name the opener's seat", () => {
        const { table } = followingTable();
        table.receiveState(relayed("held", 0));

        table.receiveKeys(keysOf(1, ME, SOMEONE, "late"));

        expect(table.relayed?.state).toBe("held");
    });
});

describe("whether this seat drives", () => {
    it.each([
        ["the opener", ME, true],
        ["another seat", SOMEONE, false],
    ])("ST-35, ST-44: is true for %s only while its table is shown", (_name, openerId, drives) => {
        const { table } = seatedTable();
        const before = table.drives;

        table.receive(stateOf(1, 1, openerId));
        const shown = table.drives;
        table.receive(stateOf(2, null));

        expect([before, shown, table.drives]).toEqual([false, drives, false]);
    });
});
