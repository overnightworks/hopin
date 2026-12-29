import asyncio
from dataclasses import dataclass, field
from types import MappingProxyType

import pytest
import pytest_asyncio
from logline.testing import captured
from tandem import StoreError

from hopin.config.constants import (
    REPLAY_LOG_LIMIT,
    RESUME_WINDOW_SECONDS,
    SESSION_RECHECK_SECONDS,
    ErrorReason,
    SignalType,
)
from hopin.signaling.call_store import DepartureTold
from hopin.signaling.features import FeatureClashError
from hopin.signaling.frames import ForeignFrame
from hopin.signaling.handler import SignalingHandler
from hopin.signaling.scheduler import InMemoryDeadlines
from tests.signaling.support.browsers import (
    SETTLE_TIMEOUT_SECONDS,
    HeldWrite,
    Link,
    commit_places,
    fill_server_log,
    host_and_guest,
    note_for,
    places_told,
    resume_holding_the_first_replayed_frame,
)
from tests.signaling.support.flow import without_seq
from tests.support.call_state import call_store_over, carrying, editing, fail_next_commit
from tests.support.signaling_fakes import (
    CommitGate,
    RecordingFeature,
    RoomGate,
    SocketAccountResolver,
    StagingFeature,
    WorkingFeature,
    account_named,
    broken_write,
    disconnect_frame,
    text_frame,
)

pytestmark = pytest.mark.integration

FOREIGN_TYPE = "quiz_start"
DECLARES_FOREIGN_TYPE = {"signal_types": {"QUIZ_START": FOREIGN_TYPE}}
# Turns of the event loop in which a frame that nothing holds back is handled, over fakeredis.
LOOP_TURNS_FOR_A_FRAME = 200


def unknown_type_refusals(browser):
    return [without_seq(frame) for frame in browser.frames(SignalType.ERROR)]


def refusal_of_unknown(signal_type):
    return {
        "type": SignalType.ERROR.value,
        "reason": ErrorReason.INVALID_MESSAGE.value,
        "message": f"Unknown signal type: {signal_type}",
    }


def handler_with(call_store, scheduler, *features):
    return SignalingHandler(call_store, SocketAccountResolver(), scheduler, InMemoryDeadlines(scheduler), features)


@pytest_asyncio.fixture
async def link_with(call_store, scheduler):
    """Links to handlers that carry a recording feature built with the given options, or none."""
    links = []

    def make(*feature_options):
        factories = [RecordingFeature(**options) for options in feature_options]
        links.append(Link(handler_with(call_store, scheduler, *factories)))
        return links[-1]

    yield make
    for link in links:
        await link.close_all()


@pytest_asyncio.fixture
async def other_link(redis_server, scheduler):
    """A link to a handler of another process over the same stores."""
    link = Link(handler_with(call_store_over(redis_server), scheduler, WorkingFeature()))
    yield link
    await link.close_all()
    await link.handler.shut_down()


@pytest.fixture
def working_feature():
    return WorkingFeature()


@pytest_asyncio.fixture
async def working_link(call_store, scheduler, working_feature):
    """A link to a handler that carries the working feature, closed and shut down after the test."""
    link = Link(handler_with(call_store, scheduler, working_feature))
    yield link
    await link.close_all()
    await link.handler.shut_down()


@pytest_asyncio.fixture
async def staging_link(call_store, scheduler):
    """A link to a handler that carries the staging feature, closed after the test."""
    link = Link(handler_with(call_store, scheduler, StagingFeature()))
    yield link
    await link.close_all()


class SecondStagingFeature(StagingFeature):
    """The staging feature under another name, with no frame type of its own."""

    name = "staging_second"
    signal_types = MappingProxyType({})


@pytest_asyncio.fixture
async def two_staging_link(call_store, scheduler):
    """A link to a handler that carries two staging features, closed after the test."""
    link = Link(handler_with(call_store, scheduler, StagingFeature(), SecondStagingFeature()))
    yield link
    await link.close_all()


