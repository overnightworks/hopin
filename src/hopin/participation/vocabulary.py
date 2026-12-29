from dataclasses import dataclass
from enum import IntEnum, StrEnum, auto
from typing import ClassVar, Final, Literal

from agents.calling import ControlOutcome, ControlRefusal, ControlRowState, InviteRefusal, control_refusal

from hopin.signaling.frames import members_by_name

FEATURE_NAME = "participation"
# The page installs this browser module beside the feature's own when agents may show figures.
FIGURE_MODULE = "figure"
AGENT_NAME_MAX_CHARACTERS = 32
SENTENCES_WAITING_PER_AGENT = 10
# How long a hold that stops a playing sentence waits for the seats to report that their sound stopped.
HOLD_REPORT_BOUND_SECONDS = 1
# A hold lets the playing sentence play to its end when less than this much of it remains.
HOLD_STOP_BOUND_SECONDS = 1
# How often the speech service is asked whether a voice is back while a window states its voice unavailable.
VOICE_RECOVERY_SECONDS = 5
# The speak line's reason when the voice has nothing to ask a speech service with.
NO_VOICE_REASON = "no_voice"
AGENT_ID_BYTES = 16
FIGURE_FETCH_SECONDS = 30
FIGURE_FETCH_WORKERS = 2
FIGURE_REDIRECTS = 1
# A look: one JPEG of the sponsor's camera, which the sponsor's browser sends back in parts of the signaling frame's
# size. The decoded picture is bounded so that, as base64, it stays within the connector's tool-result cap.
LOOK_MAX_PIXELS = 1280
LOOK_MAX_BYTES = 512 * 1024
LOOK_PART_CHARACTERS = 32 * 1024
LOOK_MAX_PARTS = 24
LOOK_ANSWER_SECONDS = 10
LOOKS_PER_WINDOW = 6
LOOK_WINDOW_SECONDS = 60
# The longest a figure shows the thinking its agent stated, so a runner that died leaves no agent thinking for ever.
THINKING_MAX_SECONDS = 120
# The hearing socket of a seat is this path and the seat's id.
HEARING_PATH = "/ws/hearing"
# The query parameter by which a hearing socket's address names the capture of the page that opens it.
HEARING_CAPTURE_PARAMETER = "capture"
# A seat posts its offer for an agent's face at this path, the agent's id and its own, and ends the viewer at that path
# and the viewer's id.
VIDEO_VIEWER_PATH = "/api/participation/video"
# A voice is fetched at this path and the voice's id; the game's lines and an agent's sentences are served alike.
VOICE_PATH = "/api/game/voice"
VOICE_SOUNDS_SEGMENT = "sounds"


class ParticipationSignal(StrEnum):
    AGENT_JOINED = "agent_joined"
    AGENT_LEFT = "agent_left"
    AGENT_REMOVE = "agent_remove"
    AGENT_REFUSED = "agent_refused"
    AGENT_OFFERS = "agent_offers"
    AGENT_ADD = "agent_add"
    AGENT_LINE = "agent_line"
    LINE_FOR_AGENTS = "line_for_agents"
    AGENT_HEARING = "agent_hearing"
    HEARD_SEATS = "heard_seats"
    AGENT_VOICE = "agent_voice"
    AGENT_STOP = "agent_stop"
    AGENT_HELD = "agent_held"
    AGENT_CONTINUED = "agent_continued"
    AGENT_GESTURE = "agent_gesture"
    AGENT_FRAMING = "agent_framing"
    AGENT_THINKING = "agent_thinking"
    AGENT_TURN_STATE = "agent_turn_state"
    AGENT_SEEING = "agent_seeing"
    AGENT_LOOK_REQUEST = "agent_look_request"
    AGENT_LOOK_PART = "agent_look_part"
    AGENT_LOOK_NONE = "agent_look_none"
    AGENT_LOOKED = "agent_looked"
    AGENT_FIGURE_ENDED = "agent_figure_ended"
    AGENT_VIDEO = "agent_video"
    AGENT_VIDEO_ENDED = "agent_video_ended"
    AGENT_VIDEO_SHOWN = "agent_video_shown"
    AGENT_VIDEO_HIDDEN = "agent_video_hidden"
    AGENT_HOLD_PLAYED = "agent_hold_played"
    HEARING_CAPTURE = "hearing_capture"


