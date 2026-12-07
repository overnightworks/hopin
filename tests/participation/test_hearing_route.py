"""The hearing route at HopIn's real `/ws` composition, with a fake speech service on a loopback port, a fake
issuer, and the agent's window read through the real `/mcp`."""

import json
import logging
from http import HTTPStatus

import pytest
from logline.testing import configured
from speech_client.hearing import OPENING_SECONDS
from speech_client.realtime_wire import SessionInput, SessionUpdate, SustainedSpeech
from speech_client.relay import HOP_FRAME_SAMPLES, HopClose
from speech_client.wire import AUTHORIZATION_HEADER, WORKLOAD_TOKEN_HEADER, Language, RefusalCode
from starlette.websockets import WebSocketDisconnect

from hopin.agent import hearing_route
from hopin.agent.tools import JOIN_CALL
from hopin.config.constants import POLICY_VIOLATION_CLOSE_CODE, SESSION_RECHECK_SECONDS, SignalType
from hopin.participation.feature import Participation
from hopin.participation.vocabulary import HearingClose, HearingFailure, HearingRefusal, ParticipationSignal
from tests.participation.support.hearing_scene import (
    entries_of,
    header_of,
    hear_one_sentence,
    lose_the_held_token,
    switch_off,
)
from tests.participation.support.scene_ends import lease_ends, leaves, sent_away, shuts_down
from tests.participation.support.speaking_scene import CLIENT_CREDENTIALS_GRANT, grants
from tests.support.dialed_call import join_arguments
from tests.support.fake_speech import Refusal, a_sentence, completed, failing, refused_with
from tests.support.hearing_socket import SOUND, closed_with, hop
from tests.support.issuer import TOKEN_EXCHANGE_GRANT, hold_grants, next_token

pytestmark = [pytest.mark.integration, pytest.mark.hears_through_fake_speech]


OFFERS = ParticipationSignal.AGENT_OFFERS.value


@pytest.fixture
def sponsored(person_token, sponsored):
    return sponsored