async def say_twice(browser, data):
    """Send the frame, then the same frame again under the same sequence number, as a resent duplicate."""
    await browser.say(data)
    await browser.send_raw({**data, "seq": browser.sent_count})


@pytest.mark.asyncio
class TestUnknownSignalType:
    async def test_without_a_feature_it_is_refused_once_after_its_sequence_number_counts(self, link_with):
        link = link_with()
        host = await link.join("host")

        await say_twice(host, {"type": FOREIGN_TYPE})

        assert unknown_type_refusals(host) == [refusal_of_unknown(FOREIGN_TYPE)]

    async def test_one_the_feature_declines_is_refused_once_after_its_sequence_number_counts(self, link_with):
        link = link_with({**DECLARES_FOREIGN_TYPE, "handles": frozenset()})
        host = await link.join("host")

        await say_twice(host, {"type": FOREIGN_TYPE, "answer": 42})

        assert unknown_type_refusals(host) == [refusal_of_unknown(FOREIGN_TYPE)]
        assert link.handler.features[0].feature.offered == [
            (host.peer_id, ForeignFrame(FOREIGN_TYPE, {"type": FOREIGN_TYPE, "answer": 42, "seq": 1}))
        ]

    async def test_one_the_feature_handles_is_offered_once_and_refused_never(self, link_with):
        link = link_with({**DECLARES_FOREIGN_TYPE, "handles": frozenset({FOREIGN_TYPE})})
        host = await link.join("host")

        await say_twice(host, {"type": FOREIGN_TYPE})

        assert unknown_type_refusals(host) == []
        assert [frame for _, frame in link.handler.features[0].feature.offered] == [
            ForeignFrame(FOREIGN_TYPE, {"type": FOREIGN_TYPE, "seq": 1})
        ]


@pytest.mark.asyncio
class TestSeatJoined:
    async def test_it_fires_for_each_join_and_not_for_a_resume(self, link_with):
        link = link_with({"handles": frozenset()})
        host, guest = await host_and_guest(link)

        await guest.drop()
        await guest.resume()

        assert guest.frames(SignalType.RESUMED)
        assert link.handler.features[0].feature.joined == [host.peer_id, guest.peer_id]

    async def test_it_does_not_fire_for_a_refused_join(self, link_with):
        link = link_with({"handles": frozenset()})
        stranger = await link.join("stranger", "no-such-room")

        assert stranger.frames(SignalType.ERROR)
        assert link.handler.features[0].feature.joined == []


def room_id_of(browser):
    return browser.socket.sent[0]["room_id"]


async def leaves(link, _host, guest, _scheduler):
    await guest.drop(code=1000)


async def session_ends(_link, _host, guest, scheduler):
    guest.socket.account = None
    await scheduler.advance(SESSION_RECHECK_SECONDS)
    await guest.drop()


async def grace_runs_out(_link, _host, guest, _scheduler):
    await guest.drop()


async def refused_for_a_log_gap(_link, host, guest, _scheduler):
    await guest.drop()
    await fill_server_log(host, guest, REPLAY_LOG_LIMIT + 5)
    await guest.resume(last_seq=0)


async def refused_for_a_browser_log_beyond_the_server(_link, _host, guest, _scheduler):
    await guest.drop()
    await guest.resume(sent_floor=1)


async def refused_for_a_browser_log_beyond_the_server_while_attached(link, _host, guest, _scheduler):
    old_socket = guest.socket
    await guest.resume(sent_floor=1)
    old_socket.push(disconnect_frame(1006))
    await link.tasks[old_socket]


async def overrun_by_the_log_while_replaying(link, host, guest, _scheduler):
    await guest.drop()
    await host.say(note_for(guest, "missed"))
    replay = await resume_holding_the_first_replayed_frame(link, guest)
    await replay.reached.wait()
    await fill_server_log(host, guest, REPLAY_LOG_LIMIT + 5)
    replay.release.set()
    await link.settle(guest.socket)
    guest.socket.push(disconnect_frame(1006))
    await link.tasks[guest.socket]


