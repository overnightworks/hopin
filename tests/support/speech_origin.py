"""The speech services a test configures, the WAVs a speech service speaks, the answers it gives off the wire as bytes
for a loopback origin, and how a test reads the log of a failed voice."""

import io
import struct
import wave
from http import HTTPStatus
from typing import TYPE_CHECKING

from logline import Outcome
from speech_client.testing import FakeSpeechService
from speech_client.wire import (
    SPEECH_PATH,
    AudioEventType,
    Health,
    ResponseFormat,
    SentenceMarks,
    StreamFormat,
    VoiceId,
    answer_media_type,
    audio_delta_event,
    audio_event,
    marks_event,
)

from hopin.agent.speech_settings import SpeechService
from tests.support.log_fields import fields_of
from tests.support.loopback_origin import http_response

if TYPE_CHECKING:
    from collections.abc import Iterator

NOT_A_WAV = b"RIFF\x00\x00\x00\x00WAVE-spoken-by-the-fake-service"
AUDIENCE_SCOPE = "speech-service-audience"
# A speech service nothing answers: participation offers hearing and speaking, and no speech call reaches a server.
UNREACHABLE_HEARING = SpeechService("http://speech.invalid:8090", VoiceId.THORSTEN, AUDIENCE_SCOPE)
SAMPLE_RATE_OFFSET = 24  # in a canonical 44-byte header, after the format, channel count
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


def split_wav(wav: bytes) -> tuple[bytes, bytes]:
    """The WAV cut where a service pauses while it renders: the header with half the sound, and the other half."""
    header_bytes = DATA_SIZE_OFFSET + 4
    middle = header_bytes + (len(wav) - header_bytes) // 4 * 2
    return wav[:middle], wav[middle:]


def health_answer(health: Health) -> bytes:
    """A health answer as bytes, for an origin that answers its speech off the wire or holds a health read."""
    return http_response(f"{HTTPStatus.OK.value} OK", health.model_dump_json().encode())


def not_chunked_answer() -> bytes:
    media_type = f"Content-Type: {ResponseFormat.WAV.media_type}\r\n".encode()
    return http_response(f"{HTTPStatus.OK.value} OK", NOT_A_WAV, extra_header=media_type)


def event_stream_past_its_done(audio: bytes) -> bytes:
    """An `sse` answer that breaks the wire: the whole WAV and `done`, then one more audio event."""
    events = (
        audio_delta_event(audio)
        + marks_event(SentenceMarks())
        + audio_event(AudioEventType.DONE)
        + audio_delta_event(audio)
    )
    head = (
        f"HTTP/1.1 200 OK\r\nContent-Type: {answer_media_type(ResponseFormat.WAV, StreamFormat.SSE)}\r\n"
        "Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
    ).encode()
    return head + f"{len(events):x}\r\n".encode() + events + b"\r\n0\r\n\r\n"


SPEAK_EVENT = "speak.ended"


def speak_failures(lines) -> list[str]:
    """The closed reason of each speak step that ended refused, in order."""
    return [line["reason"] for line in lines.events(SPEAK_EVENT) if line["outcome"] == Outcome.REFUSED]


def failures_in(logs, event: str) -> list[dict]:
    """What each log line of the event carries besides its name and level: the closed codes of a failure."""
    return fields_of(logs.events(event), "event", "level")


def running_speech_service() -> Iterator[FakeSpeechService]:
    """The speech client's fake of the speech service on a loopback port, which fails on anything off the wire: the
    one body of every fixture that serves it, at whatever scope."""
    with FakeSpeechService() as service:
        yield service


def scripted(request, answer) -> str:
    """Script the speech service's next sentence with `answer`, bytes being what only the raw origin can answer, and
    return the address of the service that answers it."""
    if isinstance(answer, bytes):
        origin = request.getfixturevalue("raw_speech_origin")
        origin.serve(SPEECH_PATH, answer)
        return origin.base_url
    service = request.getfixturevalue("fake_speech")
    service.answer_speech(answer)
    return service.origin
