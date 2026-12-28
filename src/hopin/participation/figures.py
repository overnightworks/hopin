"""An agent's figure, with its clips and persona room: the allowlist each URL meets at accept, the one fetch that
verifies its bytes, and the store the route serves them from.

The figure is kept on the joined place only when its URL lies under a prefix of `HOPIN_FIGURE_SOURCES`; otherwise the
tile keeps its symbol and a closed code is logged. `agent_joined` then carries the route's path for its digest, which
the page's `figure` module draws on the tile. The route that serves the file is `hopin.agent.mcp`'s; the store here
fetches it on the first read through `figure_transport.py`, checks it against the digest and the glTF binary header and
keeps it in memory.

Apart from the transport port and the store's own two workers, nothing here does I/O; the clock comes in as a
parameter.
"""

import asyncio
import hashlib
import logging
import string
import struct
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Protocol
from urllib.parse import urljoin, urlsplit

from logline import StepTimer

from hopin.participation.vocabulary import (
    FIGURE_FETCH_SECONDS,
    FIGURE_FETCH_WORKERS,
    FIGURE_REDIRECTS,
    FigureRefusal,
)
from hopin.rooms.reference import room_reference

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Sequence
    from contextlib import AbstractContextManager

_STEPS: Final = logging.getLogger(__name__)

HTTPS_SCHEME: Final = "https"
PATH_CHARACTERS: Final = frozenset(string.ascii_letters + string.digits + "-._~/")
REDIRECT_STATUSES: Final = frozenset({301, 302, 303, 307, 308})
GLB_HEADER: Final = struct.Struct("<4sII")
GLB_MAGIC: Final = b"glTF"
GLB_VERSION: Final = 2
FETCH_THREAD_PREFIX: Final = "participation-figure"


@dataclass(frozen=True)
class Clip:
    """A persona's clip as its accept names it: the gesture of figure's base set it replaces, the URL and the sha256
    its bytes must have."""

    gesture: str
    url: str
    sha256: str


@dataclass(frozen=True)
class PersonaRoom:
    """A persona's room as its accept names it: the URL and the sha256 its bytes must have."""

    url: str
    sha256: str


@dataclass(frozen=True)
class Figure:
    """An agent's figure as its accept names it: the URL and the sha256 its bytes must have, the clips it brings and
    the persona room it is seen in."""

    url: str
    sha256: str
    clips: tuple[Clip, ...] = ()
    persona_room: PersonaRoom | None = None


@dataclass(frozen=True)
class FigureSource:
    """An allowed source: a figure's URL is on this host, with no port, and its path starts with this path."""

    host: str
    path: str


@dataclass(frozen=True)
class TileLooks:
    """The looks an agent's tile can have: a figure from an allowed source, and its video face where HopIn opens video
    sessions."""

    figure_sources: Collection[FigureSource]
    shows_video: bool = False


@dataclass(frozen=True)
class NamedFigure:
    """A URL a joined agent names for a digest, and the room it is joined in."""

    room_id: str
    url: str


def _figure_fetch_step(room_ref: str) -> StepTimer:
    return StepTimer("figure_fetch.ended", _STEPS, room_ref=room_ref)


def _clip_fetch_step(room_ref: str) -> StepTimer:
    return StepTimer("clip_fetch.ended", _STEPS, room_ref=room_ref)


def _persona_room_fetch_step(room_ref: str) -> StepTimer:
    return StepTimer("persona_room_fetch.ended", _STEPS, room_ref=room_ref)


def _figures_of(figure: Figure) -> tuple[Figure | Clip | PersonaRoom, ...]:
    return (figure,)


def _clips_of(figure: Figure) -> tuple[Figure | Clip | PersonaRoom, ...]:
    return figure.clips


def _persona_rooms_of(figure: Figure) -> tuple[Figure | Clip | PersonaRoom, ...]:
    return () if figure.persona_room is None else (figure.persona_room,)


