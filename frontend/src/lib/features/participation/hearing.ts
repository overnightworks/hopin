import { HopClose, type Capture, type CaptureEnd, type CaptureOptions } from "overnightworks-speech-browser";
import workletUrl from "overnightworks-speech-browser/capture-worklet.js?url&no-inline";
import { HEARING_CLOSE } from "./wire.ts";

const REOPENED_ENDS: ReadonlySet<HopClose> = new Set([HopClose.NORMAL, HopClose.OVER_CAP]);

/** The close codes whose end the server records as the seat's state (the route's `failure_of`, CALL-369 and CALL-370), which the page therefore never reports; the two lists change together. */
const SERVER_RECORDED_ENDS: ReadonlySet<number> = new Set([
    HEARING_CLOSE.BUSY,
    HEARING_CLOSE.SERVICE_FAILED,
    HEARING_CLOSE.TEXT_FRAME,
    HEARING_CLOSE.FRAME_TOO_LARGE,
    HEARING_CLOSE.NO_TOKEN,
]);

type StartCapture = (options: CaptureOptions) => Capture;

function isReopened(end: CaptureEnd): boolean {
    if (end.kind === "hop") return REOPENED_ENDS.has(end.close);
    return end.kind === "local" && end.failure === "context-stopped";
}

function isRecordedByServer(end: CaptureEnd): boolean {
    if (end.kind === "hop") return SERVER_RECORDED_ENDS.has(end.close);
    return end.kind === "socket" && SERVER_RECORDED_ENDS.has(end.code);
}

type Reaction = "reopen" | "reopen-spending-one" | "give-up" | "stay-closed";

/** What the page does about the end of its capture, which a hop that ended past its deadline never spends a reopening on. */
function reactionTo(end: CaptureEnd, mayReopen: boolean): Reaction {
    if (end.kind === "hop" && end.close === HopClose.PAST_DEADLINE) return "reopen";
    if (isReopened(end) && mayReopen) return "reopen-spending-one";
    return isRecordedByServer(end) ? "stay-closed" : "give-up";
}

/** Tells the server that the page gave up, and once a capture streams again that it did. */
function closedReporter(report: (closed: boolean) => void) {
    let closed = false;
    return {
        gaveUp() {
            closed = true;
            report(true);
        },
        watch(started: Capture["started"]) {
            void started.then((state) => {
                if (state !== "streaming" || !closed) return;
                closed = false;
                report(false);
            });
        },
    };
}

/** What the person's browser sends of their microphone: one capture of the stream into the seat's hop while the server's record has an agent hearing them and the core holds their microphone, and none otherwise. */
export interface HearingCapture {
    /** The number of agents the server's record has hearing the person. */
    setHearers(count: number): void;
    setStream(stream: MediaStream | null): void;
    /** The server says the service that was busy may be asked again: a capture that ended busy and left none running opens once, however often it is told. */
    serviceFreed(): void;
}

/** `hopUrl` is read when a capture starts and `startCapture` starts it; the stream's capture stops the moment either input ends. A hop that ends past its deadline is opened again at once; one that ends over the server's hold of sound or in order, and a capture whose audio context stopped after it streamed, are opened once more. Every other end leaves the capture closed until the next change of the switch or the stream, a busy end until the server frees the service. Each change of the number of agents that hear the person allows one more reopening, and opens a capture that an earlier end left closed while an agent still hears the person. `reportClosed(true)` says the page gave up, after an end the server records no state for, and `reportClosed(false)` that a capture streams again. */
export function createHearingCapture(
    hopUrl: () => string,
    startCapture: StartCapture,
    reportClosed: (closed: boolean) => void,
): HearingCapture {
    let hearers = 0;
    let stream: MediaStream | null = null;
    let running: Capture | null = null;
    let mayReopen = true;
    let endedBusy = false;
    const closure = closedReporter(reportClosed);

    function stop() {
        running?.stop();
        running = null;
    }

    function start(microphone: MediaStream) {
        const capture = startCapture({ stream: microphone, hopUrl: hopUrl(), workletUrl });
        running = capture;
        endedBusy = false;
        closure.watch(capture.started);
        void capture.ended.then((end) => {
            if (running !== capture) return;
            running = null;
            endedBusy = end.kind === "hop" && end.close === HopClose.BUSY;
            const reaction = reactionTo(end, mayReopen);
            if (reaction === "give-up") closure.gaveUp();
            if (reaction === "reopen-spending-one") mayReopen = false;
            if (reaction === "reopen" || reaction === "reopen-spending-one") reconcile();
        });
    }

    function reconcile() {
        stop();
        if (hearers > 0 && stream !== null) start(stream);
    }

    return {
        setHearers(count) {
            if (count === hearers) return;
            const wasHeard = hearers > 0;
            hearers = count;
            mayReopen = true;
            if (wasHeard !== hearers > 0 || running === null) reconcile();
        },
        serviceFreed() {
            if (!endedBusy || running !== null) return;
            endedBusy = false;
            reconcile();
        },
        setStream(value) {
            if (value === stream) return;
            stream = value;
            mayReopen = true;
            reconcile();
        },
    };
}