async def resume_with_a_wrong_token(_link, _host, guest, _scheduler):
    wrong_token = {"token": "wrong"}
    await guest.resume(**wrong_token)


async def resume_from_another_account(_link, _host, guest, _scheduler):
    await guest.resume(account=account_named("thief"))


async def resume_as_a_later_frame_of_another_seat(link, host, guest, _scheduler):
    other_seat = await link.join("guest", room_id_of(host))
    await other_seat.say(guest.resume_frame())


async def resume_of_an_unknown_seat(_link, _host, guest, _scheduler):
    await guest.resume(participant_id="nobody")


@pytest.mark.asyncio
class TestSeatLeft:
    @pytest.mark.parametrize(
        "ending",
        [
            pytest.param(leaves, id="a leave"),
            pytest.param(session_ends, id="an ended session"),
            pytest.param(grace_runs_out, id="a grace that ran out"),
            pytest.param(refused_for_a_log_gap, id="a resume the server log cannot bridge"),
            pytest.param(refused_for_a_browser_log_beyond_the_server, id="a resume beyond the browser log"),
            pytest.param(refused_for_a_browser_log_beyond_the_server_while_attached, id="the same on an attached seat"),
            pytest.param(overrun_by_the_log_while_replaying, id="a replay that overruns the log"),
        ],
    )
    async def test_the_feature_hears_a_final_leave_once_with_the_room_and_the_name(self, link_with, scheduler, ending):
        link = link_with({"handles": frozenset()})
        host, guest = await host_and_guest(link)

        await ending(link, host, guest, scheduler)
        await scheduler.advance(RESUME_WINDOW_SECONDS)

        assert link.handler.features[0].feature.left == [(guest.peer_id, room_id_of(host), "guest")]

    @pytest.mark.parametrize(
        "refusal",
        [
            pytest.param(resume_with_a_wrong_token, id="a wrong token"),
            pytest.param(resume_from_another_account, id="another account"),
            pytest.param(resume_as_a_later_frame_of_another_seat, id="a later frame of another seat"),
            pytest.param(resume_of_an_unknown_seat, id="an unknown seat"),
        ],
    )
    async def test_a_refused_resume_that_keeps_the_seat_is_no_leave_until_its_grace_runs_out(
        self, link_with, scheduler, refusal
    ):
        link = link_with({"handles": frozenset()})
        host, guest = await host_and_guest(link)

        await guest.drop()
        await refusal(link, host, guest, scheduler)
        heard_after_the_refusal = list(link.handler.features[0].feature.left)
        await scheduler.advance(RESUME_WINDOW_SECONDS)

        assert heard_after_the_refusal == []
        assert link.handler.features[0].feature.left == [(guest.peer_id, room_id_of(host), "guest")]

    async def test_a_leave_whose_announcement_write_broke_is_still_heard_and_the_break_is_raised(self, link_with):
        link = link_with({"handles": frozenset()})
        host, guest = await host_and_guest(link)

        host.socket.send_text = broken_write

        with pytest.raises(RuntimeError, match="a write that broke"):
            await guest.drop(1000)

        assert link.handler.features[0].feature.left == [(guest.peer_id, room_id_of(host), "guest")]

    async def test_a_park_a_resume_and_the_rooms_end_are_no_leave(self, link_with, scheduler):
        link = link_with({"handles": frozenset()})
        host, guest = await host_and_guest(link)

        await guest.drop()
        await scheduler.advance(RESUME_WINDOW_SECONDS - 1)
        await guest.resume()
        await scheduler.advance(RESUME_WINDOW_SECONDS)
        await host.say({"type": SignalType.END_ROOM.value})

        assert link.handler.features[0].feature.left == []


