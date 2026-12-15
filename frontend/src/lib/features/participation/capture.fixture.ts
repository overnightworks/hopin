import type { Capture, CaptureEnd, CaptureOptions } from "overnightworks-speech-browser";

/** A capture that the test ends by hand: `stopped` once the feature stopped it, `over` once it ended by itself. */
export interface FakeCapture {
    readonly options: CaptureOptions;
    stopped: boolean;
    over: boolean;
    /** Streams the capture: its `started` resolves `"streaming"`, as it did at once unless the test holds it. */
    stream(): Promise<void>;
    end(cause: CaptureEnd): Promise<void>;
}

/** The captures a feature started, in order, and the `startCapture` that starts them; `holdsStart` leaves each one's
 * `started` open until the test streams or ends it. */
export function fakeCaptures({ holdsStart = false } = {}) {
    const started: FakeCapture[] = [];
    const startCapture = (options: CaptureOptions): Capture => {
        const ended = Promise.withResolvers<CaptureEnd>();
        const streamed = Promise.withResolvers<"streaming" | "ended">();
        const fake: FakeCapture = {
            options,
            stopped: false,
            over: false,
            stream: async () => {
                streamed.resolve("streaming");
                await Promise.resolve();
            },
            end: async (cause) => {
                fake.over = true;
                streamed.resolve("ended");
                ended.resolve(cause);
                // The feature reads the end one promise turn after it resolves.
                await Promise.resolve();
                await Promise.resolve();
            },
        };
        started.push(fake);
        if (!holdsStart) streamed.resolve("streaming");
        return {
            started: streamed.promise,
            ended: ended.promise,
            stop: () => {
                fake.stopped = true;
            },
            send: () => false,
        };
    };
    return {
        started,
        startCapture,
        live: () => started.filter((capture) => !capture.stopped && !capture.over),
        clear: () => {
            started.length = 0;
        },
    };
}
