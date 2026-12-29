"""An agent's sentence starts, and resumes after a hold, when the sentence clock says so, at participation's real
feature with a clock that answers when the test says so."""

import asyncio
from functools import partial

import pytest
from agents.member import ContinueSpeakingRefusal, DroppedSpeaking, HoldPlace, HoldPoint, SpeakRefusal
from logline.testing import captured

from hopin.participation.vocabulary import (
    AgentRefusal,
    NamedHold,
    ParticipationSignal,
    SpeakFallback,
    SpeakStarted,
)
from tests.participation.support.ends import leave_by_the_agent, pause_with_the_sponsors_seat
from tests.participation.support.people import person_named, room_of
from tests.participation.support.speaking import (
    CONTINUED,
    HELD,
    HOST,
    LONG,
    LONG_MS,
    STOP,
    VOICE,
    StreamedSentence,
    a_record_that_outlives_the_talk_over,
    ends_a_turn_with_a_word,
    hold_of_a_playing_sentence,
    marked,
    renders_failing,
    seats_overtake,
    seats_stop,
    sounds,
    speak,
    standing,
    still_rendering,
    talked_over_in_the_last_second,
    talks_over,
    turn_ends,
    voice_ids,
    voicing,
    waiting_to_speak,
    window_texts,
    word_marks,
)
from tests.signaling.support.browsers import HeldWrite
from tests.support.settling import until_every_other_task_is_blocked

pytestmark = [pytest.mark.integration, pytest.mark.asyncio, pytest.mark.hears]

GUEST = person_named("guest")
LINE = ParticipationSignal.AGENT_LINE
STREAMED_MS = 3000
PLAYED_BEFORE_THE_HOLD = 1
WORDS = word_marks((5, 400), (7, 1500), (9, 9000))


class AnsweringClock:
    """A sentence clock that answers now until a test makes it wait for `start` or `resume`, whose questions then stand
    until the test answers them; it keeps what it is told of holds and drops."""

    def __init__(self):
        self.waits = set()
        self.starts = []
        self.resumes = []
        self.holds = []
        self.drops = []

    def start(self, agent, waiting):
        return self._ask("start", self.starts, waiting[0])

    def entered(self, agent, waiting, sentence):
        pass

    def resume(self, agent, sentence, from_seconds, waiting):
        return self._ask("resume", self.resumes, sentence)

    def hold(self, agent, seconds_until_stop):
        self.holds.append(seconds_until_stop)

    def drop(self, agent, sentence):
        self.drops.append(sentence.text)

    def _ask(self, what, asked, sentence):
        if what not in self.waits:
            return None
        answer = asyncio.get_running_loop().create_future()
        asked.append((sentence.text, answer))
        return answer


@pytest.fixture
def sentence_clock():
    return AnsweringClock()


async def answers(question):
    """The clock answers, and what follows the answer has run."""
    _, answer = question
    answer.set_result(None)
    await until_every_other_task_is_blocked()


def asked(questions):
    return [text for text, _ in questions]


def lines_told(seat):
    return [frame["text"] for frame in seat.frames(LINE)]


def told(seat):
    return lines_told(seat), sounds(seat)


async def waiting_for_its_start(participation, clock, room_id, text="Eins", render=None):
    """A `speak` whose sentence's turn has come and whose start the clock was asked for."""
    clock.waits.add("start")
    waiting = await waiting_to_speak(participation, text, render, room_id=room_id)
    await until_every_other_task_is_blocked()
    return waiting


async def continuing(participation, room_id, *, hold="1"):
    """The agent's `continue_speaking` of the hold, as a task."""
    answer = asyncio.create_task(participation.continue_speaking(GUEST, room_id, NamedHold(hold)))
    await until_every_other_task_is_blocked()
    return answer


