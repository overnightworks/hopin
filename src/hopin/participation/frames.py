"""The frames participation sends a seat, each a record the browser's wire is generated from."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, get_args

from agents.calling import ControlOutcome, ControlRefusal, ControlRowState  # noqa: TC002 - the wire generator reads the field's type at runtime

from hopin.participation.figures import CLIP_FILES, FIGURE_FILES, PERSONA_ROOM_FILES
from hopin.participation.vocabulary import (
    FigureFraming,
    FigureGesture,
    FigureMood,
    HearingFailure,
    ParticipationSignal,
    TurnOutcome,
)
from hopin.signaling.frames import WireFrame, WireRecord

if TYPE_CHECKING:
    from hopin.participation.participants import DialedAgent


@dataclass(frozen=True)
class Offer(WireRecord):
    """An agent's row in a seat's control, as the calling standard decides it: the agent's key, its name, the state the
    row is drawn in, how the seat's last call of it ended while the row is ended, and whether the agent is called again
    once that outcome has run out."""

    agent_key: str
    name: str
    state: ControlRowState
    outcome: ControlOutcome | None
    calls_again: bool


@dataclass(frozen=True)
class HereRow(WireRecord):
    """A joined agent a seat may send away: the key of its row and the id of its tile."""

    agent_key: str
    agent_id: str


@dataclass(frozen=True)
class HeardSeat(WireRecord):
    """A seat some joined agents hear, their ids, and why the seat is not heard, none while it is."""

    seat: str
    agent_ids: list[str]
    not_hearing: HearingFailure | None


@dataclass(frozen=True)
class AgentJoinedFrame(WireFrame):
    TYPE: ClassVar[ParticipationSignal] = ParticipationSignal.AGENT_JOINED

    agent_id: str
    name: str
    sponsor: str
    figure: str | None = None
    gestures: dict[str, str] | None = None
    room: str | None = None
    framing: FigureFraming | None = None
    keep_days: int | None = None
    video: str | None = None


@dataclass(frozen=True)
class AgentVideoFrame(WireFrame):
    TYPE: ClassVar[ParticipationSignal] = ParticipationSignal.AGENT_VIDEO

    agent_id: str
    video: str | None


@dataclass(frozen=True)
class AgentLeftFrame(WireFrame):
    TYPE: ClassVar[ParticipationSignal] = ParticipationSignal.AGENT_LEFT

    agent_id: str


@dataclass(frozen=True)
class AgentHearingFrame(WireFrame):
    TYPE: ClassVar[ParticipationSignal] = ParticipationSignal.AGENT_HEARING

    agent_id: str
    on: bool


@dataclass(frozen=True)
class AgentSeeingFrame(WireFrame):
    TYPE: ClassVar[ParticipationSignal] = ParticipationSignal.AGENT_SEEING

    agent_id: str
    on: bool


@dataclass(frozen=True)
class AgentLookRequestFrame(WireFrame):
    TYPE: ClassVar[ParticipationSignal] = ParticipationSignal.AGENT_LOOK_REQUEST

    request_id: str


@dataclass(frozen=True)
class AgentLookedFrame(WireFrame):
    TYPE: ClassVar[ParticipationSignal] = ParticipationSignal.AGENT_LOOKED

    agent_id: str


@dataclass(frozen=True)
class AgentVoiceFrame(WireFrame):
    TYPE: ClassVar[ParticipationSignal] = ParticipationSignal.AGENT_VOICE

    agent_id: str
    voice_id: str
    mood: FigureMood | None = None


@dataclass(frozen=True)
class AgentStopFrame(WireFrame):
    TYPE: ClassVar[ParticipationSignal] = ParticipationSignal.AGENT_STOP

    agent_id: str


@dataclass(frozen=True)
class AgentHeldFrame(WireFrame):
    TYPE: ClassVar[ParticipationSignal] = ParticipationSignal.AGENT_HELD

    agent_id: str
    hold_id: str
    plays_out: bool
    word_ends_ms: list[int]
    voice_id: str | None = None


@dataclass(frozen=True)
class AgentContinuedFrame(WireFrame):
    TYPE: ClassVar[ParticipationSignal] = ParticipationSignal.AGENT_CONTINUED

    agent_id: str


@dataclass(frozen=True)
class AgentGestureFrame(WireFrame):
    TYPE: ClassVar[ParticipationSignal] = ParticipationSignal.AGENT_GESTURE

    agent_id: str
    gesture: FigureGesture


@dataclass(frozen=True)
class AgentFramingFrame(WireFrame):
    TYPE: ClassVar[ParticipationSignal] = ParticipationSignal.AGENT_FRAMING

    agent_id: str
    framing: FigureFraming


@dataclass(frozen=True)
class AgentThinkingFrame(WireFrame):
    TYPE: ClassVar[ParticipationSignal] = ParticipationSignal.AGENT_THINKING

    agent_id: str
    on: bool


@dataclass(frozen=True)
class AgentTurnStateFrame(WireFrame):
    TYPE: ClassVar[ParticipationSignal] = ParticipationSignal.AGENT_TURN_STATE

    agent_id: str
    outcome: TurnOutcome | None


@dataclass(frozen=True)
class HeardSeatsFrame(WireFrame):
    """Every seat of a room that some joined agent hears: the whole room's ear marks, as one snapshot."""

    TYPE: ClassVar[ParticipationSignal] = ParticipationSignal.HEARD_SEATS

    seats: list[HeardSeat]


@dataclass(frozen=True)
class AgentOffersFrame(WireFrame):
    TYPE: ClassVar[ParticipationSignal] = ParticipationSignal.AGENT_OFFERS

    shown: bool
    full: bool
    offers: list[Offer]
    here: list[HereRow]


@dataclass(frozen=True)
class AgentLineFrame(WireFrame):
    TYPE: ClassVar[ParticipationSignal] = ParticipationSignal.AGENT_LINE

    agent_id: str
    name: str
    text: str


@dataclass(frozen=True)
class AgentRefusedFrame(WireFrame):
    TYPE: ClassVar[ParticipationSignal] = ParticipationSignal.AGENT_REFUSED

    reason: ControlRefusal


type ParticipationFrame = (
    AgentJoinedFrame
    | AgentVideoFrame
    | AgentLeftFrame
    | AgentHearingFrame
    | HeardSeatsFrame
    | AgentSeeingFrame
    | AgentLookRequestFrame
    | AgentLookedFrame
    | AgentVoiceFrame
    | AgentStopFrame
    | AgentHeldFrame
    | AgentContinuedFrame
    | AgentGestureFrame
    | AgentFramingFrame
    | AgentThinkingFrame
    | AgentTurnStateFrame
    | AgentOffersFrame
    | AgentLineFrame
    | AgentRefusedFrame
)

# The frames the generator renders into participation's own browser wire, in the order they appear there.
BROWSER_FRAMES = get_args(ParticipationFrame.__value__)


def joined_frame(
    agent: DialedAgent, sponsor_name: str, framing: FigureFraming | None, video: str | None
) -> AgentJoinedFrame:
    figure = agent.figure
    return AgentJoinedFrame(
        agent_id=agent.agent_id,
        name=agent.name,
        sponsor=sponsor_name,
        figure=None if figure is None else FIGURE_FILES.path_of(figure.sha256),
        gestures={clip.gesture: CLIP_FILES.path_of(clip.sha256) for clip in figure.clips}
        if figure and figure.clips
        else None,
        room=None
        if figure is None or figure.persona_room is None
        else PERSONA_ROOM_FILES.path_of(figure.persona_room.sha256),
        framing=framing,
        keep_days=agent.keep_days,
        video=video,
    )
