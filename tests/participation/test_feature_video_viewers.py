"""A seat's viewer of an agent's face at HopIn's real routes, relayed to a fake video service on a loopback port under a
fake issuer and a fake TURN provider."""

import asyncio
import threading
from dataclasses import replace

import anyio
import pytest
from fakeredis import FakeAsyncRedis, FakeServer
from logline.testing import captured
from video_client.wire import AUTHORIZATION_HEADER, MAX_OFFER_BYTES, WORKLOAD_TOKEN_HEADER, RefusalCode

from hopin.agent import video_viewers
from hopin.agent.video_settings import VideoService
from hopin.participation.vocabulary import VOICE_PATH, VideoFailure, ViewerRelayFailure
from hopin.rooms.reference import room_reference
from hopin.signaling.call_store import seat_key
from tests.participation.support.scene_ends import leaves
from tests.participation.support.video_scene import (
    ENDED_EVENT,
    FIRST,
    OFFER_SDP,
    VIDEO_SCOPE,
    PostedInTheBackground,
    Watcher,
    accepted,
    deletes_viewer,
    posts_offer,
    resumes,
    sign_headers,
    viewers_of,
    watcher,
)
from tests.support.fake_turn import FakeTransport
from tests.support.fake_video import ANSWER_SDP, Reply, refused_reply
from tests.support.in_thread_stores import in_thread_stores
from tests.support.issuer import TOKEN_LIFETIME_SECONDS
from tests.support.log_fields import is_logged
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


def errors_of(lines):
    return [line for line in lines.all() if line["level"] in {"error", "critical"}]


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

    def test_call_494_a_granted_viewer_the_seat_may_no_longer_have_and_hopin_cannot_end_closes_the_session(
        self, scene, viewer, face, fake_video, seat_changes, lines
    ):
        """CALL-494."""
        session, _ = face
        fake_video.adding.clear()
        fake_video.end_reply = Reply(500)
        post = PostedInTheBackground(scene, viewer)
        fake_video.offers.wait_for(1)

        leaves_the_call(scene, viewer, seat_changes)
        fake_video.adding.set()

        assert post.answer().status_code == 404
        session.wait_until_closed()
        assert session_ended_reasons(lines) == [VideoFailure.VIEWER_UNDELIVERED.value]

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


LAPSING_SECONDS = 100


@pytest.fixture
def lapsing_video_token(scene):
    """The issuer grants the video token for a lifetime no other token of the scene has."""
    scene.call.issuer.exchange_answer_members["expires_in"] = LAPSING_SECONDS


def two_watchers_of_the_face(scene):
    watchers = watcher(scene), watcher(scene)
    for each in watchers:
        assert posts_offer(scene, each).status_code == 201
    return watchers


def refused_codes(lines):
    return [line["code"] for line in lines.events(video_viewers.VIEWER_REFUSED_EVENT)]


def fails_the_workload_grant(scene, issuer_clock):
    """The workload token held runs out and the issuer grants no further one."""
    scene.call.issuer.service_accounts_enabled = False
    issuer_clock.advance(TOKEN_LIFETIME_SECONDS)


