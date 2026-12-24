"""The reopened hearing session, at HopIn's real `/ws` with a fake speech service and issuer."""

import pytest
from logline.testing import captured
from speech_client.testing import Close, Drop, Open, Say, SessionAnswer, wait_until
from speech_client.wire import WORKLOAD_TOKEN_HEADER

from hopin.participation.vocabulary import HearingClose, HearingFailure
from tests.participation.support.hearing_scene import (
    a_hop_whose_service_stays_unavailable,
    endings_of,
    entries_of,
    frames_taken_by_the_client,
    logged_before_a_hop_is_left,
    lose_the_held_token,
    told_before_a_hop_is_left,
)
from tests.participation.support.speaking_scene import CLIENT_CREDENTIALS_GRANT, grants
from tests.support.hearing_socket import (
    SOUND,
    a_sentence,
    audio_appends,
    closed_with,
    hop,
    session_number,
    wait_for_audio,
)
from tests.support.issuer import TOKEN_LIFETIME_SECONDS, next_token

pytestmark = [pytest.mark.integration, pytest.mark.hears_through_fake_speech]


@pytest.fixture(params=["issuer", "held_token"])
def token_lost(request, issuer_clock):
    """How a scene loses the token a reopening needs, with the state the seat is then told: HopIn's own token lapses
    and the issuer refuses the next one, a failure, or the agent's token lapses after the issuer refuses its exchanges,
    for want of access."""
    if request.param == "held_token":
        return lose_the_held_token, HearingFailure.NO_ACCESS

    def refuse_the_workload_grant(scene):
        issuer_clock.advance(TOKEN_LIFETIME_SECONDS)
        scene.call.issuer.service_accounts_enabled = False

    return refuse_the_workload_grant, HearingFailure.FAILED


def a_hop_that_loses_its_token(scene, fake_speech, lose):
    """A hop whose reopening finds no token; the code its socket closed with."""
    with hop(scene) as socket:
        socket.send_bytes(SOUND)
        first = session_number(fake_speech, 1)
        wait_for_audio(first, 1)
        lose(scene)
        first.play(Drop())
        return closed_with(socket)


class TestAReopenedSession:
    """The speech client reopens a hearing the service drained or cut; the route hands it a token source that
    answers afresh on every opening."""

    def test_call_58_a_session_the_service_cut_is_reopened_and_each_sentence_enters_the_window_once(
        self, sponsored, fake_speech
    ):
        """CALL-58, CALL-395, CALL-427."""
        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            first = session_number(fake_speech, 1)
            first.play(Say(*a_sentence("erster Satz")))
            first.play(Drop())
            second = session_number(fake_speech, 2)
            second.play(Say(*a_sentence("zweiter Satz")))
            second.play(Close())
            closed = closed_with(socket)

        assert (closed, [entry["text"] for entry in entries_of(sponsored)]) == (
            HearingClose.NORMAL,
            ["erster Satz", "zweiter Satz"],
        )

    def test_call_427_sound_held_while_the_session_reopens_reaches_the_new_session(
        self, sponsored, fake_speech, monkeypatch
    ):
        """CALL-58, CALL-427."""
        taken = frames_taken_by_the_client(monkeypatch)
        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            first = session_number(fake_speech, 1)
            wait_for_audio(first, 1)
            fake_speech.answer_upgrades(SessionAnswer(opens=False))
            first.play(Drop())
            second = session_number(fake_speech, 2)
            for _ in range(3):
                socket.send_bytes(SOUND)
            wait_until(lambda: len(taken) == 4)
            assert audio_appends(second) == 0
            second.play(Open())
            wait_for_audio(second, 3)
            second.play(Close())
            closed = closed_with(socket)

        assert (closed, audio_appends(second)) == (HearingClose.NORMAL, 3)

    def test_call_58_the_reopening_carries_the_workload_token_fetched_anew_once_the_first_lapsed(
        self, sponsored, fake_speech, issuer_clock
    ):
        """CALL-58, CALL-395, CALL-411."""
        workload = sponsored.call.issuer.workload_answer_members
        first_workload = next_token(workload)
        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            wait_for_audio(session_number(fake_speech, 1), 1)
            issuer_clock.advance(TOKEN_LIFETIME_SECONDS)
            second_workload = next_token(workload)
            session_number(fake_speech, 1).play(Drop())
            second = session_number(fake_speech, 2)
            second.play(Close())
            closed_with(socket)

        assert [session.asked.headers[WORKLOAD_TOKEN_HEADER.lower()] for session in fake_speech.sessions] == [
            first_workload,
            second_workload,
        ]
        assert len(grants(sponsored, CLIENT_CREDENTIALS_GRANT)) == 2

    def test_call_58_a_reopening_without_a_token_ends_the_hearing_in_order_with_no_token_logged(
        self, sponsored, fake_speech, token_lost
    ):
        """CALL-58."""
        lose, _state = token_lost
        with captured("hopin") as lines, logged_before_a_hop_is_left(lines):
            closed = a_hop_that_loses_its_token(sponsored, fake_speech, lose)

        assert (closed, endings_of(lines), len(fake_speech.sessions)) == (HearingClose.NORMAL, ["no_token"], 1)

    def test_call_369_a_reopening_without_a_token_tells_no_access_for_the_agents_token_and_failed_for_hopins_own(
        self, sponsored, fake_speech, token_lost
    ):
        """CALL-369, CALL-370: The seat is told `no_access` when no token is held for the agent, and a failure when the
        issuer refused HopIn's own."""
        lose, state = token_lost
        with told_before_a_hop_is_left(sponsored.owner) as told:
            a_hop_that_loses_its_token(sponsored, fake_speech, lose)

        assert told == [state]

    def test_call_58_a_service_that_stays_unavailable_is_logged_as_reconnect_failed(self, sponsored, fake_speech):
        """CALL-58, CALL-396."""
        with captured("hopin") as lines, logged_before_a_hop_is_left(lines):
            a_hop_whose_service_stays_unavailable(sponsored, fake_speech)

        assert endings_of(lines) == ["reconnect_failed"]
