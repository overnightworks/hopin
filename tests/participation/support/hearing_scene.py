"""What the hearing route's tests share: the hearing's scope, the agent's window read through the real `/mcp`, the
endings the route logs, a sentence the service finished and the hops that end not heard."""

import json
import secrets
from contextlib import contextmanager
from http import HTTPStatus

import pytest
from agents.member import LEASE_SECONDS
from speech_client.hearing import HearingSession
from speech_client.realtime_wire import TranscriptDelta, error_event
from speech_client.testing import BareAnswer, Close, Drop, NoAnswer, RefusalAnswer, Say
from speech_client.wire import RefusalCode, refusal

from hopin.participation.vocabulary import HearingClose, HearingFailure, HoldOutcome, ParticipationSignal
from tests.participation.support.speaking import hold_report
from tests.support.hearing_socket import (
    ITEM,
    SOUND,
    a_sentence,
    a_voice_that_lasts,
    closed_with,
    hop,
    hop_held_until,
    session_number,
    wait_for_audio,
)
from tests.support.waiting import wait_for

AUDIENCE_SCOPE = "speech-audience"


async def heard(participation, seat, text, began_at=0.0, *, ends_turn=True):
    """The speech service's finished sentence of the seat, under an item id of its own; `ends_turn` unless a later item
    of the seat stands."""
    item_id = f"item_{secrets.token_hex(4)}"
    await participation.heard(seat, text, began_at=began_at, item_id=item_id, ends_turn=ends_turn)


def frames_taken_by_the_client(monkeypatch):
    """The sound frames the route hands the speech client from here on, each listed once the client took it."""
    taken = []
    send = HearingSession.send

    def take(session, pcm):
        send(session, pcm)
        taken.append(pcm)

    monkeypatch.setattr(HearingSession, "send", take)
    return taken


def entries_of(scene, token=None, room_id=None):
    answer = scene.call.window(
        scene.token if token is None else token, scene.owner.room_id if room_id is None else room_id
    )
    return json.loads(answer["result"]["contents"][0]["text"])["entries"]


def lose_the_held_token(scene):
    """The agent keeps calling within its lease, the issuer refuses each new exchange, and the token it held lapses."""
    scene.call.issuer.standard_token_exchange_enabled = False
    for _ in range(3):
        scene.call.pass_time(LEASE_SECONDS - 1)
        scene.standings()


def endings_of(lines):
    """How each hop ended, as the line of its ending says: the reason of a hop that served nobody, else the outcome."""
    return [line.get("reason", line["outcome"]) for line in lines.events("hearing.ended")]


def switch_agent(scene, *, on, seat=None):
    """The seat's hearing frame for the scene's agent; the owner's seat unless another is named."""
    (scene.owner if seat is None else seat).send(
        {"type": ParticipationSignal.AGENT_HEARING.value, "agent_id": scene.agent_id, "on": on}
    )


def switch_off(scene):
    switch_agent(scene, on=False)


def switch_on_and_hear_the_seats_told(scene):
    """The sponsor's switch on, which the server answers with the seats it tells; the frames before them pass over."""
    switch_agent(scene, on=True)
    scene.owner.frame_of_type(ParticipationSignal.AGENT_HEARING.value)
    return scene.owner.frame_of_type(ParticipationSignal.HEARD_SEATS.value)["seats"]


def hear_one_sentence(scene, fake_speech, text="Guten Tag", *, number=1, **sentence):
    """A hop in which the service hears one sentence and ends in order; the code the browser's socket closed with.
    The hop is the service's `number`-th session."""
    with hop(scene) as socket:
        socket.send_bytes(SOUND)
        session = session_number(fake_speech, number)
        session.play(Say(*a_sentence(text, **sentence)))
        session.play(Close())
        return closed_with(socket)


@contextmanager
def told_before_a_hop_is_left(*seats):
    """The state each seat is next told, in the order of the seats, for the hops the block drives; each hop stays open
    until the seats are told, so the route has finished the hop's end."""
    told = []
    with hop_held_until(lambda: told.extend(not_hearing_told(seat) for seat in seats)):
        yield told


@contextmanager
def logged_before_a_hop_is_left(lines):
    """The hops the block drives stay open until the route's log names a hop's end, so it has logged the ending."""
    with hop_held_until(lambda: lines.wait_for("hearing.ended")):
        yield


def not_hearing_told(seat):
    """The state the seat is next told for the owner's seat, which the one agent of the scene hears; the frames before
    it, which name no state, pass over."""
    while True:
        [heard] = seat.frame_of_type(ParticipationSignal.HEARD_SEATS.value)["seats"]
        if heard["not_hearing"] is not None:
            return heard["not_hearing"]


def a_hop_the_service_answers_with(answer):
    """The drive of a hop whose opening the service answers with `answer`; the code its socket closed with."""

    def drive(scene, fake_speech):
        fake_speech.answer_upgrades(answer)
        with hop(scene) as socket:
            socket.send_bytes(SOUND)
            return closed_with(socket)

    return drive


def a_hop_the_service_breaks(scene, fake_speech):
    with hop(scene) as socket:
        socket.send_bytes(SOUND)
        session_number(fake_speech, 1).play(Say(error_event(RefusalCode.UNAVAILABLE)))
        return closed_with(socket)


