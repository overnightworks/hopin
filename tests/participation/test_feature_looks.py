"""An accept's `looks` at HopIn's real `/mcp` and `/ws`: the figure look hopin shows, read by CALLING-41."""

import pytest
from agents.member import GESTURE_TOOL, SET_FRAMING_TOOL

from hopin.participation.figures import FIGURE_FILES, PERSONA_ROOM_FILES
from tests.participation.support.figure_scene import (
    FILE,
    JOINED,
    accept_with,
    figure_look,
    offered_tools,
    room_of,
)
from tests.participation.support.figures import SOURCE_PREFIX, digest_of, figure_url, ok

pytestmark = pytest.mark.integration

VIDEO_LOOK = {"kind": "video", "name": "studio"}


@pytest.fixture
def sources():
    return [SOURCE_PREFIX]


class TestTheLooksOfAnAccept:
    def test_calling_41_looks_with_only_a_video_look_show_no_figure_and_the_accept_stands(self, scene):
        accepted = accept_with(scene, looks=[VIDEO_LOOK])

        assert not accepted.is_error
        assert "figure" not in scene.owner.frame_of_type(JOINED)
        assert offered_tools(scene).isdisjoint({GESTURE_TOOL, SET_FRAMING_TOOL})

    def test_calling_41_the_first_figure_look_after_a_video_look_is_shown_with_its_room(self, scene, figure_origin):
        """CALL-431."""
        figure_origin.serve(figure_url(), ok(FILE))
        room = room_of(figure_url("room.glb"))
        accept_with(scene, looks=[VIDEO_LOOK, figure_look(figure_url(), room=room)])

        joined = scene.owner.frame_of_type(JOINED)

        assert (joined["figure"], joined["room"]) == (
            f"{FIGURE_FILES.path}/{digest_of(FILE)}",
            f"{PERSONA_ROOM_FILES.path}/{room['sha256']}",
        )
        assert {GESTURE_TOOL, SET_FRAMING_TOOL} <= offered_tools(scene)
