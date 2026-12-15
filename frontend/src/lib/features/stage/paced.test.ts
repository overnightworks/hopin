import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Paced } from "./paced.ts";

const INTERVAL = 100;

beforeEach(() => {
    vi.useFakeTimers();
});

afterEach(() => {
    vi.useRealTimers();
});

function pacedValues() {
    const emitted: string[] = [];
    const paced = new Paced<string>((value) => void emitted.push(value), INTERVAL);
    return { paced, emitted };
}

describe("ST-31, ST-43: a value that goes on at a pace", () => {
    it("is emitted at once when nothing was emitted within the interval", () => {
        const { paced, emitted } = pacedValues();

        paced.offer("first");

        expect(emitted).toEqual(["first"]);
    });

    it("lets a burst arrive as fewer values ending with the last", () => {
        const { paced, emitted } = pacedValues();

        for (const value of ["a", "b", "c", "d"]) {
            paced.offer(value);
            vi.advanceTimersByTime(10);
        }
        vi.advanceTimersByTime(INTERVAL);

        expect(emitted).toEqual(["a", "d"]);
    });

    it("emits at most one value in each interval, so a steady stream goes on at the interval", () => {
        const { paced, emitted } = pacedValues();

        for (let step = 0; step < 30; step += 1) {
            paced.offer(String(step));
            vi.advanceTimersByTime(10);
        }
        vi.advanceTimersByTime(INTERVAL);

        expect(emitted).toEqual(["0", "9", "19", "29"]);
    });

    it("is emitted at once again once the interval has passed without a value waiting", () => {
        const { paced, emitted } = pacedValues();
        paced.offer("a");

        vi.advanceTimersByTime(INTERVAL);
        paced.offer("b");

        expect(emitted).toEqual(["a", "b"]);
    });

    it("emits the newest value again on demand, at once or when the interval allows", () => {
        const { paced, emitted } = pacedValues();
        paced.offer("a");
        vi.advanceTimersByTime(INTERVAL);

        paced.again();
        paced.again();
        vi.advanceTimersByTime(INTERVAL);

        expect(emitted).toEqual(["a", "a", "a"]);
    });

    it("emits nothing again before a value was offered", () => {
        const { paced, emitted } = pacedValues();

        paced.again();
        vi.advanceTimersByTime(INTERVAL);

        expect(emitted).toEqual([]);
    });

    it("forgets the value and what waits when cleared", () => {
        const { paced, emitted } = pacedValues();
        paced.offer("a");
        paced.offer("b");

        paced.clear();
        vi.advanceTimersByTime(INTERVAL * 2);
        paced.again();
        paced.offer("c");

        expect(emitted).toEqual(["a", "c"]);
    });
});