@pytest.mark.asyncio
class TestSeatChanged:
    async def test_a_park_is_heard_with_the_seat_parked_in_its_room(self, link_with):
        link = link_with({"handles": frozenset()})
        _host, guest = await host_and_guest(link)

        await guest.drop()

        assert link.handler.features[0].feature.changed == [(guest.peer_id, True, True)]

    async def test_a_resume_is_heard_before_the_acknowledgement_is_written(self, link_with):
        link = link_with({"handles": frozenset()})
        _host, guest = await host_and_guest(link)
        await guest.drop()
        feature = link.handler.features[0].feature
        feature.changed.clear()
        guest.sockets.append(await link.open(account_named("guest")))
        acknowledging = HeldWrite(guest.socket)

        guest.socket.push(text_frame(guest.resume_frame()))
        await acknowledging.reached()
        heard_while_acknowledging = list(feature.changed)
        acknowledging.release.set()

        assert heard_while_acknowledging == [(guest.peer_id, True, False)]

    async def test_a_leave_is_heard_before_the_departure_is_announced(self, link_with):
        link = link_with({"handles": frozenset()})
        host, guest = await host_and_guest(link)
        feature = link.handler.features[0].feature
        feature.changed.clear()
        closing = HeldWrite(host.socket)

        leaving = asyncio.create_task(guest.drop(1000))
        await closing.reached()
        heard_while_announcing = list(feature.changed)
        closing.release.set()
        await leaving

        assert heard_while_announcing == [(guest.peer_id, False, False)]

    async def test_a_refused_resume_is_not_heard_while_the_seat_stays_parked(self, link_with):
        link = link_with({"handles": frozenset()})
        _host, guest = await host_and_guest(link)
        await guest.drop()
        feature = link.handler.features[0].feature
        feature.changed.clear()

        await guest.resume(token="wrong")

        assert feature.changed == []


class TestClashAtStart:
    @pytest.mark.parametrize(
        "signal_types",
        [
            pytest.param({"JOIN": FOREIGN_TYPE}, id="a core name"),
            pytest.param({"QUIZ_START": SignalType.MEDIA_STATE.value}, id="a core value"),
        ],
    )
    def test_a_feature_signal_type_that_reuses_a_core_one_is_refused(self, call_store, scheduler, signal_types):
        clashing = RecordingFeature(signal_types=signal_types)

        with pytest.raises(FeatureClashError):
            handler_with(call_store, scheduler, clashing)

    @pytest.mark.parametrize(
        ("first", "second"),
        [
            pytest.param({"name": "same"}, {"name": "same"}, id="a feature name"),
            pytest.param({"signal_types": {"SAME": "one"}}, {"signal_types": {"SAME": "two"}}, id="a wire name"),
            pytest.param({"signal_types": {"ONE": "same"}}, {"signal_types": {"TWO": "same"}}, id="a wire value"),
        ],
    )
    def test_two_features_that_share_a_name_are_refused(self, call_store, scheduler, first, second):
        features = [RecordingFeature(**first), RecordingFeature(**second)]

        with pytest.raises(FeatureClashError):
            handler_with(call_store, scheduler, *features)


FIRST = {"name": "first", "signal_types": {"FIRST": "first_frame"}, "handles": frozenset({"first_frame"})}
SECOND = {"name": "second", "signal_types": {"SECOND": "second_frame"}, "handles": frozenset({"second_frame"})}


@pytest.mark.asyncio
class TestSeveralFeatures:
    async def test_a_frame_goes_to_the_feature_that_declared_its_type_and_to_no_other(self, link_with):
        link = link_with(FIRST, SECOND)
        host = await link.join("host")

        await host.say({"type": "second_frame"})

        first, second = (each.feature for each in link.handler.features)
        assert [frame.signal_type for _, frame in first.offered] == []
        assert [frame.signal_type for _, frame in second.offered] == ["second_frame"]

    async def test_every_feature_hears_a_join_and_a_final_leave(self, link_with):
        link = link_with(FIRST, SECOND)
        host, guest = await host_and_guest(link)

        await guest.drop(1000)

        assert [each.feature.joined for each in link.handler.features] == [[host.peer_id, guest.peer_id]] * 2
        assert [each.feature.left for each in link.handler.features] == [
            [(guest.peer_id, room_id_of(host), "guest")]
        ] * 2


