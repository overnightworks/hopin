from typing import TYPE_CHECKING

from agents.calling import ControlOutcome, ControlRowState

from hopin.participation.frames import (
    BROWSER_FRAMES,
    AgentJoinedFrame,
    AgentOffersFrame,
    HereRow,
    Offer,
)
from hopin.participation.vocabulary import (
    ParticipationSignal,
)
from tests.support.rendered_frames import mapped_signal_names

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


def test_an_offers_frame_sends_each_row_as_its_own_object() -> None:
    frame = AgentOffersFrame(
        shown=True,
        full=False,
        offers=[Offer("k", "Bach", ControlRowState.ENDED, ControlOutcome.NO_ANSWER, calls_again=True)],
        here=[HereRow("h", "a1")],
    )

    assert list(frame.to_json().items()) == list(
        {
            "type": "agent_offers",
            "shown": True,
            "full": False,
            "offers": [
                {
                    "agent_key": "k",
                    "name": "Bach",
                    "state": ControlRowState.ENDED.value,
                    "outcome": ControlOutcome.NO_ANSWER.value,
                    "calls_again": True,
                }
            ],
            "here": [{"agent_key": "h", "agent_id": "a1"}],
        }.items()
    )


def test_the_signal_map_has_exactly_the_signals_the_frames_carry(tmp_path: Path) -> None:
    assert mapped_signal_names(tmp_path, "frontend/src/lib/features/participation/wire.ts", "PARTICIPATION_SIGNAL") == {
        frame.TYPE.name for frame in BROWSER_FRAMES
    }
