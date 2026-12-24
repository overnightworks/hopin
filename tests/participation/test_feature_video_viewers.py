"""A seat's viewer of an agent's face at HopIn's real routes, relayed to a fake video service on a loopback port under a
fake issuer and a fake TURN provider."""

import asyncio
import threading
from dataclasses import replace

import anyio
import pytest
from fakeredis import FakeAsyncRedis, FakeServer
from logline.testing import captured
from video_client.wire import RefusalCode

from hopin.agent.video_settings import VideoService
from hopin.participation.vocabulary import VideoFailure
from hopin.signaling.call_store import seat_key
from tests.participation.support.video_scene import (
    ENDED_EVENT,
    FIRST,
    OFFER_SDP,
    VIDEO_SCOPE,
    PostedInTheBackground,
    accepted,
    deletes_viewer,
    posts_offer,
    resumes,
    sign_headers,
    viewers_of,
    watcher,
)
from tests.support.fake_turn import FakeTransport
from tests.support.fake_video import Reply, refused_reply
from tests.support.in_thread_stores import in_thread_stores
from tests.support.people_export import erase, people_token
from tests.support.sign_in_settings import TEST_PEOPLE_REALM

pytestmark = [pytest.mark.integration, pytest.mark.speaks_through_fake_speech]


class ReadGate:
    """One read of one record held back: `asked` says it is waiting, and it goes on once `release` is set."""

    def __init__(self, key, nth, *, after_the_read):
        self.key = key
        self.nth = nth
        self.after_the_read = after_the_read
        self.reads = 0
        self.asked = threading.Event()
        self.release = asyncio.Event()

    async def hold(self):
        self.asked.set()
        await self.release.wait()


class GatedRedis(FakeAsyncRedis):
    """A Redis of the test's own that holds back the read a test names: before it is made, so the reader finds what has
    changed meanwhile, or after, so the reader holds what stood before."""

    gate = None

    async def hgetall(self, name):
        gate = self.gate
        if gate is None or name != gate.key:
            return await super().hgetall(name)
        gate.reads += 1
        if gate.reads != gate.nth:
            return await super().hgetall(name)
        self.gate = None
        if gate.after_the_read:
            record = await super().hgetall(name)
            await gate.hold()
            return record
        await gate.hold()
        return await super().hgetall(name)


@pytest.fixture
def video_service(fake_video):
    return VideoService(fake_video.origin, VIDEO_SCOPE)


@pytest.fixture
def turn_provider():
    return FakeTransport()


@pytest.fixture
def realm():
    return TEST_PEOPLE_REALM


@pytest.fixture
def shared_stores():
    return replace(in_thread_stores(), async_redis=GatedRedis(server=FakeServer()))


@pytest.fixture
def lines():
    with captured("hopin", level="debug") as stream:
        yield stream


@pytest.fixture
def scene(person_token, scene):
    return scene


@pytest.fixture
def face(scene, fake_video):
    """The agent is joined and its video session is open."""
    video_token = accepted(scene, [FIRST])
    session = fake_video.sessions.wait_for(1)
    session.wait_for_update()
    return session, video_token


@pytest.fixture
def viewer(scene, face):
    return watcher(scene)


def settle(scene):
    scene.call.client.portal.call(asyncio.sleep, 0)


def seat_changes_by(scene, seat_changes, change):
    """Make the change of a seat and return once the call has told it."""
    seat_changes.clear()
    change()
    assert seat_changes.wait(10)
    settle(scene)


def leaves_the_call(scene, viewer, seat_changes):
    seat_changes_by(scene, seat_changes, lambda: viewer.seat.drop(code=1000))


def parks(scene, viewer, seat_changes):
    seat_changes_by(scene, seat_changes, viewer.seat.drop)


def parks_and_resumes(scene, viewer, seat_changes):
    parks(scene, viewer, seat_changes)
    resumes(scene, viewer)


def is_erased(scene, viewer, seat_changes):
    answer = erase(scene.call.client, viewer.subject, people_token(scene.call.issuer))
    assert answer.status_code == 200
    settle(scene)


SEAT_GOES = [
    pytest.param(leaves_the_call, id="it-leaves"),
    pytest.param(is_erased, id="it-is-removed"),
    pytest.param(parks, id="it-parks"),
    pytest.param(parks_and_resumes, id="it-parks-and-resumes"),
]


