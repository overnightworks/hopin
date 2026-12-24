"""The scene of an agent that accepts with a video look: the audience its session's token is exchanged for, the accept
that opens the session, and the same agent's accept in a second call."""

import asyncio
import json
import threading

import pytest
from agents.member import STANDING_URI

from hopin.agent.video_settings import VideoService
from hopin.participation.vocabulary import ParticipationSignal
from tests.participation.support.figure_scene import JOINED, accept_invitation, accept_with
from tests.participation.support.speaking_scene import CLIENT_CREDENTIALS_GRANT
from tests.support.dialed_call import LISTEN_TIMEOUT_SECONDS, RESOURCE_UPDATED
from tests.support.fake_turn import FakeTransport, provider_answer
from tests.support.issuer import TOKEN_EXCHANGE_GRANT, hold_grants, next_token
from tests.support.sign_in_settings import TEST_PEOPLE_REALM

VIDEO_SCOPE = "video-service-audience"
ENDED_EVENT = "video_session.ended"
ESTABLISHED = "mozart"
OTHER = "salieri"
FIRST = {"kind": "video", "name": ESTABLISHED}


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
        return FakeTransport(body=json.dumps(provider_answer()).encode())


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
    with scene.call.open_listen(scene.token, [STANDING_URI]) as standing_changed:
        second.send({"type": ParticipationSignal.AGENT_ADD.value, "agent_key": key})
        assert standing_changed.wait_for(RESOURCE_UPDATED, LISTEN_TIMEOUT_SECONDS)
    second.until_offer_pending(scene.agent_name)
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
    scene.call.client.portal.call(asyncio.sleep, 0)

    def go_on():
        hold.release.set()
        first.join(10)
        second.join(10)

    return go_on


def exchanges_for(call, scope):
    return [
        request
        for request in call.issuer.requests
        if request.form["grant_type"] == TOKEN_EXCHANGE_GRANT and request.form["scope"] == scope
    ]
