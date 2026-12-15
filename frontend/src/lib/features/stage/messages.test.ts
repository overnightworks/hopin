import { describe, expect, it } from "vitest";
import {
    agedBy,
    type CurrentTable,
    greetingFor,
    placedMessage,
    roleMessage,
    seatsFor,
    stateFor,
    stateMessage,
} from "./messages.ts";
import { AGE_MAX_MS, STATE_MAX_BYTES } from "./wire.ts";

const FRAME_ORIGIN = "https://skat.example";
const TABLE = "0123456789abcdef0123456789abcdef";
const CURRENT: CurrentTable = { attachment: 7, table: TABLE };
const READY = { v: 1, type: "ready", table: TABLE };

const FRAME_WINDOW = {};

function received(overrides: { origin?: string; source?: unknown; frameWindow?: unknown; data?: unknown } = {}) {
    return { origin: FRAME_ORIGIN, source: FRAME_WINDOW, frameWindow: FRAME_WINDOW, data: READY, ...overrides };
}

describe("a message from the frame", () => {
    it("ST-11: is answered with a hello for the attachment, aimed at the frame's exact origin", () => {
        expect(greetingFor(received(), FRAME_ORIGIN, CURRENT)).toEqual({
            hello: { v: 1, type: "hello", attachment: 7, attempt: null },
            targetOrigin: FRAME_ORIGIN,
        });
    });

    it.each<[string, Parameters<typeof received>[0]]>([
        ["another origin", { origin: "https://other.example" }],
        ["another window", { source: {} }],
        ["no sender window while the frame is detached", { source: null, frameWindow: null }],
        ["a version other than 1", { data: { ...READY, v: 2 } }],
        ["a version that is the text 1", { data: { ...READY, v: "1" } }],
        ["another type", { data: { ...READY, type: "hello" } }],
        ["another table", { data: { ...READY, table: "f".repeat(32) } }],
        ["a table that is no text", { data: { ...READY, table: 5 } }],
        ["a missing key", { data: { v: 1, type: "ready" } }],
        ["an extra key", { data: { ...READY, extra: "x" } }],
        ["a key named otherwise", { data: { v: 1, type: "ready", tabel: TABLE } }],
        ["a text", { data: JSON.stringify(READY) }],
        ["null", { data: null }],
        ["an array", { data: [1, "ready", TABLE] }],
        ["an object with another prototype", { data: Object.assign(Object.create({ inherited: 1 }), READY) }],
        [
            "a class instance",
            {
                data: new (class Ready {
                    v = 1;
                    type = "ready";
                    table = TABLE;
                })(),
            },
        ],
        ["an oversized table", { data: { ...READY, table: TABLE.repeat(4096) } }],
    ])("ST-11: is ignored for %s", (_name, overrides) => {
        expect(greetingFor(received(overrides), FRAME_ORIGIN, CURRENT)).toBeNull();
    });

    it("ST-11: is ignored when the attachment changed or none is shown", () => {
        const moved: CurrentTable = { attachment: 8, table: "f".repeat(32) };
        expect(greetingFor(received(), FRAME_ORIGIN, moved)).toBeNull();
        expect(greetingFor(received(), FRAME_ORIGIN, null)).toBeNull();
    });
});

const KEYS = ["a", "b", "c", "d"].map((digit) => digit.repeat(64)) as [string, string, string, string];
const BOX = { x: 10, y: 20, w: 100, h: 80 };
const ROUND = { key: KEYS[0], box: BOX, shape: "round" };
const RECT = { key: KEYS[1], box: BOX, shape: "rect", radius: { tl: 4, tr: 0, br: 8.5, bl: 0 } };
const SEATS = { v: 1, type: "seats", table: TABLE, seats: [ROUND, RECT] };
const GREETED = CURRENT.attachment;

function seatsReceived(overrides: Parameters<typeof received>[0] = {}) {
    return received({ data: SEATS, ...overrides });
}

