"""The floor two agents of a call share, at participation's real feature: it is free once its holder is gone, whichever
way its presence ends, and agents of two calls have one each."""

import asyncio

import pytest
import pytest_asyncio
from agents.member import LEASE_SECONDS, SpeakRefusal
from redis.exceptions import RedisError

from hopin.participation.vocabulary import SpeakStarted
from tests.participation.support.ends import (
    lease_runs_out,
    leave_by_the_agent,
    leave_by_the_sponsor,
    pause_with_the_sponsors_seat,
    remove_by_the_host,
    remove_by_the_sponsor,
)
from tests.participation.support.people import room_of
from tests.participation.support.speaking import (
    GUEST,
    HOST,
    LONG,
    STOP,
    VOICE,
    rendering,
    speak,
    talks_over,
    voicing,
)
from tests.signaling.support.browsers import HeldWrite, host_and_guest
from tests.support.call_state import fail_next_commit

pytestmark = [pytest.mark.integration, pytest.mark.asyncio, pytest.mark.hears]


class TestTheFloorOfACall:
    @pytest.mark.parametrize(
        ("end", "passes"),
        [
            pytest.param(leave_by_the_agent, 0, id="leave"),
            pytest.param(remove_by_the_host, 0, id="removal"),
            pytest.param(remove_by_the_sponsor, 0, id="sponsor_removal"),
            pytest.param(leave_by_the_sponsor, 0, id="sponsor_leaves"),
            pytest.param(pause_with_the_sponsors_seat, 0, id="pause"),
            pytest.param(lease_runs_out, LEASE_SECONDS, id="lease_end"),
        ],
    )
    async def test_call_167_is_free_once_the_speaking_agent_is_gone(self, participation, call, scheduler, end, passes):
        """CALL-167; rows 10 and 11 of the scenario matrix."""
        host, guest, mozart, _ = call
        room_id = room_of(host)
        await speak(participation, room_id=room_id, render=LONG)
        assert await speak(participation, room_id=room_id, who=HOST) is SpeakRefusal.TAKEN

        await end(participation, host, guest, mozart)
        await scheduler.advance(passes)

        assert await speak(participation, room_id=room_id, who=HOST) is SpeakStarted.SPOKEN

    async def test_call_167_a_pause_mid_sentence_stops_its_sound_before_the_next_agents_voice(
        self, participation, call
    ):
        """CALL-167, CALL-151; row 10 of the scenario matrix."""
        host, guest, mozart, salieri = call
        room_id = room_of(host)
        await speak(participation, room_id=room_id, render=LONG)

        await guest.drop()
        await speak(participation, room_id=room_id, who=HOST)

        assert [(frame["type"], frame["agent_id"]) for frame in host.frames(VOICE, STOP)] == [
            (VOICE, mozart.agent_id),
            (STOP, mozart.agent_id),
            (VOICE, salieri.agent_id),
        ]

    async def test_call_167_refuses_no_agent_of_another_call(self, participation, link):
        """CALL-167; row 13 of the scenario matrix."""
        (one, _), (other, _) = [await host_and_guest(link) for _ in range(2)]
        for who, host, name in ((GUEST, one, "Mozart"), (HOST, other, "Salieri")):
            await participation.dial_in(who, room_of(host), name)

        answers = [
            await speak(participation, room_id=room_of(host), render=LONG, who=who)
            for who, host in ((GUEST, one), (HOST, other))
        ]

        assert answers == [SpeakStarted.SPOKEN] * 2

    async def test_call_167_is_not_kept_by_a_speak_that_fails_before_it_is_rendered(
        self, participation, call, call_store, monkeypatch
    ):
        """CALL-167: The end of the speaker's thinking is told after its speak takes the floor."""
        host, *_ = call
        room_id = room_of(host)
        await participation.figures.state_turn(GUEST, room_id, thinking=True)
        fail_next_commit(call_store, monkeypatch)

        with pytest.raises(RedisError):
            await participation.speak(GUEST, room_id, "Guten Tag", voicing(rendering()))

        assert await speak(participation, room_id=room_id, who=HOST) is SpeakStarted.SPOKEN


class TestAHoldBeingToldAsItsAgentIsPaused:
    @pytest_asyncio.fixture
    async def held_while_the_host_seat_blocks(self, participation, hops, call):
        """The room, the blocked write and the guest's voice lasting, which waits on that write."""
        host, guest, *_ = call
        room_id = room_of(host)
        await speak(participation, room_id=room_id, render=LONG)
        held = HeldWrite(host.socket, first_only=True)
        starting = asyncio.create_task(talks_over(participation, hops, room_id, guest.peer_id))
        await held.reached()
        yield room_id, held, starting
        held.release.set()
        await asyncio.gather(starting, return_exceptions=True)

    async def test_call_69_the_agent_is_not_held_afterwards(self, participation, call, held_while_the_host_seat_blocks):
        """CALL-69."""
        _, guest, *_ = call
        room_id, held, starting = held_while_the_host_seat_blocks

        await guest.drop()
        held.release.set()
        started = await asyncio.gather(starting, return_exceptions=True)

        window = participation.read_window(GUEST, room_id)
        assert (window.interrupted, started) == (None, [None])
