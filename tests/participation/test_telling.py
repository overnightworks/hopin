import pytest

from hopin.participation.frames import AgentStopFrame
from hopin.participation.telling import send_in_room
from hopin.signaling.frames import PeerId
from hopin.signaling.transition import RoomView, Transition

pytestmark = pytest.mark.integration

SITTING = PeerId("sitting")
LEFT = PeerId("left")


def test_a_frame_goes_only_to_the_seats_that_still_sit_in_the_room():
    view = RoomView(room_id="room", members=(SITTING,))
    transition = Transition()

    send_in_room(view, transition, [LEFT, SITTING], AgentStopFrame("a1"))

    assert [sent.peer_id for sent in transition.frames] == [SITTING]
