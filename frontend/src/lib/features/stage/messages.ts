/** The table's side of the channel with the framed app page: it answers the page's `ready` with a `hello`, reads the
 * page's `seats` and answers them with `placed`, tells it whether it drives with `role`, reads the state the page posts
 * while it drives and hands it the state of the seat that does. */

import type { Corners, Rect } from "#lib/call/feature-port.ts";
import { AGE_MAX_MS, STATE_MAX_BYTES } from "./wire.ts";

const PROTOCOL_VERSION = 1;
const READY = "ready";
const HELLO = "hello";
const SEATS = "seats";
const PLACED = "placed";
const STATE = "state";
const ROLE = "role";
const READY_KEYS = ["v", "type", "table"];
const SEATS_KEYS = ["v", "type", "table", "seats"];
const STATE_KEYS = ["v", "type", "table", "state"];
const SEAT_KEYS = ["key", "box", "shape"];
const BOX_KEYS = ["x", "y", "w", "h"];
const CORNER_KEYS = ["tl", "tr", "br", "bl"];
/** Protocol v1's bound: a table seats at most three. */
const MOST_SEATS = 3;
const PERSON_KEY = /^[0-9a-f]{64}$/;

export interface Hello {
    v: typeof PROTOCOL_VERSION;
    type: typeof HELLO;
    attachment: number;
    attempt: null;
}

export interface Greeting {
    hello: Hello;
    targetOrigin: string;
}

/** What the table shows now: the attachment's number and the id the server named for it. */
export interface CurrentTable {
    attachment: number;
    table: string;
}

/** One occupied chair of the framed table: the person key of whoever sits there, the box its tile lies in, in CSS px
 * from the frame viewport's top-left, and its shape; the corners belong to `rect` alone. */
export type Chair =
    { key: string; box: Rect; shape: "round" } | { key: string; box: Rect; shape: "rect"; radius: Corners };

export interface Placed {
    message: { v: typeof PROTOCOL_VERSION; type: typeof PLACED; table: string; keys: string[] };
    targetOrigin: string;
}

/** A message event as far as the check reads it: where it came from, its sender's window, the frame's own window
 * (absent while the frame is detached) and its payload. */
export interface Received {
    origin: string;
    source: unknown;
    frameWindow: unknown;
    data: unknown;
}

function isPlainObject(data: unknown): data is Record<string, unknown> {
    return typeof data === "object" && data !== null && Object.getPrototypeOf(data) === Object.prototype;
}

/** Whether the plain object holds exactly these keys: the count bounds its size before any value is read. */
function hasExactly(data: Record<string, unknown>, names: readonly string[]): boolean {
    const keys = Reflect.ownKeys(data);
    return keys.length === names.length && names.every((name) => keys.includes(name));
}

function isReadyFor(data: unknown, table: string): boolean {
    // Exactly three keys and a `table` equal to the server's context key (64 characters at most) bound the message's size.
    if (!isPlainObject(data) || !hasExactly(data, READY_KEYS)) return false;
    return data.v === PROTOCOL_VERSION && data.type === READY && data.table === table;
}

function isFromFrame(received: Received, frameOrigin: string): boolean {
    return received.source !== null && received.source === received.frameWindow && received.origin === frameOrigin;
}

/** The `hello` a message earns, or null when it is to be ignored: it counts only from the frame's origin and window,
 * as a plain `ready` for the table that is attached now. */
export function greetingFor(received: Received, frameOrigin: string, current: CurrentTable | null): Greeting | null {
    if (current === null || !isFromFrame(received, frameOrigin)) return null;
    if (!isReadyFor(received.data, current.table)) return null;
    return {
        hello: { v: PROTOCOL_VERSION, type: HELLO, attachment: current.attachment, attempt: null },
        targetOrigin: frameOrigin,
    };
}

function isFiniteNumber(value: unknown): value is number {
    return typeof value === "number" && Number.isFinite(value);
}

function isBox(data: unknown): data is Rect {
    if (!isPlainObject(data) || !hasExactly(data, BOX_KEYS)) return false;
    return BOX_KEYS.every((name) => isFiniteNumber(data[name])) && (data.w as number) > 0 && (data.h as number) > 0;
}