@dataclass(frozen=True)
class ServedFileKind:
    """One kind of file a joined agent's figure names and the browser reads from HopIn: where it is read by digest, the
    byte bound its fetch keeps, the cache of its store, the line each fetch writes and the files an agent's figure
    names of the kind."""

    path: str
    max_bytes: int
    cache_bytes: int
    fetch_step: Callable[[str], StepTimer]
    files_of: Callable[[Figure], tuple[Figure | Clip | PersonaRoom, ...]]

    def path_of(self, sha256: str) -> str:
        """Where the browser reads the file of this digest."""
        return f"{self.path}/{sha256}"

    def named_by(self, figure: Figure, sha256: str) -> tuple[str, ...]:
        """The URLs the figure names for the digest."""
        return tuple(file.url for file in self.files_of(figure) if file.sha256 == sha256)


# A server bound at least as large as the figure profile's file budget (12 MiB in figure v0.1.0), so every figure the
# profile admits fits.
FIGURE_FILES: Final = ServedFileKind(
    "/api/participation/figures", 12 * 1024 * 1024, 48 * 1024 * 1024, _figure_fetch_step, _figures_of
)
# A persona's clip for a gesture has its own bound and cache, apart from the figure's; the bound is at least the clip
# profile's file budget (512 KiB in figure v0.8.0).
CLIP_FILES: Final = ServedFileKind("/api/participation/clips", 512 * 1024, 8 * 1024 * 1024, _clip_fetch_step, _clips_of)
# A server bound at least as large as the room profile's file budget (4 MiB in figure v0.10.0).
PERSONA_ROOM_FILES: Final = ServedFileKind(
    "/api/participation/persona-rooms", 4 * 1024 * 1024, 16 * 1024 * 1024, _persona_room_fetch_step, _persona_rooms_of
)
SERVED_FILE_KINDS: Final = (FIGURE_FILES, CLIP_FILES, PERSONA_ROOM_FILES)


@dataclass(frozen=True)
class FigureAnswer:
    """The answer to one GET: its status, its `Location` and `Content-Length` when sent, and its body as it streams."""

    status: int
    location: str | None
    content_length: int | None
    body: Iterable[bytes]


class FigureFetchError(Exception):
    """The transport got no answer, or the body broke off."""

    def __init__(self, refusal: FigureRefusal) -> None:
        super().__init__(refusal.value)
        self.refusal = refusal


class FigureTransport(Protocol):
    def __call__(self, url: str, timeout_seconds: float) -> AbstractContextManager[FigureAnswer]:
        """One GET of exactly `url`, without credential, cookie, retry or redirect; the answer is read within the
        block. Raises `FigureFetchError`."""


def path_refusal(path: str) -> FigureRefusal | None:
    """Why a path breaks the path rule, or nothing: no `%`, only ASCII letters, digits and `-._~/`, and no empty,
    `.` or `..` segment after its leading `/`."""
    if "%" in path:
        return FigureRefusal.PERCENT
    if not path.isascii():
        return FigureRefusal.NON_ASCII
    if not PATH_CHARACTERS.issuperset(path):
        return FigureRefusal.DISALLOWED_CHARACTER
    segments = path.split("/")[1:]
    if "" in segments:
        return FigureRefusal.EMPTY_SEGMENT
    if "." in segments:
        return FigureRefusal.DOT_SEGMENT
    if ".." in segments:
        return FigureRefusal.DOT_DOT_SEGMENT
    return None


