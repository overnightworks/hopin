"""The sounds a call's seats fetch: each is kept under an unguessable id until its writer releases it or its speaker or
room ends, and the writer of an agent's sentence that played to its end releases it a moment later; it grows as its
chunks arrive, with the timed sounds speech gave for it beside it, and is served to the seats of its room only."""

import asyncio
import secrets
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from fastapi import HTTPException, Request, Response
from starlette.responses import StreamingResponse
from webauth.middleware import admitted_user

from hopin.participation.vocabulary import VOICE_PATH

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

ID_BYTES: Final = 16
WAV_MEDIA_TYPE: Final = "audio/wav"
NDJSON_MEDIA_TYPE: Final = "application/x-ndjson"
# A seat may learn of a sentence later than the sentence is long, over a slow network or from a busy server, so a
# sound that played to its end stays fetchable this long: too short for a seat back from a drop to hear an old sentence.
PLAYED_VOICE_KEPT_SECONDS: Final = 2


class VoiceBrokenError(Exception):
    """A sound's stream failed before the whole of it was kept."""


class _GrowingBody:
    """The pieces held so far of an answer that grows. A reader gets them from the start and then each one as it
    arrives, until the body is finished, which ends the reader, or broken, which fails it."""

    def __init__(self) -> None:
        self._pieces: list[bytes] = []
        self._finished = False
        self._broken = False
        self._changed = asyncio.Event()

    def append(self, piece: bytes) -> None:
        if not self._finished and not self._broken:
            self._pieces.append(piece)
            self._wake_readers()

    def finish(self) -> None:
        """The body ends here, unless it broke off."""
        if not self._broken:
            self._finished = True
            self._wake_readers()

    def break_off(self) -> None:
        """Every reader fails where it stands, unless the body ended."""
        if not self._finished:
            self._broken = True
            self._wake_readers()

    async def read(self) -> AsyncIterator[bytes]:
        """Every piece from the first, each as it arrives; raises `VoiceBrokenError` where the body broke off."""
        position = 0
        while True:
            while position < len(self._pieces):
                yield self._pieces[position]
                position += 1
            if self._finished:
                return
            if self._broken:
                raise VoiceBrokenError
            await self._changed.wait()

    def _wake_readers(self) -> None:
        self._changed.set()
        self._changed = asyncio.Event()


class StoredVoice:
    """A kept sound: its id, the path it is fetched at, the chunks held so far and the lines of its timed sounds. A
    reader of either gets it from its start and then each piece as it arrives, until the sound is finished, which ends
    the reader. A sound that broke off fails its own readers and ends those of its lines."""

    def __init__(self, voice_id: str) -> None:
        self.id = voice_id
        self.path = f"{VOICE_PATH}/{voice_id}"
        self._sound = _GrowingBody()
        self._sounds = _GrowingBody()

    def append(self, chunk: bytes) -> None:
        self._sound.append(chunk)

    def append_sounds(self, line: bytes) -> None:
        self._sounds.append(line)

    def finish(self) -> None:
        """The sound ends here: whole, or dropped, which stops every reader without a failure, unless it broke off."""
        self._sound.finish()
        self._sounds.finish()

    def break_off(self) -> None:
        """The sound's stream failed: every reader of the sound fails where it stands, unless the sound ended."""
        self._sound.break_off()
        self._sounds.finish()

    def read(self) -> AsyncIterator[bytes]:
        """Every chunk from the first, each as it arrives; raises `VoiceBrokenError` where the sound broke off."""
        return self._sound.read()

    def read_sounds(self) -> AsyncIterator[bytes]:
        """Every line of the timed sounds from the first, each as it arrives."""
        return self._sounds.read()


@dataclass(frozen=True)
class _Stored:
    room_id: str
    speaker: str
    voice: StoredVoice


