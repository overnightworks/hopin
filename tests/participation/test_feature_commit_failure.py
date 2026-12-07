"""A feature's failed commit at a seat's change leaves the features after it still told of the change."""

import pytest

from tests.participation.support.people import person_named
from tests.participation.support.windows import dial
from tests.signaling.support.browsers import host_and_guest
from tests.support.call_state import fail_next_commit
from tests.support.signaling_fakes import RecordingFeature

pytestmark = [pytest.mark.integration, pytest.mark.asyncio, pytest.mark.hears]


@pytest.fixture
def features_before_participation():
    """A feature that adds nothing to a seat's change, in the place of the game, which comes before participation."""
    return [RecordingFeature()]


def commit_of_no_change_in(room_id):
    """Whether a commit holds the room's id and no edits, frames or places: a feature's seat change that adds none."""
    return lambda commit: (
        commit.room_id == room_id
        and not (commit.edits or commit.frames or commit.places_taken or commit.places_released)
    )


async def test_a_park_whose_commit_of_an_earlier_feature_fails_still_ends_the_seats_sound_session(
    link, participation, call_store, monkeypatch
):
    """CALL-290: A parked seat is not an end: its sound ends."""
    host, guest = await host_and_guest(link)
    await dial(participation, guest)
    handle = await participation.open_hearing(person_named(guest.name), guest.peer_id, lambda agent: True)
    fail_next_commit(call_store, monkeypatch, when=commit_of_no_change_in(host.room_id))

    await guest.drop()

    assert handle.ended.is_set()
