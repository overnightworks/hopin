"""The agent's speaking side for the participation tests: a fake renderer and the calls that speak and wait."""

import asyncio
import json
from dataclasses import dataclass

from agents.member import Sense

from hopin.agent.hearing import MemberHearingRecord
from hopin.participation.face_sound import FEEDING_TASK
from hopin.participation.hearing import HearingHandle
from hopin.participation.sentence_sound import (
    RenderedSentence,
    SoundChunk,
    SoundFormat,
    SoundLength,
    VoiceSentenceMarks,
    WordEnd,
)
from hopin.participation.speaking import Voicing
from hopin.participation.vocabulary import (
    HOLD_STOP_BOUND_SECONDS,
    HoldOutcome,
    NamedHold,
    ParticipationSignal,
    VoiceFailure,
)
from hopin.participation.voice import VoiceStore
from tests.participation.support.people import person_named, room_of
from tests.signaling.support.browsers import SETTLE_TIMEOUT_SECONDS
from tests.support.settling import until_every_other_task_is_blocked

GUEST = person_named("guest")
HOST = person_named("host")
SENTENCE_MS = 1500
SENTENCE_SECONDS = SENTENCE_MS / 1000
# A sentence the hold finds with this much of it left is let finish: half the stop bound, which leaves as much on each
# side for the lasting voice's latency and a runner's jitter.
LEFT_AT_THE_HOLD_SECONDS = HOLD_STOP_BOUND_SECONDS / 2
PLAYED_BEFORE_THE_HOLD_SECONDS = SENTENCE_SECONDS - LEFT_AT_THE_HOLD_SECONDS
LONG_SENTENCE_MS = 4000
SOUND_FORMAT = SoundFormat(sample_rate=24000, header_bytes=44)
STOP = ParticipationSignal.AGENT_STOP
VOICE = ParticipationSignal.AGENT_VOICE
HELD = ParticipationSignal.AGENT_HELD
CONTINUED = ParticipationSignal.AGENT_CONTINUED
LONG_MS = 60 * 60 * 1000
HOLD_ENDED_EVENT = "agent_hold.ended"


class RecordedVoices(VoiceStore):
    """The voice store, which also says which of the sounds it ever kept are still kept."""

    def __init__(self):
        super().__init__()
        self._kept = []

    def open(self, room_id, speaker):
        voice = super().open(room_id, speaker)
        self._kept.append(voice)
        return voice

    def still_kept(self):
        """How many of the sounds the store kept it keeps now: the others were released or their speaker ended."""
        return sum(self.get(voice.id) is not None for voice in self._kept)


def word_marks(*ends):
    """The marks of a voice sentence whose words end at these (code points, milliseconds); none given, those speech
    could not prove."""
    return VoiceSentenceMarks(tuple(WordEnd(*end) for end in ends) if ends else None)


def a_sentence(wav=b"sound", duration_ms=SENTENCE_MS, marks=()):
    """A sentence whose whole sound is its first chunk, which plays `duration_ms`, then the `marks` of its voice
    sentences, and which ends after `duration_ms`."""

    async def after_the_first_chunk():
        for voice_sentence in marks:
            yield voice_sentence
        yield SoundLength(duration_ms)

    return RenderedSentence(SoundChunk(wav, duration_ms / 1000), after_the_first_chunk(), SOUND_FORMAT)