def logged(logs):
    return [(entry["level"], entry["event"], entry["error_type"]) for entry in logs.all() if "error_type" in entry]


def staged_lines(browser):
    return [frame["line"] for frame in browser.socket.sent if frame["type"] == "staged"]


@pytest.mark.asyncio
class TestAgentPlacesChanged:
    async def test_a_place_taken_is_heard_by_every_feature_on_the_view_after_it_and_its_frames_reach_the_seats(
        self, link_with
    ):
        link = link_with({"name": "first"}, {"name": "second"})
        host, guest = await host_and_guest(link)

        await commit_places(link, host.room_id, take=[("own-account-agent", "agent-account"), ("persons-agent", None)])
        await guest.socket.wait_until(lambda: len(places_told(guest)) == 2)

        assert [feature.feature.placed for feature in link.handler.features] == [
            [(host.room_id, {"own-account-agent": "agent-account"})]
        ] * 2
        told = [places_told(host), places_told(guest)]

        assert told == [[["agent-account"]] * 2] * 2

    async def test_a_place_freed_is_heard_on_the_view_without_it(self, link_with):
        link = link_with({})
        host, _guest = await host_and_guest(link)
        await commit_places(link, host.room_id, take=[("agent", "agent-account")])
        await host.socket.wait_until(lambda: len(places_told(host)) == 1)

        await commit_places(link, host.room_id, release=["agent"])
        await host.socket.wait_until(lambda: len(places_told(host)) == 2)

        assert link.handler.features[0].feature.placed == [
            (host.room_id, {"agent": "agent-account"}),
            (host.room_id, {}),
        ]

    async def test_a_commit_that_takes_or_frees_no_place_is_not_heard(self, link_with):
        link = link_with({"handles": frozenset({FOREIGN_TYPE}), **DECLARES_FOREIGN_TYPE})
        host, guest = await host_and_guest(link)
        await host.say({"type": FOREIGN_TYPE})
        await guest.drop(1000)

        await commit_places(link, host.room_id, take=[("agent", "agent-account")])
        await host.socket.wait_until(lambda: ["agent-account"] in places_told(host))

        assert link.handler.features[0].feature.placed == [(host.room_id, {"agent": "agent-account"})]

    async def test_a_feature_whose_step_on_the_places_raised_is_logged_by_its_type_and_the_others_still_tell_the_seats(
        self, link_with
    ):
        link = link_with({"name": "failing", "fails_on_places": True}, {"name": "telling"})
        host, _guest = await host_and_guest(link)

        with captured("hopin") as logs:
            await commit_places(link, host.room_id, take=[("agent", "agent-account")])
            # The turn after the failing one tells the seats, so its frame arrives after the failure was logged.
            await host.socket.wait_until(lambda: len(places_told(host)) == 1)

        assert logged(logs) == [("error", "agent_places_changed.failed", "RuntimeError")]
        logs.assert_no_secret("agent-account")
        assert places_told(host) == [["agent-account"]]


