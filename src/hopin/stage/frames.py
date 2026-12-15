"""The frames the stage sends a seat, each a record the browser's wire is generated from."""

from dataclasses import dataclass
from typing import ClassVar, get_args

from hopin.signaling.frames import WireFrame, WireRecord
from hopin.stage.vocabulary import StageRefusal, StageSignal


@dataclass(frozen=True)
class AppEntry(WireRecord):
    """An app a seat may show a table of: the name the frames carry and the title the page shows."""

    name: str
    title: str


@dataclass(frozen=True)
class AppsFrame(WireFrame):
    TYPE: ClassVar[StageSignal] = StageSignal.STAGE_APPS

    apps: list[AppEntry]


@dataclass(frozen=True)
class AttachedTableFrame(WireFrame):
    TYPE: ClassVar[StageSignal] = StageSignal.STAGE_TABLE

    revision: int
    attachment: int
    app: str
    table: str
    src: str
    opener_id: str


@dataclass(frozen=True)
class EmptyTableFrame(WireFrame):
    TYPE: ClassVar[StageSignal] = StageSignal.STAGE_TABLE

    revision: int
    attachment: None
    app: None
    table: None
    src: None
    opener_id: None


@dataclass(frozen=True)
class SeatKey(WireRecord):
    """The person key of one seat, which the page matches to the seats a framed app names."""

    participant_id: str
    key: str


@dataclass(frozen=True)
class AgentKey(WireRecord):
    """The person key of one joined agent over its own account, which the page matches to the agent's tile."""

    agent_id: str
    key: str


@dataclass(frozen=True)
class KeysFrame(WireFrame):
    """The person key of every seat in the room for the attached table, in join order, and of every joined agent that
    has an account of its own, in the order the agents joined; `attachment` is the number the table frame names, never
    the room's revision."""

    TYPE: ClassVar[StageSignal] = StageSignal.STAGE_KEYS

    attachment: int
    seats: list[SeatKey]
    agents: list[AgentKey]


@dataclass(frozen=True)
class RefusedFrame(WireFrame):
    TYPE: ClassVar[StageSignal] = StageSignal.STAGE_REFUSED

    reason: StageRefusal


@dataclass(frozen=True)
class StateFrame(WireFrame):
    """The state the frame of the seat that brought the table posted, for the attachment `attachment` names, and the
    milliseconds that seat's page held it before it sent it."""

    TYPE: ClassVar[StageSignal] = StageSignal.STAGE_STATE

    attachment: int
    state: str
    age_ms: int


type StageFrame = AppsFrame | AttachedTableFrame | EmptyTableFrame | KeysFrame | RefusedFrame | StateFrame

# The frames the generator renders into the stage's own browser wire, in the order they appear there.
BROWSER_FRAMES = get_args(StageFrame.__value__)
