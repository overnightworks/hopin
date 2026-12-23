import asyncio
import base64
import secrets

import pytest
from logline import Outcome, unit_trace
from logline.testing import captured, configured
from speech_client.testing import AudioAnswer, RefusalAnswer, Sentence
from speech_client.wire import (
    AUTHORIZATION_HEADER,
    SPEECH_PATH,
    TRACEPARENT_HEADER,
    WORKLOAD_TOKEN_HEADER,
    Language,
    RefusalCode,
    VoiceId,
    refusal,
)

from hopin.agent.speech import SpeechVoice
from hopin.agent.speech_settings import SpeechService
from hopin.game.vocabulary import VOICE_DEADLINE_SECONDS, VOICE_MAX_BYTES
from tests.game.support.world import OFFERING_GERMAN_AND_ENGLISH, build_world
from tests.support.issuer import grant_types
from tests.support.log_fields import is_logged
from tests.support.loopback_origin import ARRIVAL_CAP_SECONDS, Origin
from tests.support.speech_origin import (
    AUDIENCE_SCOPE,
    SPOKEN_WAV,
    not_chunked_answer,
)
from tests.support.waiting import wait_for

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

TEXT = f"Wie heißt die Hauptstadt {secrets.token_hex(8)}?"
VOICE_NAME = VoiceId.THORSTEN


def failures_of(lines):
    """The closed reason of each game voice step that ended refused, in order."""
    return [line["reason"] for line in lines.events("game_voice.ended") if line["outcome"] == Outcome.REFUSED]


def workload_refusals_of(lines):
    return [line["reason"] for line in lines.events("workload_token.ended") if line["outcome"] == Outcome.REFUSED]


WHOLE = AudioAnswer(Sentence((SPOKEN_WAV,)))
HELD = AudioAnswer(Sentence((SPOKEN_WAV,)), held_before=0)
OUTCOMES = [
    pytest.param(RefusalAnswer(refusal(RefusalCode.FORBIDDEN)), "refused", id="refused"),
    pytest.param(RefusalAnswer(refusal(RefusalCode.BUSY), retry_after_seconds=3), "busy", id="busy"),
    pytest.param(AudioAnswer(Sentence((SPOKEN_WAV,)), cut=True), "cut", id="cut"),
    pytest.param(AudioAnswer(Sentence((SPOKEN_WAV + bytes(VOICE_MAX_BYTES),))), "over_cap", id="over-cap"),
    pytest.param(not_chunked_answer(), "malformed", id="malformed"),
]


@pytest.fixture
def world(sign_in_settings):
    return build_world(sign_in_settings())


@pytest.fixture
def fake_speech(fake_speech):
    fake_speech.answer_speech(WHOLE)
    return fake_speech


def voice_of(world, origin, deadline_seconds=VOICE_DEADLINE_SECONDS, voice_name=VOICE_NAME):
    service = SpeechService(origin, voice_name, AUDIENCE_SCOPE)
    return SpeechVoice(service, deadline_seconds, VOICE_MAX_BYTES, world.relying_party, world.starter_person)


class TestSpeaking:
    async def test_a_line_goes_to_the_service_on_the_starters_token_and_the_workload_token_and_comes_back_whole(
        self, world, fake_speech
    ):
        """GM-21: A line goes to the service on the starter's token and the workload token and comes back whole."""
        person, workload = secrets.token_urlsafe(), secrets.token_urlsafe()
        world.issuer.refresh_answer_members["access_token"] = person
        world.issuer.workload_answer_members["access_token"] = workload
        starter, _ = world.starter()

        wav = await voice_of(world, fake_speech.origin).speak(starter, TEXT, asyncio.Event())

        [request] = fake_speech.speech_requests
        assert wav == SPOKEN_WAV
        assert (request.request.input, request.request.voice) == (TEXT, VOICE_NAME)
        assert request.headers[AUTHORIZATION_HEADER.lower()] == f"Bearer {person}"
        assert request.headers[WORKLOAD_TOKEN_HEADER.lower()] == workload
        assert [world.issuer.issued_access_tokens.count(token) for token in (person, workload)] == [1, 1]

    async def test_it_asks_the_issuer_for_one_refresh_grant_and_one_workload_grant_for_the_audience_scope(
        self, world, fake_speech
    ):
        """GM-21: It asks the issuer for one refresh grant and one workload grant for the audience scope."""
        starter, _ = world.starter()

        await voice_of(world, fake_speech.origin).speak(starter, TEXT, asyncio.Event())

        assert grant_types(world.issuer) == ["refresh_token", "client_credentials"]
        workload_grant = world.issuer.requests[1]
        assert workload_grant.form["scope"] == AUDIENCE_SCOPE

    async def test_a_line_spoken_inside_a_trace_reaches_the_service_in_that_trace(self, world, fake_speech):
        starter, _ = world.starter()

        trace_id = secrets.token_hex(16)

        with configured("hopin"), unit_trace(f"00-{trace_id}-{secrets.token_hex(8)}-01"):
            await voice_of(world, fake_speech.origin).speak(starter, TEXT, asyncio.Event())

        [request] = fake_speech.speech_requests
        assert request.headers[TRACEPARENT_HEADER.lower()].split("-")[1] == trace_id


