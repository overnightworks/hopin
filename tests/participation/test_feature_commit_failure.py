"""A feature's failed commit leaves the feature's own state as it was and signals nothing, the retry succeeds, and the
features after it are still told of a seat's change."""

import asyncio
from types import SimpleNamespace

import pytest
import pytest_asyncio
import structlog.testing
from logline.testing import configured
from redis.exceptions import RedisError

from hopin.config.constants import LINE_LIMITS
from hopin.participation.invitations import invitation_key
from hopin.participation.participants import DialedAgent
from hopin.participation.places import PlaceState
from hopin.participation.vocabulary import (
    HOLD_REPORT_BOUND_SECONDS,
    FigureEnd,
    HearingFailure,
    HoldOutcome,
    LookRefusal,
    ParticipationSignal,
    ServiceBusy,
    VideoEnd,
)
from hopin.signaling.call_store import RoomPlaces
from hopin.signaling.scheduler import DeadlineKind
from tests.participation.support.own_accounts import (
    AGENT,
    OWNER,
    acceptance_of_standing,
    add_the_offered_agent,
    agent_calls,
    let_reads_finish,
    offers_sent_to,
    owner_and_member_offered_the_agent,
)
from tests.participation.support.people import person_named, room_of
from tests.participation.support.speaking import (
    LONG,
    a_record_that_outlives_the_talk_over,
    announced_since,
    continues_after_the_talk_over,
    hold_lines,
    plays_zwei_when_the_guests_turn_ends,
    seat_reports,
    speak,
    talks_over,
)
from tests.participation.support.windows import chat, dial, window_of
from tests.signaling.support.browsers import host_and_guest
from tests.support.call_state import agent_ids, carrying, fail_next_commit
from tests.support.signaling_fakes import RecordingFeature

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.hears,
    pytest.mark.usefixtures("guest_may_call_the_owners_agents"),
]

HOST = person_named("host")
GUEST = person_named("guest")
HEARD_SEATS = ParticipationSignal.HEARD_SEATS
BUSY_WAIT_SECONDS = 30
PLAYED_BEFORE_THE_HOLD_SECONDS = 0.5


def acting_for(browser):
    """Whether a commit is made for the browser's seat, as a frame it sent is."""
    return lambda commit: commit.acting == browser.peer_id


def takes_a_place(commit):
    return commit.places is not None and bool(commit.places.taken)


def releases_a_place(commit):
    return commit.places is not None and bool(commit.places.released)


def commit_of_no_change_in(room_id):
    """Whether a commit holds the room's id and no edits, frames or places: a feature's seat change that adds none."""
    return lambda commit: commit.places == RoomPlaces(room_id) and not (commit.edits or commit.frames)


async def resumed(browser):
    await browser.resume()
    await browser.accept_resumption()


async def states_of(participation, person):
    return [standing.state for standing in await participation.standings_of(person)]


def not_hearing_told_to(browser):
    """Why each seat of the last `heard_seats` frame the browser was sent is not heard."""
    frames = browser.frames(HEARD_SEATS)
    return [seat["not_hearing"] for seat in frames[-1]["seats"]] if frames else []


@pytest_asyncio.fixture
async def invited(link, participation, listeners):
    """The owner hosts a call and has added the owner's agent, which holds the invitation: the owner, a member of the
    owner's callers group and the arguments of the agent's accept."""
    owner, member = await owner_and_member_offered_the_agent(link, participation, listeners)
    standing = await add_the_offered_agent(participation, owner)
    return owner, member, acceptance_of_standing(owner.room_id, standing)


@pytest_asyncio.fixture
async def joined(participation, invited):
    """The owner, the member and the agent that accepted the invitation, which the owner added and which hears it."""
    owner, member, acceptance = invited
    return owner, member, await participation.accept(AGENT, acceptance, None)


def invitation_timer_pending(deadlines, room_id):
    return (DeadlineKind.INVITATION, invitation_key(AGENT, room_id)) in deadlines.pending_keys


