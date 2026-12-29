// The call's one WebSocket: its connection, reconnect and resume.

import { type LoggedMessage, type OutgoingMessage, type SentFrame, SentLog } from "#lib/call/replay.ts";
import { state } from "#lib/call/state.ts";
import { getRoomIdFromUrl } from "#lib/ui/navigation.ts";
import { setStatus } from "#lib/ui/status.svelte.ts";
import {
    ERROR_REASON,
    type ExistingParticipantsFrame,
    type ResumedFrame,
    type RoomCreatedFrame,
    SESSION_ENDED_CLOSE_CODE,
    SIGNAL_TYPE,
    type SequencedFrame,
    type ServerFrame,
    type ServerFrameByType,
    WEBSOCKET_PATH,
} from "#lib/wire.ts";
import { words } from "#lib/words.ts";

// Method syntax keeps parameters bivariant, so a handler typed for one frame shape registers without a cast.
type Handler = { handle(data: ServerFrame): void }["handle"];

interface Seat {
    participantId: string | undefined;
    token: string | undefined;
}

const NORMAL_CLOSURE_CODE = 1000;
export const RECONNECT_DELAYS_MS = [1000, 2000, 4000, 8000, 8000, 6000];

const handlersByType = new Map<string, Handler[]>();
let socket: WebSocket | null = null;
let socketIsLive = false;
let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
let seat: Seat | null = null;
let sentLog = new SentLog();
let lastDispatchedSeq = 0;
const unregistered = () => {};
let sessionLost = unregistered;
let sessionDown = unregistered;
let sessionLive: (replayed: readonly SentFrame[]) => void = unregistered;
let sessionEnded = unregistered;
let connectionLost = unregistered;

function addHandler(type: string, handler: Handler) {
    handlersByType.set(type, [...(handlersByType.get(type) ?? []), handler]);
}

export function on<Type extends keyof ServerFrameByType>(
    type: Type,
    handler: (frame: ServerFrameByType[Type]) => void,
) {
    addHandler(type, handler);
}

// The server the page trusts sends the frames a feature registers for, so the handler's frame type is taken on trust.
export function onFeatureFrame(type: string, handler: (frame: never) => void) {
    addHandler(type, handler);
}

export function onSessionLost(callback: () => void) {
    sessionLost = callback;
}

/** The callback runs each time the socket turns live and its unacknowledged frames are written, after the join or the resume's fallback join it sends: it is told the frames written again. */
export function onSessionLive(callback: (replayed: readonly SentFrame[]) => void) {
    sessionLive = callback;
}

/** The callback runs each time the socket stops being live while the call goes on or is given up. */
export function onSessionDown(callback: () => void) {
    sessionDown = callback;
}

export function onSessionEnded(callback: () => void) {
    sessionEnded = callback;
}

/** The callback runs when a person in a call is given up for good: no socket follows, and the session is already lost. */
export function onConnectionLost(callback: () => void) {
    connectionLost = callback;
}

export function send(message: OutgoingMessage) {
    sendFeatureFrame(message);
}

/** A `transient` frame is sent once and nothing keeps it: a resume does not replay it and a frame sent before the session is live is dropped, so a payload that must not outlast its use leaves the page with the write. */
export function sendFeatureFrame(message: LoggedMessage, { transient = false } = {}) {
    const open = openSocket();
    const frame = transient ? sentLog.transient(message) : sentLog.append(message);
    if (socketIsLive) open.send(JSON.stringify(frame));
}

function openSocket(): WebSocket {
    if (socket === null) {
        throw new Error("No signaling session: connect() before send()");
    }
    return socket;
}

export function isConnected() {
    return socket !== null;
}

/** Whether a frame sent now goes out at once; while it is not, a logged frame waits for the next resume. */
export function isLive() {
    return socketIsLive;
}

function dispatch(data: ServerFrame) {
    for (const handler of handlersByType.get(data.type) ?? []) {
        handler(data);
    }
}

function joinMessage(): OutgoingMessage {
    const message: OutgoingMessage = { type: SIGNAL_TYPE.JOIN };
    const urlRoomId = getRoomIdFromUrl();
    if (urlRoomId) {
        message.room_id = urlRoomId;
    } else if (state.roomId) {
        message.room_id = state.roomId;
    }
    return message;
}