describe("a seats message from the frame", () => {
    it("ST-21: is taken with its round and rect entries", () => {
        expect(seatsFor(seatsReceived(), FRAME_ORIGIN, CURRENT, GREETED)).toEqual([ROUND, RECT]);
    });

    it("ST-22: is taken with a box that lies outside the frame, however small, and with corners of no radius", () => {
        const odd = {
            key: KEYS[2],
            box: { x: -5, y: -5, w: 0.5, h: 0.5 },
            shape: "rect",
            radius: { tl: 0, tr: 0, br: 0, bl: 0 },
        };

        expect(seatsFor(seatsReceived({ data: { ...SEATS, seats: [odd] } }), FRAME_ORIGIN, CURRENT, GREETED)).toEqual([
            odd,
        ]);
    });

    it("ST-21: is taken with no entry and with three", () => {
        const three = [ROUND, RECT, { ...ROUND, key: KEYS[2] }];

        expect(seatsFor(seatsReceived({ data: { ...SEATS, seats: [] } }), FRAME_ORIGIN, CURRENT, GREETED)).toEqual([]);
        expect(seatsFor(seatsReceived({ data: { ...SEATS, seats: three } }), FRAME_ORIGIN, CURRENT, GREETED)).toEqual(
            three,
        );
    });

    it.each<[string, Parameters<typeof received>[0]]>([
        ["ST-20: is ignored for another origin", { origin: "https://other.example" }],
        ["ST-20: is ignored for another window", { source: {} }],
        ["ST-20: is ignored for another table", { data: { ...SEATS, table: "f".repeat(32) } }],
        ["ST-21: is ignored for another version", { data: { ...SEATS, v: 2 } }],
        ["ST-21: is ignored for another type", { data: { ...SEATS, type: "ready" } }],
        ["ST-21: is ignored for an extra field", { data: { ...SEATS, extra: 1 } }],
        ["ST-21: is ignored for a missing field", { data: { v: 1, type: "seats", table: TABLE } }],
        ["ST-21: is ignored for seats that are no list", { data: { ...SEATS, seats: ROUND } }],
        [
            "ST-21: is ignored for more than three entries",
            { data: { ...SEATS, seats: KEYS.map((key) => ({ ...ROUND, key })) } },
        ],
        ["ST-21: is ignored for an entry that is no object", { data: { ...SEATS, seats: [5] } }],
        [
            "ST-21: is ignored for an entry that is no plain object",
            { data: { ...SEATS, seats: [Object.create(ROUND)] } },
        ],
        [
            "ST-21: is ignored for a class instance as the message",
            { data: Object.assign(Object.create({ inherited: 1 }), SEATS) },
        ],
        ["ST-21: is ignored for an extra field in an entry", { data: { ...SEATS, seats: [{ ...ROUND, extra: 1 }] } }],
        [
            "ST-21: is ignored for a missing field in an entry",
            { data: { ...SEATS, seats: [{ key: KEYS[0], shape: "round" }] } },
        ],
        ["ST-22: is ignored for a key that is no text", { data: { ...SEATS, seats: [{ ...ROUND, key: 5 }] } }],
        [
            "ST-22: is ignored for a key of upper case digits",
            { data: { ...SEATS, seats: [{ ...ROUND, key: "A".repeat(64) }] } },
        ],
        ["ST-22: is ignored for a key too short", { data: { ...SEATS, seats: [{ ...ROUND, key: "a".repeat(63) }] } }],
        ["ST-22: is ignored for a key too long", { data: { ...SEATS, seats: [{ ...ROUND, key: "a".repeat(65) }] } }],
        [
            "ST-22: is ignored for a key that is no hex digit string",
            { data: { ...SEATS, seats: [{ ...ROUND, key: "g".repeat(64) }] } },
        ],
        ["ST-22: is ignored for a repeated key", { data: { ...SEATS, seats: [ROUND, { ...RECT, key: ROUND.key }] } }],
        ["ST-21: is ignored for a box that is no object", { data: { ...SEATS, seats: [{ ...ROUND, box: 5 }] } }],
        [
            "ST-21: is ignored for a box with an extra field",
            { data: { ...SEATS, seats: [{ ...ROUND, box: { ...BOX, z: 1 } }] } },
        ],
        [
            "ST-21: is ignored for a box with a missing field",
            { data: { ...SEATS, seats: [{ ...ROUND, box: { x: 1, y: 1, w: 1 } }] } },
        ],
        [
            "ST-22: is ignored for a box number that is a text",
            { data: { ...SEATS, seats: [{ ...ROUND, box: { ...BOX, x: "1" } }] } },
        ],
        [
            "ST-22: is ignored for a box number that is not finite",
            { data: { ...SEATS, seats: [{ ...ROUND, box: { ...BOX, y: Infinity } }] } },
        ],
        [
            "ST-22: is ignored for a box number that is NaN",
            { data: { ...SEATS, seats: [{ ...ROUND, box: { ...BOX, x: NaN } }] } },
        ],
        [
            "ST-22: is ignored for a box of no width",
            { data: { ...SEATS, seats: [{ ...ROUND, box: { ...BOX, w: 0 } }] } },
        ],
        [
            "ST-22: is ignored for a box of negative height",
            { data: { ...SEATS, seats: [{ ...ROUND, box: { ...BOX, h: -1 } }] } },
        ],
        ["ST-21: is ignored for an unknown shape", { data: { ...SEATS, seats: [{ ...ROUND, shape: "square" }] } }],
        [
            "ST-21: is ignored for a rect without radius",
            { data: { ...SEATS, seats: [{ key: KEYS[1], box: BOX, shape: "rect" }] } },
        ],
        [
            "ST-21: is ignored for a round with radius",
            { data: { ...SEATS, seats: [{ ...ROUND, radius: RECT.radius }] } },
        ],
        ["ST-21: is ignored for a radius that is no object", { data: { ...SEATS, seats: [{ ...RECT, radius: 4 }] } }],
        [
            "ST-21: is ignored for a radius with an extra corner",
            { data: { ...SEATS, seats: [{ ...RECT, radius: { ...RECT.radius, c: 1 } }] } },
        ],
        [
            "ST-21: is ignored for a radius with a missing corner",
            { data: { ...SEATS, seats: [{ ...RECT, radius: { tl: 1, tr: 1, br: 1 } }] } },
        ],
        [
            "ST-22: is ignored for a negative radius",
            { data: { ...SEATS, seats: [{ ...RECT, radius: { ...RECT.radius, tl: -1 } }] } },
        ],
        [
            "ST-22: is ignored for a radius that is not finite",
            { data: { ...SEATS, seats: [{ ...RECT, radius: { ...RECT.radius, bl: Infinity } }] } },
        ],
        [
            "ST-22: is ignored for a radius that is a text",
            { data: { ...SEATS, seats: [{ ...RECT, radius: { ...RECT.radius, bl: "1" } }] } },
        ],
    ])("%s", (_name, overrides) => {
        expect(seatsFor(seatsReceived(overrides), FRAME_ORIGIN, CURRENT, GREETED)).toBeNull();
    });

    it("ST-20: is ignored before a hello for the current attachment, and when none is shown", () => {
        expect(seatsFor(seatsReceived(), FRAME_ORIGIN, CURRENT, null)).toBeNull();
        expect(seatsFor(seatsReceived(), FRAME_ORIGIN, CURRENT, GREETED - 1)).toBeNull();
        expect(seatsFor(seatsReceived(), FRAME_ORIGIN, null, GREETED)).toBeNull();
    });
});