class AgentRefusal(StrEnum):
    """Why a dial-in, an add, an accept, a leave, a removal, a line or a switch is refused; the tools answer with
    it and a seat is told it."""

    BAD_NAME = "bad_name"
    NO_SEAT = "no_seat"
    TWO_SEATS = "two_seats"
    BUSY = "busy"
    SPONSOR_AWAY = "sponsor_away"
    GONE = "gone"
    NOT_ALLOWED_TO_SEND_AWAY = "not_allowed_to_send_away"
    SEND_AWAY_UNAVAILABLE = "send_away_unavailable"
    NOT_SPONSOR = "not_sponsor"
    INVITATION_ONLY = "invitation_only"
    OWN_ACCOUNT_ONLY = "own_account_only"
    STALE_INVITATION = "stale_invitation"
    UNAVAILABLE = "unavailable"
    BAD_LINE = "bad_line"


# What the control shows a refusal of hopin's own: the calling standard's refusals go through `control_refusal`.
_CONTROL_REFUSAL_OF_OWN: Final = {
    AgentRefusal.GONE: ControlRefusal.AGENT_UNAVAILABLE,
    AgentRefusal.UNAVAILABLE: ControlRefusal.TRY_AGAIN,
    AgentRefusal.NOT_ALLOWED_TO_SEND_AWAY: ControlRefusal.NOT_ALLOWED,
    AgentRefusal.SEND_AWAY_UNAVAILABLE: ControlRefusal.TRY_AGAIN,
    AgentRefusal.NOT_SPONSOR: ControlRefusal.NOT_ALLOWED,
}


def control_refusal_of(refusal: AgentRefusal | InviteRefusal) -> ControlRefusal:
    """The token the control shows for a refusal a call frame carries."""
    if isinstance(refusal, InviteRefusal):
        return control_refusal(refusal)
    return _CONTROL_REFUSAL_OF_OWN[refusal]


class FigureGesture(StrEnum):
    """A gesture a figure makes on its tile, as a seat is told it."""

    WAVE = "wave"


class FigureFraming(StrEnum):
    """How much of itself a figure shows on its tile, as a seat is told it; the values are figure's framings."""

    FACE = "face"
    SHOULDERS = "shoulders"
    UPPER_BODY = "upperBody"
    FULL_BODY = "fullBody"


class TurnOutcome(StrEnum):
    """Why an agent's turns at its place do not answer, as a seat is told it; the values are agents' stop outcomes."""

    NOT_ENABLED = "not_enabled"
    BUSY = "busy"
    BUDGET_SPENT = "budget_spent"
    UNAVAILABLE = "unavailable"


class FigureMood(StrEnum):
    """A mood a figure's face shows while its agent speaks a sentence, as a seat is told it."""

    HAPPY = "happy"
    ANGRY = "angry"
    SAD = "sad"
    RELAXED = "relaxed"
    SURPRISED = "surprised"


class FigureEnd(StrEnum):
    """Why a figure ended on a seat's tile, as the seat's browser reports it: the figure's own four signals, and the
    figure's file that could not be fetched or loaded."""

    UNSUPPORTED = "unsupported"
    REFUSED = "refused"
    LOST = "lost"
    SLOW = "slow"
    UNLOADED = "unloaded"


class VideoEnd(StrEnum):
    """Why an agent's video look ended on a seat's tile, as the seat's browser reports it: the video look's code did not
    load, or the look closed."""

    UNLOADED = "unloaded"
    CLOSED = "closed"


class LookRefusal(StrEnum):
    """Why a look yields no picture; the tool answers with it. `not_active`: the agent is not joined there, its person's
    seat is away or went; `not_allowed`: the sponsor's see switch is off, or was turned off meanwhile; `no_camera`: the
    sponsor's browser has none on; `too_fast`: past the looks a minute allows; `no_answer`: the browser did not answer
    in time; `unavailable`: the answer was no picture within the bounds."""

    NOT_ACTIVE = "not_active"
    NOT_ALLOWED = "not_allowed"
    NO_CAMERA = "no_camera"
    TOO_FAST = "too_fast"
    NO_ANSWER = "no_answer"
    UNAVAILABLE = "unavailable"