def busy_wait_pending(deadlines, browser):
    return (DeadlineKind.HEARING_BUSY, browser.peer_id) in deadlines.pending_keys


async def seat_busy(participation, deadlines, browser):
    """The seat's sound session ends not heard because the speech service is busy, which a wait clears."""
    handle = await participation.open_hearing(person_named(browser.name), browser.peer_id, lambda agent: True)
    known = asyncio.all_tasks()
    participation.hop_failed(handle, ServiceBusy(BUSY_WAIT_SECONDS))
    await announced_since(known)
    assert busy_wait_pending(deadlines, browser)
    return handle


class TestAnEarlierFeaturesCommitFails:
    @pytest.fixture
    def features_before_participation(self):
        """A feature that adds nothing to a seat's change, in the place of the game, which precedes participation."""
        return [RecordingFeature()]

    async def test_a_park_whose_commit_of_an_earlier_feature_fails_still_ends_the_seats_sound_session(
        self, link, participation, call_store, monkeypatch
    ):
        """CALL-290: A parked seat is not an end: its sound ends."""
        host, guest = await host_and_guest(link)
        await dial(participation, guest)
        handle = await participation.open_hearing(person_named(guest.name), guest.peer_id, lambda agent: True)
        fail_next_commit(call_store, monkeypatch, when=commit_of_no_change_in(host.room_id))

        await guest.drop()

        assert handle.ended.is_set()


class TestAnAgentsPlace:
    async def test_a_dial_in_whose_commit_fails_seats_no_agent_signals_nothing_and_a_new_dial_in_seats_one(
        self, link, participation, call_store, monkeypatch, hearing, changes
    ):
        host, guest = await host_and_guest(link)
        fail_next_commit(call_store, monkeypatch, when=takes_a_place)

        with pytest.raises(RedisError):
            await dial(participation, guest)
        await changes.settled()

        assert (
            await participation.standings_of(GUEST),
            hearing.hearers(host.room_id, guest.peer_id),
            list(changes),
            guest.frames(ParticipationSignal.AGENT_JOINED),
        ) == ((), frozenset(), [], [])
        agent = await dial(participation, guest)
        assert agent_ids(await call_store.get_room(host.room_id)) == {agent.agent_id}

    async def test_an_accept_whose_commit_fails_leaves_the_invitation_open_with_its_timer_and_the_retry_seats_the_agent(
        self, participation, invited, call_store, monkeypatch, deadlines
    ):
        owner, _member, acceptance = invited
        invitation = await participation.standings_of(AGENT)
        fail_next_commit(call_store, monkeypatch, when=takes_a_place)

        with pytest.raises(RedisError):
            await participation.accept(AGENT, acceptance, None)

        assert (await participation.standings_of(AGENT), invitation_timer_pending(deadlines, owner.room_id)) == (
            invitation,
            True,
        )
        agent = await participation.accept(AGENT, acceptance, None)
        assert isinstance(agent, DialedAgent)
        assert agent_ids(await call_store.get_room(owner.room_id)) == {agent.agent_id}

    async def test_a_leave_whose_commit_fails_keeps_the_place_and_hearing_signals_nothing_and_the_retry_leaves(
        self, link, participation, call_store, monkeypatch, hearing, changes
    ):
        host, guest = await host_and_guest(link)
        agent = await dial(participation, guest)
        await changes.settled()
        signalled = len(changes)
        fail_next_commit(call_store, monkeypatch, when=releases_a_place)

        with pytest.raises(RedisError):
            await participation.leave(GUEST, host.room_id)
        await changes.settled()

        assert (
            await states_of(participation, GUEST),
            hearing.hearers(host.room_id, guest.peer_id),
            len(changes) - signalled,
            guest.frames(ParticipationSignal.AGENT_LEFT),
            agent_ids(await call_store.get_room(host.room_id)),
        ) == ([PlaceState.ACTIVE], frozenset({GUEST}), 0, [], {agent.agent_id})
        assert await participation.leave(GUEST, host.room_id) is None
        assert await participation.standings_of(GUEST) == ()

    async def test_a_send_away_whose_commit_fails_keeps_the_agent_and_after_resume_the_send_away_succeeds(
        self, link, participation, call_store, monkeypatch
    ):
        host, guest = await host_and_guest(link)
        agent = await dial(participation, guest)
        send_away = {"type": ParticipationSignal.AGENT_REMOVE.value, "agent_id": agent.agent_id}
        fail_next_commit(call_store, monkeypatch, when=acting_for(guest))

        await guest.say(send_away)
        await resumed(guest)

        assert (await states_of(participation, GUEST), agent_ids(await call_store.get_room(host.room_id))) == (
            [PlaceState.ACTIVE],
            {agent.agent_id},
        )
        await guest.say(send_away)
        assert (
            await participation.standings_of(GUEST),
            agent_ids(await call_store.get_room(host.room_id)),
            len(host.frames(ParticipationSignal.AGENT_LEFT)),
        ) == ((), frozenset(), 1)

    async def test_a_departure_whose_take_out_commit_fails_keeps_the_agents_place_and_signals_nothing(
        self, participation, invited, call_store, monkeypatch, deadlines, changes
    ):
        owner, member, _acceptance = invited
        invitation = await participation.standings_of(AGENT)
        own = await dial(participation, owner)
        await changes.settled()
        signalled = len(changes)
        fail_next_commit(call_store, monkeypatch, when=releases_a_place)

        await owner.drop(1000)
        await changes.settled()

        assert (
            await states_of(participation, person_named(OWNER)),
            agent_ids(await call_store.get_room(member.room_id)),
            len(changes) - signalled,
            member.frames(ParticipationSignal.AGENT_LEFT),
            await participation.standings_of(AGENT),
            invitation_timer_pending(deadlines, member.room_id),
        ) == ([PlaceState.ACTIVE], {own.agent_id}, 0, [], invitation, True)


