"""The hearing route at HopIn's real `/ws` composition, with a fake speech service on a loopback port, a fake
issuer, and the agent's window read through the real `/mcp`."""

import asyncio
import dataclasses
import json
import logging
import threading
from functools import partial

import pytest
import websockets.asyncio.client
from logline.testing import configured
from speech_client import hearing
from speech_client.hearing import OPENING_SECONDS
from speech_client.realtime_wire import SessionInput, SessionUpdate, SustainedSpeech
from speech_client.relay import HOP_FRAME_BYTES, HOP_FRAME_SAMPLES, HopClose
from speech_client.testing import (
    Close,
    Open,
    RefusalAnswer,
    Say,
    SessionAnswer,
)
from speech_client.wire import AUTHORIZATION_HEADER, WORKLOAD_TOKEN_HEADER, Language, RefusalCode, refusal
from starlette.websockets import WebSocket, WebSocketDisconnect

from hopin.agent import hearing_route
from hopin.agent.tools import JOIN_CALL
from hopin.config.constants import POLICY_VIOLATION_CLOSE_CODE, SESSION_RECHECK_SECONDS, SignalType
from hopin.participation.feature import Participation
from hopin.participation.vocabulary import (
    HEARING_PATH,
    HearingClose,
    HearingFailure,
    HearingRefusal,
    ParticipationSignal,
)
from tests.participation.support.hearing_scene import (
    ENDS_NOT_HEARD,
    REFUSED,
    a_hop_the_service_answers_with,
    a_hop_whose_token_is_lost,
    entries_of,
    frames_taken_by_the_client,
    hear_one_sentence,
    lose_the_held_token,
    not_hearing_told,
    switch_agent,
    switch_off,
    switch_on_and_hear_the_seats_told,
    told_before_a_hop_is_left,
)
from tests.participation.support.scene_ends import lease_ends, leaves, seat_changes_by, sent_away, shuts_down
from tests.participation.support.speaking_scene import CLIENT_CREDENTIALS_GRANT, grants
from tests.support.dialed_call import join_arguments
from tests.support.hearing_socket import (
    SOUND,
    a_sentence,
    audio_appends,
    closed_with,
    completed,
    hop,
    session_number,
    wait_for_audio,
)
from tests.support.issuer import TOKEN_EXCHANGE_GRANT, hold_grants, next_token
from tests.support.signaling_fakes import SeatRecordGate
from tests.support.waiting import WAIT_SECONDS, wait_for

pytestmark = [pytest.mark.integration, pytest.mark.hears_through_fake_speech]


OFFERS = ParticipationSignal.AGENT_OFFERS.value
# The sound a person speaks while a socket takes no more for as long as the client's write bound allows.
STALLED_FRAMES = int(hearing.WRITE_SECONDS * SessionInput().format.rate) // HOP_FRAME_SAMPLES


@pytest.fixture
def sponsored(person_token, sponsored):
    return sponsored


class TestTheWorkloadToken:
    def test_call_58_a_refusal_is_not_reused_for_the_next_hop(self, sponsored, fake_speech):
        """CALL-58, CALL-411."""
        sponsored.call.issuer.service_accounts_enabled = False
        with hop(sponsored) as socket:
            refused = closed_with(socket)
        sponsored.call.issuer.service_accounts_enabled = True

        heard = hear_one_sentence(sponsored, fake_speech)

        assert (refused, heard, len(grants(sponsored, CLIENT_CREDENTIALS_GRANT))) == (
            HearingClose.NORMAL,
            HearingClose.NORMAL,
            2,
        )