class HoldEnd(StrEnum):
    """How a hold ended: the agent continued (`continue_speaking`), finished the held sentence (`continue_speaking`
    with `finish`), stopped (`stop_speaking`), answered with a speak that names the hold or said a line of its own and
    then continued (that speak with `keeps_queue`), the call went on by itself because no word of its talk-over was
    heard, a person's voice that began after a waiting choice voided it, or the agent's own end, which is its removal,
    leave, pause, lease end or call end. The floor's `HoldEnding` has neither `ended` nor `voided`, and the values are
    the `reason` of the `agent_hold.ended` line."""

    CONTINUED = "continued"
    FINISHED = "finished"
    SAID_THEN_CONTINUED = "said_then_continued"
    WENT_ON = "went_on"
    STOPPED = "stopped"
    ANSWERED = "answered"
    VOIDED = "voided"
    ENDED = "ended"


class SentenceEnd(StrEnum):
    """How a playing sentence ended: its length ran out and the agent is silent, its length ran out and the agent's
    next sentence starts at once, or an end or a stop cut it."""

    PLAYED = "played"
    CONTINUED = "continued"
    CUT = "cut"


@dataclass(frozen=True)
class NamedHold:
    """The hold a choice names (the window's `interrupted`) and the `worded_changes` its decision was told, none when it
    was not told one."""

    id: str
    told_changes: int | None = None


class HoldOutcome(StrEnum):
    """What a seat reports of the hold on its player: the sound holds at a place, it ended before the hold (also a sound
    a mute ended after it started) and the player holds after it, or no hold came (also a seat that played none of the
    sentence, whatever the player's own answer is)."""

    HELD = "held"
    HELD_AFTER_END = "held_after_end"
    OVERTAKEN = "overtaken"


class SpeakStarted(StrEnum):
    """How a sentence whose sound was made was said: it started to play."""

    SPOKEN = "spoken"


class SpeakFallback(StrEnum):
    """How a sentence whose voice failed before it started was said instead: as a line of the chat."""

    WRITTEN = "written"


class VoiceFailure(StrEnum):
    """Why the speech service made no sound for a sentence, a failure of its voice; the code its log carries."""

    WORKLOAD_TOKEN_REFUSED = "workload_token_refused"  # noqa: S105 - name of a failure kind and no credential
    INPUT_REFUSED = "input_refused"
    REFUSED = "refused"
    BUSY = "busy"
    CUT = "cut"
    PAST_DEADLINE = "past_deadline"
    OVER_CAP = "over_cap"
    MALFORMED = "malformed"
    UNREACHABLE = "unreachable"
    UNREADABLE_AUDIO = "unreadable_audio"


class VideoFailure(StrEnum):
    """Why an agent's video session ended for good before its place did, or never opened; the code its
    `video_session.ended` line carries. The refusals of the upgrade carry the video service's own codes."""

    HEALTH_UNREAD = "health_unread"
    TOKEN_EXCHANGE_REFUSED = "token_exchange_refused"  # noqa: S105 - name of a failure kind and no credential
    WORKLOAD_TOKEN_REFUSED = "workload_token_refused"  # noqa: S105 - name of a failure kind and no credential
    TURN_CREDENTIAL_UNAVAILABLE = "turn_credential_unavailable"
    UNAUTHORIZED = "unauthorized"
    FORBIDDEN = "forbidden"
    INVALID_REQUEST = "invalid_request"
    UNAVAILABLE = "unavailable"
    BUSY = "busy"
    REFUSED = "refused"
    UNREACHABLE = "unreachable"
    PAST_DEADLINE = "past_deadline"
    ERROR = "error"
    CLOSED = "closed"
    MALFORMED = "malformed"
    TOKEN_LAPSED = auto()
    GONE = "gone"
    VIEWER_UNDELIVERED = "viewer_undelivered"
    START_LATE = "start_late"


class ViewerRelayFailure(StrEnum):
    """Why HopIn could not relay a seat's offer for a reason the video service did not name; the code its
    `video_viewer.refused` line carries where the service's own refusal code would stand."""

    PAST_DEADLINE = "past_deadline"
    CUT = "cut"
    MALFORMED = "malformed"
    OVER_CAP = "over_cap"
    UNEXPECTED_STATUS = "unexpected_status"
    UNREACHABLE = "unreachable"
    TOKEN_MISSING = "token_missing"  # noqa: S105 - name of a failure kind and no credential
    WORKLOAD_TOKEN_REFUSED = "workload_token_refused"  # noqa: S105 - name of a failure kind and no credential


class VoiceRefusedError(Exception):
    """The voice refuses a sentence before any sound is asked for; `reason` is the code its speak line carries."""

    reason: ClassVar[str]