@pytest.mark.asyncio
class TestTransitions:
    async def test_a_refused_hook_commits_neither_its_state_nor_its_frames(self, staging_link):
        host, guest = await host_and_guest(staging_link)
        await host.say({"type": "stage", "line": "kept"})

        await host.say({"type": "stage", "line": "refused"})
        await guest.say({"type": "show"})

        assert (staged_lines(host), staged_lines(guest)) == (["kept"], ["kept", "kept"])
        assert host.frames(SignalType.ERROR)

    async def test_a_hook_a_leave_follows_with_reads_the_leaves_state_and_its_frames_reach_the_room(self, staging_link):
        host, guest = await host_and_guest(staging_link)

        await guest.drop(1000)

        assert staged_lines(host) == ["guest left"]

    async def test_a_follower_whose_commit_fails_leaves_the_first_commit_held_and_its_seats_woken(
        self, staging_link, call_store, monkeypatch
    ):
        host, guest = await host_and_guest(staging_link)
        fail_next_commit(call_store, monkeypatch, when=carrying("chained"))

        await host.say({"type": "chain", "line": "first"})

        assert (staged_lines(guest), [frame for frame in guest.socket.sent if frame["type"] == "chained"]) == (
            ["first"],
            [],
        )

    async def test_after_commit_effects_run_in_order_only_once_the_store_holds_the_change(
        self, staging_link, call_store, monkeypatch
    ):
        host, guest = await host_and_guest(staging_link)
        feature = staging_link.handler.features[0].feature
        fail_next_commit(call_store, monkeypatch, when=carrying("staged"))
        await host.say({"type": "stage", "line": "lost"})

        await guest.say({"type": "stage", "line": "refused"})
        await guest.say({"type": "chain", "line": "kept"})

        assert feature.effects == ["kept first", "kept second"]
        assert feature.seen_by_follower == ["kept first", "kept second"]

    async def test_an_after_commit_effect_that_raises_propagates_after_the_store_holds_the_change_and_wakes_its_seats(
        self, staging_link
    ):
        host, guest = await host_and_guest(staging_link)

        with pytest.raises(RuntimeError):
            await host.say({"type": "stage", "line": "explosive"})

        assert staged_lines(guest)[:1] == ["explosive"]

    async def test_a_departure_whose_feature_follower_fails_is_still_told_to_the_room_at_once(
        self, staging_link, call_store, monkeypatch
    ):
        host, guest = await host_and_guest(staging_link)
        fail_next_commit(call_store, monkeypatch, when=carrying("staged"))

        with captured("hopin") as logs:
            await guest.drop(1000)

        assert (
            [frame["participant_id"] for frame in host.frames(SignalType.PARTICIPANT_LEFT)],
            staged_lines(host),
            logged(logs),
        ) == ([guest.peer_id], [], [("error", "call_end.failed", "RedisError")])

    async def test_a_departure_whose_commits_of_two_features_fail_raises_the_first_and_logs_the_second_by_its_type(
        self, two_staging_link, call_store, monkeypatch
    ):
        _host, guest = await host_and_guest(two_staging_link)
        # The registration made last wraps the earlier one, so its refusal is the first feature's.
        fail_next_commit(call_store, monkeypatch, when=carrying("staged"))
        fail_next_commit(call_store, monkeypatch, when=carrying("staged"), error=StoreError("refused"))

        with captured("hopin") as logs:
            await guest.drop(1000)

        assert logged(logs) == [
            ("warning", "feature_hook.failed", "RedisError"),
            ("error", "call_end.failed", "StoreError"),
        ]

    async def test_a_work_that_raised_is_logged_by_its_type_and_has_ended_for_a_later_stop(
        self, working_link, working_feature
    ):
        host, _guest = await host_and_guest(working_link)

        with captured("hopin") as logs:
            await host.say({"type": "work", "key": "failing"})
        await host.say({"type": "stop", "key": "failing"})

        assert logged(logs) == [("error", "feature_work.failed", "RuntimeError")]
        assert working_feature.stop_asked == []

    async def test_a_work_whose_frame_is_over_the_stored_cap_commits_nothing_and_fails_loud_with_no_socket_closed(
        self, working_link
    ):
        """A work has no acting socket to close, so the refused transition is the work's own failure."""
        host, guest = await host_and_guest(working_link)
        heard_before = (len(host.socket.sent), len(guest.socket.sent))

        with captured("hopin") as logs:
            await host.say({"type": "work", "key": "oversized"})
            await host.say({"type": "stop", "key": "oversized"})

        assert logged(logs) == [("error", "feature_work.failed", "CommitRefusedError")]
        assert heard_before == (len(host.socket.sent), len(guest.socket.sent))
        assert (host.socket.closed_with, guest.socket.closed_with) == (None, None)

    async def test_a_work_for_a_seat_another_process_holds_is_left_to_that_process(
        self, working_link, working_feature, other_link
    ):
        host = await working_link.join("host")
        guest = await other_link.join("guest", host.room_id)

        await host.say({"type": "work", "key": "own"})
        await host.say({"type": "work", "key": "guests", "seat": guest.peer_id})
        await host.say({"type": "stop", "key": "own"})
        await host.say({"type": "stop", "key": "guests"})

        assert working_feature.stop_asked == ["own"]

    async def test_a_rooms_end_stops_only_the_work_dispatched_in_that_room(self, working_link, working_feature):
        ending, _ = await host_and_guest(working_link)
        staying, _ = await host_and_guest(working_link)
        await ending.say({"type": "work", "key": "ending"})
        await staying.say({"type": "work", "key": "staying"})

        await ending.say({"type": SignalType.END_ROOM.value})

        assert working_feature.stop_asked == ["ending"]

    async def test_a_shutdown_cancels_a_step_that_still_runs_in_its_own_turn(self, working_link, working_feature):
        host, _guest = await host_and_guest(working_link)
        await host.say({"type": "step", "key": "waiting"})

        await working_link.close_all()
        async with asyncio.timeout(SETTLE_TIMEOUT_SECONDS):
            await working_link.handler.shut_down()

        assert working_feature.steps_cancelled == ["waiting"]