class TestAFinishedSentence:
    def test_call_58_it_enters_the_window_of_the_agent_that_hears_as_a_spoken_line_of_kind_person_under_the_shown_name(
        self, sponsored, fake_speech
    ):
        """CALL-58, CALL-398: With everything on, a finished sentence is one `PlaceEntry` of kind person, with the
        speaker's shown name and `spoken` true."""
        closed = hear_one_sentence(sponsored, fake_speech)

        [entry] = entries_of(sponsored)
        untraced = {field: value for field, value in entry.items() if field != "traceparent"}
        assert (closed, untraced) == (
            HearingClose.NORMAL,
            {
                "seq": entry["seq"],
                "kind": "person",
                "name": sponsored.owner_account.username,
                "text": "Guten Tag",
                "own": False,
                "spoken": True,
            },
        )

    def test_call_58_the_lines_of_a_heard_sentence_share_one_trace_that_the_next_line_does_not_carry(
        self, sponsored, fake_speech, capsys
    ):
        """CALL-58."""
        with configured("hopin"):
            hear_one_sentence(sponsored, fake_speech)
            logging.getLogger("hopin.after").info("later.ended")
        lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]

        by_event = {line["event"]: line for line in lines}
        turn = {by_event[event]["trace_id"] for event in ("transcript_relay.ended", "line.entered", "pulse.sent")}
        assert (len(turn), None in turn, by_event["later.ended"]["trace_id"]) == (1, False, None)

    def test_call_58_it_is_asked_for_german_and_english(self, sponsored, fake_speech):
        """CALL-58, CALL-397."""
        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            session = session_number(fake_speech, 1)
            wait_for_audio(session, 1)
            session.play(Close())
            closed_with(socket)

        update = SessionUpdate.model_validate_json(session.frames[0])
        assert update.session.audio.input.transcription.allowed == (Language.DE, Language.EN)

    def test_call_54_it_asks_the_service_for_sustained_speech_with_the_services_default_duration(
        self, sponsored, fake_speech
    ):
        """CALL-54, CALL-400."""
        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            session = session_number(fake_speech, 1)
            wait_for_audio(session, 1)
            session.play(Close())
            closed_with(socket)

        update = SessionUpdate.model_validate_json(session.frames[0])
        assert update.session.audio.input.sustained_speech == SustainedSpeech()

    def test_call_58_the_service_gets_both_tokens_and_the_browser_only_a_close_code(
        self, sponsored, person_token, fake_speech
    ):
        """CALL-58, CALL-394, CALL-401."""
        workload = next_token(sponsored.call.issuer.workload_answer_members)
        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            session = session_number(fake_speech, 1)
            session.play(Close())
            closed = closed_with(socket)

        assert (
            closed,
            session.asked.headers[WORKLOAD_TOKEN_HEADER.lower()],
            session.asked.headers[AUTHORIZATION_HEADER.lower()],
        ) == (
            HearingClose.NORMAL,
            workload,
            f"Bearer {person_token}",
        )

    @pytest.mark.parametrize(
        "events",
        [
            pytest.param(lambda: [completed("")], id="an_empty_transcript"),
            pytest.param(lambda: list(a_sentence("Guten", started_ms=None, stopped_ms=None))[:-1], id="deltas_only"),
        ],
    )
    def test_call_58_an_empty_transcript_and_deltas_enter_no_window(self, sponsored, fake_speech, events):
        """CALL-58, CALL-399."""
        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            session = session_number(fake_speech, 1)
            session.play(Say(*events()))
            session.play(Close())
            closed_with(socket)

        assert entries_of(sponsored) == []

    def test_call_58_a_sentence_began_at_the_moment_the_hop_opened_plus_its_position_in_the_sound(
        self, sponsored, fake_speech, monkeypatch
    ):
        """CALL-58: The record reads the scheduler's clock, so the start is that clock at the hop's opening plus the
        service's position; a sentence without a position begins where the one before it ended."""
        began = []
        heard = Participation.heard

        async def recording(participation, seat, text, began_at, item_id, *, ends_turn):
            began.append((text, began_at))
            await heard(participation, seat, text, began_at, item_id, ends_turn=ends_turn)

        monkeypatch.setattr(Participation, "heard", recording)
        sponsored.call.pass_time(40)
        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            session = session_number(fake_speech, 1)
            for event in (
                *a_sentence("Erster", started_ms=500, stopped_ms=900),
                *a_sentence("Zweiter", started_ms=None, stopped_ms=None),
            ):
                session.play(Say(event))
            session.play(Close())
            closed_with(socket)

        assert began == [("Erster", pytest.approx(40.5)), ("Zweiter", pytest.approx(40.9))]

    def test_call_58_two_sentences_enter_in_the_order_they_were_heard(self, sponsored, fake_speech):
        """CALL-58."""
        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            session = session_number(fake_speech, 1)
            for event in (*a_sentence("Erster"), *a_sentence("Zweiter", started_ms=None, stopped_ms=None)):
                session.play(Say(event))
            session.play(Close())
            closed_with(socket)

        assert [entry["text"] for entry in entries_of(sponsored)] == ["Erster", "Zweiter"]


class TestASeatThatLeavesWhileTheRoomIsRead:
    def test_call_500_the_finished_sentence_enters_the_window_and_the_hearing_session_stays_open(
        self, room_actions, sponsored, fake_speech, shared_stores, seat_changes, monkeypatch
    ):
        """CALL-500."""
        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            session = session_number(fake_speech, 1)
            wait_for_audio(session, 1)
            gate = SeatRecordGate(
                shared_stores.async_redis,
                monkeypatch,
                sponsored.member.participant_id,
                passes=0,
                answered=False,
                room_actions=room_actions,
            )
            session.play(Say(*a_sentence("first")))
            sponsored.call.client.portal.call(gate.until_held, 1)

            seat_changes_by(sponsored, seat_changes, lambda: sponsored.member.drop(code=1000))
            sponsored.call.client.portal.call(gate.open)
            session.play(Say(*a_sentence("second", item_id="item_two")))
            session.play(Close())
            closed = closed_with(socket)

        assert (closed, [entry["text"] for entry in entries_of(sponsored)]) == (
            HearingClose.NORMAL,
            ["first", "second"],
        )


class TestOnlyTheSponsoredAgentHears:
    def test_call_58_another_agent_in_the_call_hears_nothing_of_the_sponsor(self, sponsored, fake_speech):
        """CALL-58, CALL-398: The sentence reaches the agent whose switch for the seat is on and no other agent."""
        call = sponsored.call
        other_token = call.token(sponsored.member_account)
        call.call(other_token, JOIN_CALL, join_arguments(sponsored.member))

        hear_one_sentence(sponsored, fake_speech)

        assert (len(entries_of(sponsored)), entries_of(sponsored, other_token, sponsored.member.room_id)) == (1, [])


