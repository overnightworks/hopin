// Generated from the Python wire owners by scripts/generate_wire.py. Do not edit.

export enum PARTICIPATION_SIGNAL {
    AGENT_JOINED = "agent_joined",
    AGENT_LEFT = "agent_left",
    AGENT_REMOVE = "agent_remove",
    AGENT_REFUSED = "agent_refused",
    AGENT_OFFERS = "agent_offers",
    AGENT_ADD = "agent_add",
    AGENT_LINE = "agent_line",
    LINE_FOR_AGENTS = "line_for_agents",
    AGENT_HEARING = "agent_hearing",
    HEARD_SEATS = "heard_seats",
    AGENT_VOICE = "agent_voice",
    AGENT_STOP = "agent_stop",
    AGENT_HELD = "agent_held",
    AGENT_CONTINUED = "agent_continued",
    AGENT_GESTURE = "agent_gesture",
    AGENT_FRAMING = "agent_framing",
    AGENT_THINKING = "agent_thinking",
    AGENT_TURN_STATE = "agent_turn_state",
    AGENT_SEEING = "agent_seeing",
    AGENT_LOOK_REQUEST = "agent_look_request",
    AGENT_LOOK_PART = "agent_look_part",
    AGENT_LOOK_NONE = "agent_look_none",
    AGENT_LOOKED = "agent_looked",
    AGENT_FIGURE_ENDED = "agent_figure_ended",
    AGENT_VIDEO = "agent_video",
    AGENT_VIDEO_ENDED = "agent_video_ended",
    AGENT_VIDEO_SHOWN = "agent_video_shown",
    AGENT_VIDEO_HIDDEN = "agent_video_hidden",
    AGENT_HOLD_PLAYED = "agent_hold_played",
    HEARING_CAPTURE = "hearing_capture",
}

export enum CONTROL_REFUSAL {
    NOT_ALLOWED = "not-allowed",
    OWNER_ABSENT = "owner-absent",
    PLACE_FULL = "place-full",
    AGENT_UNAVAILABLE = "agent-unavailable",
    NOT_EVERYONE_AGREED = "not-everyone-agreed",
    TRY_AGAIN = "try-again",
}

export enum CONTROL_OUTCOME {
    NO_ANSWER = "no-answer",
    BUSY = "busy",
    OWNER_ABSENT = "owner-absent",
    NOT_EVERYONE_AGREED = "not-everyone-agreed",
}

export enum CONTROL_ROW_STATE {
    AVAILABLE = "available",
    INVITING = "inviting",
    HERE = "here",
    ENDED = "ended",
}

export enum HEARING_CLOSE {
    NO_SEAT = 4404,
    SEAT_AWAY = 4409,
    NOBODY_HEARS = 4403,
    NO_TOKEN = 4503,
    NORMAL = 1000,
    TEXT_FRAME = 4400,
    FRAME_TOO_LARGE = 4413,
    OVER_CAP = 4507,
    BUSY = 4429,
    PAST_DEADLINE = 4504,
    SERVICE_FAILED = 4502,
}

export enum HEARING_FAILURE {
    BUSY = "busy",
    FAILED = "failed",
    NO_ACCESS = "no_access",
}

export enum FIGURE_GESTURE {
    WAVE = "wave",
}

export enum FIGURE_FRAMING {
    FACE = "face",
    SHOULDERS = "shoulders",
    UPPER_BODY = "upperBody",
    FULL_BODY = "fullBody",
}

export enum FIGURE_MOOD {
    HAPPY = "happy",
    ANGRY = "angry",
    SAD = "sad",
    RELAXED = "relaxed",
    SURPRISED = "surprised",
}

export enum TURN_OUTCOME {
    NOT_ENABLED = "not_enabled",
    BUSY = "busy",
    BUDGET_SPENT = "budget_spent",
    UNAVAILABLE = "unavailable",
}

export enum FIGURE_END {
    UNSUPPORTED = "unsupported",
    REFUSED = "refused",
    LOST = "lost",
    SLOW = "slow",
    UNLOADED = "unloaded",
}

export enum VIDEO_END {
    UNLOADED = "unloaded",
    CLOSED = "closed",
}

export enum HOLD_OUTCOME {
    HELD = "held",
    HELD_AFTER_END = "held_after_end",
    OVERTAKEN = "overtaken",
}

export interface SpokenSound {
    ipa: string;
    start: number;
    end: number;
}

export interface HeardSeat {
    seat: string;
    agent_ids: string[];
    not_hearing: HEARING_FAILURE | null;
}

export interface Offer {
    agent_key: string;
    name: string;
    state: CONTROL_ROW_STATE;
    outcome: CONTROL_OUTCOME | null;
    calls_again: boolean;
}

export interface HereRow {
    agent_key: string;
    agent_id: string;
}

export type AgentJoinedFrame = {
    type: PARTICIPATION_SIGNAL.AGENT_JOINED;
    agent_id: string;
    name: string;
    sponsor: string;
    figure?: string;
    gestures?: Record<string, string>;
    room?: string;
    framing?: FIGURE_FRAMING;
    keep_days?: number;
    video?: string;
};

export type AgentVideoFrame = {
    type: PARTICIPATION_SIGNAL.AGENT_VIDEO;
    agent_id: string;
    video: string | null;
};

