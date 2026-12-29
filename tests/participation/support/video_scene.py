"""The scene of an agent that accepts with a video look: the audience its session's token is exchanged for, the accept
that opens the session, the same agent's accept in a second call, and a further seat that watches the agent's face."""

import asyncio
import secrets
import threading
from dataclasses import dataclass
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from starlette.requests import Request
from video_client.wire import CallerTokens

from hopin.agent import video_session, video_viewers
from hopin.agent.video_settings import VideoService
from hopin.agent.video_viewers import ViewerRelay, ViewerRoutes
from hopin.config.constants import WEBSOCKET_PATH
from hopin.participation.vocabulary import VIDEO_VIEWER_PATH, ParticipationSignal, VideoEnd, VideoFailure
from tests.participation.support.figure_scene import JOINED, accept_invitation, accept_with
from tests.participation.support.people import person_named, room_of
from tests.participation.support.speaking_scene import CLIENT_CREDENTIALS_GRANT
from tests.participation.support.windows import dial
from tests.support.fake_turn import FakeTransport
from tests.support.issuer import TOKEN_EXCHANGE_GRANT, hold_grants, next_token
from tests.support.sign_in_settings import TEST_PEOPLE_REALM
from tests.support.signed_in import SignedInMember, handshake_headers

if TYPE_CHECKING:
    from tests.support.dialed_call import Seat

VIDEO_SCOPE = "video-service-audience"
ENDED_EVENT = "video_session.ended"
ESTABLISHED = "mozart"
OTHER = "salieri"
FIRST = {"kind": "video", "name": ESTABLISHED}
# A lifetime no other token of the scene has, so that moving the clock by it lapses the video token alone.
LAPSING_SECONDS = 100


@pytest.mark.speaks_through_fake_speech
class AtThePeopleRoutesWithVideo:
    """A test class whose HopIn opens video sessions on the fake service and answers the people routes."""

    @pytest.fixture
    def realm(self):
        return TEST_PEOPLE_REALM

    @pytest.fixture
    def video_service(self, fake_video):
        return VideoService(fake_video.origin, VIDEO_SCOPE)

    @pytest.fixture
    def turn_provider(self):
        return FakeTransport()

    @pytest.fixture
    def viewer(self, scene, face):
        """A further seat in the owner's call, once the module's `face` has opened the agent's session."""
        return watcher(scene)

    @pytest.fixture
    def lapsing_video_token(self, scene):
        """The issuer grants the video token for a lifetime of `LAPSING_SECONDS`."""
        scene.call.issuer.exchange_answer_members["expires_in"] = LAPSING_SECONDS


def accepted(scene, looks):
    """The member adds the agent and it accepts with the looks; the open starts when the app's scheduler runs. The
    access token the exchange for the video audience is answered with."""
    assert not accept_with(scene, looks=looks).is_error
    scene.joined = scene.owner.frame_of_type(JOINED)
    video_token = next_token(scene.call.issuer.exchange_answer_members)
    scene.call.pass_time(0)
    return video_token


def accepts_in_a_second_call(scene, looks):
    """The owner takes a seat in a call of their own and adds the agent there, which accepts with the looks; that seat.
    The open starts when the app's scheduler runs."""
    key = next(
        offer["agent_key"]
        for frame in scene.member.received
        if frame["type"] == ParticipationSignal.AGENT_OFFERS.value
        for offer in frame["offers"]
    )
    second = scene.call.seat(scene.owner_login)
    scene.add_awaiting_invitation(key, seat=second, name=scene.agent_name)
    assert not accept_invitation(scene, looks=looks).is_error
    return second


