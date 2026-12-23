"""The window of a call's chat one joined agent reads: the lines said in its room since it joined, bounded, the
record of people talking over the agent's sentence, the ids of the holds that record opens and the id of the latest
hold that went on by itself; whether the agent is held and plays and whether another agent has the floor is its
speaking's state, which a read takes from its caller.

Plain state with no clock and no I/O. It lives and dies with the agent's place and keeps no history beyond its
bounds.
"""

from collections import deque
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from agents.member import Interrupted, PlaceFloor, WentOn

from hopin.utf8 import utf8_length

if TYPE_CHECKING:
    from hopin.participation.person import Person

LINES_PER_WINDOW: Final = 100
TEXT_BYTES_PER_WINDOW: Final = 256 * 1024


class LineKind(StrEnum):
    """Who said a line: a person in the call or an agent in it."""

    PERSON = "person"
    AGENT = "agent"


class WindowVoice(StrEnum):
    """Whether the agent's voice at the place works: it fails for the app's own reasons only, never for a social one."""

    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class WindowLine:
    """One line of a window; `traceparent` is the trace it entered in, none when it entered outside a trace, and `by`
    the agent with an account of its own that said it, none for anyone else's line."""

    seq: int
    kind: LineKind
    name: str
    text: str
    own: bool
    spoken: bool = False
    cut: bool = False
    continues: bool = False
    traceparent: str | None = None
    by: Person | None = None


@dataclass(frozen=True)
class Saying:
    """One line as it was said, which every window it entered holds a copy of: `account` is the account of the token
    that said it, `call_id` the call, `kind`, `spoken` and `by` as the line has them, and `number` the order in which
    the process made its sayings. The account reaches an agent only where `by` names it."""

    number: int
    account: str
    call_id: str
    text: str
    kind: LineKind
    spoken: bool
    by: Person | None = None

    def is_own_to(self, holder: str) -> bool:
        """Whether the window of the agent held under the account `holder` marks the line own: an agent's line said
        under that account."""
        return self.kind is LineKind.AGENT and self.account == holder


@dataclass(frozen=True)
class WindowPartial:
    """What one person has said so far in a turn that has not ended; `text` is empty until a word is heard."""

    name: str
    text: str


@dataclass(frozen=True)
class WindowTalkedOver:
    """People talking over the agent: `playing` says whether a sentence of the agent plays now."""

    id: str
    playing: bool
    speech: tuple[WindowPartial, ...]


@dataclass(frozen=True)
class WindowRead:
    """The lines a window holds, oldest first. `starts_at` is the `seq` of the first, or of the next line when there
    is none, so a reader that last saw `n` missed lines exactly when `starts_at > n + 1`."""

    generation: str
    starts_at: int
    lines: tuple[WindowLine, ...]
    place_floor: PlaceFloor
    talked_over: WindowTalkedOver | None = None
    voice: WindowVoice | None = None
    interrupted: Interrupted | None = None
    went_on: WentOn | None = None