function isCorners(data: unknown): data is Corners {
    if (!isPlainObject(data) || !hasExactly(data, CORNER_KEYS)) return false;
    return CORNER_KEYS.every((name) => isFiniteNumber(data[name]) && data[name] >= 0);
}

function isChair(data: unknown): data is Chair {
    if (!isPlainObject(data)) return false;
    const isRect = data.shape === "rect";
    if (!hasExactly(data, isRect ? [...SEAT_KEYS, "radius"] : SEAT_KEYS)) return false;
    if (typeof data.key !== "string" || !PERSON_KEY.test(data.key) || !isBox(data.box)) return false;
    return isRect ? isCorners(data.radius) : data.shape === "round";
}

function isSeatsFor(data: unknown, table: string): data is { seats: Chair[] } {
    if (!isPlainObject(data) || !hasExactly(data, SEATS_KEYS)) return false;
    if (data.v !== PROTOCOL_VERSION || data.type !== SEATS || data.table !== table) return false;
    const { seats } = data;
    if (!Array.isArray(seats) || seats.length > MOST_SEATS || !seats.every(isChair)) return false;
    return new Set(seats.map((chair: Chair) => chair.key)).size === seats.length;
}

/** The chairs a message tells, or null when it is to be ignored: it counts only from the frame's origin and window,
 * as a plain `seats` for the table attached now, and only once a `hello` went out for that attachment (`greeted` is
 * the number of the attachment the last `hello` named). */
export function seatsFor(
    received: Received,
    frameOrigin: string,
    current: CurrentTable | null,
    greeted: number | null,
): Chair[] | null {
    if (current?.attachment !== greeted || !isFromFrame(received, frameOrigin)) return null;
    return isSeatsFor(received.data, current.table) ? received.data.seats : null;
}

/** The `placed` that tells the frame which keys have their video in the call, aimed at the frame's exact origin. */
export function placedMessage(table: string, keys: readonly string[], frameOrigin: string): Placed {
    return { message: { v: PROTOCOL_VERSION, type: PLACED, table, keys: [...keys] }, targetOrigin: frameOrigin };
}

function isState(data: unknown, table: string): data is { state: string } {
    if (!isPlainObject(data) || !hasExactly(data, STATE_KEYS)) return false;
    if (data.v !== PROTOCOL_VERSION || data.type !== STATE || data.table !== table) return false;
    const { state } = data;
    // The length in code units bounds the text before it is read: every unit takes a byte at least.
    if (typeof state !== "string" || state.length > STATE_MAX_BYTES || !state.isWellFormed()) return false;
    const bytes = new TextEncoder().encode(state).length;
    return bytes >= 1 && bytes <= STATE_MAX_BYTES;
}

/** The state a message tells, or null when it is to be ignored: it counts only from the frame's origin and window, as a
 * plain `state` for the table attached now, once a `hello` went out for that attachment, and only while this seat
 * drives. */
export function stateFor(
    received: Received,
    frameOrigin: string,
    current: CurrentTable | null,
    greeted: number | null,
    drives: boolean,
): string | null {
    if (!drives || current?.attachment !== greeted || !isFromFrame(received, frameOrigin)) return null;
    return isState(received.data, current.table) ? received.data.state : null;
}

/** The whole milliseconds a state is old once it has been held `heldMs` more, at most the age the server accepts. */
export function agedBy(ageMs: number, heldMs: number): number {
    return Math.min(AGE_MAX_MS, ageMs + Math.floor(heldMs));
}

/** The `state` that tells the frame the state of the seat that drives and how old it is, aimed at the frame's exact origin. */
export function stateMessage(table: string, state: string, ageMs: number, frameOrigin: string) {
    return { message: { v: PROTOCOL_VERSION, type: STATE, table, state, age_ms: ageMs }, targetOrigin: frameOrigin };
}

/** The `role` that tells the frame whether this seat drives it, aimed at the frame's exact origin. */
export function roleMessage(table: string, drives: boolean, frameOrigin: string) {
    return { message: { v: PROTOCOL_VERSION, type: ROLE, table, drives }, targetOrigin: frameOrigin };
}
