from typing import TYPE_CHECKING

import pytest

from hopin.participation.frames import (
    BROWSER_FRAMES,
    AgentJoinedFrame,
)
from hopin.participation.vocabulary import (
    ParticipationSignal,
)
from tests.support.rendered_frames import mapped_signal_names

pytestmark = pytest.mark.integration

if TYPE_CHECKING:
    from pathlib import Path


def test_the_joined_frame_sends_no_figure_or_gestures_it_does_not_have() -> None:
    assert AgentJoinedFrame("a1", "Mozart", "Ana").to_json() == {
        "type": ParticipationSignal.AGENT_JOINED.value,
        "agent_id": "a1",
        "name": "Mozart",
        "sponsor": "Ana",
    }


def test_call_498_the_joined_frame_carries_the_video_look_only_while_there_is_one() -> None:
    """CALL-498."""
    path = "/api/participation/video/a1"

    assert AgentJoinedFrame("a1", "Mozart", "Ana", video=path).to_json()["video"] == path
    assert "video" not in AgentJoinedFrame("a1", "Mozart", "Ana", video=None).to_json()


def test_the_signal_map_has_exactly_the_signals_the_frames_carry(tmp_path: Path) -> None:
    assert mapped_signal_names(tmp_path, "frontend/src/lib/features/participation/wire.ts", "PARTICIPATION_SIGNAL") == {
        frame.TYPE.name for frame in BROWSER_FRAMES
    }