def held_back(gate, call, fake_video, turn_gate=None):
    """Hold one step of the open back; what lets it go on and what is set once the open has asked it. The exchange and
    the grant are held for the video's scope alone, so the sentence's own grants pass."""
    match gate:
        case "health":
            fake_video.health_open.clear()
            return fake_video.health_open.set, fake_video.health_asked
        case "exchange":
            hold = hold_grants(call.issuer, TOKEN_EXCHANGE_GRANT, scope=VIDEO_SCOPE)
            return hold.release.set, hold.parked
        case "grant":
            hold = hold_grants(call.issuer, CLIENT_CREDENTIALS_GRANT, scope=VIDEO_SCOPE)
            return hold.release.set, hold.parked
        case "turn":
            turn_gate.issuing.clear()
            return turn_gate.issuing.set, turn_gate.asked
        case _:
            fake_video.opening.clear()
            return fake_video.opening.set, fake_video.upgrade_asked


def two_openings_on_one_exchange(scene, looks, openings_started):
    """The agent accepted in the owner's call and in a second one while the exchange for the video audience is held
    back, so one opening runs the exchange and the other waits for it. What lets the exchange go on and sees both
    openings out."""
    hold = hold_grants(scene.call.issuer, TOKEN_EXCHANGE_GRANT, scope=VIDEO_SCOPE)
    assert not accept_with(scene, looks=looks).is_error
    first = threading.Thread(target=scene.call.pass_time, args=(0,))
    first.start()
    assert hold.parked.wait(10)
    accepts_in_a_second_call(scene, looks)
    second = threading.Thread(target=scene.call.pass_time, args=(0,))
    second.start()
    assert openings_started.acquire(timeout=10)
    assert openings_started.acquire(timeout=10)
    scene.call.run_until_blocked()

    def go_on():
        hold.release.set()
        first.join(10)
        second.join(10)

    return go_on


async def dialed_with_an_open_video(participation, browser):
    """The browser's person dials an agent in, which holds an open stub video session at the participation feature; the
    agent and the attempt that opened the session."""
    await dial(participation, browser)
    looks = participation.video_looks
    agent = looks.joined(person_named(browser.name), room_of(browser))
    attempt = looks.attempt(agent)
    looks.opened(agent, SimpleNamespace(close=lambda: None, listen=lambda listener: None), attempt)
    return agent, attempt


async def opened_on(fake_video, ended, closed, tasks):
    """A session opened on the fake as the connector opens one, its connection and the fake's side of it."""
    opened = await video_session.open_connection(fake_video.origin, ESTABLISHED, {}, [])
    assert not isinstance(opened, VideoFailure), opened
    session = video_session.OpenSession(opened, ended, closed, tasks, _end_no_viewer)
    service = await asyncio.to_thread(fake_video.sessions.wait_for, len(fake_video.sessions))
    return session, opened.connection, service


async def _end_no_viewer(_session_id, _viewer_id):
    return True


def exchanges_for(call, scope):
    return [
        request
        for request in call.issuer.requests
        if request.form["grant_type"] == TOKEN_EXCHANGE_GRANT and request.form["scope"] == scope
    ]


# The offer a browser posts; its last line marks it, so a test finds it wherever it travels.
OFFER_SDP = b"v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\na=offer-marker\r\n"
SDP = "application/sdp"


@dataclass
class Watcher:
    """A person in the owner's call who is neither its owner nor the agent's sponsor: their login and their seat."""

    subject: str
    login: SignedInMember
    seat: Seat


def watcher(scene):
    """A further person takes a seat in the owner's call; returns once the app has handled the join."""
    subject = f"watcher-{secrets.token_hex(4)}"
    _, login = scene.call.member(subject=subject, groups=())
    seat = scene.call.seat(login, scene.owner.room_id)
    # The join logs on a thread, which the app counts as blocked, so only the answer to a later frame says it is done.
    seat.settle_as_guest()
    scene.call.run_until_blocked()
    return Watcher(subject, login, seat)


def viewers_of(agent_id, seat_id):
    """The path a seat posts its offer for the agent's face to."""
    return f"{VIDEO_VIEWER_PATH}/{agent_id}/{seat_id}"