class StreamedSentence:
    """A sentence whose pieces the test hands out: it begins with its first chunk, which holds more sound than any
    test plays, and `closed` says whether the rendering was ended before the stream was. Each piece it hands out is
    awaited until the queue has taken it; `then` runs in that very step, before anything the taking made due."""

    def __init__(self, first=b"first"):
        self._pieces = asyncio.Queue()
        self._taken = asyncio.Event()
        self._closed = asyncio.Event()
        self._then = None
        self._sentence = RenderedSentence(SoundChunk(first, LONG_MS / 1000), self._stream(), SOUND_FORMAT)

    @property
    def closed(self):
        return self._closed.is_set()

    async def render(self, text, voice):
        return self._sentence

    async def _stream(self):
        try:
            while True:
                piece = await self._pieces.get()
                if isinstance(piece, Exception):
                    raise piece
                yield piece
                # The reader asks for the next piece only when it has kept this one.
                self._taken.set()
                then, self._then = self._then, None
                if then is not None:
                    then()
                if not isinstance(piece, SoundChunk | VoiceSentenceMarks):
                    return
        finally:
            self._closed.set()
            self._taken.set()

    async def until_closed(self):
        async with asyncio.timeout(SETTLE_TIMEOUT_SECONDS):
            await self._closed.wait()

    async def chunk(self, wav):
        await self._arrive(SoundChunk(wav, 0.0))

    async def marked(self, marks):
        await self._arrive(marks)

    async def ends_after(self, duration_ms, *, then=None):
        await self._arrive(SoundLength(duration_ms), then)

    async def breaks_off(self, failure=VoiceFailure.CUT, *, then=None):
        await self._arrive(failure, then)

    async def crashes(self):
        await self._arrive(RuntimeError("the stream crashed"))

    async def _arrive(self, piece, then=None):
        self._taken.clear()
        self._then = then
        self._pieces.put_nowait(piece)
        async with asyncio.timeout(SETTLE_TIMEOUT_SECONDS):
            await self._taken.wait()


def rendering(wav=b"sound", duration_ms=SENTENCE_MS, marks=()):
    async def render(text, voice):
        return a_sentence(wav, duration_ms, marks)

    return render


def voicing(render):
    """How a sentence gets its sound while speaking is on: `render` makes it, and speech can be asked for it."""
    return Voicing(render, lambda voices: True)


def marked(*voice_sentences, duration_ms=LONG_SENTENCE_MS):
    """A rendering whose voice sentences carry these marks and which ends after `duration_ms`."""
    return rendering(duration_ms=duration_ms, marks=voice_sentences)


