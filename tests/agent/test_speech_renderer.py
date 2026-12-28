"""A crash of the speech client's stream after the sound began reaches the sentence's reader as that crash.

The worker that reads the stream runs in the trace of the turn that asked for the sentence."""

import asyncio
import secrets

import pytest
from logline import current_traceparent, unit_trace
from logline.testing import configured
from pydantic import SecretStr
from speech_client.outcomes import PastDeadline
from speech_client.speak import SpokenChunk
from speech_client.testing import AudioAnswer, Sentence
from speech_client.wire import SPEECH_PATH, Language, SentenceMarks, Sound, StreamFormat, VoiceId, Word

from hopin.agent.speaking import SPEECH_STREAM, SpeechRenderer
from hopin.agent.speech_settings import SpeechService
from hopin.participation.sentence_sound import (
    SoundChunk,
    SoundFormat,
    SoundLength,
    SpokenSound,
    VoiceSentenceMarks,
    WordEnd,
)
from hopin.participation.vocabulary import VoiceFailure
from tests.support.speech_origin import SPOKEN_WAV

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


class StubRelyingParty:
    def workload_access_token(self, *, scopes):
        return SecretStr("workload-token")


def renderer_of(speak_stream, origin="http://speech.test", deadline_seconds=1, cap_bytes=1024):
    return SpeechRenderer(
        SpeechService(origin, VoiceId.THORSTEN, "speech-scope"),
        deadline_seconds=deadline_seconds,
        cap_bytes=cap_bytes,
        relying_party=StubRelyingParty(),
        speak_stream=speak_stream,
    )


async def test_the_worker_reading_the_stream_runs_in_the_trace_of_the_turn_that_asked_for_the_sentence():
    """CALL-61."""
    seen = []

    def stream_noting_its_trace(*_arguments, **_named):
        seen.append(current_traceparent())
        yield SpokenChunk(b"first", pcm=b"", sample_rate=16000)

    trace_id = secrets.token_hex(16)

    with configured("hopin"), unit_trace(f"00-{trace_id}-{secrets.token_hex(8)}-01"):
        await renderer_of(stream_noting_its_trace).stream("Guten Tag", "person-token", Language.DE, (VoiceId.THORSTEN,))

    assert [traceparent.split("-")[1] for traceparent in seen] == [trace_id]


async def test_call_61_a_stream_that_crashes_after_the_first_chunk_ends_the_pieces_with_that_crash():
    """CALL-61."""

    def crashing_stream(*_arguments, **_named):
        yield SpokenChunk(b"first", pcm=b"", sample_rate=16000)
        message = "the crash"
        raise RuntimeError(message)

    renderer = renderer_of(crashing_stream)

    rendered = await renderer.stream("Guten Tag", "person-token", Language.DE, (VoiceId.THORSTEN,))

    with pytest.raises(RuntimeError, match="the crash"):
        await anext(rendered.rest)
    assert rendered.first.audio == b"first"


@pytest.mark.integration
async def test_call_223_a_speech_service_that_never_answers_ends_the_render_as_past_the_deadline(raw_speech_origin):
    """CALL-223."""
    raw_speech_origin.serve(SPEECH_PATH, b"", held=True)
    renderer = renderer_of(SPEECH_STREAM, raw_speech_origin.base_url, deadline_seconds=0.2)

    rendered = await asyncio.wait_for(
        renderer.stream("Guten Tag", "person-token", Language.DE, (VoiceId.THORSTEN,)), timeout=5
    )

    assert rendered is VoiceFailure.PAST_DEADLINE


async def test_call_462_a_stream_past_its_deadline_after_the_first_chunk_ends_the_pieces_as_past_the_deadline():
    """CALL-462."""

    def overdue_stream(*_arguments, **_named):
        yield SpokenChunk(b"first", pcm=b"", sample_rate=16000)
        yield PastDeadline()

    renderer = renderer_of(overdue_stream)

    rendered = await renderer.stream("Guten Tag", "person-token", Language.DE, (VoiceId.THORSTEN,))
    pieces = [piece async for piece in rendered.rest]

    assert rendered.first.audio == b"first"
    assert pieces == [VoiceFailure.PAST_DEADLINE]