class TestAViewerIsRelayed:
    def test_call_492_a_post_answers_201_with_the_services_answer_under_a_viewer_path_of_hopins_own(
        self, scene, viewer, fake_video
    ):
        """CALL-492."""
        answer = posts_offer(scene, viewer)

        path = viewers_of(scene.joined["agent_id"], viewer.seat.participant_id)
        [offer] = fake_video.offers
        location = answer.headers["location"]
        assert (
            answer.status_code,
            answer.headers["content-type"],
            answer.headers["cache-control"],
            answer.content,
            location.startswith(f"{path}/"),
            offer.viewer_id in location,
        ) == (201, "application/sdp", "no-store", ANSWER_SDP, True, False)

    def test_call_492_the_service_gets_the_offer_under_the_agents_video_token_and_hopins_workload_token(
        self, scene, face, viewer, fake_video
    ):
        """CALL-492."""
        session, video_token = face

        posts_offer(scene, viewer)

        [offer] = fake_video.offers
        headers = {name.lower(): value for name, value in offer.headers.items()}
        assert (
            offer.session_id,
            offer.offer,
            headers[AUTHORIZATION_HEADER.lower()],
            headers[WORKLOAD_TOKEN_HEADER.lower()],
        ) == ("service-session-1", OFFER_SDP, f"Bearer {video_token}", session.header(WORKLOAD_TOKEN_HEADER))

    def test_call_492_one_account_with_two_seats_holds_a_viewer_for_each(self, scene, viewer, fake_video):
        """CALL-492, CALL-493."""
        second = Watcher(viewer.subject, viewer.login, scene.call.seat(viewer.login, scene.owner.room_id))

        answers = [posts_offer(scene, viewer), posts_offer(scene, second)]

        assert ([answer.status_code for answer in answers], fake_video.ended_viewers()) == ([201, 201], [])

    @pytest.mark.parametrize(
        ("content_type", "status", "offers"),
        [
            pytest.param("application/json", 415, 0, id="another-type"),
            pytest.param(None, 415, 0, id="no-type"),
            pytest.param("Application/SDP; charset=utf-8", 201, 1, id="sdp-with-a-parameter"),
        ],
    )
    def test_call_492_only_an_offer_of_the_sdp_media_type_is_relayed(
        self, scene, viewer, fake_video, content_type, status, offers
    ):
        """CALL-492."""
        answer = posts_offer(scene, viewer, content_type=content_type)

        assert (answer.status_code, len(fake_video.offers)) == (status, offers)


class TestTheBodyLimit:
    def test_call_492_an_offer_above_the_default_limit_and_within_the_viewers_is_relayed(
        self, scene, viewer, fake_video
    ):
        """CALL-492."""
        offer = OFFER_SDP + b"a=x\r\n" * 2000

        answer = posts_offer(scene, viewer, offer=offer)

        assert (answer.status_code, fake_video.offers[0].offer) == (201, offer)

    @pytest.mark.parametrize(
        "body",
        [
            pytest.param(lambda offer: offer, id="of-a-declared-length"),
            pytest.param(lambda offer: iter([offer]), id="streamed"),
        ],
    )
    def test_call_492_an_offer_above_the_viewers_limit_gets_413_and_the_service_is_not_called(
        self, scene, viewer, fake_video, body
    ):
        """CALL-492."""
        answer = posts_offer(scene, viewer, offer=body(b"x" * (MAX_OFFER_BYTES + 1)))

        assert (answer.status_code, len(fake_video.offers)) == (413, 0)

    def test_another_path_keeps_its_limit(self, scene, viewer):
        answer = scene.call.client.post(VOICE_PATH, content=b"x" * 5000, headers=sign_headers(viewer.login))

        assert answer.status_code == 413


class TestADelete:
    def test_call_491_a_delete_gets_204_and_the_viewer_is_ended_at_the_service(self, scene, viewer, fake_video):
        """CALL-491."""
        location = posts_offer(scene, viewer).headers["location"]

        answer = deletes_viewer(scene, viewer, location)

        assert (answer.status_code, fake_video.ended_viewers()) == (204, [fake_video.offers[0].viewer_id])

    @pytest.mark.parametrize(
        "names",
        [
            pytest.param(lambda older, newer: older, id="an-older-viewer"),
            pytest.param(
                lambda older, newer: newer.rsplit("/", 1)[0] + "/no%20such%20viewer", id="an-id-that-cannot-be-one"
            ),
        ],
    )
    def test_call_493_a_delete_of_a_viewer_the_seat_does_not_hold_gets_404_and_the_held_one_lives(
        self, scene, viewer, fake_video, names
    ):
        """CALL-493."""
        older = posts_offer(scene, viewer).headers["location"]
        newer = posts_offer(scene, viewer).headers["location"]

        answer = deletes_viewer(scene, viewer, names(older, newer))

        assert (answer.status_code, fake_video.ended_viewers()) == (404, [fake_video.offers[0].viewer_id])

    def test_call_491_a_delete_of_another_seats_viewer_gets_404_and_the_viewer_lives(self, scene, viewer, fake_video):
        """CALL-491."""
        other = watcher(scene)
        location = posts_offer(scene, viewer).headers["location"]
        assert posts_offer(scene, other).status_code == 201
        viewer_id = location.rsplit("/", 1)[1]
        of_the_other = f"{viewers_of(scene.joined['agent_id'], other.seat.participant_id)}/{viewer_id}"

        answers = [deletes_viewer(scene, other, of_the_other), deletes_viewer(scene, other, location)]

        assert ([answer.status_code for answer in answers], fake_video.ended_viewers()) == ([404, 404], [])

    def test_call_494_an_end_the_service_answers_not_found_gets_204_and_the_session_stays(
        self, scene, viewer, face, fake_video, lines
    ):
        """CALL-494."""
        session, _ = face
        location = posts_offer(scene, viewer).headers["location"]
        fake_video.end_reply = refused_reply(RefusalCode.NOT_FOUND)

        answer = deletes_viewer(scene, viewer, location)

        assert (answer.status_code, session.is_closed(), session_ended_reasons(lines)) == (204, False, [])