class TestTheLanguageOfALine:
    @pytest.mark.parametrize("voice_name", [VoiceId.THORSTEN, VoiceId.RYAN])
    async def test_a_line_is_spoken_in_the_language_of_the_starters_page_which_is_german(
        self, world, fake_speech, voice_name
    ):
        starter, _ = world.starter()

        wav = await voice_of(world, fake_speech.origin, voice_name=voice_name).speak(starter, TEXT, asyncio.Event())

        [request] = fake_speech.speech_requests
        assert (wav, request.request.language) == (SPOKEN_WAV, Language.DE)

    @pytest.mark.parametrize(("account_language", "spoken"), [("en", Language.EN), (None, Language.DE)])
    async def test_a_line_is_spoken_in_the_starters_language(
        self, sign_in_settings, fake_speech, account_language, spoken
    ):
        """GM-39: A line is spoken in the starter's language: the account's, else the default."""
        world = build_world(sign_in_settings(), OFFERING_GERMAN_AND_ENGLISH)
        starter, _ = world.starter(account_language=account_language)

        wav = await voice_of(world, fake_speech.origin, voice_name=VoiceId.RYAN).speak(starter, TEXT, asyncio.Event())

        [request] = fake_speech.speech_requests
        assert (wav, request.request.language) == (SPOKEN_WAV, spoken)

    async def test_a_starters_language_the_voice_does_not_speak_leaves_the_line_text_only(
        self, sign_in_settings, fake_speech
    ):
        """GM-34: A starter's language the voice does not speak leaves the line text only, before any token."""
        world = build_world(sign_in_settings(), OFFERING_GERMAN_AND_ENGLISH)
        starter, _ = world.starter(account_language="en")

        with captured("hopin") as logs:
            wav = await voice_of(world, fake_speech.origin, voice_name=VoiceId.THORSTEN).speak(
                starter, TEXT, asyncio.Event()
            )

        assert (wav, failures_of(logs), grant_types(world.issuer), fake_speech.speech_requests) == (
            None,
            ["language_unavailable"],
            [],
            (),
        )