class SpeakFailure(StrEnum):
    """Why participation answers a sentence `unavailable` before any sound is asked for; the code its log carries."""

    NO_TEXT = "no_text"
    SPEAKING_OFF = "speaking_off"
    QUEUE_FULL = "queue_full"


class HearingRefusal(StrEnum):
    """Why a seat gets no handle to be heard through: the account does not hold a seat in a room under that id, the
    seat waits to resume, or no joined agent hears it."""

    NO_SEAT = "no_seat"
    SEAT_AWAY = "seat_away"
    NOBODY_HEARS = "nobody_hears"


def capture_number(named: object) -> int | None:
    """The number of a page's capture as a hop's address or a capture report names it: a positive integer, given as
    one or as its decimal digits; none for anything else."""
    if isinstance(named, str) and named.isascii() and named.isdigit():
        named = int(named)
    if isinstance(named, int) and not isinstance(named, bool) and named > 0:
        return named
    return None


class HearingClose(IntEnum):
    """How a hearing socket closes, as the page reads it: the refusals of a socket that never opened a hop, then the
    ways a hop ends. A hop's own code is 4000 plus the HTTP status nearest its meaning."""

    NO_SEAT = 4404
    SEAT_AWAY = 4409
    NOBODY_HEARS = 4403
    NO_TOKEN = 4503
    # The hop's endings are the codes the speech client's relay closes the socket with; they are named here for the
    # page, and a test holds each equal to the client's.
    NORMAL = 1000
    TEXT_FRAME = 4400
    FRAME_TOO_LARGE = 4413
    OVER_CAP = 4507
    BUSY = 4429
    PAST_DEADLINE = 4504
    SERVICE_FAILED = 4502


class HearingFailure(StrEnum):
    """Why a seat is not heard, as the page reads it: the service is busy, the hop failed, or HopIn holds no hearing
    token for any agent that would serve it."""

    BUSY = "busy"
    FAILED = "failed"
    NO_ACCESS = "no_access"


@dataclass(frozen=True)
class ServiceBusy:
    """A hop that ended because the speech service is busy, and the whole seconds it asks to wait."""

    retry_after_seconds: int


type HopFailure = ServiceBusy | Literal[HearingFailure.FAILED, HearingFailure.NO_ACCESS]


class FigureRefusal(StrEnum):
    """Why an agent's figure is not kept at its accept or not fetched from its source; logged, never told a seat."""

    NO_SOURCE = "no_source"
    ALTERED_BY_PARSING = "altered_by_parsing"
    NOT_HTTPS = "not_https"
    QUERY = "query"
    FRAGMENT = "fragment"
    PORT = "port"
    UPPERCASE_HOST = "uppercase_host"
    OTHER_HOST = "other_host"
    PERCENT = "percent"
    NON_ASCII = "non_ascii"
    DISALLOWED_CHARACTER = "disallowed_character"
    EMPTY_SEGMENT = "empty_segment"
    DOT_SEGMENT = "dot_segment"
    DOT_DOT_SEGMENT = "dot_dot_segment"
    OUTSIDE_PREFIX = "outside_prefix"
    UNREACHABLE = "unreachable"
    NOT_OK = "not_ok"
    SECOND_REDIRECT = "second_redirect"
    REDIRECT_NOT_HTTPS = "redirect_not_https"
    MALFORMED_URL = "malformed_url"
    PAST_DEADLINE = "past_deadline"
    TOO_LARGE = "too_large"
    MISMATCH = "mismatch"
    BAD_HEADER = "bad_header"


SIGNAL_TYPES = members_by_name(ParticipationSignal)
# The enums the generator renders into the feature's own browser wire, by their exported name.
BROWSER_ENUMS: dict[str, type[StrEnum | IntEnum]] = {
    "PARTICIPATION_SIGNAL": ParticipationSignal,
    "CONTROL_REFUSAL": ControlRefusal,
    "CONTROL_OUTCOME": ControlOutcome,
    "CONTROL_ROW_STATE": ControlRowState,
    "HEARING_CLOSE": HearingClose,
    "HEARING_FAILURE": HearingFailure,
    "FIGURE_GESTURE": FigureGesture,
    "FIGURE_FRAMING": FigureFraming,
    "FIGURE_MOOD": FigureMood,
    "TURN_OUTCOME": TurnOutcome,
    "FIGURE_END": FigureEnd,
    "VIDEO_END": VideoEnd,
    "HOLD_OUTCOME": HoldOutcome,
}
