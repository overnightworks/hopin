"""The agent's `speak` when the sentence cannot be spoken or the voice fails."""

import logging
from functools import partial

import pytest
from agents.member import LEASE_SECONDS, SPEAK_TOOL, PlaceRef
from logline.testing import captured
from speech_client.testing import AudioAnswer, RefusalAnswer, Sentence
from speech_client.wire import (
    SPEECH_PATH,
    RefusalCode,
    VoiceId,
    refusal,
)

from hopin.agent.speaking import SPEAK_MAX_BYTES
from hopin.agent.speech_settings import SpeechService
from hopin.agent.tools import CALL_KIND, JOIN_CALL, SPEAK_MAX_CHARACTERS
from hopin.participation.vocabulary import VOICE_PATH
from hopin.rooms.reference import room_reference
from tests.participation.support.speaking_scene import (
    ANSWER_SECONDS,
    CLIENT_CREDENTIALS_GRANT,
    LINE,
    SOUND,
    VOICE,
    drained,
    frames_of,
    grants,
    refusal_of,
    sound_at,
    still_waiting,
)
from tests.support.agent_speak import TEXT, speak
from tests.support.dialed_call import join_arguments
from tests.support.log_fields import is_logged
from tests.support.loopback_origin import Origin
from tests.support.speech_origin import (
    AUDIENCE_SCOPE,
    NOT_A_WAV,
    event_stream_past_its_done,
    failures_in,
    not_chunked_answer,
    silent_wav,
    speak_failures,
    with_sample_rate,
)

pytestmark = [pytest.mark.integration, pytest.mark.speaks_through_fake_speech]

VOICE_UNAVAILABLE = "agent_voice.lost"
STREAM_BROKEN = "voice_stream.broken"
UNREADABLE = "unreadable_audio"
failures_of = speak_failures
breaks_of = partial(failures_in, event=STREAM_BROKEN)


def scripted(request, answer):
    """Script the speech service's next sentence with `answer`, bytes being what only the raw origin can answer."""
    if isinstance(answer, bytes):
        request.getfixturevalue("raw_speech_origin").serve(SPEECH_PATH, answer)
    else:
        request.getfixturevalue("fake_speech").answer_speech(answer)


def voices_lost(lines):
    """The reason and the room reference of each line that says the agent's voice was lost."""
    return [(line["reason"], line["room_ref"]) for line in failures_in(lines, VOICE_UNAVAILABLE)]


SPEECH_FAILS = [
    pytest.param(RefusalAnswer(refusal(RefusalCode.FORBIDDEN)), "refused", id="refused"),
    pytest.param(RefusalAnswer(refusal(RefusalCode.BUSY), retry_after_seconds=3), "busy", id="busy"),
    pytest.param(not_chunked_answer(), "malformed", marks=pytest.mark.speaks_through_raw_origin, id="malformed"),
    pytest.param(AudioAnswer(Sentence((NOT_A_WAV,))), "malformed", id="unreadable-sound"),
    pytest.param(AudioAnswer(Sentence((with_sample_rate(SOUND, 0),))), "malformed", id="zero-sample-rate"),
]
"""A speech service that fails before any sound."""

STREAM_BREAKS = [
    pytest.param(AudioAnswer(Sentence((SOUND,)), cut=True), "cut", id="cut"),
    pytest.param(AudioAnswer(Sentence((SOUND, bytes(SPEAK_MAX_BYTES)))), "over_cap", id="over-cap"),
    pytest.param(AudioAnswer(Sentence((silent_wav(0),))), UNREADABLE, id="no-sound-at-all"),
    pytest.param(
        event_stream_past_its_done(SOUND),
        "malformed",
        marks=pytest.mark.speaks_through_raw_origin,
        id="wire-break",
    ),
]
"""A speech service whose stream breaks off after the sound began."""


