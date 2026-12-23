"""What a speech service answers, as bytes on a loopback origin, and how a test reads what it was sent."""

import base64
import io
import struct
import wave
from http import HTTPStatus

from logline import Outcome
from speech_client.wire import (
    HEALTH_PATH,
    SPEECH_PATH,
    VOICES,
    AudioEventType,
    Health,
    HearingHealth,
    ResponseFormat,
    SentenceMarks,
    Sound,
    SpeakingHealth,
    SpeechRequest,
    StreamFormat,
    VoiceHealth,
    VoiceId,
    Word,
    answer_media_type,
    audio_event,
    refusal,
)

from tests.support.log_fields import fields_of
from tests.support.loopback_origin import Origin, http_response

NOT_A_WAV = b"RIFF\x00\x00\x00\x00WAVE-spoken-by-the-fake-service"
WAV_MEDIA_TYPE = ResponseFormat.WAV.media_type
EVENT_STREAM_MEDIA_TYPE = answer_media_type(ResponseFormat.WAV, StreamFormat.SSE)
AUDIENCE_SCOPE = "speech-service-audience"
SAMPLE_RATE_OFFSET = 24  # in a canonical 44-byte header, after the format, channel count
SAMPLE_RATE = 22050
DATA_SIZE_OFFSET = 40  # in a canonical 44-byte header, the size field of the data chunk


def silent_wav(seconds: float = 0.2, rate: int = 8000) -> bytes:
    """A WAV a browser decodes: mono 16-bit silence."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(rate)
        writer.writeframes(bytes(int(seconds * rate) * 2))
    return buffer.getvalue()


SPOKEN_WAV = silent_wav(0.1)


def with_sample_rate(wav: bytes, rate: int) -> bytes:
    """The WAV with its header's sample rate overwritten, as a wave writer refuses to write it."""
    header = bytearray(wav)
    struct.pack_into("<I", header, SAMPLE_RATE_OFFSET, rate)
    return bytes(header)


def with_data_size(wav: bytes, size: int) -> bytes:
    """The WAV with the size its header declares for its sound overwritten, as a stream declares it before its end."""
    header = bytearray(wav)
    struct.pack_into("<I", header, DATA_SIZE_OFFSET, size)
    return bytes(header)


def _chunked_head(media_type: str) -> bytes:
    return (
        f"HTTP/1.1 200 OK\r\nContent-Type: {media_type}\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
    ).encode()


def _chunk(body: bytes) -> bytes:
    return f"{len(body):x}\r\n".encode() + body + b"\r\n"


def chunked_wav(wav: bytes, *, terminated: bool = True) -> bytes:
    return _chunked_head(WAV_MEDIA_TYPE) + _chunk(wav) + (b"0\r\n\r\n" if terminated else b"")


def _audio_delta(audio: bytes) -> bytes:
    return audio_event(AudioEventType.DELTA, audio=base64.b64encode(audio).decode("ascii"))


def _marks_and_done(words: tuple[Word, ...] | None, sounds: tuple[Sound, ...] | None = None) -> bytes:
    marks = SentenceMarks(words=words, sounds=sounds)
    return audio_event(AudioEventType.MARKS, **marks.model_dump(mode="json")) + audio_event(AudioEventType.DONE)


def event_stream(
    *audio: bytes,
    words: tuple[Word, ...] | None = None,
    sounds: tuple[Sound, ...] | None = None,
    terminated: bool = True,
) -> bytes:
    """A chunked `sse` answer (WIRE-158) that carries the WAV, joined from its `audio` parts, as one audio event each,
    then the marks of its one voice sentence, `words` and `sounds` being none for a voice that marks nothing, and
    `done`;
    unterminated, it ends after the audio."""
    events = b"".join(_audio_delta(part) for part in audio) + (_marks_and_done(words, sounds) if terminated else b"")
    return _event_answer(events, terminated=terminated)