export type AgentLeftFrame = {
    type: PARTICIPATION_SIGNAL.AGENT_LEFT;
    agent_id: string;
};

export type AgentHearingFrame = {
    type: PARTICIPATION_SIGNAL.AGENT_HEARING;
    agent_id: string;
    on: boolean;
};

export type HeardSeatsFrame = {
    type: PARTICIPATION_SIGNAL.HEARD_SEATS;
    seats: HeardSeat[];
};

export type AgentSeeingFrame = {
    type: PARTICIPATION_SIGNAL.AGENT_SEEING;
    agent_id: string;
    on: boolean;
};

export type AgentLookRequestFrame = {
    type: PARTICIPATION_SIGNAL.AGENT_LOOK_REQUEST;
    request_id: string;
};

export type AgentLookedFrame = {
    type: PARTICIPATION_SIGNAL.AGENT_LOOKED;
    agent_id: string;
};

export type AgentVoiceFrame = {
    type: PARTICIPATION_SIGNAL.AGENT_VOICE;
    agent_id: string;
    voice_id: string;
    mood?: FIGURE_MOOD;
};

export type AgentStopFrame = {
    type: PARTICIPATION_SIGNAL.AGENT_STOP;
    agent_id: string;
};

export type AgentHeldFrame = {
    type: PARTICIPATION_SIGNAL.AGENT_HELD;
    agent_id: string;
    hold_id: string;
    plays_out: boolean;
    word_ends_ms: number[];
    voice_id?: string;
};

export type AgentContinuedFrame = {
    type: PARTICIPATION_SIGNAL.AGENT_CONTINUED;
    agent_id: string;
};

export type AgentGestureFrame = {
    type: PARTICIPATION_SIGNAL.AGENT_GESTURE;
    agent_id: string;
    gesture: FIGURE_GESTURE;
};

export type AgentFramingFrame = {
    type: PARTICIPATION_SIGNAL.AGENT_FRAMING;
    agent_id: string;
    framing: FIGURE_FRAMING;
};

export type AgentThinkingFrame = {
    type: PARTICIPATION_SIGNAL.AGENT_THINKING;
    agent_id: string;
    on: boolean;
};

export type AgentTurnStateFrame = {
    type: PARTICIPATION_SIGNAL.AGENT_TURN_STATE;
    agent_id: string;
    outcome: TURN_OUTCOME | null;
};

export type AgentOffersFrame = {
    type: PARTICIPATION_SIGNAL.AGENT_OFFERS;
    shown: boolean;
    full: boolean;
    offers: Offer[];
    here: HereRow[];
};

export type AgentLineFrame = {
    type: PARTICIPATION_SIGNAL.AGENT_LINE;
    agent_id: string;
    name: string;
    text: string;
};

export type AgentRefusedFrame = {
    type: PARTICIPATION_SIGNAL.AGENT_REFUSED;
    reason: CONTROL_REFUSAL;
};

export type ParticipationFrameByType = {
    [PARTICIPATION_SIGNAL.AGENT_JOINED]: AgentJoinedFrame;
    [PARTICIPATION_SIGNAL.AGENT_VIDEO]: AgentVideoFrame;
    [PARTICIPATION_SIGNAL.AGENT_LEFT]: AgentLeftFrame;
    [PARTICIPATION_SIGNAL.AGENT_HEARING]: AgentHearingFrame;
    [PARTICIPATION_SIGNAL.HEARD_SEATS]: HeardSeatsFrame;
    [PARTICIPATION_SIGNAL.AGENT_SEEING]: AgentSeeingFrame;
    [PARTICIPATION_SIGNAL.AGENT_LOOK_REQUEST]: AgentLookRequestFrame;
    [PARTICIPATION_SIGNAL.AGENT_LOOKED]: AgentLookedFrame;
    [PARTICIPATION_SIGNAL.AGENT_VOICE]: AgentVoiceFrame;
    [PARTICIPATION_SIGNAL.AGENT_STOP]: AgentStopFrame;
    [PARTICIPATION_SIGNAL.AGENT_HELD]: AgentHeldFrame;
    [PARTICIPATION_SIGNAL.AGENT_CONTINUED]: AgentContinuedFrame;
    [PARTICIPATION_SIGNAL.AGENT_GESTURE]: AgentGestureFrame;
    [PARTICIPATION_SIGNAL.AGENT_FRAMING]: AgentFramingFrame;
    [PARTICIPATION_SIGNAL.AGENT_THINKING]: AgentThinkingFrame;
    [PARTICIPATION_SIGNAL.AGENT_TURN_STATE]: AgentTurnStateFrame;
    [PARTICIPATION_SIGNAL.AGENT_OFFERS]: AgentOffersFrame;
    [PARTICIPATION_SIGNAL.AGENT_LINE]: AgentLineFrame;
    [PARTICIPATION_SIGNAL.AGENT_REFUSED]: AgentRefusedFrame;
};

export const HEARING_PATH = "/ws/hearing";
export const VOICE_PATH = "/api/game/voice";
export const HEARING_CAPTURE_PARAMETER = "capture";
export const VOICE_SOUNDS_SEGMENT = "sounds";
export const LOOK_MAX_PIXELS = 1280;
export const LOOK_ANSWER_SECONDS = 10;
export const LOOK_MAX_BYTES = 524288;
export const LOOK_PART_CHARACTERS = 32768;