class TestAnEndThatFindsNoToken:
    def test_call_494_an_end_that_gets_no_workload_token_closes_the_session(
        self, scene, viewer, face, fake_video, lines, issuer_clock
    ):
        """CALL-494."""
        session, _ = face
        location = posts_offer(scene, viewer).headers["location"]
        fails_the_workload_grant(scene, issuer_clock)

        answer = deletes_viewer(scene, viewer, location)

        session.wait_until_closed()
        assert (answer.status_code, fake_video.ended_viewers(), session_ended_reasons(lines)) == (
            204,
            [],
            [VideoFailure.VIEWER_UNDELIVERED.value],
        )

    def test_call_494_an_end_past_its_bound_closes_the_session(
        self, scene, viewer, face, fake_video, lines, monkeypatch
    ):
        """CALL-494."""
        session, _ = face
        location = posts_offer(scene, viewer).headers["location"]
        monkeypatch.setattr(video_viewers, "VIEWER_END_SECONDS", 0.3)
        fake_video.ending.clear()

        answer = deletes_viewer(scene, viewer, location)

        session.wait_until_closed()
        assert (answer.status_code, session_ended_reasons(lines)) == (204, [VideoFailure.VIEWER_UNDELIVERED.value])


class TestTheSeatsGoingEndsItsViewers:
    @pytest.mark.parametrize("goes", SEAT_GOES[:3])
    def test_call_493_a_seat_that_goes_has_its_viewer_ended_and_the_session_stays(
        self, scene, viewer, face, fake_video, seat_changes, goes
    ):
        """CALL-493."""
        session, _ = face
        assert posts_offer(scene, viewer).status_code == 201

        goes(scene, viewer, seat_changes)

        end = fake_video.ends.wait_for(1)
        assert (end.viewer_id, session.is_closed()) == (fake_video.offers[0].viewer_id, False)

    def test_call_494_two_seats_that_leave_with_no_end_delivered_close_the_session_once(
        self, scene, face, fake_video, seat_changes, lines
    ):
        """CALL-494."""
        session, _ = face
        watchers = two_watchers_of_the_face(scene)
        fake_video.end_reply = Reply(500)
        fake_video.ending.clear()

        for each in watchers:
            leaves_the_call(scene, each, seat_changes)
        fake_video.ends.wait_for(2)
        fake_video.ending.set()

        session.wait_until_closed()
        assert lines.wait_for(ENDED_EVENT, timeout=10)
        settle(scene)
        assert (session_ended_reasons(lines), errors_of(lines)) == ([VideoFailure.VIEWER_UNDELIVERED.value], [])

    def test_call_494_an_agent_that_leaves_while_an_end_is_under_way_closes_the_session_once(
        self, scene, viewer, face, fake_video, seat_changes, lines
    ):
        """CALL-494."""
        session, _ = face
        assert posts_offer(scene, viewer).status_code == 201
        fake_video.end_reply = Reply(500)
        fake_video.ending.clear()
        leaves_the_call(scene, viewer, seat_changes)
        fake_video.ends.wait_for(1)

        leaves(scene)
        session.wait_until_closed()
        fake_video.ending.set()

        assert lines.wait_for(ENDED_EVENT, timeout=10)
        scene.call.client.portal.call(anyio.wait_all_tasks_blocked)
        assert ([line["outcome"] for line in lines.events(ENDED_EVENT)], errors_of(lines)) == (["ok"], [])


SESSION_ENDS = [
    pytest.param(lambda scene, session: session.fail(RefusalCode.UNAVAILABLE), id="with-an-error"),
    pytest.param(lambda scene, session: leaves(scene), id="with-the-agents-place"),
    pytest.param(lambda scene, session: scene.call.pass_time(LAPSING_SECONDS), id="with-the-tokens-lapse"),
]