@dataclass(eq=False)
class HeardInOrder(RecordingFeature):
    """A feature that notes, in a list it shares with the others, each seat change, leave and frame it hears."""

    heard: list = field(default_factory=list)

    def seat_changed(self, view, peer_id, change):
        self.heard.append((self.name, "seat_changed"))

    def seat_left(self, view, peer_id, transition):
        self.heard.append((self.name, "seat_left"))

    def on_frame(self, view, peer_id, frame, transition):
        self.heard.append((self.name, "on_frame"))
        return True


async def a_leave(link, host, guest):
    return guest.drop(1000)


async def a_park(link, host, guest):
    return guest.drop(1006)


async def a_resume(link, host, guest):
    await guest.drop(1006)
    return guest.resume()


def a_seats_change_commits(commit):
    return not commit.edits and not commit.frames


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("arrange", "held", "answered", "hooks"),
    [
        pytest.param(a_leave, a_seats_change_commits, False, ["seat_changed"], id="a_leave"),
        pytest.param(a_park, a_seats_change_commits, False, ["seat_changed"], id="a_park"),
        pytest.param(a_resume, a_seats_change_commits, False, ["seat_changed"], id="a_resume"),
        pytest.param(a_leave, editing(DepartureTold), True, ["seat_changed", "seat_left"], id="an_announcement"),
    ],
)
async def test_a_frame_waiting_for_the_rooms_turn_is_heard_after_every_feature_heard_the_seats_change(
    call_store, scheduler, monkeypatch, arrange, held, answered, hooks
):
    heard = []
    first = HeardInOrder(name="first", heard=heard, **DECLARES_FOREIGN_TYPE)
    link = Link(handler_with(call_store, scheduler, first, HeardInOrder(name="second", heard=heard)))
    host, guest = await host_and_guest(link)
    changing = await arrange(link, host, guest)
    heard.clear()
    gate = CommitGate(call_store, monkeypatch, held, answered=answered)
    changed = asyncio.create_task(changing)
    await gate.until_held(1)
    turn = RoomGate(call_store, monkeypatch, host.room_id, parks=1)
    host.sent_count += 1
    host.socket.push(text_frame({"type": FOREIGN_TYPE}, host.sent_count))
    await turn.until_held(1)

    turn.open()
    for _ in range(LOOP_TURNS_FOR_A_FRAME):
        await asyncio.sleep(0)
    gate.open()
    await changed
    await link.settle(host.socket)
    await link.close_all()

    of_the_seat = [(feature, hook) for hook in hooks for feature in ("first", "second")]
    assert heard[: len(of_the_seat) + 1] == [*of_the_seat, ("first", "on_frame")]