class TestTheEarMarksOfAFailedCommit:
    async def test_a_busy_end_whose_commit_fails_leaves_no_busy_and_no_wait(
        self, link, participation, joined, call_store, monkeypatch, deadlines
    ):
        """CALL-372: A busy and its wait commit together, so a commit that fails leaves neither."""
        owner, _member, _agent = joined
        handle = await participation.open_hearing(person_named(owner.name), owner.peer_id, lambda agent: True)
        fail_next_commit(call_store, monkeypatch, when=carrying(HEARD_SEATS.value))
        known = asyncio.all_tasks()

        with structlog.testing.capture_logs():
            participation.hop_failed(handle, ServiceBusy(BUSY_WAIT_SECONDS))
            await announced_since(known)
        third = await link.join("third", owner.room_id)

        assert (not_hearing_told_to(third), busy_wait_pending(deadlines, owner)) == ([None], False)

    async def test_a_leave_whose_commit_fails_keeps_the_seats_busy_reason_and_its_wait(
        self, link, participation, joined, call_store, monkeypatch, deadlines
    ):
        owner, _member, _agent = joined
        await seat_busy(participation, deadlines, owner)
        fail_next_commit(call_store, monkeypatch, when=releases_a_place)

        with pytest.raises(RedisError):
            await participation.leave(AGENT, owner.room_id)
        third = await link.join("third", owner.room_id)

        assert (not_hearing_told_to(third), busy_wait_pending(deadlines, owner)) == ([HearingFailure.BUSY], True)
        assert await participation.leave(AGENT, owner.room_id) is None

    async def test_a_hearing_switch_off_whose_commit_fails_keeps_the_seats_busy_reason_and_its_wait(
        self, link, participation, joined, call_store, monkeypatch, deadlines
    ):
        owner, _member, agent = joined
        await seat_busy(participation, deadlines, owner)
        switch_off = {"type": ParticipationSignal.AGENT_HEARING.value, "agent_id": agent.agent_id, "on": False}
        fail_next_commit(call_store, monkeypatch, when=acting_for(owner))

        await owner.say(switch_off)
        await resumed(owner)
        third = await link.join("third", owner.room_id)

        assert (not_hearing_told_to(third), busy_wait_pending(deadlines, owner)) == ([HearingFailure.BUSY], True)
        await owner.say(switch_off)
        assert [frame["on"] for frame in owner.frames(ParticipationSignal.AGENT_HEARING)][-1:] == [False]

    @pytest.mark.parametrize("change", ["park", "departure"])
    async def test_a_seat_change_whose_participation_commit_fails_still_ends_the_seats_sound_session(
        self, link, participation, call_store, monkeypatch, deadlines, change
    ):
        """CALL-290, CALL-292, CALL-362: A parked or departed seat's sound ends, a departed seat's state and wait go,
        and a parked seat is no longer heard, though participation's own commit fails."""
        host, guest = await host_and_guest(link)
        await dial(participation, guest)
        handle = await seat_busy(participation, deadlines, guest)
        known = asyncio.all_tasks()
        if change == "park":
            fail_next_commit(call_store, monkeypatch, when=commit_of_no_change_in(host.room_id))
            await guest.drop()
        else:
            fail_next_commit(call_store, monkeypatch, when=releases_a_place)
            await guest.drop(1000)
        await announced_since(known)

        heard_by_the_host = [seat["seat"] for seat in host.frames(HEARD_SEATS)[-1]["seats"]]
        assert handle.ended.is_set()
        if change == "park":
            assert guest.peer_id not in heard_by_the_host
        else:
            assert not busy_wait_pending(deadlines, guest)