def agent_hears_no_more(scene, agent_id):
    """The sponsor switches the agent off and is answered with the record."""
    scene.owner.send({"type": ParticipationSignal.AGENT_HEARING.value, "agent_id": agent_id, "on": False})
    assert scene.owner.frame_of_type(ParticipationSignal.AGENT_HEARING.value)["agent_id"] == agent_id


def add_second_agent(scene):
    """The scene's owner also adds a second agent of an account of its own from its own seat, so both hear the owner's
    seat."""
    scene.add_second_agent()
    scene.owner.frame_of_type(ParticipationSignal.AGENT_HEARING.value)
    return scene


@pytest.fixture
def second_agents_token(sponsored):
    """The access token the second agent's exchange is answered with."""
    return next_token(sponsored.call.issuer.exchange_answer_members)


@pytest.fixture
def two_agents(sponsored, second_agents_token):
    return add_second_agent(sponsored)


def second_entries(scene):
    return entries_of(scene, scene.second_token)


class TestTwoAgentsOfOneSponsor:
    def test_call_58_a_hop_is_served_by_the_agent_that_holds_a_token_when_the_other_holds_none(
        self, sponsored, fake_speech
    ):
        """CALL-58: An agent whose exchange was refused serves no hop while another agent that hears holds a token."""
        lose_the_held_token(sponsored)
        sponsored.call.issuer.standard_token_exchange_enabled = True
        add_second_agent(sponsored)

        closed = hear_one_sentence(sponsored, fake_speech)

        assert (closed, len(second_entries(sponsored))) == (HearingClose.NORMAL, 1)

    def test_call_58_the_agent_serving_the_hop_switched_off_ends_it_and_the_next_hop_is_served_by_the_other(
        self, two_agents, second_agents_token, fake_speech
    ):
        """CALL-58: The hop ends with the agent whose token it uses; the other agent keeps hearing on a new hop."""
        with hop(two_agents) as socket:
            socket.send_bytes(SOUND)
            wait_for_audio(session_number(fake_speech, 1), 1)
            agent_hears_no_more(two_agents, two_agents.agent_id)
            ended = closed_with(socket)

        reopened = hear_one_sentence(two_agents, fake_speech, number=2)

        assert (ended, reopened, entries_of(two_agents), len(second_entries(two_agents))) == (
            HearingClose.NORMAL,
            HearingClose.NORMAL,
            [],
            1,
        )
        assert fake_speech.sessions[-1].asked.headers[AUTHORIZATION_HEADER.lower()] == f"Bearer {second_agents_token}"

    def test_call_58_both_switches_off_end_the_hop_and_nobody_hears_the_next(self, two_agents, fake_speech):
        """CALL-58."""
        with hop(two_agents) as socket:
            socket.send_bytes(SOUND)
            wait_for_audio(session_number(fake_speech, 1), 1)
            agent_hears_no_more(two_agents, two_agents.second_agent_id)
            agent_hears_no_more(two_agents, two_agents.agent_id)
            ended = closed_with(socket)

        with hop(two_agents) as refused:
            refusal = closed_with(refused)

        assert (ended, refusal) == (HearingClose.NORMAL, HearingClose.NOBODY_HEARS)


def member_hears(scene):
    """The member, who did not bring the agent, switches it on and is answered with the record."""
    switch_agent(scene, on=True, seat=scene.member)
    while not scene.member.frame_of_type(ParticipationSignal.AGENT_HEARING.value)["on"]:
        pass


def a_hop_of_the_member(scene):
    return hop(scene, seat=scene.member, login=scene.member_login)


class TestASeatThatDoesNotSponsorTheAgent:
    def test_call_58_a_non_sponsor_seats_hop_ends_in_order_when_its_serving_agent_leaves(self, sponsored, fake_speech):
        """CALL-58, CALL-291: The hop of a seat the agent does not sponsor ends with the agent that serves it."""
        member_hears(sponsored)

        with a_hop_of_the_member(sponsored) as socket:
            socket.send_bytes(SOUND)
            session = session_number(fake_speech, 1)
            wait_for_audio(session, 1)

            leaves(sponsored)
            closed = closed_with(socket)
            wait_for(lambda: session.closed)

        assert (closed, audio_appends(session)) == (HearingClose.NORMAL, 1)

    def test_call_58_a_second_seat_refused_busy_closes_with_busy_while_the_first_is_still_heard(
        self, sponsored, fake_speech
    ):
        """CALL-58, CALL-402: A seat the service refuses as busy closes its hop with busy, and the seat already heard
        goes on being heard."""
        member_hears(sponsored)
        with hop(sponsored) as owners:
            owners.send_bytes(SOUND)
            first = session_number(fake_speech, 1)
            fake_speech.answer_upgrades(RefusalAnswer(refusal(RefusalCode.BUSY), retry_after_seconds=2))
            with a_hop_of_the_member(sponsored) as members:
                members.send_bytes(SOUND)
                busy = closed_with(members)
            first.play(Say(*a_sentence("still heard")))
            first.play(Close())
            ended = closed_with(owners)

        assert (busy, ended, len(entries_of(sponsored))) == (HearingClose.BUSY, HearingClose.NORMAL, 1)