class TestWhenTheSentenceCannotBeSpoken:
    def test_call_60_a_sentence_one_character_over_the_bound_is_too_long_and_nobody_is_called(
        self, joined_agent, fake_speech
    ):
        """CALL-60, CALL-132."""
        dialed = speak(joined_agent, "x" * (SPEAK_MAX_CHARACTERS + 1))

        assert (refusal_of(dialed), fake_speech.speech_requests) == ((True, {"refused": "too_long"}), ())

    def test_call_61_an_agent_with_no_held_token_is_unavailable_and_nothing_is_written(
        self, adding_call, joined_agent, fake_speech
    ):
        """CALL-61."""
        adding_call.issuer.standard_token_exchange_enabled = False
        for _ in range(3):
            joined_agent.call.pass_time(LEASE_SECONDS - 1)
            joined_agent.standings()
        grants_before = len(grants(joined_agent, CLIENT_CREDENTIALS_GRANT))

        with captured("hopin") as logs:
            dialed = speak(joined_agent)
        drained(joined_agent)

        assert (
            refusal_of(dialed),
            failures_of(logs),
            voices_lost(logs),
            len(grants(joined_agent, CLIENT_CREDENTIALS_GRANT)) - grants_before,
            fake_speech.speech_requests,
            joined_agent.entries(),
            "voice_state" in joined_agent.window(),
            frames_of(joined_agent.member, LINE),
        ) == ((True, {"refused": "unavailable"}), ["no_voice"], [], 0, (), [], False, [])


class TestWhenTheVoiceFails:
    @pytest.mark.parametrize(("answer", "logged"), SPEECH_FAILS)
    def test_call_61_a_sentence_speech_does_not_answer_whole_is_written_as_the_agents_line_with_one_closed_code_logged(
        self, joined_agent, request, answer, logged
    ):
        """CALL-61."""
        scripted(request, answer)

        with captured("hopin") as logs:
            written = speak(joined_agent)
        drained(joined_agent)

        [entry] = joined_agent.entries()
        assert (written.is_error, written.outcome, failures_of(logs), voices_lost(logs)) == (
            False,
            {"written": True},
            [logged],
            [(logged, room_reference(joined_agent.owner.room_id))],
        )
        assert (entry["text"], entry["own"], entry["spoken"]) == (TEXT, True, False)
        assert [frames_of(seat, VOICE) for seat in (joined_agent.owner, joined_agent.member)] == [[], []]
        assert [len(frames_of(seat, LINE)) for seat in (joined_agent.owner, joined_agent.member)] == [1, 1]

    @pytest.mark.parametrize(("answer", "logged"), STREAM_BREAKS)
    def test_call_462_a_stream_that_breaks_off_after_the_sound_began_cuts_the_sentence_with_one_closed_code_logged(
        self, joined_agent, request, answer, logged
    ):
        """CALL-462."""
        scripted(request, answer)

        with captured("hopin") as logs:
            spoken = speak(joined_agent, seconds=None)
            joined_agent.call.after_sounds_released(1)
        drained(joined_agent)

        [entry] = joined_agent.entries()
        assert (spoken.is_error, spoken.outcome, breaks_of(logs), voices_lost(logs)) == (
            False,
            {"spoken": True},
            [{"reason": logged}],
            [],
        )
        assert (entry["text"], entry["own"], entry["spoken"], entry["cut"]) == (TEXT, True, True, True)
        assert [len(frames_of(seat, LINE)) for seat in (joined_agent.owner, joined_agent.member)] == [1, 1]

    def test_call_61_a_workload_token_the_issuer_refuses_writes_the_sentence_and_speech_is_not_called(
        self, adding_call, joined_agent, fake_speech
    ):
        """CALL-61."""
        adding_call.issuer.service_accounts_enabled = False

        with captured("hopin") as logs:
            written = speak(joined_agent)

        assert (written.outcome, failures_of(logs), fake_speech.speech_requests) == (
            {"written": True},
            ["workload_token_refused"],
            (),
        )

    def test_call_61_a_sentence_with_nothing_to_pronounce_is_written_and_speech_is_not_called(
        self, joined_agent, fake_speech
    ):
        """CALL-61."""
        with captured("hopin") as logs:
            written = speak(joined_agent, text="... !?")

        assert (written.outcome, failures_of(logs), fake_speech.speech_requests) == (
            {"written": True},
            ["input_refused"],
            (),
        )