async def held_and_quiet(participation, hops, call, scheduler, render=LONG, *, heard_seconds=0.0, arrives=None):
    """The room where the agent's sentence played for a while and is held, and the person who held it says nothing
    more, so a continue plays at once. `arrives` hands out what reaches the sentence's stream while it plays."""
    host, guest, *_ = call
    room_id = room_of(host)
    await speak(participation, "Guten Tag", room_id=room_id, render=render)
    if arrives is not None:
        await arrives()
    await scheduler.advance(PLAYED_BEFORE_THE_HOLD)
    await talks_over(participation, hops, room_id, guest.peer_id)
    await seats_stop(host, guest, played_seconds=heard_seconds)
    await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
    return room_id


async def resume_asked(participation, hops, call, clock, scheduler, render=LONG, *, heard_seconds=0.0, arrives=None):
    """The room of `held_and_quiet` and the continue whose resume the clock was asked for."""
    room_id = await held_and_quiet(
        participation, hops, call, scheduler, render, heard_seconds=heard_seconds, arrives=arrives
    )
    clock.waits.add("resume")
    return room_id, await continuing(participation, room_id)


async def resume_asked_under_a_record(
    participation, hops, call, member_hearing, clock, scheduler, render, *, heard_seconds, arrives=None
):
    """`resume_asked` for `Guten Tag` with a record of the talk-over that stands, so the window says whether it
    plays."""

    async def plays_for_a_while():
        if arrives is not None:
            await arrives()
        await scheduler.advance(PLAYED_BEFORE_THE_HOLD)

    room_id = await a_record_that_outlives_the_talk_over(
        participation,
        hops,
        call,
        member_hearing,
        "Guten Tag",
        render,
        heard_seconds=heard_seconds,
        arrives=plays_for_a_while,
    )
    await ends_a_turn_with_a_word(participation, hops, call[1].peer_id)
    clock.waits.add("resume")
    return room_id, await continuing(participation, room_id)