def figure_refusal(sources: Collection[FigureSource], url: str) -> FigureRefusal | None:
    """Why the figure's URL is outside every allowed source, or nothing when one allows it: not https, a query, a
    fragment, a port, an upper-case host, a host or path no source allows, a string that parsing changes (it strips
    whitespace and control characters) and one that parsing rejects are all refused here."""
    if not sources:
        return FigureRefusal.NO_SOURCE
    try:
        parts = urlsplit(url)
    except ValueError:
        return FigureRefusal.MALFORMED_URL
    if parts.geturl() != url:
        return FigureRefusal.ALTERED_BY_PARSING
    if parts.scheme != HTTPS_SCHEME:
        return FigureRefusal.NOT_HTTPS
    if parts.query:
        return FigureRefusal.QUERY
    if parts.fragment:
        return FigureRefusal.FRAGMENT
    # The netloc, not `hostname`, which lowercases the host and drops an empty port.
    if ":" in parts.netloc:
        return FigureRefusal.PORT
    if parts.netloc != parts.netloc.lower():
        return FigureRefusal.UPPERCASE_HOST
    paths = [source.path for source in sources if source.host == parts.netloc]
    if not paths:
        return FigureRefusal.OTHER_HOST
    refusal = path_refusal(parts.path)
    if refusal is not None:
        return refusal
    if not parts.path.startswith(tuple(paths)):
        return FigureRefusal.OUTSIDE_PREFIX
    return None


@dataclass(frozen=True)
class FigureVerdict:
    """What an accept's figure comes to: the figure to show, with the clips and the persona room an allowed source
    holds, or none; why the figure is refused, why each dropped clip's gesture is, and why the persona room is."""

    shown: Figure | None
    refusal: FigureRefusal | None
    clip_refusals: dict[str, FigureRefusal]
    persona_room_refusal: FigureRefusal | None = None


def judge_figure(sources: Collection[FigureSource], figure: Figure | None) -> FigureVerdict:
    """A refused figure takes its clips and its persona room with it; a refused clip leaves its gesture to figure's
    own, and a refused persona room leaves the figure."""
    if figure is None:
        return FigureVerdict(None, None, {})
    refusal = figure_refusal(sources, figure.url)
    if refusal is not None:
        return FigureVerdict(None, refusal, {})
    clip_refusals = {clip.gesture: why for clip in figure.clips if (why := figure_refusal(sources, clip.url))}
    allowed = tuple(clip for clip in figure.clips if clip.gesture not in clip_refusals)
    room = figure.persona_room
    room_refusal = None if room is None else figure_refusal(sources, room.url)
    shown = Figure(figure.url, figure.sha256, allowed, room if room_refusal is None else None)
    return FigureVerdict(shown, None, clip_refusals, room_refusal)


@dataclass(frozen=True)
class _Redirect:
    location: str


def fetch_figure(
    transport: FigureTransport,
    figure: Figure,
    *,
    monotonic: Callable[[], float],
    max_bytes: int = FIGURE_FILES.max_bytes,
) -> bytes | FigureRefusal:
    """The verified bytes of the file the figure's URL and digest name (a clip or a persona room is fetched alike,
    within its own `max_bytes`), or why there are none. One deadline spans the whole fetch, and at most one redirect to
    https is followed: the source that holds the file decides where it goes, and only bytes with the digest are kept."""
    deadline = monotonic() + FIGURE_FETCH_SECONDS
    url, redirects = figure.url, 0
    while True:
        try:
            outcome = _get_once(transport, url, figure.sha256, deadline, monotonic, max_bytes)
        except FigureFetchError as error:
            return error.refusal
        if not isinstance(outcome, _Redirect):
            return outcome
        if redirects == FIGURE_REDIRECTS:
            return FigureRefusal.SECOND_REDIRECT
        try:
            url, redirects = urljoin(url, outcome.location), redirects + 1
        except ValueError:
            return FigureRefusal.MALFORMED_URL
        if urlsplit(url).scheme != HTTPS_SCHEME:
            return FigureRefusal.REDIRECT_NOT_HTTPS