GUTEN = Word(text="Guten", start_char=0, end_char=5, start=0.0, end=0.04)
TAG = Word(text="Tag", start_char=6, end_char=9, start=0.05, end=0.09)
# The largest times speech's client lets through have no finite number of milliseconds.
ENDLESS_TAG = Word(text="Tag", start_char=6, end_char=9, start=0.05, end=1e306)


@pytest.mark.parametrize(
    ("words", "sounds", "marks"),
    [
        pytest.param(
            (GUTEN, TAG),
            None,
            VoiceSentenceMarks((WordEnd(5, 40), WordEnd(9, 90))),
            id="the words speech proved",
        ),
        pytest.param(None, None, VoiceSentenceMarks(None), id="a voice that marks nothing"),
        pytest.param(
            (GUTEN, ENDLESS_TAG),
            None,
            VoiceSentenceMarks(None),
            id="a word time past every number of milliseconds",
        ),
        pytest.param(
            (GUTEN, TAG),
            (Sound(ipa="g", start=0.0, end=0.02), Sound(ipa="ts", start=0.02, end=0.05, estimated=True)),
            VoiceSentenceMarks(
                (WordEnd(5, 40), WordEnd(9, 90)), (SpokenSound("g", 0.0, 0.02), SpokenSound("ts", 0.02, 0.05))
            ),
            id="the sounds speech timed",
        ),
    ],
)
@pytest.mark.integration
async def test_call_116_the_sentence_is_asked_with_its_marks_which_arrive_after_its_audio(
    fake_speech, words, sounds, marks
):
    """CALL-116, CALL-463, CALL-468."""
    fake_speech.answer_speech(AudioAnswer(Sentence((SPOKEN_WAV,), SentenceMarks(words=words, sounds=sounds))))
    renderer = renderer_of(SPEECH_STREAM, fake_speech.origin, deadline_seconds=5, cap_bytes=len(SPOKEN_WAV))

    rendered = await renderer.stream("Guten Tag", "person-token", Language.DE, (VoiceId.THORSTEN,))
    pieces = [piece async for piece in rendered.rest]
    [request] = fake_speech.speech_requests

    assert (request.request.stream_format, rendered.first, pieces) == (
        StreamFormat.SSE,
        SoundChunk(SPOKEN_WAV, 0.1),
        [marks, SoundLength(100)],
    )


@pytest.mark.integration
async def test_call_442_each_chunk_says_how_long_it_plays(fake_speech):
    """CALL-442."""
    half = len(SPOKEN_WAV) - 800
    parts = (SPOKEN_WAV[:half], SPOKEN_WAV[half:])
    fake_speech.answer_speech(AudioAnswer(Sentence(parts)))
    renderer = renderer_of(SPEECH_STREAM, fake_speech.origin, deadline_seconds=5, cap_bytes=len(SPOKEN_WAV))

    rendered = await renderer.stream("Guten Tag", "person-token", Language.DE, (VoiceId.THORSTEN,))
    chunks = [rendered.first] + [piece async for piece in rendered.rest if isinstance(piece, SoundChunk)]

    assert [(chunk.audio, chunk.seconds) for chunk in chunks] == list(zip(parts, (0.05, 0.05), strict=True))


WAV_HEADER = bytes(44)


@pytest.mark.parametrize(
    ("wav", "pcm"),
    [
        pytest.param(WAV_HEADER, b"", id="a-first-chunk-of-the-header-alone"),
        pytest.param(WAV_HEADER + b"abc", b"ab", id="a-first-chunk-that-splits-a-sample"),
    ],
)
async def test_the_format_of_a_sentences_sound_is_read_from_its_first_chunk(wav, pcm):
    def stream_of_two_chunks(*_arguments, **_named):
        yield SpokenChunk(wav, pcm=pcm, sample_rate=22050)
        yield SpokenChunk(b"later", pcm=b"late", sample_rate=22050)
        yield PastDeadline()

    renderer = renderer_of(stream_of_two_chunks)

    rendered = await renderer.stream("Guten Tag", "person-token", Language.DE, (VoiceId.THORSTEN,))
    await rendered.rest.aclose()

    assert rendered.sound_format == SoundFormat(sample_rate=22050, header_bytes=len(WAV_HEADER))