function resumeMessage(heldSeat: Seat): OutgoingMessage {
    return {
        type: SIGNAL_TYPE.RESUME,
        participant_id: heldSeat.participantId,
        token: heldSeat.token,
        last_seq: lastDispatchedSeq,
        sent_floor: sentLog.floor,
    };
}

function writeFirstFrame(current: WebSocket, message: OutgoingMessage | SentFrame) {
    current.send(JSON.stringify(message));
}

function startWriting(current: WebSocket): SentFrame[] {
    socketIsLive = true;
    const replayed = sentLog.unacknowledged();
    for (const frame of replayed) {
        writeFirstFrame(current, frame);
    }
    return replayed;
}

function forgetSeat() {
    seat = null;
    sentLog = new SentLog();
    lastDispatchedSeq = 0;
}

function handleOpen(current: WebSocket) {
    setStatus(words["call.statusJoining"], "connecting");
    if (seat) {
        writeFirstFrame(current, resumeMessage(seat));
    } else {
        writeFirstFrame(current, joinMessage());
        sessionLive(startWriting(current));
    }
}

function handleResumed(current: WebSocket, heldSeat: Seat, data: ResumedFrame) {
    heldSeat.token = data.resume_token;
    sentLog.acknowledge(data.last_seq);
    sessionLive(startWriting(current));
    state.reconnectAttempt = 0;
    setStatus(words["call.statusInCall"], "connected");
}

function fallBackToJoin(current: WebSocket) {
    forgetSeat();
    sessionLost();
    const replayed = startWriting(current);
    send(joinMessage());
    sessionLive(replayed);
}

function keepSeat(data: RoomCreatedFrame | ExistingParticipantsFrame) {
    seat = { participantId: data.participant_id, token: data.resume_token };
}

function isAlreadyDispatched(data: SequencedFrame) {
    if (data.seq === undefined) return false;
    if (data.seq <= lastDispatchedSeq) return true;
    lastDispatchedSeq = data.seq;
    return false;
}

function handleMessage(current: WebSocket, event: MessageEvent<string>) {
    const data = JSON.parse(event.data) as SequencedFrame;
    if (data.type === SIGNAL_TYPE.RESUMED) {
        handleResumed(current, seat as Seat, data);
    } else if (data.type === SIGNAL_TYPE.ERROR && data.reason === ERROR_REASON.RESUME_REFUSED) {
        fallBackToJoin(current);
    } else if (!isAlreadyDispatched(data)) {
        if ("resume_token" in data) keepSeat(data);
        dispatch(data);
    }
}

function endSession() {
    socket = null;
    socketIsLive = false;
    forgetSeat();
}

function scheduleReconnect(delay: number) {
    state.reconnectAttempt++;
    setStatus(words["call.statusReconnecting"](delay / 1000), "connecting");
    reconnectTimer = setTimeout(connect, delay);
}

function handleClose(event: CloseEvent) {
    socketIsLive = false;
    if (state.intentionalLeave) return;
    sessionDown();
    if (event.code === SESSION_ENDED_CLOSE_CODE) {
        endSession();
        sessionEnded();
        return;
    }
    const delay = RECONNECT_DELAYS_MS[state.reconnectAttempt];
    if (seat !== null && delay !== undefined) {
        scheduleReconnect(delay);
        return;
    }
    endSession();
    sessionLost();
    if (state.inCall) {
        connectionLost();
    } else {
        setStatus(words["call.statusDisconnected"], "disconnected");
    }
}

export function connect() {
    const scheme = location.protocol.replace("http", "ws");
    const current = new WebSocket(`${scheme}//${location.host}${WEBSOCKET_PATH}`);
    socket = current;

    const ifCurrent =
        <Incoming>(handler: (event: Incoming) => void) =>
        (event: Incoming) => {
            if (current === socket) handler(event);
        };
    current.onopen = ifCurrent(() => {
        handleOpen(current);
    });
    current.onmessage = ifCurrent((event: MessageEvent<string>) => {
        handleMessage(current, event);
    });
    current.onclose = ifCurrent(handleClose);
    current.onerror = ifCurrent(() => {
        setStatus(words["call.statusConnectionError"], "error");
    });
}

export function disconnect() {
    if (reconnectTimer) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
    }
    socket?.close(NORMAL_CLOSURE_CODE);
    endSession();
}
