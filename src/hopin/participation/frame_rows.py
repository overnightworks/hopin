"""The rows of the frame types participation takes: how each one is parsed and handed to its handler."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from hopin.errors import InvalidMessageError

if TYPE_CHECKING:
    from collections.abc import Callable
    from enum import StrEnum

    from hopin.signaling.frames import ForeignFrame, PeerId
    from hopin.signaling.transition import RoomView, Transition


@dataclass(frozen=True)
class FrameRow:
    """How participation takes the frames of one type: `parse` checks the frame's form once, an invalid message when it
    is none; `in_room` parses a frame of a seat in a call and hands it to its handler; `refused_outside` says a seat in
    no call is refused the agent as gone, where every other row drops what that seat sends."""

    parse: Callable[[ForeignFrame], object]
    in_room: Callable[[PeerId, ForeignFrame, RoomView, Transition], None]
    refused_outside: bool


def frame_row[Asked](
    parse: Callable[[ForeignFrame], Asked],
    handle: Callable[[PeerId, Asked, RoomView, Transition], None],
    *,
    refused_outside: bool = False,
) -> FrameRow:
    def in_room(peer_id: PeerId, frame: ForeignFrame, view: RoomView, transition: Transition) -> None:
        handle(peer_id, parse(frame), view, transition)

    return FrameRow(parse, in_room, refused_outside)


@dataclass(frozen=True)
class EndReported[EndCode: StrEnum]:
    """A seat's report that something an agent shows ended, and why."""

    agent_id: str
    code: EndCode


def end_report_in[EndCode: StrEnum](codes: type[EndCode], frame: ForeignFrame) -> EndReported[EndCode]:
    """The report the frame carries; an invalid message without the agent's id or one of the closed `codes`."""
    agent_id = frame.data.get("agent_id")
    code = frame.data.get("code")
    if not isinstance(agent_id, str) or not isinstance(code, str) or code not in codes:
        raise InvalidMessageError("An end report needs the agent's id and one of the closed codes")
    return EndReported(agent_id, codes(code))


def face_report_in(frame: ForeignFrame) -> str:
    """The id of the agent whose face the frame says is shown or hidden; an invalid message without one."""
    agent_id = frame.data.get("agent_id")
    if not isinstance(agent_id, str):
        raise InvalidMessageError("A report of a face needs the agent's id")
    return agent_id