class TestAnOffersTelling:
    async def test_an_offers_telling_whose_commit_fails_is_told_again_at_the_next_trigger(
        self, link, participation, listeners, call_store, monkeypatch
    ):
        owner = await link.join(OWNER)
        member = await link.join("guest", owner.room_id)
        await let_reads_finish()
        listeners.add(AGENT)
        fail_next_commit(call_store, monkeypatch, when=carrying(ParticipationSignal.AGENT_OFFERS.value))

        with pytest.raises(RedisError):
            await agent_calls(participation)
        await participation.listening_changed()

        assert len(offers_sent_to(member)) == 1


class TestASentencesAnnouncement:
    async def test_a_sentence_announcement_whose_commit_fails_tells_no_window_change_for_the_sentences_start(
        self, participation, hops, call, member_hearing, window_changes, call_store, monkeypatch
    ):
        room_id = await a_record_that_outlives_the_talk_over(participation, hops, call, member_hearing)
        window_changes.clear()
        fail_next_commit(call_store, monkeypatch, when=carrying(ParticipationSignal.AGENT_LINE.value))

        await plays_zwei_when_the_guests_turn_ends(participation, hops, call, room_id)

        assert window_changes == [
            (GUEST, room_id),  # the guest's words reach the record
            (GUEST, room_id),  # the held sentence's heard part ends as a line in the guest agent's window
            (HOST, room_id),  # and in the host agent's window
            (GUEST, room_id),  # the hold over the guest's agent ends
            (GUEST, room_id),  # the guest's turn ends
        ]