class TestANumberedCapture:
    def test_call_473_475_the_hops_address_names_the_capture_its_report_names(self, sponsored, fake_speech):
        """CALL-473, CALL-475: The first capture's hop is refused busy; the second one's hop clears the look until the
        page reports that very capture closed, which brings the busy back."""
        switch_on_and_hear_the_seats_told(sponsored)
        fake_speech.answer_upgrades(RefusalAnswer(refusal(RefusalCode.BUSY), retry_after_seconds=600))
        with told_before_a_hop_is_left(sponsored.owner) as refused, hop(sponsored, query="?capture=1") as socket:
            socket.send_bytes(SOUND)
            closed_with(socket)
        fake_speech.answer_upgrades(SessionAnswer())

        with hop(sponsored, query="?capture=2") as socket:
            socket.send_bytes(SOUND)
            wait_for_audio(session_number(fake_speech, 1), 1)
            sponsored.owner.send({"type": ParticipationSignal.HEARING_CAPTURE.value, "closed": True, "capture": 2})
            told = [not_hearing_told(sponsored.owner)]

        assert (refused, told) == ([HearingFailure.BUSY], [HearingFailure.BUSY])

    @pytest.mark.parametrize("number", ["", "0", "-1", "1.5", "two"])
    def test_call_473_a_hop_whose_capture_is_no_positive_integer_is_refused(self, sponsored, fake_speech, number):
        """CALL-473."""
        with hop(sponsored, query=f"?capture={number}") as socket:
            closed = closed_with(socket)

        assert (closed, fake_speech.sessions) == (POLICY_VIOLATION_CLOSE_CODE, ())


class TestARefusedHop:
    def test_call_58_a_seat_no_agent_hears_gets_a_code_and_no_service_session_and_no_token_exchange(
        self, sponsored, fake_speech
    ):
        """CALL-58, CALL-392: The member's seat has no agent that hears it."""
        exchanges_before = len(sponsored.call.issuer.requests)

        with hop(sponsored, seat=sponsored.member, login=sponsored.member_login) as socket:
            closed = closed_with(socket)

        assert (closed, fake_speech.sessions, len(sponsored.call.issuer.requests)) == (
            HearingClose.NOBODY_HEARS,
            (),
            exchanges_before,
        )

    def test_call_58_another_accounts_seat_gets_a_code_and_no_service_session(self, sponsored, fake_speech):
        """CALL-58, CALL-392: A seat an account does not hold is refused, though an agent hears it."""
        with hop(sponsored, login=sponsored.member_login) as socket:
            closed = closed_with(socket)

        assert (closed, fake_speech.sessions) == (HearingClose.NO_SEAT, ())

    def test_call_58_a_seat_that_waits_to_resume_gets_a_code(self, sponsored, fake_speech, seat_changes):
        """CALL-58, CALL-392."""
        seat_changes.clear()
        sponsored.owner.drop()
        assert seat_changes.wait(timeout=10)

        with hop(sponsored) as socket:
            closed = closed_with(socket)

        assert (closed, fake_speech.sessions) == (HearingClose.SEAT_AWAY, ())

    def test_call_58_an_agent_without_a_held_token_has_no_workload_token_asked_for_and_no_session_opened(
        self, sponsored, fake_speech
    ):
        """CALL-58, CALL-393: With no token held for the agent, nothing is exchanged and nothing reaches the service."""
        workload_grants = len(grants(sponsored, CLIENT_CREDENTIALS_GRANT))

        a_hop_whose_token_is_lost(sponsored, fake_speech)

        assert (len(grants(sponsored, CLIENT_CREDENTIALS_GRANT)) - workload_grants, fake_speech.sessions) == (0, ())

    def test_call_58_a_refused_workload_token_ends_the_hearing_in_order_and_opens_no_service_session(
        self, sponsored, fake_speech
    ):
        """CALL-58, CALL-396."""
        sponsored.call.issuer.service_accounts_enabled = False

        with hop(sponsored) as socket:
            closed = closed_with(socket)

        assert (closed, fake_speech.sessions) == (HearingClose.NORMAL, ())

    def test_call_58_a_socket_without_a_session_is_refused_before_it_is_accepted(self, sponsored, fake_speech):
        """CALL-58, CALL-391."""
        with pytest.raises(WebSocketDisconnect) as refused, hop(sponsored, login=None):
            pass

        assert (refused.value.code, fake_speech.sessions) == (POLICY_VIOLATION_CLOSE_CODE, ())


class TestTheCloseCodes:
    def test_call_58_every_refusal_has_a_close_code_of_its_name(self):
        """CALL-58."""
        assert set(HearingRefusal.__members__) <= set(HearingClose.__members__)

    def test_call_58_every_ending_the_relay_closes_with_is_named_by_its_own_code(self):
        """CALL-58."""
        assert {ending.name: ending.value for ending in HopClose} == {
            name: HearingClose[name].value for name in HopClose.__members__
        }