class TestTheWorkloadToken:
    def test_call_58_a_refusal_is_not_reused_for_the_next_hop(self, sponsored, fake_speech):
        """CALL-58."""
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
        """CALL-58: With everything on, a finished sentence is one `PlaceEntry` of kind person, with the speaker's
        shown name and `spoken` true."""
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
        """CALL-58."""
        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            session = fake_speech.sessions.wait_for(1)
            session.wait_for_audio(1)
            session.hang_up()
            closed_with(socket)

        update = SessionUpdate.model_validate_json(session.client_messages[0])
        assert update.session.audio.input.transcription.allowed == (Language.DE, Language.EN)

    def test_call_54_it_asks_the_service_for_sustained_speech_with_the_services_default_duration(
        self, sponsored, fake_speech
    ):
        """CALL-54."""
        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            session = fake_speech.sessions.wait_for(1)
            session.wait_for_audio(1)
            session.hang_up()
            closed_with(socket)

        update = SessionUpdate.model_validate_json(session.client_messages[0])
        assert update.session.audio.input.sustained_speech == SustainedSpeech()

    def test_call_58_the_service_gets_both_tokens_and_the_browser_only_a_close_code(
        self, sponsored, person_token, fake_speech
    ):
        """CALL-58."""
        workload = next_token(sponsored.call.issuer.workload_answer_members)
        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            session = fake_speech.sessions.wait_for(1)
            session.hang_up()
            closed = closed_with(socket)

        assert (closed, header_of(session, WORKLOAD_TOKEN_HEADER), header_of(session, AUTHORIZATION_HEADER)) == (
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
        """CALL-58."""
        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            session = fake_speech.sessions.wait_for(1)
            for event in events():
                session.say(event)
            session.hang_up()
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
            session = fake_speech.sessions.wait_for(1)
            for event in (
                *a_sentence("Erster", started_ms=500, stopped_ms=900),
                *a_sentence("Zweiter", started_ms=None, stopped_ms=None),
            ):
                session.say(event)
            session.hang_up()
            closed_with(socket)

        assert began == [("Erster", pytest.approx(40.5)), ("Zweiter", pytest.approx(40.9))]

    def test_call_58_two_sentences_enter_in_the_order_they_were_heard(self, sponsored, fake_speech):
        """CALL-58."""
        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            session = fake_speech.sessions.wait_for(1)
            for event in (*a_sentence("Erster"), *a_sentence("Zweiter", started_ms=None, stopped_ms=None)):
                session.say(event)
            session.hang_up()
            closed_with(socket)

        assert [entry["text"] for entry in entries_of(sponsored)] == ["Erster", "Zweiter"]


class TestOnlyTheSponsoredAgentHears:
    def test_call_58_another_agent_in_the_call_hears_nothing_of_the_sponsor(self, sponsored, fake_speech):
        """CALL-58: The sentence reaches the agent whose switch for the seat is on and no other agent of the call."""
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
            fake_speech.sessions.wait_for(1).wait_for_audio(1)
            agent_hears_no_more(two_agents, two_agents.agent_id)
            ended = closed_with(socket)

        reopened = hear_one_sentence(two_agents, fake_speech, session_number=2)

        assert (ended, reopened, entries_of(two_agents), len(second_entries(two_agents))) == (
            HearingClose.NORMAL,
            HearingClose.NORMAL,
            [],
            1,
        )
        assert header_of(fake_speech.sessions[-1], AUTHORIZATION_HEADER) == f"Bearer {second_agents_token}"

    def test_call_58_both_switches_off_end_the_hop_and_nobody_hears_the_next(self, two_agents, fake_speech):
        """CALL-58."""
        with hop(two_agents) as socket:
            socket.send_bytes(SOUND)
            fake_speech.sessions.wait_for(1).wait_for_audio(1)
            agent_hears_no_more(two_agents, two_agents.second_agent_id)
            agent_hears_no_more(two_agents, two_agents.agent_id)
            ended = closed_with(socket)

        with hop(two_agents) as refused:
            refusal = closed_with(refused)

        assert (ended, refusal) == (HearingClose.NORMAL, HearingClose.NOBODY_HEARS)


class TestARefusedHop:
    def test_call_58_a_seat_no_agent_hears_gets_a_code_and_no_service_session_and_no_token_exchange(
        self, sponsored, fake_speech
    ):
        """CALL-58: The member's seat has no agent that hears it."""
        exchanges_before = len(sponsored.call.issuer.requests)

        with hop(sponsored, seat=sponsored.member, login=sponsored.member_login) as socket:
            closed = closed_with(socket)

        assert (closed, fake_speech.sessions, len(sponsored.call.issuer.requests)) == (
            HearingClose.NOBODY_HEARS,
            [],
            exchanges_before,
        )

    def test_call_58_another_accounts_seat_gets_a_code_and_no_service_session(self, sponsored, fake_speech):
        """CALL-58: A seat an account does not hold is refused, though an agent hears it."""
        with hop(sponsored, login=sponsored.member_login) as socket:
            closed = closed_with(socket)

        assert (closed, fake_speech.sessions) == (HearingClose.NO_SEAT, [])

    def test_call_58_a_seat_that_waits_to_resume_gets_a_code(self, sponsored, fake_speech, seat_changes):
        """CALL-58."""
        seat_changes.clear()
        sponsored.owner.drop()
        assert seat_changes.wait(timeout=10)

        with hop(sponsored) as socket:
            closed = closed_with(socket)

        assert (closed, fake_speech.sessions) == (HearingClose.SEAT_AWAY, [])

    def test_call_58_an_agent_without_a_held_token_gets_a_code_and_no_workload_token_is_asked_for(
        self, sponsored, fake_speech
    ):
        """CALL-58: With no token held for the agent, nothing is exchanged and nothing reaches the service."""
        lose_the_held_token(sponsored)
        workload_grants = len(grants(sponsored, CLIENT_CREDENTIALS_GRANT))

        with hop(sponsored) as socket:
            closed = closed_with(socket)

        assert (closed, len(grants(sponsored, CLIENT_CREDENTIALS_GRANT)) - workload_grants, fake_speech.sessions) == (
            HearingClose.NO_TOKEN,
            0,
            [],
        )

    def test_call_58_a_refused_workload_token_ends_the_hearing_in_order_and_opens_no_service_session(
        self, sponsored, fake_speech
    ):
        """CALL-58."""
        sponsored.call.issuer.service_accounts_enabled = False

        with hop(sponsored) as socket:
            closed = closed_with(socket)

        assert (closed, fake_speech.sessions) == (HearingClose.NORMAL, [])

    def test_call_58_a_socket_without_a_session_is_refused_before_it_is_accepted(self, sponsored, fake_speech):
        """CALL-58."""
        with pytest.raises(WebSocketDisconnect) as refused, hop(sponsored, login=None):
            pass

        assert (refused.value.code, fake_speech.sessions) == (POLICY_VIOLATION_CLOSE_CODE, [])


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
    @pytest.mark.parametrize(
        ("answer", "close"),
        [
            pytest.param(refused_with(RefusalCode.BUSY, headers=(("Retry-After", "2"),)), HearingClose.BUSY, id="busy"),
            pytest.param(refused_with(RefusalCode.FORBIDDEN), HearingClose.SERVICE_FAILED, id="refused"),
            pytest.param(Refusal(HTTPStatus.OK), HearingClose.SERVICE_FAILED, id="off_the_wire"),
        ],
    )
    def test_call_58_a_refused_upgrade_closes_the_browser_with_the_code_of_its_kind(
        self, sponsored, fake_speech, answer, close
    ):
        """CALL-58."""
        fake_speech.refusal = answer

        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            closed = closed_with(socket)

        assert closed == close

    def test_call_58_an_error_event_ends_the_hop_with_a_service_code_and_no_entry(self, sponsored, fake_speech):
        """CALL-58."""
        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            fake_speech.sessions.wait_for(1).say(failing(RefusalCode.UNAVAILABLE))
            closed = closed_with(socket)

        assert (closed, entries_of(sponsored)) == (HearingClose.SERVICE_FAILED, [])

    def test_call_58_a_service_that_is_down_closes_the_browser_with_a_service_code(self, sponsored, fake_speech):
        """CALL-58."""
        fake_speech.stop()

        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            closed = closed_with(socket)

        assert closed == HearingClose.SERVICE_FAILED

    def test_call_58_a_hop_past_its_deadline_closes_with_its_own_code(self, sponsored, fake_speech, monkeypatch):
        """CALL-58."""
        monkeypatch.setattr(hearing_route, "HEARING_DEADLINE_SECONDS", 0.2)

        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            closed = closed_with(socket)

        assert closed == HearingClose.PAST_DEADLINE

    def test_call_58_a_frame_that_is_text_or_too_large_ends_the_hop_with_its_code(self, sponsored, fake_speech):
        """CALL-58."""
        with hop(sponsored) as socket:
            socket.send_text("sound?")
            text_closed = closed_with(socket)
        with hop(sponsored) as socket:
            socket.send_bytes(bytes(hearing_route.HOP_FRAME_BYTES + 1))
            large_closed = closed_with(socket)

        assert (text_closed, large_closed) == (HearingClose.TEXT_FRAME, HearingClose.FRAME_TOO_LARGE)

    def test_call_58_more_sound_than_the_hold_allows_before_the_service_opens_ends_the_hop(
        self, sponsored, fake_speech
    ):
        """CALL-58: Sound the service has not read is held up to a few frames; one more ends the hop."""
        fake_speech.opening.clear()
        try:
            with hop(sponsored) as socket:
                for _ in range(hearing_route.HELD_FRAMES + 1):
                    socket.send_bytes(bytes(hearing_route.HOP_FRAME_BYTES))
                closed = closed_with(socket)
        finally:
            fake_speech.opening.set()

        assert closed == HearingClose.OVER_CAP

    def test_call_58_sound_spoken_while_the_service_opens_slowly_is_held_and_its_sentence_still_enters_the_window(
        self, sponsored, fake_speech
    ):
        """CALL-58: The hold covers the client's opening bound, so a session that opens late, after the sound of that
        whole bound has been sent, does not end the hop."""
        frames_of_the_opening_bound = int(OPENING_SECONDS * SessionInput().format.rate) // HOP_FRAME_SAMPLES
        fake_speech.opening.clear()
        try:
            with hop(sponsored) as socket:
                for _ in range(frames_of_the_opening_bound):
                    socket.send_bytes(bytes(hearing_route.HOP_FRAME_BYTES))
                fake_speech.opening.set()
                session = fake_speech.sessions.wait_for(1)
                for event in a_sentence("Guten Tag"):
                    session.say(event)
                session.hang_up()
                closed = closed_with(socket)
        finally:
            fake_speech.opening.set()

        [entry] = entries_of(sponsored)
        assert (closed, entry["text"]) == (HearingClose.NORMAL, "Guten Tag")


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
        """CALL-58: Each end of hearing ends the hop at once."""
        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            session = fake_speech.sessions.wait_for(1)
            session.wait_for_audio(1)

            end(sponsored)
            closed = closed_with(socket)
            session.wait_until_closed()

        assert (closed, session.audio_appends()) == (HearingClose.NORMAL, 1)

    @EVERY_END
    def test_call_58_an_end_while_the_workload_grant_is_awaited_closes_the_browser_and_opens_no_service_session(
        self, sponsored, fake_speech, end
    ):
        """CALL-58: The hop ends at once also while the issuer is still answering for HopIn's own token."""
        hold = hold_grants(sponsored.call.issuer, CLIENT_CREDENTIALS_GRANT)
        try:
            with hop(sponsored) as socket:
                assert hold.parked.wait(timeout=10)
                end(sponsored)
                closed = closed_with(socket)
        finally:
            hold.release.set()

        assert (closed, fake_speech.sessions) == (HearingClose.NORMAL, [])

    def test_call_58_a_sentence_that_finishes_after_the_end_is_not_appended(self, sponsored, fake_speech):
        """CALL-58."""
        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            session = fake_speech.sessions.wait_for(1)
            session.wait_for_audio(1)
            switch_off(sponsored)
            closed_with(socket)
            session.wait_until_closed()
            for event in a_sentence("too late"):
                session.say(event)

        assert entries_of(sponsored) == []

    def test_call_58_a_newer_hop_of_the_seat_ends_the_older(self, sponsored, fake_speech):
        """CALL-58."""
        with hop(sponsored) as older:
            older.send_bytes(SOUND)
            fake_speech.sessions.wait_for(1).wait_for_audio(1)

            with hop(sponsored) as newer:
                newer.send_bytes(SOUND)
                second = fake_speech.sessions.wait_for(2)
                second.wait_for_audio(1)
                older_closed = closed_with(older)
                second.hang_up()
                newer_closed = closed_with(newer)

        assert (older_closed, newer_closed) == (HearingClose.NORMAL, HearingClose.NORMAL)


def _rechecks_waiting(call):
    return [timer for timer in call.scheduler.pending_timers() if timer.delay == SESSION_RECHECK_SECONDS]


class TestTheSessionIsRechecked:
    def test_call_58_a_hop_whose_session_was_revoked_ends_at_the_next_recheck_while_the_account_keeps_its_seat(
        self, sponsored, fake_speech
    ):
        """CALL-58: Another login of the account holds the seat; revoking the hop's own session ends the hop alone."""
        call = sponsored.call
        hop_login = call.another_device(sponsored.owner_account)
        with hop(sponsored, login=hop_login) as socket:
            socket.send_bytes(SOUND)
            session = fake_speech.sessions.wait_for(1)
            session.wait_for_audio(1)

            call.stores.sessions.delete(hop_login.session.session_id)
            call.pass_time(SESSION_RECHECK_SECONDS)
            closed = closed_with(socket)
            session.wait_until_closed()

        assert (closed, session.audio_appends()) == (HearingClose.NORMAL, 1)

    def test_call_58_a_hop_whose_session_still_admits_goes_on_through_the_recheck(self, sponsored, fake_speech):
        """CALL-58."""
        with hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            session = fake_speech.sessions.wait_for(1)
            session.wait_for_audio(1)

            sponsored.call.pass_time(SESSION_RECHECK_SECONDS)
            socket.send_bytes(SOUND)
            session.wait_for_audio(2)
            session.hang_up()

            assert closed_with(socket) == HearingClose.NORMAL

    def test_call_58_a_recheck_that_fails_ends_the_hop(self, sponsored, fake_speech):
        """CALL-58."""
        call = sponsored.call
        hop_login = call.another_device(sponsored.owner_account)
        with hop(sponsored, login=hop_login) as socket:
            socket.send_bytes(SOUND)
            fake_speech.sessions.wait_for(1).wait_for_audio(1)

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
            fake_speech.sessions.wait_for(1).wait_for_audio(1)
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
            session = fake_speech.sessions.wait_for(1)
            session.wait_for_audio(1)
            hold = call.stores.sessions.hold_loads_of(hop_login.session.session_id)
            checking = call.client.portal.start_task_soon(call.scheduler.advance, SESSION_RECHECK_SECONDS)
            assert hold.parked.wait(timeout=10)

            session.hang_up()
            closed_with(socket)
        hold.release.set()
        checking.result(timeout=10)

        assert len(_rechecks_waiting(call)) == of_the_seats


HEARD_SEATS = ParticipationSignal.HEARD_SEATS.value
REFUSED = refused_with(RefusalCode.FORBIDDEN)


def a_hop_the_service_answers_with(answer):
    def drive(scene, fake_speech):
        fake_speech.refusal = answer
        with hop(scene) as socket:
            socket.send_bytes(SOUND)
            closed_with(socket)

    return drive


def a_hop_the_service_breaks(scene, fake_speech):
    with hop(scene) as socket:
        socket.send_bytes(SOUND)
        fake_speech.sessions.wait_for(1).say(failing(RefusalCode.UNAVAILABLE))
        closed_with(socket)


def a_hop_to_a_service_that_is_down(scene, fake_speech):
    fake_speech.stop()
    with hop(scene) as socket:
        socket.send_bytes(SOUND)
        closed_with(socket)


def a_hop_whose_page_sends_text(scene, fake_speech):
    with hop(scene) as socket:
        socket.send_text("sound?")
        closed_with(socket)


def a_hop_whose_token_is_lost(scene, fake_speech):
    lose_the_held_token(scene)
    with hop(scene) as socket:
        closed_with(socket)


def a_hop_the_service_closes_in_order(scene, fake_speech):
    hear_one_sentence(scene, fake_speech)


def a_hop_the_browser_leaves(scene, fake_speech):
    with hop(scene) as socket:
        socket.send_bytes(SOUND)
        fake_speech.sessions.wait_for(1)
        socket.close()


def a_hop_the_switch_ends(scene, fake_speech):
    with hop(scene) as socket:
        socket.send_bytes(SOUND)
        fake_speech.sessions.wait_for(1)
        switch_off(scene)
        closed_with(socket)
    scene.owner.send({"type": ParticipationSignal.AGENT_HEARING.value, "agent_id": scene.agent_id, "on": True})


def not_hearing_told(seat):
    """The state the seat is next told for the owner's seat, which the one agent of the scene hears; the frames before
    it, which name no state, pass over."""
    while True:
        [heard] = seat.frame_of_type(HEARD_SEATS)["seats"]
        if heard["not_hearing"] is not None:
            return heard["not_hearing"]


def states_told(seat):
    """The state of the owner's seat in each `heard_seats` frame the seat has read."""
    return [heard["not_hearing"] for frame in seat.received if frame["type"] == HEARD_SEATS for heard in frame["seats"]]


class TestANotHeardSeatIsTold:
    @pytest.mark.parametrize(
        ("drive", "state"),
        [
            pytest.param(
                a_hop_the_service_answers_with(refused_with(RefusalCode.BUSY, headers=(("Retry-After", "2"),))),
                HearingFailure.BUSY,
                id="busy",
            ),
            pytest.param(a_hop_the_service_answers_with(REFUSED), HearingFailure.FAILED, id="refused"),
            pytest.param(
                a_hop_the_service_answers_with(Refusal(HTTPStatus.OK)), HearingFailure.FAILED, id="off_the_wire"
            ),
            pytest.param(a_hop_the_service_breaks, HearingFailure.FAILED, id="an_error_event"),
            pytest.param(a_hop_to_a_service_that_is_down, HearingFailure.FAILED, id="the_service_down"),
            pytest.param(a_hop_whose_page_sends_text, HearingFailure.FAILED, id="a_text_frame"),
            pytest.param(a_hop_whose_token_is_lost, HearingFailure.NO_ACCESS, id="no_held_token_at_the_open"),
        ],
    )
    def test_call_369_each_end_not_heard_tells_every_seat_its_state(self, sponsored, fake_speech, drive, state):
        """CALL-368, CALL-369, CALL-370: A hop that ends not heard, or is refused for want of a token, tells every
        seat the seat's state."""
        drive(sponsored, fake_speech)

        assert (not_hearing_told(sponsored.owner), not_hearing_told(sponsored.member)) == (state, state)

    @pytest.mark.parametrize(
        "drive",
        [a_hop_the_service_closes_in_order, a_hop_the_browser_leaves, a_hop_the_switch_ends],
        ids=["the_service_closes_in_order", "the_browser_leaves", "the_switch_goes_off"],
    )
    def test_call_369_an_end_in_order_or_the_persons_own_tells_no_state(self, sponsored, fake_speech, drive):
        """CALL-369: A hop that ends in order, by the person leaving or by the switch, leaves the seat heard."""
        drive(sponsored, fake_speech)
        sponsored.owner.send(
            {"type": ParticipationSignal.AGENT_HEARING.value, "agent_id": sponsored.agent_id, "on": True}
        )
        sponsored.owner.frame_of_type(ParticipationSignal.AGENT_HEARING.value)
        sponsored.owner.frame_of_type(HEARD_SEATS)

        assert set(states_told(sponsored.owner)) == {None}

    def test_call_373_a_hop_refused_at_the_token_check_clears_nothing(self, sponsored, fake_speech):
        """CALL-373: A refused hop leaves a state standing: no frame names the seat heard in between."""
        a_hop_whose_token_is_lost(sponsored, fake_speech)
        not_hearing_told(sponsored.owner)
        told = len(states_told(sponsored.owner))
        with hop(sponsored) as socket:
            closed_with(socket)

        again = not_hearing_told(sponsored.owner)

        assert (again, states_told(sponsored.owner)[told:]) == (HearingFailure.NO_ACCESS, [HearingFailure.NO_ACCESS])

    @pytest.mark.parametrize(
        "unheard",
        [switch_off, leaves, sent_away, lease_ends],
        ids=["the_switch_goes_off", "the_agent_leaves", "the_agent_is_sent_away", "the_lease_ends"],
    )
    def test_call_373_a_state_goes_when_nobody_hears_the_seat_and_does_not_return_with_a_new_hearer(
        self, sponsored, fake_speech, second_agents_token, unheard
    ):
        """CALL-373: A state the seat's hops left goes when no agent hears the seat, and a later hearer meets none."""
        a_hop_the_service_answers_with(REFUSED)(sponsored, fake_speech)
        not_hearing_told(sponsored.owner)

        unheard(sponsored)
        if unheard is switch_off:
            assert sponsored.owner.frame_of_type(HEARD_SEATS)["seats"] == []
        sponsored.add_second_agent()

        [heard] = sponsored.owner.frame_of_type(HEARD_SEATS)["seats"]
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
            [],
        )