class TestAFrameWhoseCommitFails:
    async def test_a_line_for_agents_whose_commit_fails_enters_no_window_and_spends_no_budget(
        self, link, participation, call_store, monkeypatch
    ):
        host, guest = await host_and_guest(link)
        await dial(participation, guest)
        fail_next_commit(call_store, monkeypatch, when=acting_for(host))

        await host.say(chat("lost"))
        await resumed(host)
        lines = [f"line {number}" for number in range(LINE_LIMITS.burst_lines)]
        for line in lines:
            await host.say(chat(line))

        assert [saying.text for saying in window_of(participation, guest).lines] == lines

    async def test_a_hold_report_whose_commit_fails_counts_for_nothing(
        self, call, participation, hops, scheduler, call_store, monkeypatch, capsys
    ):
        host, guest, _mozart, _salieri = call
        room_id = room_of(host)
        with configured("hopin"):
            await speak(participation, room_id=room_id, render=LONG)
            await scheduler.advance(PLAYED_BEFORE_THE_HOLD_SECONDS)
            await talks_over(participation, hops, room_id, guest.peer_id)
            fail_next_commit(call_store, monkeypatch, when=acting_for(host))

            await seat_reports(host, HoldOutcome.HELD, PLAYED_BEFORE_THE_HOLD_SECONDS)
            await resumed(host)
            await scheduler.advance(HOLD_REPORT_BOUND_SECONDS)
            await continues_after_the_talk_over(participation, hops, room_id, guest.peer_id)

        [line] = hold_lines(capsys)
        assert line["seat_report_count"] == 0

    async def test_a_look_answer_whose_commit_fails_leaves_the_look_waiting(
        self, link, participation, call_store, monkeypatch
    ):
        """The answer does not end the look as no camera; the sponsor's lost socket parks its seat, which ends it as
        not active."""
        _host, guest = await host_and_guest(link)
        agent = await dial(participation, guest)
        await guest.say({"type": ParticipationSignal.AGENT_SEEING.value, "agent_id": agent.agent_id, "on": True})
        look = asyncio.create_task(participation.look(GUEST, room_of(guest)))
        await guest.socket.wait_until(lambda: guest.frames(ParticipationSignal.AGENT_LOOK_REQUEST))
        [request] = guest.frames(ParticipationSignal.AGENT_LOOK_REQUEST)
        fail_next_commit(call_store, monkeypatch, when=acting_for(guest))

        await guest.say({"type": ParticipationSignal.AGENT_LOOK_NONE.value, "request_id": request["request_id"]})

        assert await asyncio.wait_for(look, timeout=1) is LookRefusal.NOT_ACTIVE

    async def test_a_figure_end_whose_commit_fails_is_not_logged(self, link, participation, call_store, monkeypatch):
        host, guest = await host_and_guest(link)
        agent = await dial(participation, guest)
        ended = {
            "type": ParticipationSignal.AGENT_FIGURE_ENDED.value,
            "agent_id": agent.agent_id,
            "code": FigureEnd.LOST.value,
        }
        fail_next_commit(call_store, monkeypatch, when=acting_for(host))

        with structlog.testing.capture_logs() as failed:
            await host.say(ended)
        await resumed(host)
        with structlog.testing.capture_logs() as retried:
            await host.say(ended)

        events = [entry["event"] for logs in (failed, retried) for entry in logs]
        assert events.count("agent_figure.failed") == 1
        assert not [entry for entry in failed if entry["event"] == "agent_figure.failed"]

    async def test_call_499_a_video_end_whose_commit_fails_is_not_logged(
        self, link, participation, call_store, monkeypatch
    ):
        """CALL-499."""
        host, guest = await host_and_guest(link)
        await dial(participation, guest)
        looks = participation.video_looks
        agent = looks.joined(GUEST, room_of(host))
        looks.opened(agent, SimpleNamespace(close=lambda: None), looks.attempt(agent))
        ended = {
            "type": ParticipationSignal.AGENT_VIDEO_ENDED.value,
            "agent_id": agent.agent_id,
            "code": VideoEnd.CLOSED.value,
        }
        fail_next_commit(call_store, monkeypatch, when=acting_for(host))

        with structlog.testing.capture_logs() as failed:
            await host.say(ended)
        await resumed(host)
        with structlog.testing.capture_logs() as retried:
            await host.say(ended)

        events = [entry["event"] for logs in (failed, retried) for entry in logs]
        assert events.count("video_viewer.ended") == 1
        assert not [entry for entry in failed if entry["event"] == "video_viewer.ended"]