class TestWhatTheServiceAnswers:
    @pytest.mark.parametrize(("drive", "close", "_state"), ENDS_NOT_HEARD)
    def test_call_58_an_end_not_heard_closes_the_browser_with_the_code_of_its_kind_and_enters_no_line(
        self, sponsored, fake_speech, drive, close, _state
    ):
        """CALL-58."""
        closed = drive(sponsored, fake_speech)

        assert (closed, entries_of(sponsored)) == (close, [])

    def test_call_58_a_hop_past_its_deadline_closes_with_its_own_code(self, sponsored, fake_speech, monkeypatch):
        """CALL-58, CALL-402."""
        monkeypatch.setattr(hearing_route, "HEARING_DEADLINE_SECONDS", 0.2)

        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            closed = closed_with(socket)

        assert closed == HearingClose.PAST_DEADLINE

    def test_call_58_a_frame_that_is_too_large_ends_the_hop_with_its_code(self, sponsored, fake_speech):
        """CALL-58, CALL-402."""
        with hop(sponsored) as socket:
            socket.send_bytes(bytes(hearing_route.HOP_FRAME_BYTES + 1))
            closed = closed_with(socket)

        assert closed == HearingClose.FRAME_TOO_LARGE

    def test_call_58_more_sound_than_the_hold_allows_before_the_service_opens_ends_the_hop(
        self, sponsored, fake_speech
    ):
        """CALL-58, CALL-403: Sound the service has not read is held up to the hold; one frame more ends the hop."""
        fake_speech.answer_upgrades(SessionAnswer(opens=False))
        with hop(sponsored) as socket:
            for _ in range(hearing_route.HELD_FRAMES + 1):
                socket.send_bytes(bytes(hearing_route.HOP_FRAME_BYTES))
            closed = closed_with(socket)

        assert closed == HearingClose.OVER_CAP

    def test_call_58_sound_spoken_while_the_service_opens_slowly_is_held_and_its_sentence_still_enters_the_window(
        self, sponsored, fake_speech, monkeypatch
    ):
        """CALL-58, CALL-403, CALL-408, CALL-409: The hold covers the client's opening bound, its write bound and a
        whole reconnect together, so a session that opens late, after the sound of all of them has been sent, does not
        end the hop."""
        covered_seconds = OPENING_SECONDS + hearing.WRITE_SECONDS + hearing.RECONNECT_BOUND.within_seconds
        covered_frames = int(covered_seconds * SessionInput().format.rate) // HOP_FRAME_SAMPLES
        taken = frames_taken_by_the_client(monkeypatch)
        fake_speech.answer_upgrades(SessionAnswer(opens=False))
        with hop(sponsored) as socket:
            for _ in range(covered_frames):
                socket.send_bytes(bytes(hearing_route.HOP_FRAME_BYTES))
            wait_for(lambda: len(taken), lambda count: count == covered_frames)
            session = session_number(fake_speech, 1)
            assert audio_appends(session) == 0
            session.play(Open())
            wait_for_audio(session, covered_frames)
            session.play(Say(*a_sentence("Guten Tag")), Close())
            closed = closed_with(socket)

        [entry] = entries_of(sponsored)
        assert (closed, entry["text"]) == (HearingClose.NORMAL, "Guten Tag")