class TestAStartThatWaits:
    async def test_speak_answers_and_the_seats_are_told_the_sentence_only_at_the_clocks_answer(
        self, participation, call, sentence_clock
    ):
        host, *_ = call
        waiting = await waiting_for_its_start(participation, sentence_clock, room_of(host))
        before = (waiting.done(), told(host))

        await answers(sentence_clock.starts[0])

        assert (before, await waiting, told(host)) == (
            (False, ([], [])),
            SpeakStarted.SPOKEN,
            (["Eins"], [VOICE.value]),
        )

    async def test_call_265_a_sentence_whose_caller_gave_up_starts_all_the_same(
        self, participation, call, sentence_clock
    ):
        """CALL-265."""
        host, *_ = call
        waiting = await waiting_for_its_start(participation, sentence_clock, room_of(host))
        waiting.cancel()
        await until_every_other_task_is_blocked()

        await answers(sentence_clock.starts[0])

        assert told(host) == (["Eins"], [VOICE.value])

    async def test_call_121_a_second_speak_of_the_agent_waits_behind_it_and_asks_nothing(
        self, participation, call, sentence_clock
    ):
        """CALL-121."""
        host, *_ = call
        room_id = room_of(host)
        await waiting_for_its_start(participation, sentence_clock, room_id)

        second = await waiting_to_speak(participation, "Zwei", room_id=room_id)
        await until_every_other_task_is_blocked()

        assert (second.done(), asked(sentence_clock.starts), told(host)) == (False, ["Eins"], ([], []))

    async def test_call_167_another_agent_is_refused_taken_while_the_start_waits(
        self, participation, call, sentence_clock
    ):
        """CALL-167."""
        host, *_ = call
        room_id = room_of(host)
        await waiting_for_its_start(participation, sentence_clock, room_id)

        refused = await speak(participation, "Nein", who=HOST, room_id=room_id)

        assert (refused, told(host)) == (SpeakRefusal.TAKEN, ([], []))

    async def test_a_stop_answers_it_stopped_and_the_late_answer_starts_nothing(
        self, participation, call, sentence_clock
    ):
        host, *_ = call
        room_id = room_of(host)
        waiting = await waiting_for_its_start(participation, sentence_clock, room_id)

        stopped = await participation.stop_speaking(GUEST, room_id)
        await answers(sentence_clock.starts[0])

        assert (
            stopped,
            await waiting,
            told(host),
            sentence_clock.drops,
            window_texts(participation, GUEST, room_id),
        ) == (
            DroppedSpeaking(dropped=True),
            SpeakRefusal.STOPPED,
            ([], [STOP.value]),
            ["Eins"],
            [],
        )

    async def test_a_speak_after_that_stop_asks_the_clock_anew(self, participation, call, sentence_clock):
        host, *_ = call
        room_id = room_of(host)
        await waiting_for_its_start(participation, sentence_clock, room_id)
        await participation.stop_speaking(GUEST, room_id)

        await waiting_to_speak(participation, "Zwei", room_id=room_id)
        await until_every_other_task_is_blocked()

        assert asked(sentence_clock.starts) == ["Eins", "Zwei"]

    async def test_call_174_177_a_hold_keeps_it_from_starting_at_the_late_answer(
        self, participation, hops, call, sentence_clock
    ):
        """CALL-174, CALL-177."""
        host, guest, *_ = call
        room_id = room_of(host)
        waiting = await waiting_for_its_start(participation, sentence_clock, room_id)

        await talks_over(participation, hops, room_id, guest.peer_id)
        await until_every_other_task_is_blocked()
        await answers(sentence_clock.starts[0])

        place = participation.read_window(GUEST, room_id).interrupted.place
        voices = [frame.get("voice_id") for frame in host.frames(HELD)]
        assert (waiting.done(), place, voices, sentence_clock.holds, told(host)) == (
            False,
            HoldPlace(at=HoldPoint.BETWEEN_SENTENCES),
            [None],
            [0],
            ([], [HELD.value]),
        )

    async def test_call_181_a_hold_that_ends_before_the_answer_asks_anew_and_the_first_answer_is_ignored(
        self, participation, hops, call, sentence_clock
    ):
        """CALL-181."""
        host, guest, *_ = call
        room_id = room_of(host)
        waiting = await waiting_for_its_start(participation, sentence_clock, room_id)
        await talks_over(participation, hops, room_id, guest.peer_id)
        await turn_ends(participation, hops, guest.peer_id)

        await answers(sentence_clock.starts[0])
        after_the_first = (waiting.done(), sounds(host))
        await answers(sentence_clock.starts[1])

        assert (after_the_first, await waiting, sounds(host)) == (
            (False, [HELD.value, CONTINUED.value]),
            SpeakStarted.SPOKEN,
            [HELD.value, CONTINUED.value, VOICE.value],
        )

    async def test_a_hold_that_gives_way_to_another_agent_drops_it(self, participation, hops, call, sentence_clock):
        host, guest, *_ = call
        room_id = room_of(host)
        waiting = await waiting_for_its_start(participation, sentence_clock, room_id)
        await talks_over(participation, hops, room_id, guest.peer_id)
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        sentence_clock.waits.clear()

        await speak(participation, "Ich", who=HOST, room_id=room_id)

        assert (await waiting, sentence_clock.drops) == (SpeakRefusal.STOPPED, ["Eins"])

    @pytest.mark.parametrize(
        "end",
        [
            pytest.param(leave_by_the_agent, id="the agent's end"),
            pytest.param(pause_with_the_sponsors_seat, id="the sponsor's park"),
        ],
    )
    async def test_an_end_answers_it_not_active_and_drops_it(self, participation, call, sentence_clock, end):
        host, guest, mozart, _ = call
        waiting = await waiting_for_its_start(participation, sentence_clock, room_of(host))

        await end(participation, host, guest, mozart)
        await until_every_other_task_is_blocked()
        await answers(sentence_clock.starts[0])

        assert (await waiting, sentence_clock.drops, lines_told(host)) == (AgentRefusal.GONE, ["Eins"], [])

    async def test_a_sentence_whose_sound_broke_off_meanwhile_enters_cut_at_the_answer(
        self, participation, call, sentence_clock
    ):
        host, *_ = call
        room_id = room_of(host)
        streamed = StreamedSentence()
        waiting = await waiting_for_its_start(participation, sentence_clock, room_id, render=streamed.render)
        await streamed.breaks_off()
        await until_every_other_task_is_blocked()
        before = (waiting.done(), window_texts(participation, GUEST, room_id))

        await answers(sentence_clock.starts[0])

        assert (before, await waiting, window_texts(participation, GUEST, room_id)) == (
            (False, []),
            SpeakStarted.SPOKEN,
            [("Eins", True, True)],
        )

    async def test_a_sentence_whose_voice_failed_is_written_without_asking_the_clock(
        self, participation, call, sentence_clock
    ):
        host, *_ = call
        sentence_clock.waits.add("start")

        answer = await speak(participation, "Eins", renders_failing, room_id=room_of(host))

        assert (answer, sentence_clock.starts) == (SpeakFallback.WRITTEN, [])

    async def test_a_written_sentence_still_being_posted_does_not_ask_the_clock_a_second_time(
        self, participation, call, sentence_clock
    ):
        host, *_ = call
        room_id = room_of(host)
        sentence_clock.waits.add("start")
        held = HeldWrite(host.socket, first_only=True)
        written = asyncio.create_task(participation.speak(GUEST, room_id, "Eins", voicing(renders_failing)))
        await held.reached()
        spoken = await waiting_to_speak(participation, "Zwei", room_id=room_id)

        held.release.set()
        await written
        await until_every_other_task_is_blocked()

        assert asked(sentence_clock.starts) == ["Zwei"]
        await answers(sentence_clock.starts[0])
        assert await spoken == SpeakStarted.SPOKEN


