"""Feature hooks defer in-memory mutations and external callbacks until CallStore.commit succeeds."""

import pytest

from hopin.participation.participants import DialedAgent
from hopin.participation.vocabulary import ParticipationSignal
from hopin.signaling.call_store import VersionConflictError
from tests.participation.support.people import person_named, room_of
from tests.signaling.support.browsers import host_and_guest

pytestmark = [pytest.mark.integration, pytest.mark.hears, pytest.mark.asyncio]


def fail_next_commit(call_store, monkeypatch, *, when=lambda _commit: True):
    """Fail the next matching CallStore.commit with VersionConflictError, then restore normal commits."""
    original = call_store.commit
    failed = False

    async def failing_commit(commit):
        nonlocal failed
        if not failed and when(commit):
            failed = True
            raise VersionConflictError
        return await original(commit)

    monkeypatch.setattr(call_store, "commit", failing_commit)


class TestParticipationCommitAtomicity:
    async def test_a_failed_dial_in_commit_mutates_no_places_hearing_or_callbacks_and_can_retry(
        self, link, participation, call_store, hearing, changes, monkeypatch
    ):
        host, guest = await host_and_guest(link)
        person, room_id = person_named("guest"), room_of(guest)
        fail_next_commit(call_store, monkeypatch, when=lambda commit: bool(commit.places_taken))

        with pytest.raises(VersionConflictError):
            await participation.dial_in(person, room_id, "Mozart")

        await changes.settled()
        assert await participation.standings_of(person) == ()
        assert hearing.hearers(room_id, guest.peer_id) == frozenset()
        assert changes == []

        agent = await participation.dial_in(person, room_id, "Mozart")
        await changes.settled()
        assert isinstance(agent, DialedAgent)
        assert len(await participation.standings_of(person)) == 1
        assert hearing.switch_of(agent) is True
        assert len(changes) == 1
        assert len(host.frames(ParticipationSignal.AGENT_JOINED)) == 1

    async def test_a_failed_leave_commit_keeps_places_hearing_and_suppresses_callbacks_and_can_retry(
        self, link, participation, call_store, hearing, changes, monkeypatch
    ):
        _host, guest = await host_and_guest(link)
        person, room_id = person_named("guest"), room_of(guest)
        agent = await participation.dial_in(person, room_id, "Mozart")
        await changes.settled()
        changes.clear()
        fail_next_commit(call_store, monkeypatch, when=lambda commit: bool(commit.places_released))

        with pytest.raises(VersionConflictError):
            await participation.leave(person, room_id)

        await changes.settled()
        assert len(await participation.standings_of(person)) == 1
        assert hearing.switch_of(agent) is True
        assert changes == []

        assert await participation.leave(person, room_id) is None
        await changes.settled()
        assert await participation.standings_of(person) == ()
        assert hearing.hearers(room_id, guest.peer_id) == frozenset()
        assert len(changes) == 1

    async def test_a_failed_send_away_commit_keeps_agent_place_and_suppresses_callbacks(
        self, link, participation, call_store, hearing, changes, monkeypatch
    ):
        host, guest = await host_and_guest(link)
        person, room_id = person_named("guest"), room_of(guest)
        agent = await participation.dial_in(person, room_id, "Mozart")
        await changes.settled()
        changes.clear()
        fail_next_commit(call_store, monkeypatch, when=lambda commit: bool(commit.places_released))

        await host.say({"type": ParticipationSignal.AGENT_REMOVE.value, "agent_id": agent.agent_id})
        await changes.settled()

        assert len(await participation.standings_of(person)) == 1
        assert hearing.switch_of(agent) is True
        assert changes == []

        await host.resume()
        await host.accept_resumption()
        await host.say({"type": ParticipationSignal.AGENT_REMOVE.value, "agent_id": agent.agent_id})
        await changes.settled()
        assert await participation.standings_of(person) == ()
        assert hearing.hearers(room_id, guest.peer_id) == frozenset()
        assert len(changes) == 1

    async def test_a_failed_departed_seat_commit_keeps_agent_place_and_suppresses_callbacks(
        self, link, participation, call_store, hearing, changes, monkeypatch
    ):
        _host, guest = await host_and_guest(link)
        person, room_id = person_named("guest"), room_of(guest)
        agent = await participation.dial_in(person, room_id, "Mozart")
        await changes.settled()
        changes.clear()
        fail_next_commit(call_store, monkeypatch, when=lambda commit: bool(commit.places_released))

        await guest.drop(code=1000)
        await changes.settled()

        assert len(await participation.standings_of(person)) == 1
        assert hearing.switch_of(agent) is True
        assert changes == []

    async def test_a_failed_switch_commit_does_not_mutate_hearing_or_seeing_switches(
        self, link, participation, call_store, hearing, monkeypatch
    ):
        _host, guest = await host_and_guest(link)
        person, room_id = person_named("guest"), room_of(guest)
        agent = await participation.dial_in(person, room_id, "Mozart")
        assert hearing.switch_of(agent) is True
        assert hearing.sees(agent) is False

        fail_next_commit(call_store, monkeypatch)
        await guest.say({"type": ParticipationSignal.AGENT_HEARING.value, "agent_id": agent.agent_id, "on": False})
        assert hearing.switch_of(agent) is True

        await guest.resume()
        await guest.accept_resumption()
        fail_next_commit(call_store, monkeypatch)
        await guest.say({"type": ParticipationSignal.AGENT_SEEING.value, "agent_id": agent.agent_id, "on": True})
        assert hearing.sees(agent) is False