class TestASocketThatTakesNoMore:
    """The hop's socket towards the speech client's own fake takes no more sound, which is what a service that stops
    reading causes. The test tells the client's connection so, as its transport would, so no kernel buffer's size
    decides when."""

    @pytest.fixture(autouse=True)
    def the_stall_stays_within_the_write_bound(self, monkeypatch):
        """A loaded machine takes a while over a stall; only the test of a longer stall shortens the bound."""
        monkeypatch.setattr(hearing, "WRITE_SECONDS", 6 * WAIT_SECONDS)

    @pytest.fixture
    def service_connections(self, monkeypatch):
        """The client's connections to the service."""
        opened = []

        class Tapped(websockets.asyncio.client.ClientConnection):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                opened.append(self)

        monkeypatch.setattr(websockets.asyncio.client, "ClientConnection", Tapped)
        return opened

    @pytest.fixture
    def pause(self, fake_speech, service_connections):
        """Let the socket of the hop's open session take no more sound; the session and the call that lets it take
        sound again."""

        def pause_the_hop():
            wait_for(lambda: fake_speech.sessions and fake_speech.sessions[0].frames)
            [session], [connection] = fake_speech.sessions, service_connections
            connection.loop.call_soon_threadsafe(connection.pause_writing)

            def resume_if_still_paused():
                # A connection lost meanwhile is no longer paused, and resuming it fails inside the loop.
                if connection.paused:
                    connection.resume_writing()

            return session, partial(connection.loop.call_soon_threadsafe, resume_if_still_paused)

        return pause_the_hop

    @pytest.fixture
    def stall(self, pause, monkeypatch):
        """Stall the hop's open session and speak into it, returning what `pause` returns once the client has the
        whole sound."""
        taken = frames_taken_by_the_client(monkeypatch)

        def stall_the_hop(socket):
            paused = pause()
            for _ in range(STALLED_FRAMES):
                socket.send_bytes(bytes(HOP_FRAME_BYTES))
            wait_for(lambda: len(taken), lambda count: count == STALLED_FRAMES)
            return paused

        return stall_the_hop

    def test_call_396_a_stall_past_the_write_bound_ends_the_hearing_failed_and_tells_every_seat(
        self, sponsored, fake_speech, monkeypatch, pause
    ):
        """CALL-369, CALL-396, CALL-409: The client takes no bound for a write or a reconnect from its caller, so its
        constants are shortened here."""
        monkeypatch.setattr(hearing, "WRITE_SECONDS", 0.2)
        monkeypatch.setattr(
            hearing, "RECONNECT_BOUND", dataclasses.replace(hearing.RECONNECT_BOUND, attempts=2, pause_seconds=0)
        )
        fake_speech.answer_upgrades(SessionAnswer(), RefusalAnswer(refusal(RefusalCode.UNAVAILABLE)))

        with told_before_a_hop_is_left(sponsored.owner, sponsored.member) as told, hop(sponsored) as socket:
            pause()
            # One blocked write is enough: waiting for more sound would race the shortened bound.
            socket.send_bytes(bytes(HOP_FRAME_BYTES))
            # A second upgrade says the client cut the stalled session itself.
            wait_for(lambda: len(fake_speech.upgrades), lambda count: count > 1)
            closed = closed_with(socket)

        assert (closed, told) == (HearingClose.SERVICE_FAILED, [HearingFailure.FAILED] * 2)

    def test_call_409_a_stall_shorter_than_the_write_bound_loses_no_sound_and_the_person_stays_heard(
        self, sponsored, fake_speech, stall
    ):
        """CALL-58, CALL-409."""
        with hop(sponsored) as socket:
            session, take_sound_again = stall(socket)
            sent_while_stalled = audio_appends(session)
            take_sound_again()
            wait_for(lambda: audio_appends(session), lambda count: count == STALLED_FRAMES)
            session.play(Say(*a_sentence("Guten Tag")), Close())
            closed = closed_with(socket)

        [entry] = entries_of(sponsored)
        assert sent_while_stalled < STALLED_FRAMES
        assert (closed, entry["text"], len(fake_speech.upgrades)) == (HearingClose.NORMAL, "Guten Tag", 1)

    @pytest.fixture
    def browser_close_returns(self, monkeypatch):
        """The server's close of the hearing socket sends its code and then hangs until this event is set."""
        returns = threading.Event()
        close = WebSocket.close

        async def hanging_close(websocket, code=1000, reason=None):
            await close(websocket, code, reason)
            if websocket.url.path.startswith(HEARING_PATH):
                await asyncio.to_thread(returns.wait, WAIT_SECONDS)

        monkeypatch.setattr(WebSocket, "close", hanging_close)
        return returns

    def test_call_407_sound_still_held_when_the_switch_goes_off_is_not_sent_afterwards(
        self, sponsored, stall, browser_close_returns
    ):
        """CALL-58, CALL-407: The socket takes sound again while the browser's close still hangs."""
        with hop(sponsored) as socket:
            session, take_sound_again = stall(socket)
            switch_off(sponsored)
            closed = closed_with(socket)
            take_sound_again()
            wait_for(lambda: session.closed or audio_appends(session) == STALLED_FRAMES)
            sent = audio_appends(session)
            browser_close_returns.set()

        assert closed == HearingClose.NORMAL
        assert sent < STALLED_FRAMES


def _seat_parks(scene):
    scene.owner.drop()


def _seat_leaves(scene):
    scene.owner.drop(code=1000)


def _call_ends(scene):
    scene.owner.send({"type": SignalType.END_ROOM.value})


EVERY_END = pytest.mark.parametrize(
    "end",
    [switch_off, sent_away, leaves, lease_ends, _seat_parks, _seat_leaves, _call_ends, shuts_down],
    ids=["switch_off", "removal", "leave", "lease_end", "park", "seat_leaves", "call_end", "shutdown"],
)


class TestEveryEndStopsTheHopAtOnce:
    @EVERY_END
    def test_call_58_the_browser_is_closed_in_order_the_service_is_left_and_no_later_frame_reaches_it(
        self, sponsored, fake_speech, end
    ):
        """CALL-58, CALL-401, CALL-404: Each end of hearing ends the hop at once."""
        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            session = session_number(fake_speech, 1)
            wait_for_audio(session, 1)

            end(sponsored)
            closed = closed_with(socket)
            wait_for(lambda: session.closed)

        assert (closed, audio_appends(session)) == (HearingClose.NORMAL, 1)

    @EVERY_END
    def test_call_58_an_end_while_the_workload_grant_is_awaited_closes_the_browser_and_opens_no_service_session(
        self, sponsored, fake_speech, end
    ):
        """CALL-58, CALL-404: The hop ends at once also while the issuer is still answering for HopIn's own token."""
        hold = hold_grants(sponsored.call.issuer, CLIENT_CREDENTIALS_GRANT)
        try:
            with hop(sponsored) as socket:
                assert hold.parked.wait(timeout=10)
                end(sponsored)
                closed = closed_with(socket)
        finally:
            hold.release.set()

        assert (closed, fake_speech.sessions) == (HearingClose.NORMAL, ())

    def test_call_58_a_sentence_that_finishes_after_the_end_is_not_appended(self, sponsored, fake_speech):
        """CALL-58, CALL-405, CALL-428."""
        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            session = session_number(fake_speech, 1)
            wait_for_audio(session, 1)
            switch_off(sponsored)
            closed_with(socket)
            wait_for(lambda: session.closed)
            session.play(Say(*a_sentence("too late")))

        assert entries_of(sponsored) == []

    def test_call_58_a_newer_hop_of_the_seat_ends_the_older(self, sponsored, fake_speech):
        """CALL-58."""
        with hop(sponsored) as older:
            older.send_bytes(SOUND)
            wait_for_audio(session_number(fake_speech, 1), 1)

            with hop(sponsored) as newer:
                newer.send_bytes(SOUND)
                second = session_number(fake_speech, 2)
                wait_for_audio(second, 1)
                older_closed = closed_with(older)
                second.play(Close())
                newer_closed = closed_with(newer)

        assert (older_closed, newer_closed) == (HearingClose.NORMAL, HearingClose.NORMAL)