@contextmanager
def stopped(fake_speech):
    """The service is down while the block runs: nothing listens on its port."""
    fake_speech.__exit__(None, None, None)
    try:
        yield
    finally:
        fake_speech.__enter__()


def a_hop_to_a_service_that_is_down(scene, fake_speech):
    with stopped(fake_speech), hop(scene) as socket:
        socket.send_bytes(SOUND)
        return closed_with(socket)


def a_hop_whose_page_sends_text(scene, fake_speech):
    with hop(scene) as socket:
        socket.send_text("sound?")
        return closed_with(socket)


def a_hop_whose_token_is_lost(scene, fake_speech):
    lose_the_held_token(scene)
    with hop(scene) as socket:
        return closed_with(socket)


def a_hop_whose_connection_the_service_closes_on_the_upgrade(scene, fake_speech):
    fake_speech.answer_upgrades(NoAnswer())
    with hop(scene) as socket:
        socket.send_bytes(SOUND)
        return closed_with(socket)


def a_hop_whose_service_stays_unavailable(scene, fake_speech):
    with hop(scene) as socket:
        socket.send_bytes(SOUND)
        first = session_number(fake_speech, 1)
        wait_for_audio(first, 1)
        fake_speech.answer_upgrades(RefusalAnswer(refusal(RefusalCode.UNAVAILABLE)))
        first.play(Drop())
        return closed_with(socket)


REFUSED = RefusalAnswer(refusal(RefusalCode.FORBIDDEN))

# Each end that leaves a seat not heard: its drive, the code the browser's socket closes with and the state every seat
# is told.
ENDS_NOT_HEARD = [
    pytest.param(
        a_hop_the_service_answers_with(RefusalAnswer(refusal(RefusalCode.BUSY), retry_after_seconds=2)),
        HearingClose.BUSY,
        HearingFailure.BUSY,
        id="busy",
    ),
    pytest.param(
        a_hop_the_service_answers_with(REFUSED), HearingClose.SERVICE_FAILED, HearingFailure.FAILED, id="refused"
    ),
    pytest.param(
        a_hop_the_service_answers_with(BareAnswer(HTTPStatus.OK)),
        HearingClose.SERVICE_FAILED,
        HearingFailure.FAILED,
        id="off_the_wire",
    ),
    pytest.param(a_hop_the_service_breaks, HearingClose.SERVICE_FAILED, HearingFailure.FAILED, id="an_error_event"),
    pytest.param(
        a_hop_to_a_service_that_is_down, HearingClose.SERVICE_FAILED, HearingFailure.FAILED, id="the_service_down"
    ),
    pytest.param(a_hop_whose_page_sends_text, HearingClose.TEXT_FRAME, HearingFailure.FAILED, id="a_text_frame"),
    pytest.param(
        a_hop_whose_token_is_lost, HearingClose.NO_TOKEN, HearingFailure.NO_ACCESS, id="no_held_token_at_the_open"
    ),
    pytest.param(
        a_hop_whose_connection_the_service_closes_on_the_upgrade,
        HearingClose.SERVICE_FAILED,
        HearingFailure.FAILED,
        id="the_service_closes_the_connection_on_the_upgrade",
    ),
    pytest.param(
        a_hop_whose_service_stays_unavailable,
        HearingClose.SERVICE_FAILED,
        HearingFailure.FAILED,
        id="the_service_stays_unavailable_after_a_drop",
    ),
]


def window_when(scene, condition):
    """The agent's window once `condition` holds of it; the server handles the service's events on its own thread."""
    return wait_for(scene.window, condition)


def lasts(session):
    """The service's events of a person's voice that has lasted its bound."""
    session.play(Say(*a_voice_that_lasts()))


def seat_stops(scene, played_seconds=0.0):
    """Each seat of the call reports that its player holds the sound of the hold it was told, `played_seconds` in."""
    for seat in (scene.owner, scene.member):
        held = seat.frame_of_type(ParticipationSignal.AGENT_HELD.value)
        outcome = HoldOutcome.HELD_AFTER_END if held["plays_out"] else HoldOutcome.HELD
        seat.send(hold_report(held, outcome, voice_id=held["voice_id"], played_seconds=played_seconds))


def partial_of(scene, text):
    return lambda window: "talked_over" in window and window["talked_over"]["speech"][0]["text"] == text


def says_a_word(scene, session, word="Moment"):
    """The person says a word in the turn that talks over the agent, which the window shows as their partial, so no
    hold of that talk-over goes on by itself."""
    session.play(Say(TranscriptDelta(item_id=ITEM, delta=word)))
    window_when(scene, partial_of(scene, word))


def talks_over_until_held(scene, fake_speech, played_seconds=0.0, *, number=1):
    """A person talks over the agent's playing sentence with a word, each seat stops its sound `played_seconds` in and
    the person's hop ends: the agent is held, nobody speaks and no hold goes on by itself."""
    with hop(scene) as socket:
        socket.send_bytes(SOUND)
        session = session_number(fake_speech, number)
        lasts(session)
        says_a_word(scene, session)
        seat_stops(scene, played_seconds)
        window_when(scene, lambda window: "interrupted" in window)
        session.play(Close())
        closed_with(socket)
