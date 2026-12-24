"""The rows of the frame types participation takes: how each one is parsed and handed to its handler."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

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