def _rechecks_waiting(call):
    return [timer for timer in call.scheduler.pending_timers() if timer.delay == SESSION_RECHECK_SECONDS]


class TestTheSessionIsRechecked:
    def test_call_58_a_hop_whose_session_was_revoked_ends_at_the_next_recheck_while_the_account_keeps_its_seat(
        self, sponsored, fake_speech
    ):
        """CALL-58, CALL-406: Another login of the account holds the seat; revoking the hop's session ends it alone."""
        call = sponsored.call
        hop_login = call.another_device(sponsored.owner_account)
        with hop(sponsored, login=hop_login) as socket:
            socket.send_bytes(SOUND)
            session = session_number(fake_speech, 1)
            wait_for_audio(session, 1)

            call.stores.sessions.delete(hop_login.session.session_id)
            call.pass_time(SESSION_RECHECK_SECONDS)
            closed = closed_with(socket)
            wait_for(lambda: session.closed)

        assert (closed, audio_appends(session)) == (HearingClose.NORMAL, 1)

    def test_call_58_a_hop_whose_session_still_admits_goes_on_through_the_recheck(self, sponsored, fake_speech):
        """CALL-58, CALL-406."""
        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            session = session_number(fake_speech, 1)
            wait_for_audio(session, 1)

            sponsored.call.pass_time(SESSION_RECHECK_SECONDS)
            socket.send_bytes(SOUND)
            wait_for_audio(session, 2)
            session.play(Close())

            assert closed_with(socket) == HearingClose.NORMAL

    def test_call_58_a_recheck_that_fails_ends_the_hop(self, sponsored, fake_speech):
        """CALL-58, CALL-406."""
        call = sponsored.call
        hop_login = call.another_device(sponsored.owner_account)
        with hop(sponsored, login=hop_login) as socket:
            socket.send_bytes(SOUND)
            wait_for_audio(session_number(fake_speech, 1), 1)

            call.stores.sessions.fail_loads_of(hop_login.session.session_id)
            with pytest.raises(ConnectionError):
                call.pass_time(SESSION_RECHECK_SECONDS)

            assert closed_with(socket) == HearingClose.NORMAL

    def test_call_58_a_recheck_that_starts_after_the_hop_ended_looks_nothing_up_and_asks_again_no_more(
        self, sponsored, fake_speech
    ):
        """CALL-58."""
        call = sponsored.call
        hop_login = call.another_device(sponsored.owner_account)
        with hop(sponsored, login=hop_login) as socket:
            socket.send_bytes(SOUND)
            wait_for_audio(session_number(fake_speech, 1), 1)
            switch_off(sponsored)
            closed_with(socket)
        looked_up = call.stores.sessions.loaded.count(hop_login.session.session_id)

        call.client.portal.call(call.scheduler.run_cancelled)

        assert call.stores.sessions.loaded.count(hop_login.session.session_id) == looked_up

    def test_call_58_a_recheck_still_running_when_the_hop_is_over_sets_no_timer_for_the_next(
        self, sponsored, fake_speech
    ):
        """CALL-58: The hop is over without its end having been set: the service hung up."""
        call = sponsored.call
        hop_login = call.another_device(sponsored.owner_account)
        of_the_seats = len(_rechecks_waiting(call))
        with hop(sponsored, login=hop_login) as socket:
            socket.send_bytes(SOUND)
            session = session_number(fake_speech, 1)
            wait_for_audio(session, 1)
            hold = call.stores.sessions.hold_loads_of(hop_login.session.session_id)
            checking = call.client.portal.start_task_soon(call.scheduler.advance, SESSION_RECHECK_SECONDS)
            assert hold.parked.wait(timeout=10)

            session.play(Close())
            closed_with(socket)
        hold.release.set()
        checking.result(timeout=10)

        assert len(_rechecks_waiting(call)) == of_the_seats


HEARD_SEATS = ParticipationSignal.HEARD_SEATS.value


def a_hop_the_service_closes_in_order(scene, fake_speech):
    hear_one_sentence(scene, fake_speech)


def a_hop_the_browser_leaves(scene, fake_speech):
    with hop(scene) as socket:
        socket.send_bytes(SOUND)
        session_number(fake_speech, 1)
        socket.close()