def event_stream_past_its_done(audio: bytes) -> bytes:
    """An `sse` answer that breaks the wire: the whole WAV and `done`, then one more audio event."""
    return _event_answer(_audio_delta(audio) + _marks_and_done(None) + _audio_delta(audio), terminated=True)


def _event_answer(events: bytes, *, terminated: bool) -> bytes:
    return _chunked_head(EVENT_STREAM_MEDIA_TYPE) + _chunk(events) + (b"0\r\n\r\n" if terminated else b"")


def event_stream_in_two(
    wav: bytes, words: tuple[Word, ...] | None = None, sounds: tuple[Sound, ...] | None = None
) -> tuple[bytes, bytes]:
    """An `sse` answer split where a service pauses while it renders: the head with the first half of the audio, and
    the second half with the marks, `done` and the end of the body."""
    header_bytes = DATA_SIZE_OFFSET + 4
    middle = header_bytes + (len(wav) - header_bytes) // 4 * 2
    rest = _chunk(_audio_delta(wav[middle:]) + _marks_and_done(words, sounds)) + b"0\r\n\r\n"
    return _chunked_head(EVENT_STREAM_MEDIA_TYPE) + _chunk(_audio_delta(wav[:middle])), rest


def refusal_answer(code, param=None, *, retry_after_seconds=None) -> bytes:
    wired = refusal(code, param)
    status = wired.status
    extra = b"" if retry_after_seconds is None else f"Retry-After: {retry_after_seconds}\r\n".encode()
    return http_response(f"{status.value} {status.phrase}", wired.model_dump_json().encode(), extra_header=extra)


def not_chunked_answer() -> bytes:
    return http_response(
        f"{HTTPStatus.OK.value} OK", NOT_A_WAV, extra_header=f"Content-Type: {WAV_MEDIA_TYPE}\r\n".encode()
    )


def speaking(origin: Origin, answer: bytes) -> None:
    origin.serve(SPEECH_PATH, answer)


def health_answer(*offered: VoiceId, unready: tuple[VoiceId, ...] = ()) -> bytes:
    """A health answer that offers the voices as ready, and the `unready` ones as offered but not ready."""
    voices = {
        voice.value: VoiceHealth(
            model=VOICES[voice].model,
            name=VOICES[voice].name,
            languages=VOICES[voice].languages,
            takes_instructions=VOICES[voice].takes_instructions,
            ready=voice not in unready,
            sample_rate=SAMPLE_RATE,
        )
        for voice in (*offered, *unready)
    }
    health = Health(
        speaking=SpeakingHealth(ready=bool(offered), voices=voices),
        hearing=HearingHealth(model="speech", ready=True),
        card_memory_mb=0,
    )
    return http_response(f"{HTTPStatus.OK.value} OK", health.model_dump_json().encode())


def offering(origin: Origin, *offered: VoiceId, unready: tuple[VoiceId, ...] = ()) -> None:
    """From now on the origin's health offers exactly these voices."""
    origin.serve(HEALTH_PATH, health_answer(*offered, unready=unready))


def speech_requests(origin: Origin) -> list:
    """The requests the origin got to speak a sentence, not those that read its health."""
    return [request for request in origin.requests if request[1] == SPEECH_PATH]


def header_of(request, name: str) -> str:
    _, _, headers, _ = request
    return next(value for header, value in headers.items() if header.lower() == name.lower())


def spoken_request(request) -> SpeechRequest:
    """The request parsed with the client's own model, never rebuilt."""
    _, _, _, body = request
    return SpeechRequest.model_validate_json(body)


SPEAK_EVENT = "speak.ended"


def speak_failures(lines) -> list[str]:
    """The closed reason of each speak step that ended refused, in order."""
    return [line["reason"] for line in lines.events(SPEAK_EVENT) if line["outcome"] == Outcome.REFUSED]


def failures_in(logs, event: str) -> list[dict]:
    """What each log line of the event carries besides its name and level: the closed codes of a failure."""
    return fields_of(logs.events(event), "event", "level")