@pytest.mark.usefixtures("lapsing_video_token")
@pytest.mark.parametrize("ends", SESSION_ENDS)
class TestTheSessionEndsWithViewers:
    def test_call_493_a_post_under_way_gets_404_and_nothing_is_left_to_end(
        self, scene, viewer, face, fake_video, lines, ends
    ):
        """CALL-493."""
        session, _ = face
        fake_video.adding.clear()
        post = PostedInTheBackground(scene, viewer)
        fake_video.offers.wait_for(1)

        ends(scene, session)
        assert lines.wait_for(ENDED_EVENT, timeout=10)
        fake_video.adding.set()

        assert (post.answer().status_code, fake_video.ended_viewers()) == (404, [])

    def test_call_493_a_held_viewer_is_forgotten_and_a_delete_of_it_gets_404(
        self, scene, viewer, face, fake_video, lines, ends
    ):
        """CALL-493."""
        session, _ = face
        location = posts_offer(scene, viewer).headers["location"]

        ends(scene, session)
        assert lines.wait_for(ENDED_EVENT, timeout=10)
        answer = deletes_viewer(scene, viewer, location)

        assert (answer.status_code, fake_video.ended_viewers()) == (404, [])


class TestARefusedOffer:
    @pytest.mark.parametrize("code", [code for code in RefusalCode if code is not RefusalCode.NOT_FOUND])
    def test_call_496_a_refusal_gets_503_with_one_line_and_leaves_the_session(
        self, scene, viewer, face, fake_video, lines, code
    ):
        """CALL-496."""
        session, _ = face
        fake_video.add_reply = refused_reply(code)

        answer = posts_offer(scene, viewer)

        [line] = lines.events(video_viewers.VIEWER_REFUSED_EVENT)
        assert (answer.status_code, answer.content, line["code"], session.is_closed()) == (503, b"", code.value, False)
        assert (line["agent_id"], line["room_ref"]) == (
            scene.joined["agent_id"],
            room_reference(scene.owner.room_id),
        )

    def test_call_494_a_session_the_service_no_longer_knows_gets_404_and_ends_with_gone(
        self, scene, viewer, face, fake_video, lines
    ):
        """CALL-494."""
        session, _ = face
        fake_video.add_reply = refused_reply(RefusalCode.NOT_FOUND)

        answer = posts_offer(scene, viewer)

        session.wait_until_closed()
        assert (answer.status_code, refused_codes(lines), session_ended_reasons(lines)) == (
            404,
            [RefusalCode.NOT_FOUND.value],
            [VideoFailure.GONE.value],
        )


def is_unreachable(scene, fake_video, issuer_clock):
    fake_video.stop_accepting()


def has_no_kept_token(scene, fake_video, issuer_clock):
    """The token's lifetime is over and its lapse has not run yet."""
    scene.call.scheduler.skip(LAPSING_SECONDS)


def has_no_workload_token(scene, fake_video, issuer_clock):
    fails_the_workload_grant(scene, issuer_clock)