describe("ST-27: the placed message", () => {
    it("names the table and the keys, aimed at the frame's exact origin", () => {
        expect(placedMessage(TABLE, [KEYS[1], KEYS[0]], FRAME_ORIGIN)).toEqual({
            message: { v: 1, type: "placed", table: TABLE, keys: [KEYS[1], KEYS[0]] },
            targetOrigin: FRAME_ORIGIN,
        });
    });
});

const STATE = { v: 1, type: "state", table: TABLE, state: "song 3 playing" };

function stateReceived(overrides: Parameters<typeof received>[0] = {}) {
    return received({ data: STATE, ...overrides });
}

describe("a state message from the frame", () => {
    it.each([
        ["one byte", "x"],
        ["a text of 1024 one-byte letters", "x".repeat(STATE_MAX_BYTES)],
        ["a text of 1024 bytes in two-byte letters", "é".repeat(STATE_MAX_BYTES / 2)],
        ["a text of 1024 bytes in four-byte letters", "😀".repeat(STATE_MAX_BYTES / 4)],
        ["a JSON text the page never reads", '{"song":3,"playing":true}'],
    ])("ST-30, ST-37: is taken with %s", (_name, state) => {
        expect(stateFor(stateReceived({ data: { ...STATE, state } }), FRAME_ORIGIN, CURRENT, GREETED, true)).toBe(
            state,
        );
    });

    it.each<[string, Parameters<typeof received>[0]]>([
        ["another origin", { origin: "https://other.example" }],
        ["another window", { source: {} }],
        ["no sender window while the frame is detached", { source: null, frameWindow: null }],
        ["a version other than 1", { data: { ...STATE, v: 2 } }],
        ["another type", { data: { ...STATE, type: "seats" } }],
        ["another table", { data: { ...STATE, table: "f".repeat(32) } }],
        ["an age the frame may not set", { data: { ...STATE, age_ms: 0 } }],
        ["an extra key", { data: { ...STATE, extra: "x" } }],
        ["a key named otherwise", { data: { v: 1, type: "state", table: TABLE, stat: "x" } }],
        ["a missing state", { data: { v: 1, type: "state", table: TABLE } }],
        ["a state that is a number", { data: { ...STATE, state: 7 } }],
        ["a state that is an object", { data: { ...STATE, state: { song: 3 } } }],
        ["an empty state", { data: { ...STATE, state: "" } }],
        ["a state one byte over the bound", { data: { ...STATE, state: "x".repeat(STATE_MAX_BYTES + 1) } }],
        [
            "a state of two-byte letters over the bound",
            { data: { ...STATE, state: "é".repeat(STATE_MAX_BYTES / 2 + 1) } },
        ],
        ["a state that is a lone surrogate", { data: { ...STATE, state: "\ud800" } }],
        ["a state with a lone surrogate among letters", { data: { ...STATE, state: "ab\udc00cd" } }],
        ["an enormous state", { data: { ...STATE, state: "x".repeat(10_000_000) } }],
        ["a text", { data: JSON.stringify(STATE) }],
        ["null", { data: null }],
        ["an array", { data: [1, "state", TABLE, "x"] }],
        ["an object with another prototype", { data: Object.assign(Object.create({ inherited: 1 }), STATE) }],
    ])("ST-30, ST-37: is ignored for %s", (_name, overrides) => {
        expect(stateFor(stateReceived(overrides), FRAME_ORIGIN, CURRENT, GREETED, true)).toBeNull();
    });

    it("ST-48: is ignored in a seat that does not drive", () => {
        expect(stateFor(stateReceived(), FRAME_ORIGIN, CURRENT, GREETED, false)).toBeNull();
    });

    it("ST-30, ST-48: is ignored before a hello for the current attachment, and when none is shown", () => {
        expect(stateFor(stateReceived(), FRAME_ORIGIN, CURRENT, null, true)).toBeNull();
        expect(stateFor(stateReceived(), FRAME_ORIGIN, CURRENT, GREETED - 1, true)).toBeNull();
        expect(stateFor(stateReceived(), FRAME_ORIGIN, null, GREETED, true)).toBeNull();
    });
});

describe("the messages the table posts about the state", () => {
    it("ST-33: the state names the table, the state and its age, aimed at the frame's exact origin", () => {
        expect(stateMessage(TABLE, "song 3", 1500, FRAME_ORIGIN)).toEqual({
            message: { v: 1, type: "state", table: TABLE, state: "song 3", age_ms: 1500 },
            targetOrigin: FRAME_ORIGIN,
        });
    });

    it.each([true, false])(
        "ST-35: the role names the table and whether it drives (%s), aimed at the frame's exact origin",
        (drives) => {
            expect(roleMessage(TABLE, drives, FRAME_ORIGIN)).toEqual({
                message: { v: 1, type: "role", table: TABLE, drives },
                targetOrigin: FRAME_ORIGIN,
            });
        },
    );

    it.each([
        ["adds the whole milliseconds held to the age", 1000, 250.9, 1250],
        ["holds nothing for no time", 40, 0, 40],
        ["stops at the oldest age the server takes", AGE_MAX_MS - 5, 1000, AGE_MAX_MS],
    ])("ST-42: the age %s", (_name, ageMs, heldMs, expected) => {
        expect(agedBy(ageMs, heldMs)).toBe(expected);
    });
});