class TestASentenceWithNoText:
    def test_call_60_a_blank_one_is_unavailable_with_no_text_logged_and_nobody_is_called(
        self, joined_agent, fake_speech
    ):
        """CALL-60, CALL-133."""
        place = PlaceRef(kind=CALL_KIND, id=joined_agent.owner.room_id).model_dump()
        arguments = {"place": place, "text": "   "}

        with captured("hopin") as logs:
            dialed = joined_agent.call.call(joined_agent.token, SPEAK_TOOL, arguments)

        assert (refusal_of(dialed), failures_of(logs), fake_speech.speech_requests) == (
            (True, {"refused": "unavailable"}),
            ["no_text"],
            (),
        )


class TestAPersonsOwnAgent:
    def test_call_60_it_has_no_token_held_and_its_speak_is_unavailable_and_nobody_is_called(
        self, joined_agent, fake_speech
    ):
        """CALL-60, CALL-109."""
        call = joined_agent.call
        token = call.token(joined_agent.member_account)
        call.call(token, JOIN_CALL, join_arguments(joined_agent.member))
        place = PlaceRef(kind=CALL_KIND, id=joined_agent.member.room_id).model_dump()

        dialed = call.call(token, SPEAK_TOOL, {"place": place, "text": TEXT})

        assert (refusal_of(dialed), fake_speech.speech_requests) == ((True, {"refused": "unavailable"}), ())


class TestAServiceThatIsNotThere:
    @pytest.fixture
    def speaking_service(self):
        gone = Origin()
        origin = gone.base_url
        gone.close()
        return SpeechService(origin, VoiceId.THORSTEN, AUDIENCE_SCOPE)

    def test_call_61_the_sentence_is_written_and_unreachable_is_logged(self, joined_agent):
        """CALL-61."""
        with captured("hopin") as logs:
            written = speak(joined_agent)

        assert (written.outcome, failures_of(logs)) == ({"written": True}, ["unreachable"])


class TestEveryEndAtTheRoute:
    def test_call_60_a_lease_that_runs_out_drops_the_sound_and_the_next_speak_is_not_active(
        self, joined_agent, fake_speech, speaking_behind
    ):
        """CALL-60, CALL-151."""
        fake_speech.answer_speech(AudioAnswer(Sentence((silent_wav(LEASE_SECONDS + 1),))))
        speak(joined_agent, seconds=LEASE_SECONDS + 1)
        waiting = speaking_behind()
        waiting_before = still_waiting(joined_agent, waiting)
        path = f"{VOICE_PATH}/{joined_agent.member.frame_of_type(VOICE)['voice_id']}"

        joined_agent.call.pass_time(LEASE_SECONDS)
        drained(joined_agent)

        assert (
            waiting_before,
            joined_agent.call.voice(joined_agent.member_login, path).status_code,
            len(frames_of(joined_agent.member, VOICE)),
            refusal_of(waiting.result(timeout=ANSWER_SECONDS)),
            refusal_of(speak(joined_agent)),
        ) == (True, 404, 1, (True, {"refused": "not_active"}), (True, {"refused": "not_active"}))


class TestNothingLeaks:
    def test_call_60_no_frame_to_a_seat_and_no_route_answer_carries_a_token(self, joined_agent):
        """CALL-60, CALL-156."""
        speak(joined_agent)
        answers = []
        for seat in (joined_agent.owner, joined_agent.member):
            fetched = sound_at(joined_agent, seat)
            answers.append(repr(fetched.headers))
        drained(joined_agent)

        issuer = joined_agent.call.issuer
        tokens = [*issuer.issued_access_tokens, joined_agent.token]
        seen = repr([seat.received for seat in (joined_agent.owner, joined_agent.member)]) + repr(answers)
        assert [token for token in tokens if token in seen] == []

    def test_call_60_a_debug_log_of_a_sentence_carries_no_text_no_sound_and_no_token(self, joined_agent, caplog):
        """CALL-60."""
        with caplog.at_level(logging.DEBUG), captured("hopin", level="debug") as logs:
            speak(joined_agent)
            sound_at(joined_agent, joined_agent.member)
        issuer = joined_agent.call.issuer
        tokens = issuer.issued_access_tokens

        leaked = [needle for needle in (TEXT, SOUND.hex(), *tokens) if needle in caplog.text or is_logged(logs, needle)]
        assert leaked == []