class TestAnOfferHopInCannotRelay:
    @pytest.mark.usefixtures("lapsing_video_token")
    @pytest.mark.parametrize(
        ("break_it", "code"),
        [
            pytest.param(is_unreachable, ViewerRelayFailure.UNREACHABLE, id="nothing-listens"),
            pytest.param(has_no_kept_token, ViewerRelayFailure.TOKEN_MISSING, id="no-kept-token"),
            pytest.param(has_no_workload_token, ViewerRelayFailure.WORKLOAD_TOKEN_REFUSED, id="no-workload-token"),
        ],
    )
    def test_call_496_an_offer_that_cannot_be_relayed_gets_503_with_one_line_and_leaves_the_session(
        self, scene, viewer, face, fake_video, lines, issuer_clock, break_it, code
    ):
        """CALL-496."""
        session, _ = face
        break_it(scene, fake_video, issuer_clock)

        answer = posts_offer(scene, viewer)

        assert (answer.status_code, refused_codes(lines), session.is_closed(), len(fake_video.offers)) == (
            503,
            [code.value],
            False,
            0,
        )

    @pytest.mark.parametrize(
        ("reply", "code"),
        [
            pytest.param(Reply(500), ViewerRelayFailure.UNEXPECTED_STATUS, id="an-unexpected-status"),
            pytest.param(
                Reply(201, b"v=0", "application/sdp", "/elsewhere"),
                ViewerRelayFailure.MALFORMED,
                id="a-viewer-path-that-is-none",
            ),
            pytest.param(
                Reply(201, b"v=0", "application/sdp", unsent_bytes=100),
                ViewerRelayFailure.CUT,
                id="an-answer-cut-off",
            ),
            pytest.param(
                Reply(201, b"v" * (video_viewers.VIEWER_ANSWER_MAX_BYTES + 1), "application/sdp"),
                ViewerRelayFailure.OVER_CAP,
                id="an-answer-above-the-cap",
            ),
        ],
    )
    def test_call_494_an_outcome_after_which_a_viewer_may_exist_gets_503_and_closes_the_session(
        self, scene, viewer, face, fake_video, lines, reply, code
    ):
        """CALL-494."""
        session, _ = face
        fake_video.add_reply = reply

        answer = posts_offer(scene, viewer)

        session.wait_until_closed()
        assert (answer.status_code, refused_codes(lines), session_ended_reasons(lines)) == (
            503,
            [code.value],
            [VideoFailure.VIEWER_UNDELIVERED.value],
        )

    def test_call_494_an_answer_past_its_bound_gets_503_and_closes_the_session(
        self, scene, viewer, face, fake_video, lines, monkeypatch
    ):
        """CALL-494."""
        session, _ = face
        monkeypatch.setattr(video_viewers, "VIEWER_ADD_SECONDS", 0.3)
        fake_video.adding.clear()

        answer = posts_offer(scene, viewer)

        session.wait_until_closed()
        assert (answer.status_code, refused_codes(lines), session_ended_reasons(lines)) == (
            503,
            [ViewerRelayFailure.PAST_DEADLINE.value],
            [VideoFailure.VIEWER_UNDELIVERED.value],
        )


class TestNothingSecretLeaves:
    def test_call_495_no_token_service_id_offer_or_answer_reaches_a_line_or_the_browser(
        self, scene, face, viewer, fake_video, lines
    ):
        """CALL-495."""
        _, video_token = face
        granted = posts_offer(scene, viewer)
        deletes_viewer(scene, viewer, granted.headers["location"])
        fake_video.add_reply = refused_reply(RefusalCode.BUSY)
        refused = posts_offer(scene, viewer)
        workload = fake_video.sessions[0].header(WORKLOAD_TOKEN_HEADER)
        secrets_of_hopin = (video_token, workload, scene.token, "service-session", "service-viewer")

        assert [
            secret for secret in (*secrets_of_hopin, "offer-marker", "answer-marker") if is_logged(lines, secret)
        ] == []
        browser_saw = [f"{dict(answer.headers)} {answer.text}" for answer in (granted, refused)]
        assert [secret for secret in secrets_of_hopin if any(secret in seen for seen in browser_saw)] == []


class TestNoRoute:
    def post_of_an_offer_of(self, scene, viewer, length):
        path = viewers_of("0" * 32, viewer.seat.participant_id)
        return scene.call.client.post(path, content=b"x" * length, headers=sign_headers(viewer.login))


class TestTheOriginUnset(TestNoRoute):
    @pytest.fixture
    def video_service(self):
        return None

    def test_call_491_a_post_gets_404_and_no_larger_body_is_taken(self, scene, fake_video):
        """CALL-491."""
        viewer = watcher(scene)

        answers = [self.post_of_an_offer_of(scene, viewer, length) for length in (10, 5000)]

        assert ([answer.status_code for answer in answers], len(fake_video.offers)) == ([404, 413], 0)


class TestTurnOff(TestNoRoute):
    @pytest.fixture
    def turn_provider(self):
        return None

    def test_call_491_a_post_within_the_viewers_limit_gets_404(self, scene):
        """CALL-491."""
        answer = self.post_of_an_offer_of(scene, watcher(scene), 5000)

        assert answer.status_code == 404


class TestSpeakingOff(TestNoRoute):
    @pytest.fixture
    def speaking_service(self):
        return None

    def test_call_491_a_post_within_the_viewers_limit_gets_404(self, scene):
        """CALL-491."""
        answer = self.post_of_an_offer_of(scene, watcher(scene), 5000)

        assert answer.status_code == 404