def session_ended_reasons(lines):
    return [line["reason"] for line in lines.events(ENDED_EVENT)]


def signed_out(scene, viewer):
    path = viewers_of(scene.joined["agent_id"], viewer.seat.participant_id)
    return scene.call.client.post(path, content=OFFER_SDP, headers=sign_headers(None))


def an_account_without_a_seat(scene, viewer):
    _, login = scene.call.member(groups=())
    return {"login": login, "seat_id": "no-such-seat"}


def a_seat_of_another_room(scene, viewer):
    _, login = scene.call.member(groups=())
    return {"login": login, "seat_id": scene.call.seat(login).participant_id}


def another_accounts_seat(scene, viewer):
    return {"seat_id": scene.member.participant_id}


def an_unknown_agent(scene, viewer):
    return {"agent_id": "0" * 32}


NOT_ADMITTED = [
    pytest.param(an_account_without_a_seat, id="an-account-without-a-seat-in-the-call"),
    pytest.param(a_seat_of_another_room, id="a-seat-of-another-room"),
    pytest.param(another_accounts_seat, id="another-accounts-seat"),
    pytest.param(an_unknown_agent, id="an-unknown-agent"),
]


class TestWhoMayHaveAViewer:
    def test_call_491_a_signed_out_browser_gets_401_and_the_service_is_not_called(self, scene, viewer, fake_video):
        """CALL-491."""
        answer = signed_out(scene, viewer)

        assert (answer.status_code, len(fake_video.offers)) == (401, 0)

    @pytest.mark.parametrize("asks_for", NOT_ADMITTED)
    def test_call_491_whoever_holds_no_seat_of_the_call_gets_404_and_the_service_is_not_called(
        self, scene, viewer, fake_video, asks_for
    ):
        """CALL-491."""
        answer = posts_offer(scene, viewer, **asks_for(scene, viewer))

        assert (answer.status_code, len(fake_video.offers)) == (404, 0)

    def test_call_491_a_parked_seat_gets_404_and_the_service_is_not_called(
        self, scene, viewer, fake_video, seat_changes
    ):
        """CALL-491."""
        parks(scene, viewer, seat_changes)

        answer = posts_offer(scene, viewer)

        assert (answer.status_code, len(fake_video.offers)) == (404, 0)

    def test_call_491_an_agent_without_an_open_session_gets_404_and_the_service_is_not_called(
        self, scene, viewer, face, fake_video, lines
    ):
        """CALL-491."""
        session, _ = face
        session.fail(RefusalCode.UNAVAILABLE)
        assert lines.wait_for(ENDED_EVENT, timeout=10)

        answer = posts_offer(scene, viewer)

        assert (answer.status_code, len(fake_video.offers)) == (404, 0)


class TestWhoGoesWhileItsPostIsUnderWay:
    @pytest.mark.parametrize("goes", SEAT_GOES)
    def test_call_493_a_seat_that_goes_while_the_service_answers_gets_404_and_the_viewer_is_ended(
        self, scene, viewer, fake_video, seat_changes, goes
    ):
        """CALL-493."""
        fake_video.adding.clear()
        post = PostedInTheBackground(scene, viewer)
        offer = fake_video.offers.wait_for(1)

        goes(scene, viewer, seat_changes)
        fake_video.adding.set()

        assert (post.answer().status_code, fake_video.ended_viewers()) == (404, [offer.viewer_id])

    @pytest.mark.parametrize("goes", SEAT_GOES[:3])
    def test_call_491_a_seat_that_goes_while_its_offer_arrives_gets_404_and_the_service_is_not_called(
        self, scene, viewer, fake_video, seat_changes, goes
    ):
        """CALL-491."""
        path = viewers_of(scene.joined["agent_id"], viewer.seat.participant_id)
        with scene.call.held_post(path, sign_headers(viewer.login), first=OFFER_SDP[:9], rest=OFFER_SDP[9:]) as post:
            goes(scene, viewer, seat_changes)

        assert (post.status, len(fake_video.offers)) == (404, 0)

    def test_call_491_a_session_that_ends_while_the_offer_arrives_gets_404_and_the_service_is_not_called(
        self, scene, viewer, face, fake_video, lines
    ):
        """CALL-491."""
        session, _ = face
        path = viewers_of(scene.joined["agent_id"], viewer.seat.participant_id)
        with scene.call.held_post(path, sign_headers(viewer.login), first=OFFER_SDP[:9], rest=OFFER_SDP[9:]) as post:
            session.fail(RefusalCode.UNAVAILABLE)
            assert lines.wait_for(ENDED_EVENT, timeout=10)

        assert (post.status, len(fake_video.offers)) == (404, 0)

    @pytest.mark.parametrize("after_the_read", [True, False], ids=["with-an-old-view", "with-a-read-that-raises"])
    def test_call_493_a_seat_that_leaves_while_its_admission_is_read_again_gets_404_and_the_viewer_is_ended(
        self, scene, viewer, fake_video, shared_stores, seat_changes, after_the_read
    ):
        """CALL-493."""
        fake_video.adding.clear()
        post = PostedInTheBackground(scene, viewer)
        offer = fake_video.offers.wait_for(1)
        # The read after the grant names the seat's record twice: to find its room and as a member of that room.
        gate = ReadGate(seat_key(viewer.seat.participant_id), 2, after_the_read=after_the_read)
        shared_stores.async_redis.gate = gate
        fake_video.adding.set()
        assert gate.asked.wait(10)

        leaves_the_call(scene, viewer, seat_changes)
        scene.call.client.portal.call(gate.release.set)

        assert (post.answer().status_code, fake_video.ended_viewers()) == (404, [offer.viewer_id])