class VoiceStore:
    """The sounds of a room's speakers, in memory only, fetched by an unguessable id until they are released, which
    their writer decides, or their speaker or room ends."""

    def __init__(self) -> None:
        self._by_id: dict[str, _Stored] = {}
        self._ids_of_speaker: defaultdict[tuple[str, str], list[str]] = defaultdict(list)

    def open(self, room_id: str, speaker: str) -> StoredVoice:
        """Keep a sound under a new id, empty and unfinished, for its writer to fill."""
        voice = StoredVoice(secrets.token_urlsafe(ID_BYTES))
        self._by_id[voice.id] = _Stored(room_id, speaker, voice)
        self._ids_of_speaker[room_id, speaker].append(voice.id)
        return voice

    def put(self, room_id: str, speaker: str, wav: bytes) -> StoredVoice:
        """Keep a whole sound under a new id."""
        voice = self.open(room_id, speaker)
        voice.append(wav)
        voice.finish()
        return voice

    def get(self, voice_id: str) -> StoredVoice | None:
        stored = self._by_id.get(voice_id)
        return None if stored is None else stored.voice

    def room_of(self, voice_id: str) -> str | None:
        stored = self._by_id.get(voice_id)
        return None if stored is None else stored.room_id

    def ids_of(self, room_id: str, speaker: str) -> tuple[str, ...]:
        """The ids of the sounds kept for the speaker in the room."""
        return tuple(self._ids_of_speaker.get((room_id, speaker), ()))

    def release(self, voice_id: str) -> None:
        """Drop the sound: no one fetches it again, and a reader of it ends where the sound stands."""
        stored = self._by_id.pop(voice_id)
        stored.voice.finish()
        held = self._ids_of_speaker[stored.room_id, stored.speaker]
        held.remove(voice_id)
        if not held:
            del self._ids_of_speaker[stored.room_id, stored.speaker]

    def keep_latest(self, room_id: str, speaker: str, count: int) -> None:
        """Release the speaker's sounds in the room but the `count` it kept last."""
        held = self._ids_of_speaker.get((room_id, speaker), [])
        for voice_id in held[: max(len(held) - count, 0)]:
            self.release(voice_id)

    def forget_speaker(self, room_id: str, speaker: str) -> None:
        for voice_id in self._ids_of_speaker.pop((room_id, speaker), []):
            self._by_id.pop(voice_id).voice.finish()


async def _admitted_voice(
    store: VoiceStore, holds_seat: Callable[[str, str], Awaitable[bool]], request: Request, voice_id: str
) -> StoredVoice:
    """The sound a request asks for: only a signed-in account that holds a seat in the sound's room gets it, anyone else
    the 404 an unknown id gets."""
    user = admitted_user(request)
    stored = store.get(voice_id)
    room_id = store.room_of(voice_id)
    if user is None or stored is None or room_id is None or not await holds_seat(user.id, room_id):
        raise HTTPException(status_code=404)
    return stored


def _streamed(body: AsyncIterator[bytes], media_type: str) -> Response:
    return StreamingResponse(body, media_type=media_type, headers={"Cache-Control": "no-store"})


def voice_endpoint(
    store: VoiceStore, holds_seat: Callable[[str, str], Awaitable[bool]]
) -> Callable[[Request, str], Awaitable[Response]]:
    """The route of a sound, at `VOICE_PATH` and the voice's id: the seats of its room get it from its start as it
    grows, no one else."""

    async def voice(request: Request, voice_id: str) -> Response:
        stored = await _admitted_voice(store, holds_seat, request, voice_id)
        return _streamed(stored.read(), WAV_MEDIA_TYPE)

    return voice


def voice_sounds_endpoint(
    store: VoiceStore, holds_seat: Callable[[str, str], Awaitable[bool]]
) -> Callable[[Request, str], Awaitable[Response]]:
    """The route of a sound's timed sounds, at its route and `VOICE_SOUNDS_SEGMENT`: admitted as the sound is, one JSON
    line for each voice sentence that has sounds."""

    async def voice_sounds(request: Request, voice_id: str) -> Response:
        stored = await _admitted_voice(store, holds_seat, request, voice_id)
        return _streamed(stored.read_sounds(), NDJSON_MEDIA_TYPE)

    return voice_sounds