class TestANextStartThatWaits:
    async def test_call_126_the_ended_line_continues_and_the_next_speak_answers_at_the_clocks_answer(
        self, participation, call, scheduler, sentence_clock
    ):
        """CALL-121, CALL-126."""
        host, *_ = call
        room_id = room_of(host)
        await speak(participation, "Eins", room_id=room_id)
        sentence_clock.waits.add("start")
        second = await waiting_to_speak(participation, "Zwei", room_id=room_id)

        await scheduler.advance(10)
        await until_every_other_task_is_blocked()
        ended = [(line.text, line.continues) for line in participation.read_window(GUEST, room_id).lines]
        before = (second.done(), len(voice_ids(host)))
        await answers(sentence_clock.starts[0])

        assert (ended, before, await second, len(voice_ids(host))) == (
            [("Eins", True)],
            (False, 1),
            SpeakStarted.SPOKEN,
            2,
        )

    async def test_call_213_a_standing_record_reads_that_a_sentence_plays_only_at_the_answer(
        self, participation, hops, call, scheduler, sentence_clock, member_hearing, window_changes
    ):
        """CALL-126, CALL-213."""
        room_id = await a_record_that_outlives_the_talk_over(participation, hops, call, member_hearing)
        await ends_a_turn_with_a_word(participation, hops, call[1].peer_id)
        await participation.stop_speaking(GUEST, room_id, "1")
        await speak(participation, "Kurz", room_id=room_id)
        sentence_clock.waits.add("start")
        await waiting_to_speak(participation, "Zwei", room_id=room_id)
        await scheduler.advance(10)
        await until_every_other_task_is_blocked()
        between = standing(participation, room_id)
        window_changes.clear()

        await answers(sentence_clock.starts[0])

        assert (between, standing(participation, room_id), (GUEST, room_id) in window_changes) == (
            (None, False),
            (None, True),
            True,
        )