class TestOneViewerASeat:
    def test_call_493_of_two_posts_at_once_the_second_is_served_and_the_first_ends_its_viewer_and_gets_404(
        self, scene, viewer, fake_video
    ):
        """CALL-493."""
        fake_video.adding.clear()
        first = PostedInTheBackground(scene, viewer)
        offer = fake_video.offers.wait_for(1)
        second = PostedInTheBackground(scene, viewer)
        fake_video.offers.wait_for(2)

        fake_video.adding.set()

        assert (first.answer().status_code, second.answer().status_code, fake_video.ended_viewers()) == (
            404,
            201,
            [offer.viewer_id],
        )

    def test_call_493_a_third_post_while_the_second_waits_for_the_older_end_is_served_and_the_second_calls_nothing(
        self, scene, viewer, fake_video
    ):
        """CALL-493."""
        assert posts_offer(scene, viewer).status_code == 201
        fake_video.ending.clear()
        second = PostedInTheBackground(scene, viewer)
        fake_video.ends.wait_for(1)

        path = viewers_of(scene.joined["agent_id"], viewer.seat.participant_id)
        with scene.call.held_post(path, sign_headers(viewer.login), first=OFFER_SDP[:9], rest=OFFER_SDP[9:]) as third:
            scene.call.client.portal.call(third.hand_over)
            scene.call.client.portal.call(anyio.wait_all_tasks_blocked)
            fake_video.ending.set()

        assert (second.answer().status_code, third.status, len(fake_video.offers), fake_video.ended_viewers()) == (
            404,
            201,
            2,
            [fake_video.offers[0].viewer_id],
        )


UNDELIVERABLE = [
    pytest.param(Reply(500), id="an-unexpected-status"),
    pytest.param(refused_reply(RefusalCode.UNAVAILABLE), id="a-refusal-that-is-not-not-found"),
]


class TestAnEndHopInCannotDeliver:
    @pytest.mark.parametrize("answer_of_the_service", UNDELIVERABLE)
    def test_call_494_a_delete_whose_end_cannot_be_delivered_gets_204_and_closes_the_session(
        self, scene, viewer, face, fake_video, lines, answer_of_the_service
    ):
        """CALL-494."""
        session, _ = face
        location = posts_offer(scene, viewer).headers["location"]
        fake_video.end_reply = answer_of_the_service

        answer = deletes_viewer(scene, viewer, location)

        session.wait_until_closed()
        assert (answer.status_code, session_ended_reasons(lines)) == (204, [VideoFailure.VIEWER_UNDELIVERED.value])

    def test_call_494_a_new_post_whose_older_viewer_cannot_be_ended_gets_404_and_closes_the_session(
        self, scene, viewer, face, fake_video, lines
    ):
        """CALL-494."""
        session, _ = face
        assert posts_offer(scene, viewer).status_code == 201
        fake_video.end_reply = Reply(500)

        answer = posts_offer(scene, viewer)

        session.wait_until_closed()
        assert (answer.status_code, len(fake_video.offers), session_ended_reasons(lines)) == (
            404,
            1,
            [VideoFailure.VIEWER_UNDELIVERED.value],
        )