class Watch:
    """A render the queue calls, which notes what the queue does with its sentence: `settled` is set once the queue
    reads the sentence's stream or drops it unread, or at once when the render made none; `readers` are the tasks that
    read the streams, `known` the tasks that ran meanwhile, and `finishing` says that the reader was handed the stream's
    last piece, after which `exhausted` is set."""

    def __init__(self, render):
        self._render = render
        self.settled = asyncio.Event()
        self.exhausted = asyncio.Event()
        self.finishing = False
        self.readers = set()
        self._called = False
        self._running = asyncio.all_tasks()

    @property
    def known(self):
        return self._running | self.readers

    async def render(self, text, voice):
        self._called = True
        try:
            rendered = await self._render(text, voice)
        except BaseException:
            self.settled.set()
            raise
        finally:
            self._running.update(asyncio.all_tasks())
        if not isinstance(rendered, RenderedSentence):
            self.settled.set()
            return rendered
        return RenderedSentence(rendered.first, _NotedStream(rendered.rest, self), rendered.sound_format)

    async def until_settled(self, answer=None):
        """Wait until the queue has read the sentence's stream as far as it goes without another piece, or `answer`
        is in; a render the queue never called leaves nothing to wait for."""
        if answer is None and not self._called:
            return
        async with asyncio.timeout(SETTLE_TIMEOUT_SECONDS):
            settling = asyncio.ensure_future(self.settled.wait())
            try:
                await asyncio.wait({settling, answer or settling}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                settling.cancel()
            if self.settled.is_set() and self.finishing:
                await self.exhausted.wait()


class _NotedStream:
    """A sentence's stream, which tells its `Watch` who reads it, when it was dropped unread and when it ran out."""

    def __init__(self, pieces, watch):
        self._pieces = pieces
        self._watch = watch

    def __aiter__(self):
        return self

    async def __anext__(self):
        self._watch.readers.add(asyncio.current_task())
        self._watch.settled.set()
        try:
            piece = await anext(self._pieces)
        except BaseException:
            self._watch.finishing = True
            self._watch.exhausted.set()
            raise
        self._watch.finishing = self._watch.finishing or not isinstance(piece, bytes)
        return piece

    async def aclose(self):
        self._watch.settled.set()
        await self._pieces.aclose()


async def announced_since(known):
    """Wait for the announcements the queue started after the tasks `known` were running."""
    # The feeding of an open video session waits for the playout, so it is no announcement.
    started = asyncio.all_tasks() - known - {asyncio.current_task()}
    announcements = {task for task in started if task.get_name() != FEEDING_TASK}
    if announcements:
        await asyncio.wait(announcements)


async def speak(
    participation,
    text="Guten Tag",
    render=None,
    *,
    who=GUEST,
    room_id,
    offered=None,
    interrupted=None,
    keeps_queue=False,
    after=None,
):
    """The agent's answer once the sentence started and the announcement of it that follows the answer was sent;
    `interrupted` names the hold the sentence answers, which waits while a person of the hold's talk-over speaks:
    with `after`, the hop of that person's seat, their turn ends with a word once the call is made."""
    watch = Watch(rendering() if render is None else render)
    named = None if interrupted is None else NamedHold(interrupted)
    call = participation.speak(
        who, room_id, text, voicing(watch.render), offered, interrupted=named, keeps_queue=keeps_queue
    )
    if after is None:
        answer = await call
    else:
        pending = asyncio.create_task(call)
        await until_every_other_task_is_blocked()
        says_a_word_and_ends_the_turn(participation, after)
        answer = await pending
    await watch.until_settled()
    # A stream still being read is no announcement.
    await announced_since(watch.known)
    return answer


async def speak_naming_the_hold(participation, hops, room_id, seat):
    """The agent's `speak` that names the hold, which waits while the person at `seat` talks over it and starts once
    their turn ends with a word."""
    return await speak(participation, "Zwei", room_id=room_id, interrupted="1", after=await hops.of(seat))


async def waiting_to_speak(participation, text="Guten Tag", render=None, *, who=GUEST, room_id):
    """A `speak` waiting in the agent's queue for its sentence to start; the task holds its answer. It returns once the
    queue reads the sentence's stream, so a render that makes none for a while is left to a test that starts the
    speak itself."""
    watch = Watch(rendering() if render is None else render)
    answer = asyncio.create_task(participation.speak(who, room_id, text, voicing(watch.render)))
    await watch.until_settled(answer)
    return answer


async def answers_so_far(scheduler, seconds, *answers):
    """Which of the answers are in after the clock moved on by `seconds`."""
    await scheduler.advance(seconds)
    await until_every_other_task_is_blocked()
    return [answer.done() for answer in answers]


LONG = rendering(duration_ms=LONG_MS)


async def renders_nothing(sentence, voice):
    return None


def renders_noted(asked):
    """A renderer that notes each sentence it is asked for in `asked` and makes no sound."""

    async def render(sentence, voice):
        asked.append(sentence)

    return render


async def renders_failing(sentence, voice):
    return VoiceFailure.BUSY


async def renders_cancelled(sentence, voice):
    raise asyncio.CancelledError


async def renders_broken(sentence, voice):
    raise RuntimeError("the speech service broke")


def sounds(browser, agent=None):
    """The kinds of the sound frames a seat was told, of one agent when named, in the order it was told them."""
    return [
        frame["type"]
        for frame in browser.frames(VOICE, HELD, CONTINUED, STOP)
        if agent is None or frame["agent_id"] == agent.agent_id
    ]


def voice_ids(browser):
    return [frame["voice_id"] for frame in browser.frames(ParticipationSignal.AGENT_VOICE)]


def window_texts(participation, person, room_id):
    return [(line.text, line.own, line.cut) for line in participation.read_window(person, room_id).lines]


def hold_report(held_frame, outcome, **fields):
    """The `agent_hold_played` frame a seat sends for the `agent_held` frame it was told."""
    return {
        "type": ParticipationSignal.AGENT_HOLD_PLAYED.value,
        "agent_id": held_frame["agent_id"],
        "hold_id": held_frame["hold_id"],
        "outcome": outcome.value,
        **fields,
    }


async def seat_reports(seat, outcome, played_seconds=None):
    """The seat reports for the newest hold it was told: at `played_seconds` in the sentence's sound, unless it
    overtook the hold."""
    frame = seat.frames(HELD)[-1]
    fields = (
        {} if outcome is HoldOutcome.OVERTAKEN else {"voice_id": frame["voice_id"], "played_seconds": played_seconds}
    )
    await seat.say(hold_report(frame, outcome, **fields))


async def seats_stop(*seats, played_seconds=0.0):
    """Each seat reports for the holds it was told that its player holds: at `played_seconds` in the sound a hold names,
    as held after the end where the hold lets the sentence play out, and as overtaken where a hold names none. The
    seats are told in a turn of the call's own, which has run."""
    await until_every_other_task_is_blocked()
    for seat in seats:
        for frame in seat.frames(HELD):
            if "voice_id" not in frame:
                report = hold_report(frame, HoldOutcome.OVERTAKEN)
            else:
                outcome = HoldOutcome.HELD_AFTER_END if frame["plays_out"] else HoldOutcome.HELD
                report = hold_report(frame, outcome, voice_id=frame["voice_id"], played_seconds=played_seconds)
            await seat.say(report)


class OpenedHops:
    """The sound sessions a scene opens for its seats, each opened as the route opens it the first time a test asks and
    the same one after, so the turn a hop began is the turn that hop ends. The scene names the account that holds each
    seat."""

    def __init__(self, participation, accounts):
        self._participation = participation
        self._accounts = accounts
        self._opened = {}

    async def of(self, seat):
        if seat not in self._opened:
            opened = await self._participation.open_hearing(self._accounts[seat], seat, lambda agent: True)
            assert isinstance(opened, HearingHandle), opened
            self._opened[seat] = opened
        return self._opened[seat]


def hears_the_host(member_hearing, call):
    """The guest's agent hears the host's seat too, so the host can talk over it."""
    host, *_ = call
    MemberHearingRecord(member_hearing).allow(room_of(host), host.peer_id, GUEST, Sense.HEARING, allowed=True)


async def talks_over(participation, hops, room_id, seat, *, seats=()):
    """A person starts speaking and their voice lasts the bound: the call's agents that speak are stopping and the seats
    are told, and the `seats` then report that their sound stopped, which places the hold."""
    participation.person_started(await hops.of(seat))
    await participation.voice_lasted(room_id, seat)
    await seats_stop(*seats)


async def talked_over_at(participation, hops, call, scheduler, seconds, text, render, *, seats=()):
    """The call's room where the agent played `text` rendered by `render` for `seconds` when the guest's voice lasted;
    the `seats` reported for the hold, none when none are named."""
    host, guest, *_ = call
    room_id = room_of(host)
    await speak(participation, text, room_id=room_id, render=render)
    await scheduler.advance(seconds)
    await talks_over(participation, hops, room_id, guest.peer_id, seats=seats)
    return room_id


async def talked_over_in_the_last_second(participation, hops, call, scheduler, *, seats=()):
    """The call's room where the guest's agent played `Guten Tag` until half the stop bound of it was left, and the
    guest's voice lasted: the `seats` reported for the hold."""
    return await talked_over_at(
        participation, hops, call, scheduler, PLAYED_BEFORE_THE_HOLD_SECONDS, "Guten Tag", None, seats=seats
    )


async def seats_overtake(*seats):
    """Each seat reports that its player overtook the newest hold it was told. The seats are told in a turn of the
    call's own, which has run."""
    await until_every_other_task_is_blocked()
    for seat in seats:
        await seat_reports(seat, HoldOutcome.OVERTAKEN)


async def turn_ends(participation, hops, seat):
    """The person's turn ends with no word heard in it, and the steps it started have run."""
    participation.speech.turn_ended(await hops.of(seat))
    await until_every_other_task_is_blocked()


async def ends_a_turn_with_a_word(participation, hops, seat):
    """The person says a word, then their turn ends: a hold their talk-over stands in goes on only by a decision."""
    says_a_word_and_ends_the_turn(participation, await hops.of(seat))


def says_a_word_and_ends_the_turn(participation, hop):
    """The person on `hop` says a word, then their turn ends."""
    participation.speech.words_heard(hop.room_id, hop.seat, "Moment")
    participation.speech.turn_ended(hop)


async def continues_after_the_talk_over(participation, hops, room_id, seat, hold="1", *, finish=False):
    """The agent's `continue_speaking` of the hold `hold` while the person at `seat` still talks over it: the call
    waits, then the person says a word and their turn ends, which plays the choice, answers it and tells the seats."""
    answer = asyncio.create_task(participation.continue_speaking(GUEST, room_id, NamedHold(hold), finish=finish))
    await until_every_other_task_is_blocked()
    await ends_a_turn_with_a_word(participation, hops, seat)
    answered = await answer
    await until_every_other_task_is_blocked()
    return answered


def hold_lines(capsys):
    """The `agent_hold.ended` lines logged so far."""
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    return [line for line in lines if line["event"] == HOLD_ENDED_EVENT]


async def hold_of_a_playing_sentence(participation, hops, call, text="Guten Tag", *, seats=None):
    """The call's room, where the guest's agent plays `text` and the guest has started speaking: its hold, which the
    `seats` stopped for (the host's and the guest's when none are named; `()` leaves the agent Stopping)."""
    room_id, _ = await hold_with_a_sentence_waiting(participation, hops, call, text, (), seats=seats)
    return room_id


async def hold_with_a_sentence_waiting(
    participation, hops, call, text="Guten Tag", waiting_texts=("Zwei",), render=LONG, *, seats=None
):
    """The room of `hold_of_a_playing_sentence` and the answers of the sentences that waited behind `text` when the
    hold arose."""
    host, guest, *_ = call
    room_id = room_of(host)
    await speak(participation, text, room_id=room_id, render=render)
    waiting = [await waiting_to_speak(participation, waiting_text, room_id=room_id) for waiting_text in waiting_texts]
    await talks_over(participation, hops, room_id, guest.peer_id, seats=(host, guest) if seats is None else seats)
    return room_id, waiting


@dataclass(frozen=True)
class OpenSpeak:
    """A `speak` of the call's agent that has not been answered: its `answer` task, and `release`, which lets its
    render return where the sentence still renders."""

    answer: asyncio.Task
    release: asyncio.Event


async def speaking_while_it_renders(
    participation, room_id, render=None, *, text="Guten Tag", who=GUEST, interrupted=None
):
    """A `speak` whose render stays open until its `release` is set, then ends as `render` does; `interrupted` names
    the hold the sentence answers."""
    release = asyncio.Event()
    entered = asyncio.Event()
    outcome = rendering() if render is None else render

    async def gated(sentence, voice):
        entered.set()
        await release.wait()
        return await outcome(sentence, voice)

    named = None if interrupted is None else NamedHold(interrupted)
    answer = asyncio.create_task(participation.speak(who, room_id, text, voicing(gated), interrupted=named))
    async with asyncio.timeout(SETTLE_TIMEOUT_SECONDS):
        await entered.wait()
    return OpenSpeak(answer, release)


async def _open_speak(participation, room_id, *, rendering_it):
    if rendering_it:
        return await speaking_while_it_renders(participation, room_id)
    return OpenSpeak(await waiting_to_speak(participation, room_id=room_id), asyncio.Event())


async def queued_behind_a_playing_sentence(participation, hops, host, guest):
    await speak(participation, room_id=room_of(host), render=LONG)
    return await _open_speak(participation, room_of(host), rendering_it=False)


async def waiting_behind_a_hold(participation, hops, host, guest):
    waiting = await queued_behind_a_playing_sentence(participation, hops, host, guest)
    await talks_over(participation, hops, room_of(host), guest.peer_id, seats=(host, guest))
    return waiting


async def waiting_continue_over_a_hold(participation, hops, host, guest):
    """A `continue_speaking` of the hold that waits while the guest talks over it."""
    room_id = await hold_of_a_playing_sentence(participation, hops, (host, guest))
    answer = asyncio.create_task(participation.continue_speaking(GUEST, room_id, NamedHold("1")))
    await until_every_other_task_is_blocked()
    return OpenSpeak(answer, asyncio.Event())


async def rendering_behind_a_playing_sentence(participation, hops, host, guest):
    await speak(participation, room_id=room_of(host), render=LONG)
    return await _open_speak(participation, room_of(host), rendering_it=True)


async def rendering_while_held(participation, hops, host, guest):
    rendering_one = await rendering_behind_a_playing_sentence(participation, hops, host, guest)
    await talks_over(participation, hops, room_of(host), guest.peer_id, seats=(host, guest))
    return rendering_one


def still_rendering(rendered, entered=None, made_by=None):
    """A renderer that makes its sentence, that of `made_by` or else a plain one, once the test says so, and says when
    it began to render."""
    make = made_by or rendering()

    async def render(text, voice):
        if entered is not None:
            entered.set()
        await rendered.wait()
        return await make(text, voice)

    return render


def stops(browser):
    return [frame["agent_id"] for frame in browser.frames(STOP)]


def holds(browser):
    return [frame["agent_id"] for frame in browser.frames(HELD)]


def continues(browser):
    return [frame["agent_id"] for frame in browser.frames(CONTINUED)]


def hold_id(window):
    """The id of the hold a window read states, none when it states none."""
    return None if window.interrupted is None else window.interrupted.id


def talked_over_record(participation, person, room_id):
    """What the person's window shows of the people talking over the agent, as (id, playing, [(name, text)]), none when
    it shows none."""
    record = participation.read_window(person, room_id).talked_over
    return (
        None
        if record is None
        else (record.id, record.playing, [(partial.name, partial.text) for partial in record.speech])
    )


def standing(participation, room_id, person=GUEST):
    window = participation.read_window(person, room_id)
    record = window.talked_over
    return hold_id(window), None if record is None else record.playing


async def a_record_that_outlives_the_talk_over(
    participation, hops, call, member_hearing, text="Eins", render=LONG, *, heard_seconds=0.0, arrives=None
):
    """The room where `text` plays an hour, the host began speaking before it and the guest has held the agent: the
    host's voice lasting joins the record, but only the guest's turn holds, so the record stands when a choice plays.
    `arrives` runs while the sentence plays, and the seats report `heard_seconds` of it."""
    host, guest, *_ = call
    hears_the_host(member_hearing, call)
    room_id = room_of(host)
    participation.person_started(await hops.of(host.peer_id))
    await speak(participation, text, room_id=room_id, render=render)
    if arrives is not None:
        await arrives()
    await talks_over(participation, hops, room_id, guest.peer_id)
    await seats_stop(host, guest, played_seconds=heard_seconds)
    await participation.voice_lasted(room_id, host.peer_id)
    return room_id


async def plays_zwei_when_the_guests_turn_ends(participation, hops, call, room_id):
    return await speak(participation, "Zwei", room_id=room_id, interrupted="1", after=await hops.of(call[1].peer_id))