def a_hop_the_switch_ends(scene, fake_speech):
    with hop(scene) as socket:
        socket.send_bytes(SOUND)
        session_number(fake_speech, 1)
        switch_off(scene)
        closed_with(socket)


def states_told(seat):
    """The state of the owner's seat in each `heard_seats` frame the seat has read."""
    return [heard["not_hearing"] for frame in seat.received if frame["type"] == HEARD_SEATS for heard in frame["seats"]]


class TestANotHeardSeatIsTold:
    @pytest.mark.parametrize(("drive", "_close", "state"), ENDS_NOT_HEARD)
    def test_call_369_each_end_not_heard_tells_every_seat_its_state(self, sponsored, fake_speech, drive, _close, state):
        """CALL-368, CALL-369, CALL-370: A hop that ends not heard, or is refused for want of a token, tells every
        seat the seat's state."""
        with told_before_a_hop_is_left(sponsored.owner, sponsored.member) as told:
            drive(sponsored, fake_speech)

        assert told == [state, state]

    def test_a_seat_waiting_for_a_frame_no_hop_sends_fails_within_the_deadline_naming_the_frames_read(self, sponsored):
        sponsored.owner.listen_timeout_seconds = 0.5

        with pytest.raises(AssertionError, match=r"No frame in 0\.5 seconds.*heard_seats"):
            not_hearing_told(sponsored.owner)

    @pytest.mark.parametrize(
        "drive",
        [a_hop_the_service_closes_in_order, a_hop_the_browser_leaves, a_hop_the_switch_ends],
        ids=["the_service_closes_in_order", "the_browser_leaves", "the_switch_goes_off"],
    )
    def test_call_369_an_end_in_order_or_the_persons_own_tells_no_state(self, sponsored, fake_speech, drive):
        """CALL-369: A hop that ends in order, by the person leaving or by the switch, leaves the seat heard."""
        drive(sponsored, fake_speech)
        switch_on_and_hear_the_seats_told(sponsored)

        assert set(states_told(sponsored.owner)) == {None}

    def test_call_373_a_hop_refused_at_the_token_check_clears_nothing(self, sponsored, fake_speech):
        """CALL-373: A refused hop leaves a state standing: no frame names the seat heard in between."""
        with told_before_a_hop_is_left(sponsored.owner):
            a_hop_whose_token_is_lost(sponsored, fake_speech)
        told = len(states_told(sponsored.owner))
        with told_before_a_hop_is_left(sponsored.owner) as told_again, hop(sponsored) as socket:
            closed_with(socket)

        assert told_again == [HearingFailure.NO_ACCESS]
        assert states_told(sponsored.owner)[told:] == [HearingFailure.NO_ACCESS]

    @pytest.mark.parametrize(
        "unheard",
        [switch_off, leaves, sent_away, lease_ends],
        ids=["the_switch_goes_off", "the_agent_leaves", "the_agent_is_sent_away", "the_lease_ends"],
    )
    def test_call_373_a_state_goes_when_nobody_hears_the_seat_and_does_not_return_with_a_new_hearer(
        self, sponsored, fake_speech, second_agents_token, unheard
    ):
        """CALL-373: A state the seat's hops left goes when no agent hears the seat, and a later hearer meets none."""
        with told_before_a_hop_is_left(sponsored.owner):
            a_hop_the_service_answers_with(REFUSED)(sponsored, fake_speech)

        unheard(sponsored)
        sponsored.add_second_agent()

        [heard] = sponsored.owner.frame_of_type(HEARD_SEATS)["seats"]
        assert heard["not_hearing"] is None

    def test_call_373_a_seat_no_agent_hears_is_not_listed(self, sponsored, fake_speech):
        """CALL-373: A seat whose agent is switched off is listed in no frame, whatever state its hops left."""
        with told_before_a_hop_is_left(sponsored.owner):
            a_hop_the_service_answers_with(REFUSED)(sponsored, fake_speech)

        switch_off(sponsored)

        assert sponsored.owner.frame_of_type(HEARD_SEATS)["seats"] == []

    def test_call_373_a_hop_that_passes_the_token_check_clears_the_state(self, sponsored, fake_speech):
        """CALL-373: A state stands until the seat's next hop passes HopIn's token check."""
        with told_before_a_hop_is_left(sponsored.owner):
            a_hop_the_service_answers_with(REFUSED)(sponsored, fake_speech)
        fake_speech.answer_upgrades(SessionAnswer())

        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            session_number(fake_speech, 1)
            [heard] = switch_on_and_hear_the_seats_told(sponsored)

        assert heard["not_hearing"] is None


class TestHearingOff:
    @pytest.fixture
    def hearing_service(self):
        return

    def test_call_58_with_the_setting_off_there_is_no_route_and_nobody_is_called(self, scene, fake_speech):
        """CALL-58."""
        with pytest.raises(WebSocketDisconnect), hop(scene):
            pass

        assert (grants(scene, TOKEN_EXCHANGE_GRANT), grants(scene, CLIENT_CREDENTIALS_GRANT), fake_speech.sessions) == (
            [],
            [],
            (),
        )
