"""What a hearing hop writes to the log: how it ends, the transcript relay and what no log line carries."""

import base64
import logging

import pytest
from logline import Outcome
from logline.testing import captured
from speech_client.outcomes import Cut, Refused, Unreachable
from speech_client.relay import HopClose, RuleBroken
from speech_client.testing import Close, RefusalAnswer, Say
from speech_client.wire import RefusalCode, refusal

from hopin.agent import hearing_route
from hopin.rooms.reference import room_reference
from tests.participation.support.hearing_scene import hear_one_sentence, switch_off
from tests.support.hearing_socket import SOUND, a_sentence, closed_with, hop, session_number, wait_for_audio
from tests.support.log_fields import is_logged
from tests.support.waiting import WAIT_SECONDS

pytestmark = [pytest.mark.integration, pytest.mark.hears_through_fake_speech]


def the_browser_leaves(_scene, _session, socket):
    socket.close()


def the_service_closes(_scene, session, socket):
    session.play(Close())
    closed_with(socket)


def the_app_ends_it(scene, _session, socket):
    switch_off(scene)
    closed_with(socket)


class TestHowAHopEndsInTheLog:
    @pytest.mark.parametrize(
        "end",
        [the_browser_leaves, the_service_closes, the_app_ends_it],
        ids=["browser_leaves", "service_closes", "app_ends"],
    )
    def test_call_58_a_hop_that_ends_as_designed_ends_its_step_line_ok_and_names_no_reason(
        self, sponsored, fake_speech, end
    ):
        """CALL-58, CALL-410."""
        with captured("hopin") as lines, hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            session = session_number(fake_speech, 1)
            wait_for_audio(session, 1)
            end(sponsored, session, socket)
            assert lines.wait_for("hearing.ended", timeout=WAIT_SECONDS), "the hop's ending was never logged"

        [ending] = lines.events("hearing.ended")
        assert (
            ending["outcome"],
            "reason" in ending,
            ending["room_ref"],
            isinstance(ending["duration_ms"], float),
        ) == (
            Outcome.OK,
            False,
            room_reference(sponsored.owner.room_id),
            True,
        )

    @pytest.mark.parametrize(
        ("outcome", "reason"),
        [
            (Cut(), "cut"),
            (Unreachable(), "unreachable"),
            (Refused(refusal(RefusalCode.INVALID_REQUEST)), "invalid_request"),
            (RuleBroken(HopClose.TEXT_FRAME), "text_frame"),
            (RuleBroken(HopClose.FRAME_TOO_LARGE), "frame_too_large"),
        ],
    )
    def test_call_58_an_outcome_that_served_nobody_is_named_by_its_closed_reason(self, outcome, reason):
        """CALL-58, CALL-410."""
        assert hearing_route.ending_reason(outcome) == reason


class TestTheTranscriptRelay:
    def test_call_58_a_sentence_writes_its_relay_hop_its_line_and_its_pulse_with_the_room_reference_and_no_content(
        self, sponsored, fake_speech
    ):
        """CALL-58, CALL-410."""
        text = "ein geheimer Satz"
        with captured("hopin") as lines:
            hear_one_sentence(sponsored, fake_speech, text)

        by_event = {line["event"]: line for line in lines.all()}
        relay, entered, pulse = (by_event[name] for name in ("transcript_relay.ended", "line.entered", "pulse.sent"))
        room_ref = room_reference(sponsored.owner.room_id)
        assert (relay["outcome"], relay["room_ref"], entered["room_ref"], entered["seq"], pulse["seq"]) == (
            Outcome.OK,
            room_ref,
            room_ref,
            1,
            1,
        )
        assert (entered["agent_id"], entered["kind"], isinstance(relay["duration_ms"], float)) == (
            pulse["agent_id"],
            "heard",
            True,
        )
        assert (is_logged(lines, text), is_logged(lines, sponsored.owner.room_id)) == (False, False)


class TestNothingIsLogged:
    @pytest.mark.parametrize("ending", ["a_sentence", "a_refusal"])
    def test_call_58_a_debug_log_of_a_hop_carries_no_sound_no_text_and_no_token(
        self, sponsored, fake_speech, caplog, ending
    ):
        """CALL-58, CALL-410."""
        if ending == "a_refusal":
            fake_speech.answer_upgrades(RefusalAnswer(refusal(RefusalCode.FORBIDDEN)))
        text = "ein geheimer Satz"

        with caplog.at_level(logging.DEBUG), captured("hopin", level="debug") as logs, hop(sponsored) as socket:
            socket.send_bytes(SOUND)
            session = session_number(fake_speech, 1) if ending == "a_sentence" else None
            if session is not None:
                session.play(Say(*a_sentence(text)))
                session.play(Close())
            closed_with(socket)

        tokens = sponsored.call.issuer.issued_access_tokens
        sound = (SOUND.hex(), base64.b64encode(SOUND).decode())
        leaked = [needle for needle in (text, *sound, *tokens) if needle in caplog.text or is_logged(logs, needle)]
        assert leaked == []