class ChatWindow:
    """The newest 100 lines of at most 256 KiB of text, numbered from 1 within one generation."""

    def __init__(self, generation: str) -> None:
        self._generation = generation
        self._lines: deque[tuple[WindowLine, int, Saying]] = deque()
        self._text_bytes = 0
        self._next_seq = 1
        self._talked_over: _TalkedOver | None = None
        self._talked_over_count = 0
        self._began_over: set[str] = set()
        self._lasted: set[str] = set()
        self._hold_count = 0
        self._went_on: str | None = None
        self._voice: WindowVoice | None = None

    def append(
        self,
        saying: Saying,
        name: str,
        *,
        own: bool,
        cut: bool = False,
        continues: bool = False,
        traceparent: str | None = None,
    ) -> bool:
        """Add the saying's line under the name and evict the oldest past the bounds; say whether it was added. A line
        whose name or text is empty or does not encode as UTF-8 is refused and takes no `seq`. `cut` marks a spoken
        sentence that was cut before its end, `continues` a spoken one whose speaker's next sentence already waits to
        play, and `traceparent` names the trace the line entered in."""
        size = utf8_length(saying.text)
        if size is None or utf8_length(name) is None:
            return False
        line = WindowLine(
            self._next_seq, saying.kind, name, saying.text, own, saying.spoken, cut, continues, traceparent, saying.by
        )
        self._lines.append((line, size, saying))
        self._next_seq += 1
        self._text_bytes += size
        while len(self._lines) > LINES_PER_WINDOW or self._text_bytes > TEXT_BYTES_PER_WINDOW:
            self._text_bytes -= self._lines.popleft()[1]
        return True

    def sayings_of(self, account: str) -> tuple[Saying, ...]:
        """The sayings of the account the window holds, oldest first."""
        return tuple(saying for _, _, saying in self._lines if saying.account == account)

    def count_of_others(self, account: str) -> int:
        """How many lines the window holds that another account said."""
        return sum(saying.account != account for _, _, saying in self._lines)

    def remove_lines_of(self, account: str) -> tuple[Saying, ...]:
        """Take every line the account said out of the window and answer them, oldest first. The others keep their
        `seq`, and the window keeps its generation and its newest `seq`."""
        removed = self.sayings_of(account)
        self._lines = deque(entry for entry in self._lines if entry[2].account != account)
        self._text_bytes = sum(size for _, size, _ in self._lines)
        return removed

    @property
    def last_seq(self) -> int:
        """The `seq` of the newest line, 0 for a window that never held one."""
        return self._next_seq - 1

    def turn_began(self, speaker: str, *, over: bool) -> None:
        """A person starts speaking, `over` when a sentence of the agent plays or waits or the agent is held: only such
        a turn opens a record once its voice has lasted. Nothing enters the record yet."""
        self._lasted.discard(speaker)
        if over:
            self._began_over.add(speaker)
        else:
            self._began_over.discard(speaker)

    def voice_lasted(self, speaker: str, name: str, *, opens: bool) -> bool:
        """A person's voice has lasted the app's bound: they join the record that stands, or open one when `opens`,
        which is when a sentence of the agent plays or waits or the agent is held now and the turn began over; say
        whether the speaker was added. The record keeps its id until its last person's turn has ended."""
        self._lasted.add(speaker)
        record = self._talked_over
        if record is not None and speaker in record.partials:
            return False
        if record is None:
            if not (opens and speaker in self._began_over):
                return False
            self._talked_over_count += 1
            record = self._talked_over = _TalkedOver(str(self._talked_over_count))
        record.partials[speaker] = WindowPartial(name, "")
        return True

    def has_lasted(self, speaker: str) -> bool:
        """Whether the speaker's voice has lasted the bound in the turn that stands."""
        return speaker in self._lasted

    @property
    def has_record(self) -> bool:
        """Whether a record of people talking over the agent stands."""
        return self._talked_over is not None

    def new_hold_id(self) -> str:
        """The id of a hold that arises: the window's own, which never repeats within its generation."""
        self._hold_count += 1
        return str(self._hold_count)

    def hold_went_on(self, hold_id: str) -> None:
        """The hold `hold_id` ended by itself, no word of its talk-over having been heard: the window states it until a
        later hold that went on replaces it, and its generation's end clears it."""
        self._went_on = hold_id

    def hear_partial(self, speaker: str, text: str) -> bool:
        """The words the speaker has said so far; say whether the record changed. Text that does not encode as UTF-8
        is not taken."""
        record = self._talked_over
        if record is None or speaker not in record.partials:
            return False
        if text and utf8_length(text) is None:
            return False
        partial = record.partials[speaker]
        if partial.text == text:
            return False
        record.partials[speaker] = WindowPartial(partial.name, text)
        return True

    def turn_ended(self, speaker: str) -> bool:
        """The speaker's turn ended, or they can no longer be heard: their partial goes, and the record with its last
        one; say whether the record changed."""
        self._began_over.discard(speaker)
        self._lasted.discard(speaker)
        record = self._talked_over
        if record is None or record.partials.pop(speaker, None) is None:
            return False
        if not record.partials:
            self._talked_over = None
        return True

    def voice_failed(self) -> bool:
        """The agent's voice failed; say whether it turned unavailable just now."""
        turned = self._voice is not WindowVoice.UNAVAILABLE
        self._voice = WindowVoice.UNAVAILABLE
        return turned

    @property
    def voice_unavailable(self) -> bool:
        return self._voice is WindowVoice.UNAVAILABLE

    def voice_worked(self) -> bool:
        """The agent's voice made a sound; say whether that turned an unavailable voice available again."""
        turned = self._voice is WindowVoice.UNAVAILABLE
        if turned:
            self._voice = WindowVoice.AVAILABLE
        return turned

    def read(self, *, interrupted: Interrupted | None, playing: bool, place_floor: PlaceFloor) -> WindowRead:
        """The window, saying the agent is held as `interrupted` does, whether a sentence of it `playing` and whether
        another agent has the floor (`place_floor`), which its speaking knows."""
        lines = tuple(line for line, _, _ in self._lines)
        record = self._talked_over
        talked_over = None if record is None else WindowTalkedOver(record.id, playing, tuple(record.partials.values()))
        return WindowRead(
            self._generation,
            lines[0].seq if lines else self._next_seq,
            lines,
            place_floor,
            talked_over,
            self._voice,
            interrupted,
            None if self._went_on is None else WentOn(id=self._went_on),
        )


@dataclass
class _TalkedOver:
    """The record that stands: its people in the order they started speaking, keyed by the app's speaker."""

    id: str
    partials: dict[str, WindowPartial] = field(default_factory=dict)