def sign_headers(login, content_type=SDP):
    """The headers a signed-in browser posts an offer with."""
    return handshake_headers(login) | ({} if content_type is None else {"content-type": content_type})


def posts_offer(scene, viewer, *, offer=OFFER_SDP, content_type=SDP, agent_id=None, login=None, seat_id=None):
    """The watcher's seat posts an offer for the agent's face; the answer."""
    path = viewers_of(agent_id or scene.joined["agent_id"], seat_id or viewer.seat.participant_id)
    return scene.call.client.post(path, content=offer, headers=sign_headers(login or viewer.login, content_type))


def deletes_viewer(scene, viewer, location, *, login=None):
    return scene.call.client.delete(location, headers=handshake_headers(login or viewer.login))


class PostedInTheBackground:
    """An offer posted while the test goes on; `answer` waits for the response."""

    def __init__(self, scene, viewer, **options):
        self._answers = []
        self._thread = threading.Thread(target=lambda: self._answers.append(posts_offer(scene, viewer, **options)))
        self._thread.start()

    def answer(self):
        self._thread.join(10)
        [answer] = self._answers
        return answer


def resumes(scene, viewer):
    """The watcher's page reconnects and resumes its parked seat."""
    viewer.seat.resume(
        scene.call.sockets.enter_context(
            scene.call.client.websocket_connect(WEBSOCKET_PATH, headers=handshake_headers(viewer.login))
        )
    )


class _RelayWithTokens(ViewerRelay):
    """The relay to the fake service, with tokens of its own: a scene without an issuer has none to ask for."""

    def __init__(self, origin):
        super().__init__(VideoService(origin, VIDEO_SCOPE), None, None)

    async def tokens_of(self, person):
        return CallerTokens(workload_token="workload-token", person_token="person-token")


def viewer_routes(participation, origin, monkeypatch):
    """HopIn's two viewer routes over the fake service at `origin`, for a request that names its own account, which
    stands in for the session gate."""
    monkeypatch.setattr(video_viewers, "admitted_user", lambda request: SimpleNamespace(id=request.scope["account"]))
    return ViewerRoutes(_RelayWithTokens(origin), lambda: participation)


def _viewer_request(account, method, body=b""):
    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    scope = {"type": "http", "method": method, "account": account, "headers": [(b"content-type", SDP.encode())]}
    return Request(scope, receive)


class ViewingSeat:
    """A browser's seat at an agent's face: the viewer it takes at the viewer routes, and what its page reports."""

    def __init__(self, routes, browser, agent_id):
        self.browser = browser
        self.agent_id = agent_id
        self._routes = routes
        self._account = person_named(browser.name).subject
        self._viewer_id = None

    async def takes_a_viewer(self):
        request = _viewer_request(self._account, "POST", OFFER_SDP)
        answer = await self._routes.start(request, self.agent_id, self.browser.peer_id)
        assert answer.status_code == 201
        self._viewer_id = answer.headers["location"].rsplit("/", 1)[1]

    async def ends_its_viewer(self):
        request = _viewer_request(self._account, "DELETE")
        await self._routes.end(request, self.agent_id, self.browser.peer_id, self._viewer_id)

    async def reports_shown(self):
        await self.browser.say(shown_report(self.agent_id))

    async def reports_hidden(self):
        await self.browser.say(hidden_report(self.agent_id))

    async def reports_the_end(self):
        await self.browser.say(report(self.agent_id))

    async def watches(self):
        await self.takes_a_viewer()
        await self.reports_shown()


def report(agent_id, code=VideoEnd.CLOSED.value):
    return {"type": ParticipationSignal.AGENT_VIDEO_ENDED.value, "agent_id": agent_id, "code": code}


def shown_report(agent_id):
    return {"type": ParticipationSignal.AGENT_VIDEO_SHOWN.value, "agent_id": agent_id}


def hidden_report(agent_id):
    return {"type": ParticipationSignal.AGENT_VIDEO_HIDDEN.value, "agent_id": agent_id}