def _get_once(
    transport: FigureTransport, url: str, sha256: str, deadline: float, monotonic: Callable[[], float], max_bytes: int
) -> bytes | FigureRefusal | _Redirect:
    remaining = deadline - monotonic()
    if remaining <= 0:
        return FigureRefusal.PAST_DEADLINE
    with transport(url, remaining) as answer:
        if answer.status in REDIRECT_STATUSES and answer.location is not None:
            return _Redirect(answer.location)
        if answer.status != 200:
            return FigureRefusal.NOT_OK
        if answer.content_length is not None and answer.content_length > max_bytes:
            return FigureRefusal.TOO_LARGE
        body = _read_within(answer.body, deadline, monotonic, max_bytes)
    return body if isinstance(body, FigureRefusal) else _verified(body, sha256)


def _read_within(
    chunks: Iterable[bytes], deadline: float, monotonic: Callable[[], float], max_bytes: int
) -> bytes | FigureRefusal:
    body = bytearray()
    for chunk in chunks:
        if monotonic() >= deadline:
            return FigureRefusal.PAST_DEADLINE
        body += chunk
        if len(body) > max_bytes:
            return FigureRefusal.TOO_LARGE
    return bytes(body)


def _verified(body: bytes, sha256: str) -> bytes | FigureRefusal:
    if hashlib.sha256(body).hexdigest() != sha256:
        return FigureRefusal.MISMATCH
    if len(body) < GLB_HEADER.size or GLB_HEADER.unpack_from(body) != (GLB_MAGIC, GLB_VERSION, len(body)):
        return FigureRefusal.BAD_HEADER
    return body


class FigureStore:
    """The verified files of one kind by digest (figures, clips or persona rooms), least recently used first, within
    `cache_bytes`. A digest has one fetch at a time, and fetches run on two workers of their own, so stalled ones cannot
    starve the loop's default executor. Each fetch writes the line of its `step`."""

    def __init__(
        self,
        fetch: Callable[[Figure], bytes | FigureRefusal],
        *,
        cache_bytes: int = FIGURE_FILES.cache_bytes,
        step: Callable[[str], StepTimer] = FIGURE_FILES.fetch_step,
    ) -> None:
        self._fetch_one = fetch
        self._cache_bytes = cache_bytes
        self._step = step
        self._executor = ThreadPoolExecutor(max_workers=FIGURE_FETCH_WORKERS, thread_name_prefix=FETCH_THREAD_PREFIX)
        self._cache: OrderedDict[str, bytes] = OrderedDict()
        self._fetches: dict[str, asyncio.Task[bytes | None]] = {}

    async def bytes_of(self, sha256: str, named: Sequence[NamedFigure]) -> bytes | None:
        """The verified bytes of the digest, fetched from the named URLs one after another until one verifies; nothing
        when none does, and the next read fetches again."""
        cached = self._cache.get(sha256)
        if cached is not None:
            self._cache.move_to_end(sha256)
            return cached
        fetch = self._fetches.get(sha256)
        if fetch is None:
            fetch = asyncio.create_task(self._fetch(sha256, tuple(named)))
            self._fetches[sha256] = fetch
        # A reader that goes away leaves the fetch running for the others.
        return await asyncio.shield(fetch)

    def shut_down(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)

    async def _fetch(self, sha256: str, named: tuple[NamedFigure, ...]) -> bytes | None:
        loop = asyncio.get_running_loop()
        try:
            for figure in named:
                async with self._step(room_reference(figure.room_id)) as step:
                    outcome = await loop.run_in_executor(self._executor, self._fetch_one, Figure(figure.url, sha256))
                    if isinstance(outcome, FigureRefusal):
                        step.refuse(outcome.value)
                if isinstance(outcome, bytes):
                    self._keep(sha256, outcome)
                    return outcome
            return None
        finally:
            del self._fetches[sha256]

    def _keep(self, sha256: str, body: bytes) -> None:
        self._cache[sha256] = body
        while sum(map(len, self._cache.values())) > self._cache_bytes:
            self._cache.popitem(last=False)
