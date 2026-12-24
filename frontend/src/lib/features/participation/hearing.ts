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

/** The close code of a hop refused because the seat was away, as the number a socket's end carries. */
const REFUSED_AS_AWAY: number = HEARING_CLOSE.SEAT_AWAY;

/** The WebSocket protocol's close code for a connection that dropped without a close frame. */
const DROPPED_SOCKET = 1006;

type StartCapture = (options: CaptureOptions) => Capture;

/** A dropped socket is reopened only when the session turned live since the capture started: the drop's close reached the page late. */
function isReopened(end: CaptureEnd, turnedLive: boolean): boolean {
    if (end.kind === "hop") return REOPENED_ENDS.has(end.close);
    if (end.kind === "socket") return turnedLive && end.code === DROPPED_SOCKET;
    return end.failure === "context-stopped";
}

function isRecordedByServer(end: CaptureEnd): boolean {
    if (end.kind === "hop") return SERVER_RECORDED_ENDS.has(end.close);
    return end.kind === "socket" && SERVER_RECORDED_ENDS.has(end.code);
}

type Reaction = "reopen" | "reopen-spending-one" | "give-up" | "stay-closed";

/** What the page does about the end of its capture, which a hop that ended past its deadline never spends a reopening on. A hop refused because the seat was away waits for the session, unless the session turned live since the capture started. */
function reactionTo(end: CaptureEnd, mayReopen: boolean, turnedLive: boolean): Reaction {
    if (end.kind === "socket" && end.code === REFUSED_AS_AWAY) return turnedLive ? "reopen" : "stay-closed";
    if (end.kind === "hop" && end.close === HopClose.PAST_DEADLINE) return "reopen";
    if (isReopened(end, turnedLive) && mayReopen) return "reopen-spending-one";
    return isRecordedByServer(end) ? "stay-closed" : "give-up";
}

/** What lets an ended capture open again: one reopening, which a change of who hears the person or of the stream and each turn of the session to live allow anew, and, after a busy end, the server's word that the service is free. */
function createReopening() {
    let mayReopen = true;
    let turnedLive = false; // the session turned live since the capture last started
    let endedBusy = false;
    return {
        allowOne() {
            mayReopen = true;
        },
        sessionLive() {
            mayReopen = true;
            turnedLive = true;
        },
        captureStarted() {
            turnedLive = false;
            endedBusy = false;
        },
        /** What the page does about this end, which spends the reopening where the reaction takes it. */
        reactionAfter(end: CaptureEnd): Reaction {
            endedBusy = end.kind === "hop" && end.close === HopClose.BUSY;
            const reaction = reactionTo(end, mayReopen, turnedLive);
            if (reaction === "reopen-spending-one") mayReopen = false;
            return reaction;
        },
        waitsForService: () => endedBusy,
        /** Whether an ended capture waited for the service; it no longer does. */
        takeServiceWait() {
            const waited = endedBusy;
            endedBusy = false;
            return waited;
        },
    };
}

/** What the page tells the server of one of its captures, by its number: that it gave up on it, or takes that back. */
type ReportClosed = (closed: boolean, capture: number) => void;

/** Tells the server that the page gave up, and takes it back once a capture streams again or there is nothing left to capture. */
function closedReporter(report: ReportClosed) {
    let closed: number | null = null; // the capture the server holds as given up
    function takeBack() {
        if (closed === null) return;
        report(false, closed);
        closed = null;
    }
    return {
        takeBack,
        gaveUp(capture: number) {
            closed = capture;
            report(true, capture);
        },
        /** The seat the report spoke of is gone, so nothing is taken back. */
        forget() {
            closed = null;
        },
        watch(started: Capture["started"]) {
            void started.then((state) => {
                if (state === "streaming") takeBack();
            });
        },
    };
}

/** The one capture that runs, each started under the next number, which `hopUrl` gets; `ended` hears of an end only while that capture still runs. */
function createCaptureRun(hopUrl: (capture: number) => string, startCapture: StartCapture) {
    let captures = 0;
    let running: Capture | null = null;
    return {
        isRunning: () => running !== null,
        stop() {
            running?.stop();
            running = null;
        },
        start(microphone: MediaStream, ended: (end: CaptureEnd, number: number) => void): Capture["started"] {
            captures += 1;
            const number = captures;
            const capture = startCapture({ stream: microphone, hopUrl: hopUrl(number), workletUrl });
            running = capture;
            void capture.ended.then((end) => {
                if (running !== capture) return;
                running = null;
                ended(end, number);
            });
            return capture.started;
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
    /** The session turned live: allows one more reopening, and opens a capture that an earlier end left closed, except one that ended busy. */
    sessionLive(): void;
    /** The seat is gone, and with it who hears it: stops the capture and tells the server nothing. */
    seatLost(): void;
}

/** Each capture has a number, which `hopUrl` gets when it starts and `startCapture` starts it; the stream's capture stops the moment either input ends. A hop that ends past its deadline is opened again at once; one that ends over the server's hold of sound or in order, and a capture whose audio context stopped after it streamed, are opened once more. Every other end leaves the capture closed until the next change of the switch or the stream, a busy end until the server frees the service. Each change of the number of agents that hear the person allows one more reopening, and opens a capture that an earlier end left closed while an agent still hears the person. Each time the session turns live allows one more reopening too, and opens a capture that any end but a busy one left closed; a running one is left alone. A hop refused because the seat is away is neither reported nor spends a reopening: it waits for the session, and opens again at once if the session turned live while it ran. A socket that dropped with the network is opened once more too if the session turned live while it ran. `reportClosed(true, capture)` says the page gave up on that capture, after any other end the server records no state for, and `reportClosed(false, capture)` takes that back once a capture streams again or nothing is left to capture, a muted microphone being no failure. */
export function createHearingCapture(
    hopUrl: (capture: number) => string,
    startCapture: StartCapture,
    reportClosed: ReportClosed,
): HearingCapture {
    let hearers = 0;
    let stream: MediaStream | null = null;
    const run = createCaptureRun(hopUrl, startCapture);
    const reopening = createReopening();
    const closure = closedReporter(reportClosed);

    function start(microphone: MediaStream) {
        reopening.captureStarted();
        const started = run.start(microphone, (end, number) => {
            const reaction = reopening.reactionAfter(end);
            if (reaction === "give-up") closure.gaveUp(number);
            if (reaction === "reopen" || reaction === "reopen-spending-one") reconcile();
        });
        closure.watch(started);
    }

    function reconcile() {
        run.stop();
        if (hearers > 0 && stream !== null) start(stream);
        else closure.takeBack();
    }

    return {
        setHearers(count) {
            if (count === hearers) return;
            const wasHeard = hearers > 0;
            hearers = count;
            reopening.allowOne();
            if (wasHeard !== hearers > 0 || !run.isRunning()) reconcile();
        },
        sessionLive() {
            reopening.sessionLive();
            if (!run.isRunning() && !reopening.waitsForService()) reconcile();
        },
        seatLost() {
            closure.forget();
            hearers = 0;
            run.stop();
        },
        serviceFreed() {
            if (!run.isRunning() && reopening.takeServiceWait()) reconcile();
        },
        setStream(value) {
            if (value === stream) return;
            stream = value;
            reopening.allowOne();
            reconcile();
        },
    };
}
