"""The scene of an agent that accepts with a video look: the audience its session's token is exchanged for, the accept
that opens the session, and the same agent's accept in a second call."""

from agents.member import STANDING_URI

from hopin.participation.vocabulary import ParticipationSignal
from tests.participation.support.figure_scene import JOINED, accept_invitation, accept_with
from tests.support.dialed_call import LISTEN_TIMEOUT_SECONDS, RESOURCE_UPDATED
from tests.support.issuer import TOKEN_EXCHANGE_GRANT, next_token

VIDEO_SCOPE = "video-service-audience"
ENDED_EVENT = "video_session.ended"
ESTABLISHED = "mozart"
OTHER = "salieri"
FIRST = {"kind": "video", "name": ESTABLISHED}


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


def exchanges_for(call, scope):
    return [
        request
        for request in call.issuer.requests
        if request.form["grant_type"] == TOKEN_EXCHANGE_GRANT and request.form["scope"] == scope
    ]