class TestAResumeThatWaits:
    async def test_call_213_263_a_continue_answers_and_the_seats_hear_it_go_on_only_at_the_clocks_answer(
        self, participation, hops, call, scheduler, sentence_clock
    ):
        """CALL-213, CALL-263."""
        host, *_ = call
        room_id, continued = await resume_asked(participation, hops, call, sentence_clock, scheduler)
        before = (continued.done(), participation.read_window(GUEST, room_id).interrupted, sounds(host))

        await answers(sentence_clock.resumes[0])

        assert (before, await continued, sounds(host)) == (
            (False, None, [VOICE.value, HELD.value]),
            None,
            [VOICE.value, HELD.value, CONTINUED.value],
        )

    async def test_call_263_a_continue_that_waited_for_the_talk_over_answers_at_the_clocks_answer(
        self, participation, hops, call, sentence_clock
    ):
        """CALL-263."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        sentence_clock.waits.add("resume")
        continued = await continuing(participation, room_id)
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        await until_every_other_task_is_blocked()
        before = (continued.done(), asked(sentence_clock.resumes), sounds(host))

        await answers(sentence_clock.resumes[0])

        assert (before, await continued, sounds(host)) == (
            (False, ["Guten Tag"], [VOICE.value, HELD.value]),
            None,
            [VOICE.value, HELD.value, CONTINUED.value],
        )

    async def test_call_213_a_wordless_hold_goes_on_in_the_seats_only_at_the_clocks_answer(
        self, participation, hops, call, sentence_clock
    ):
        """CALL-213."""
        host, guest, *_ = call
        await hold_of_a_playing_sentence(participation, hops, call)
        sentence_clock.waits.add("resume")
        await turn_ends(participation, hops, guest.peer_id)
        before = sounds(host)

        await answers(sentence_clock.resumes[0])

        assert (before, sounds(host)) == ([VOICE.value, HELD.value], [VOICE.value, HELD.value, CONTINUED.value])

    async def test_call_265_a_sentence_whose_continue_was_given_up_resumes_all_the_same(
        self, participation, hops, call, scheduler, sentence_clock
    ):
        """CALL-265."""
        host, *_ = call
        _, continued = await resume_asked(participation, hops, call, sentence_clock, scheduler)
        continued.cancel()
        await until_every_other_task_is_blocked()

        await answers(sentence_clock.resumes[0])

        assert sounds(host) == [VOICE.value, HELD.value, CONTINUED.value]

    @pytest.mark.parametrize(
        "heard_seconds",
        [pytest.param(0.4, id="a part was heard"), pytest.param(0.0, id="nothing was heard")],
    )
    async def test_call_101_501_the_window_reads_that_it_plays_and_is_told_only_at_the_clocks_answer(
        self, participation, hops, call, scheduler, sentence_clock, member_hearing, window_changes, heard_seconds
    ):
        """CALL-101, CALL-501."""
        room_id, _ = await resume_asked_under_a_record(
            participation,
            hops,
            call,
            member_hearing,
            sentence_clock,
            scheduler,
            marked(WORDS, duration_ms=LONG_MS),
            heard_seconds=heard_seconds,
        )
        waiting = standing(participation, room_id)
        window_changes.clear()

        await answers(sentence_clock.resumes[0])

        assert (waiting, standing(participation, room_id), (GUEST, room_id) in window_changes) == (
            (None, False),
            (None, True),
            True,
        )

    @pytest.mark.parametrize(
        ("heard_seconds", "lines"),
        [
            pytest.param(0.4, [("Guten", True, True)], id="a part was heard"),
            pytest.param(0.0, [], id="nothing was heard"),
        ],
    )
    async def test_call_501_a_stop_in_the_wait_tells_the_window(
        self,
        participation,
        hops,
        call,
        scheduler,
        sentence_clock,
        member_hearing,
        window_changes,
        heard_seconds,
        lines,
    ):
        """CALL-501."""
        room_id, _ = await resume_asked_under_a_record(
            participation,
            hops,
            call,
            member_hearing,
            sentence_clock,
            scheduler,
            marked(WORDS, duration_ms=LONG_MS),
            heard_seconds=heard_seconds,
        )
        window_changes.clear()

        await participation.stop_speaking(GUEST, room_id)

        assert (
            standing(participation, room_id),
            window_texts(participation, GUEST, room_id),
            (GUEST, room_id) in window_changes,
        ) == ((None, False), lines, True)

    @pytest.mark.parametrize("heard_seconds", [pytest.param(0.4, id="heard"), pytest.param(0.0, id="unheard")])
    @pytest.mark.parametrize(
        ("waiting_texts", "plays"),
        [pytest.param((), False, id="nothing waits"), pytest.param(("Zwei",), True, id="the queue goes on")],
    )
    async def test_call_501_a_stream_that_breaks_off_in_the_wait_tells_the_window(
        self,
        participation,
        hops,
        call,
        scheduler,
        sentence_clock,
        member_hearing,
        window_changes,
        heard_seconds,
        waiting_texts,
        plays,
    ):
        """CALL-501."""
        streamed = StreamedSentence()
        room_id, _ = await resume_asked_under_a_record(
            participation,
            hops,
            call,
            member_hearing,
            sentence_clock,
            scheduler,
            streamed.render,
            heard_seconds=heard_seconds,
            arrives=lambda: streamed.marked(WORDS),
        )
        for text in waiting_texts:
            await waiting_to_speak(participation, text, room_id=room_id)
        window_changes.clear()

        await streamed.breaks_off()
        await until_every_other_task_is_blocked()

        assert (standing(participation, room_id), (GUEST, room_id) in window_changes) == ((None, plays), True)

    async def test_call_238_a_sentence_nobody_heard_plays_again_only_at_the_clocks_answer(
        self, participation, hops, call, sentence_clock
    ):
        """CALL-238."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call, seats=())
        await seats_overtake(host, guest)
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        sentence_clock.waits.add("resume")
        continued = await continuing(participation, room_id)
        before = sounds(host)

        await answers(sentence_clock.resumes[0])

        assert (before, await continued, sounds(host)) == (
            [VOICE.value, HELD.value],
            None,
            [VOICE.value, HELD.value, STOP.value, VOICE.value],
        )

    async def test_call_167_another_agent_is_refused_taken_while_the_resume_waits(
        self, participation, hops, call, scheduler, sentence_clock
    ):
        """CALL-167."""
        host, *_ = call
        room_id, _ = await resume_asked(participation, hops, call, sentence_clock, scheduler)

        refused = await speak(participation, "Nein", who=HOST, room_id=room_id)

        assert (refused, sounds(host)) == (SpeakRefusal.TAKEN, [VOICE.value, HELD.value])

    @pytest.mark.parametrize(
        "rendering", [False, True], ids=["sent_in_the_wait", "rendering_since_before_the_continue"]
    )
    async def test_call_215_a_speak_that_names_the_ended_hold_is_refused_and_the_resume_waits_on(
        self, participation, hops, call, scheduler, sentence_clock, rendering
    ):
        """CALL-215."""
        room_id = await held_and_quiet(participation, hops, call, scheduler)
        rendered = asyncio.Event()
        reply = partial(speak, participation, "Ja", room_id=room_id, interrupted="1")
        if rendering:
            entered = asyncio.Event()
            waiting = asyncio.create_task(reply(render=still_rendering(rendered, entered)))
            await entered.wait()
        sentence_clock.waits.add("resume")
        continued = await continuing(participation, room_id)

        rendered.set()
        refused = await (waiting if rendering else reply())

        assert (refused, continued.done(), sentence_clock.drops) == (SpeakRefusal.NOT_INTERRUPTED, False, [])

    async def test_call_256_257_a_new_hold_answers_the_continue_not_interrupted_and_stands_where_the_last_one_did(
        self, participation, hops, call, sentence_clock
    ):
        """CALL-256, CALL-257."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call, seats=())
        await seats_stop(host, guest, played_seconds=0.4)
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        place = participation.read_window(GUEST, room_id).interrupted.place
        sentence_clock.waits.add("resume")
        continued = await continuing(participation, room_id)

        await talks_over(participation, hops, room_id, guest.peer_id)
        await until_every_other_task_is_blocked()
        await answers(sentence_clock.resumes[0])

        hold = participation.read_window(GUEST, room_id).interrupted
        frames = host.frames(HELD)
        assert (await continued, hold.id, hold.place, "voice_id" in frames[-1], sounds(host)) == (
            ContinueSpeakingRefusal.NOT_INTERRUPTED,
            "2",
            place,
            False,
            [VOICE.value, HELD.value, HELD.value],
        )
        assert sentence_clock.holds[1:] == [0]

    async def test_call_259_a_stop_cuts_it_at_the_heard_part_and_the_late_answer_tells_nothing(
        self, participation, hops, call, scheduler, sentence_clock
    ):
        """CALL-239, CALL-259."""
        host, *_ = call
        room_id, continued = await resume_asked(
            participation,
            hops,
            call,
            sentence_clock,
            scheduler,
            marked(WORDS, duration_ms=LONG_MS),
            heard_seconds=0.4,
        )

        stopped = await participation.stop_speaking(GUEST, room_id)
        await answers(sentence_clock.resumes[0])

        heard = window_texts(participation, GUEST, room_id)
        assert (stopped, await continued, heard, sounds(host), sentence_clock.drops) == (
            "Guten",
            ContinueSpeakingRefusal.NOT_INTERRUPTED,
            [("Guten", True, True)],
            [VOICE.value, HELD.value, STOP.value],
            ["Guten Tag"],
        )

    @pytest.mark.parametrize(
        "end",
        [
            pytest.param(leave_by_the_agent, id="the agent's end"),
            pytest.param(pause_with_the_sponsors_seat, id="the sponsor's park"),
        ],
    )
    async def test_call_260_an_end_answers_the_continue_not_active_and_cuts_it_at_the_heard_part(
        self, participation, hops, call, scheduler, sentence_clock, end
    ):
        """CALL-260."""
        host, guest, mozart, _ = call
        room_id, continued = await resume_asked(
            participation,
            hops,
            call,
            sentence_clock,
            scheduler,
            marked(WORDS, duration_ms=LONG_MS),
            heard_seconds=0.4,
        )

        await end(participation, host, guest, mozart)
        await until_every_other_task_is_blocked()
        await answers(sentence_clock.resumes[0])

        heard = window_texts(participation, HOST, room_id)
        assert (await continued, heard, sentence_clock.drops, CONTINUED.value in sounds(host)) == (
            AgentRefusal.GONE,
            [("Guten", False, True)],
            ["Guten Tag"],
            False,
        )

    @pytest.mark.parametrize(
        ("overtaken", "seconds_left"),
        [
            pytest.param(False, STREAMED_MS / 1000 - PLAYED_BEFORE_THE_HOLD, id="its rest"),
            pytest.param(True, STREAMED_MS / 1000, id="a replay's whole length"),
        ],
    )
    async def test_call_218_a_stream_that_finishes_meanwhile_is_timed_from_the_answer(
        self, participation, hops, call, scheduler, sentence_clock, overtaken, seconds_left
    ):
        """CALL-218."""
        host, guest, *_ = call
        room_id = room_of(host)
        streamed = StreamedSentence()
        await speak(participation, "Eins", streamed.render, room_id=room_id)
        await scheduler.advance(PLAYED_BEFORE_THE_HOLD)
        await talks_over(participation, hops, room_id, guest.peer_id)
        await (seats_overtake(host, guest) if overtaken else seats_stop(host, guest))
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        sentence_clock.waits.add("resume")
        await continuing(participation, room_id)
        await streamed.ends_after(STREAMED_MS)
        await scheduler.advance(2 * STREAMED_MS / 1000)
        unanswered = window_texts(participation, GUEST, room_id)

        await answers(sentence_clock.resumes[0])
        await scheduler.advance(seconds_left - 0.1)
        before_its_end = window_texts(participation, GUEST, room_id)
        await scheduler.advance(0.2)

        assert (unanswered, before_its_end, window_texts(participation, GUEST, room_id)) == (
            [],
            [],
            [("Eins", True, False)],
        )

    @pytest.mark.parametrize(
        ("waiting_texts", "heard"),
        [
            pytest.param((), [VOICE.value, HELD.value, CONTINUED.value], id="nothing waits"),
            pytest.param(("Zwei",), [VOICE.value, HELD.value, CONTINUED.value, VOICE.value], id="the queue goes on"),
        ],
    )
    async def test_call_199_a_stream_that_breaks_off_meanwhile_cuts_it_and_answers_the_continue_at_once(
        self, participation, hops, call, scheduler, sentence_clock, waiting_texts, heard
    ):
        """CALL-199."""
        host, *_ = call
        streamed = StreamedSentence()
        room_id, continued = await resume_asked(
            participation,
            hops,
            call,
            sentence_clock,
            scheduler,
            streamed.render,
            heard_seconds=0.4,
            arrives=lambda: streamed.marked(WORDS),
        )
        sentence_clock.waits.clear()
        waiting = [await waiting_to_speak(participation, text, room_id=room_id) for text in waiting_texts]

        await streamed.breaks_off()
        await until_every_other_task_is_blocked()

        assert (await continued, [await each for each in waiting], sounds(host), sentence_clock.drops) == (
            None,
            [SpeakStarted.SPOKEN for _ in waiting_texts],
            heard,
            ["Guten Tag"],
        )
        assert window_texts(participation, GUEST, room_id)[0] == ("Guten", True, True)

    async def test_call_461_a_sentence_that_broke_off_meanwhile_leaves_the_agent_silent_until_its_next_speak(
        self, participation, hops, call, scheduler, sentence_clock
    ):
        """CALL-461."""
        streamed = StreamedSentence()
        room_id, continued = await resume_asked(
            participation,
            hops,
            call,
            sentence_clock,
            scheduler,
            streamed.render,
            heard_seconds=0.4,
            arrives=lambda: streamed.marked(WORDS),
        )

        with captured("hopin") as logs:
            await streamed.breaks_off()
            await until_every_other_task_is_blocked()
            await continued
            await speak(participation, room_id=room_id)

        assert [line["outcome"] for line in logs.events("agent_silence.ended")] == ["ok"]


class TestWhatTheClockIsTold:
    async def test_a_hold_that_stops_a_sentence_at_its_word_end_says_in_how_many_seconds(
        self, participation, hops, call, sentence_clock
    ):
        host, guest, *_ = call
        await speak(participation, room_id=room_of(host), render=marked(WORDS))

        await talks_over(participation, hops, room_of(host), guest.peer_id)

        assert sentence_clock.holds == [pytest.approx(0.4)]

    async def test_a_hold_that_lets_a_sentence_play_to_its_end_says_no_seconds(
        self, participation, hops, call, scheduler, sentence_clock
    ):
        await talked_over_in_the_last_second(participation, hops, call, scheduler)

        assert sentence_clock.holds == [None]

    async def test_a_sentence_given_up_under_a_hold_for_its_broken_sound_is_a_drop(
        self, participation, hops, call, sentence_clock
    ):
        host, guest, *_ = call
        streamed = StreamedSentence()
        await speak(participation, "Eins", streamed.render, room_id=room_of(host))
        await talks_over(participation, hops, room_of(host), guest.peer_id, seats=(host, guest))

        await streamed.breaks_off()
        await until_every_other_task_is_blocked()

        assert sentence_clock.drops == ["Eins"]

    async def test_a_sentence_that_broke_off_while_it_played_is_a_drop_and_one_that_played_out_is_none(
        self, participation, call, scheduler, sentence_clock
    ):
        host, *_ = call
        room_id = room_of(host)
        await speak(participation, room_id=room_id)
        await scheduler.advance(10)
        streamed = StreamedSentence()
        await speak(participation, "Zwei", streamed.render, room_id=room_id)

        await streamed.breaks_off()
        await until_every_other_task_is_blocked()

        assert sentence_clock.drops == ["Zwei"]