class TestWithoutAVoice:
    @pytest.mark.parametrize(("answer", "logged"), OUTCOMES)
    async def test_an_answer_that_is_no_whole_wav_is_nothing_and_logs_its_outcome_code(
        self, world, fake_speech, answer, logged
    ):
        """GM-34: An answer that is no whole WAV is nothing and logs its outcome code."""
        if isinstance(answer, bytes):
            raw = Origin()
            raw.serve(SPEECH_PATH, answer)
            url = raw.base_url
        else:
            raw, url = None, fake_speech.origin
            fake_speech.answer_speech(answer)
        starter, _ = world.starter()

        with captured("hopin") as logs:
            wav = await voice_of(world, url).speak(starter, TEXT, asyncio.Event())
        if raw:
            raw.close()

        assert (wav, failures_of(logs)) == (None, [logged])

    async def test_a_service_that_is_not_there_is_nothing_and_logs_unreachable(self, world):
        """GM-34: A service that is not there is nothing and logs unreachable."""
        gone = Origin()
        gone.close()
        voice = voice_of(world, gone.base_url)
        starter, _ = world.starter()

        with captured("hopin") as logs:
            wav = await voice.speak(starter, TEXT, asyncio.Event())

        assert (wav, failures_of(logs)) == (None, ["unreachable"])

    async def test_an_answer_past_the_deadline_is_nothing_and_logs_past_deadline(self, world, fake_speech):
        """GM-34: An answer past the deadline is nothing and logs past deadline."""
        fake_speech.answer_speech(HELD)
        starter, _ = world.starter()

        with captured("hopin") as logs:
            wav = await voice_of(world, fake_speech.origin, deadline_seconds=0.2).speak(starter, TEXT, asyncio.Event())

        assert (wav, failures_of(logs)) == (None, ["past_deadline"])

    async def test_a_call_cut_at_the_games_deadline_is_nothing_and_ends_its_one_line_refused_past_deadline(
        self, world, fake_speech
    ):
        """GM-34: A call cut at the game's deadline is nothing and ends its one line refused past deadline."""
        fake_speech.answer_speech(HELD)
        starter, _ = world.starter()

        with captured("hopin") as logs:
            cut = asyncio.Event()
            call = asyncio.create_task(voice_of(world, fake_speech.origin).speak(starter, TEXT, cut))
            await asyncio.to_thread(wait_for, lambda: fake_speech.speech_requests, seconds=ARRIVAL_CAP_SECONDS)
            cut.set()
            wav = await call
            fake_speech.release()

        ended = logs.events("game_voice.ended")
        assert (wav, [(line["outcome"], line.get("reason")) for line in ended]) == (
            None,
            [(Outcome.REFUSED, "past_deadline")],
        )

    async def test_a_call_cancelled_by_the_end_of_its_run_stays_cancelled_and_ends_its_one_line_cancelled(
        self, world, fake_speech
    ):
        """GM-34: A call cancelled by the end of its run stays cancelled and ends its one line cancelled."""
        fake_speech.answer_speech(HELD)
        starter, _ = world.starter()

        with captured("hopin") as logs:
            call = asyncio.create_task(voice_of(world, fake_speech.origin).speak(starter, TEXT, asyncio.Event()))
            await asyncio.to_thread(wait_for, lambda: fake_speech.speech_requests, seconds=ARRIVAL_CAP_SECONDS)
            call.cancel()
            with pytest.raises(asyncio.CancelledError):
                await call
            fake_speech.release()

        assert [line["outcome"] for line in logs.events("game_voice.ended")] == [Outcome.CANCELLED]

    async def test_a_starter_without_a_standing_session_is_nothing_and_no_workload_token_is_asked_for(
        self, world, fake_speech
    ):
        """GM-34: A starter without a standing session is nothing and no workload token is asked for."""
        starter, _ = world.starter(with_refresh_token=False)

        with captured("hopin") as logs:
            wav = await voice_of(world, fake_speech.origin).speak(starter, TEXT, asyncio.Event())

        assert (wav, failures_of(logs), grant_types(world.issuer), fake_speech.speech_requests) == (
            None,
            ["starter_token_refused"],
            [],
            (),
        )

    async def test_a_refused_workload_token_is_nothing_and_logs_the_issuers_closed_error(self, world, fake_speech):
        """GM-34: A refused workload token is nothing and logs the issuer's closed error."""
        world.issuer.service_accounts_enabled = False
        starter, _ = world.starter()

        with captured("hopin") as logs:
            wav = await voice_of(world, fake_speech.origin).speak(starter, TEXT, asyncio.Event())

        assert (wav, failures_of(logs), workload_refusals_of(logs), fake_speech.speech_requests) == (
            None,
            ["workload_token_refused"],
            ["unauthorized_client"],
            (),
        )

    async def test_a_line_without_a_letter_or_digit_is_nothing_and_never_leaves(self, world, fake_speech):
        """GM-34: A line without a letter or digit is nothing and never leaves."""
        starter, _ = world.starter()

        with captured("hopin") as logs:
            wav = await voice_of(world, fake_speech.origin).speak(starter, "…!?", asyncio.Event())

        assert (wav, failures_of(logs), fake_speech.speech_requests) == (None, ["input_refused"], ())

    async def test_no_log_holds_the_text_a_token_or_the_audio(self, world, fake_speech):
        """GM-34: No log holds the text, a token or the audio."""
        starter, _ = world.starter()

        with captured("hopin") as logs:
            await voice_of(world, fake_speech.origin).speak(starter, TEXT, asyncio.Event())
            fake_speech.answer_speech(RefusalAnswer(refusal(RefusalCode.FORBIDDEN)))
            await voice_of(world, fake_speech.origin).speak(starter, TEXT, asyncio.Event())

        secrets_seen = [
            TEXT,
            repr(SPOKEN_WAV),
            SPOKEN_WAV.hex(),
            base64.b64encode(SPOKEN_WAV).decode(),
            *world.issuer.issued_access_tokens,
        ]
        assert [secret for secret in secrets_seen if is_logged(logs, secret)] == []
