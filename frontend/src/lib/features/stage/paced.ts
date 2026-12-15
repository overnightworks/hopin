/** How often the page lets a state go on: at most one in this many milliseconds, the newest first. */
export const STATE_PACE_MS = 100;

interface Boxed<Value> {
    value: Value;
}

/** Holds the newest value and emits it at most once in `intervalMs`, so that a burst arrives as fewer values ending with
 * the last, and a value is emitted again on demand. It knows no age: the emitter reads the clock when it runs. */
export class Paced<Value> {
    readonly #emit: (value: Value) => void;
    readonly #intervalMs: number;
    #newest: Boxed<Value> | null = null;
    #waiting: Boxed<Value> | null = null;
    #cooling: ReturnType<typeof setTimeout> | null = null;

    constructor(emit: (value: Value) => void, intervalMs: number) {
        this.#emit = emit;
        this.#intervalMs = intervalMs;
    }

    /** Take a value that replaces the one that waits and goes on at once or when the interval since the last is over. */
    offer(value: Value) {
        this.#newest = { value };
        this.#send(this.#newest);
    }

    /** Emit the newest value once more, as soon as the interval allows; nothing before one was offered. */
    again() {
        if (this.#newest !== null) this.#send(this.#newest);
    }

    /** Forget the newest value and what waits. */
    clear() {
        this.#newest = null;
        this.#waiting = null;
        if (this.#cooling !== null) clearTimeout(this.#cooling);
        this.#cooling = null;
    }

    #send(boxed: Boxed<Value>) {
        if (this.#cooling !== null) {
            this.#waiting = boxed;
            return;
        }
        this.#waiting = null;
        this.#cooling = setTimeout(() => {
            this.#cooling = null;
            if (this.#waiting !== null) this.#send(this.#waiting);
        }, this.#intervalMs);
        this.#emit(boxed.value);
    }
}
