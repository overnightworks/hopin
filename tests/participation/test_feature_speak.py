"""An agent's sentences at participation's real feature and handler, rendered by a fake renderer: the order
they start in on the scheduler's clock, where each is shown and the ends that drop them."""

import asyncio
import contextlib

import pytest
import pytest_asyncio
from agents.member import LEASE_SECONDS, DroppedSpeaking, SpeakRefusal, StopSpeakingRefusal
from logline import Outcome
from logline.testing import captured

from hopin.participation.chat_window import LineKind, WindowLine
from hopin.participation.vocabulary import (
    SENTENCES_WAITING_PER_AGENT,
    AgentRefusal,
    ParticipationSignal,
    SpeakStarted,
)
from hopin.participation.voice import PLAYED_VOICE_KEPT_SECONDS
from hopin.rooms.reference import room_reference
from tests.participation.support.ends import (
    end_by_the_host,
    lease_runs_out,
    leave_by_the_agent,
    leave_by_the_sponsor,
    pause_with_the_sponsors_seat,
    remove_by_the_host,
    remove_by_the_sponsor,
    shut_down,
)
from tests.participation.support.people import person_named, room_of
from tests.participation.support.speaking import (
    LONG,
    LONG_MS,
    SENTENCE_MS,
    StreamedSentence,
    a_sentence,
    answers_so_far,
    queued_behind_a_playing_sentence,
    rendering,
    rendering_behind_a_playing_sentence,
    rendering_while_held,
    renders_broken,
    renders_cancelled,
    renders_noted,
    renders_nothing,
    speak,
    still_rendering,
    voice_ids,
    voicing,
    waiting_behind_a_hold,
    waiting_continue_over_a_hold,
    waiting_to_speak,
    window_texts,
)
from tests.signaling.support.browsers import SETTLE_TIMEOUT_SECONDS, HeldWrite
from tests.support.settling import until_every_other_task_is_blocked
from tests.support.speech_origin import speak_failures
from tests.support.stores import sound_of

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

HOST = person_named("host")
GUEST = person_named("guest")
VOICE = ParticipationSignal.AGENT_VOICE
LINE = ParticipationSignal.AGENT_LINE


async def nine_waiting_in(participation, room_id, scheduler):
    """The room where the agent plays an hour-long sentence with nine waiting."""
    await speak(participation, room_id=room_id, render=LONG)
    for _ in range(SENTENCES_WAITING_PER_AGENT - 1):
        await waiting_to_speak(participation, room_id=room_id, render=LONG)
    return room_id


async def a_full_queue(participation, room_id, scheduler):
    """The room of `nine_waiting_in`, with one more waiting."""
    await nine_waiting_in(participation, room_id, scheduler)
    await waiting_to_speak(participation, room_id=room_id, render=LONG)
    return room_id


@pytest_asyncio.fixture
async def nine_waiting(participation, call, scheduler):
    """The room where the guest's agent plays an hour-long sentence with nine waiting."""
    host, *_ = call
    return await nine_waiting_in(participation, room_of(host), scheduler)


class TestASentenceStarts:
    async def test_call_60_it_answers_that_the_sentence_plays(self, participation, call):
        """CALL-60, CALL-115."""
        host, *_ = call

        answered = await speak(participation, room_id=room_of(host))

        assert answered == SpeakStarted.SPOKEN

    async def test_call_60_more_than_ten_sentences_within_a_minute_are_all_spoken(self, participation, call, scheduler):
        """CALL-60."""
        host, *_ = call
        answers = []
        for number in range(SENTENCES_WAITING_PER_AGENT + 2):
            answers.append(await speak(participation, f"sentence {number}", room_id=room_of(host)))
            await scheduler.advance(SENTENCE_MS / 1000)

        assert answers == [SpeakStarted.SPOKEN] * (SENTENCES_WAITING_PER_AGENT + 2)

    async def test_call_60_every_seat_is_told_one_voice_of_the_agent_with_the_sound_stored_under_it(
        self, participation, call, voices
    ):
        """CALL-60, CALL-123."""
        host, guest, mozart, _ = call

        await speak(participation, room_id=room_of(host), render=rendering(b"the sound"))

        for seat in (host, guest):
            [frame] = seat.frames(VOICE)
            assert (frame["agent_id"], await sound_of(voices.get(frame["voice_id"]))) == (mozart.agent_id, b"the sound")

    async def test_call_60_every_seat_reads_it_once_as_the_agents_line(self, participation, call):
        """CALL-60, CALL-122."""
        host, guest, mozart, _ = call

        await speak(participation, "Guten Tag", room_id=room_of(host))

        for seat in (host, guest):
            [frame] = seat.frames(LINE)
            assert (frame["agent_id"], frame["name"], frame["text"]) == (mozart.agent_id, "Mozart", "Guten Tag")

    async def test_call_60_it_enters_the_agents_window_as_own_and_spoken_and_every_other_agents_as_spoken_once_it_ended(
        self, participation, call, scheduler
    ):
        """CALL-60, CALL-124."""
        host, *_ = call
        await speak(participation, "Guten Tag", room_id=room_of(host))
        while_playing = [participation.read_window(person, room_of(host)).lines for person in (GUEST, HOST)]

        await scheduler.advance(SENTENCE_MS / 1000)

        assert while_playing == [(), ()]
        assert [participation.read_window(person, room_of(host)).lines for person in (GUEST, HOST)] == [
            (WindowLine(1, LineKind.AGENT, "Mozart", "Guten Tag", own=True, spoken=True),),
            (WindowLine(1, LineKind.AGENT, "Mozart", "Guten Tag", own=False, spoken=True),),
        ]

    async def test_call_60_a_sentence_that_ended_with_the_next_one_waiting_enters_every_window_marked_continues(
        self, participation, call, scheduler
    ):
        """CALL-60, CALL-126."""
        host, *_ = call
        room_id = room_of(host)
        await speak(participation, "one", room_id=room_id)
        second = await waiting_to_speak(participation, "two", room_id=room_id)

        await answers_so_far(scheduler, SENTENCE_MS / 1000, second)
        await scheduler.advance(SENTENCE_MS / 1000)

        assert [
            [(line.text, line.continues) for line in participation.read_window(person, room_id).lines]
            for person in (GUEST, HOST)
        ] == [[("one", True), ("two", False)]] * 2

    async def test_a_sentences_speak_line_carries_the_newest_seq_of_the_agents_window(
        self, participation, call, scheduler
    ):
        """CALL-60."""
        host, *_ = call
        room_id = room_of(host)

        with captured("hopin") as logs:
            await speak(participation, room_id=room_id)
            await scheduler.advance(SENTENCE_MS / 1000)
            await speak(participation, room_id=room_id)

        assert [line["seq"] for line in logs.events("speak.ended")] == [0, 1]

    async def test_call_60_whitespace_around_the_sentence_is_dropped_and_a_line_break_is_a_space(
        self, participation, call
    ):
        """CALL-60."""
        host, *_ = call

        await speak(participation, "  Guten\nTag  ", room_id=room_of(host))

        [frame] = host.frames(LINE)
        assert frame["text"] == "Guten Tag"

    async def test_call_60_a_sentence_no_window_can_hold_stays_out_of_the_windows_and_still_plays(
        self, participation, call, scheduler
    ):
        """CALL-60."""
        host, *_ = call
        room_id = room_of(host)

        answer = await speak(participation, "Guten \ud800 Tag", room_id=room_id)
        await scheduler.advance(SENTENCE_MS / 1000)

        assert (answer, [participation.read_window(person, room_id).lines for person in (GUEST, HOST)]) == (
            SpeakStarted.SPOKEN,
            [(), ()],
        )


class TestTheAnswerComesWhenTheSentenceStarts:
    async def test_call_60_each_waiting_sentence_answers_when_the_previous_ones_length_has_run_out(
        self, participation, call, scheduler
    ):
        """CALL-60, CALL-118."""
        host, *_ = call
        room_id = room_of(host)
        first = await speak(participation, room_id=room_id)
        second = await waiting_to_speak(participation, room_id=room_id)
        third = await waiting_to_speak(participation, room_id=room_id)
        seconds = SENTENCE_MS / 1000

        done = [[second.done(), third.done()]]
        for step in (seconds - 0.001, 0.001, seconds - 0.001, 0.001):
            done.append(await answers_so_far(scheduler, step, second, third))

        assert (done, [first, second.result(), third.result()]) == (
            [[False, False], [False, False], [True, False], [True, False], [True, True]],
            [SpeakStarted.SPOKEN] * 3,
        )

    async def test_a_sentence_that_waits_behind_another_writes_its_wait_when_it_starts(
        self, participation, call, scheduler
    ):
        """CALL-60."""
        host, *_ = call
        room_id = room_of(host)

        with captured("hopin") as logs:
            await speak(participation, room_id=room_id)
            second = await waiting_to_speak(participation, room_id=room_id)
            waits_while_waiting = logs.events("sentence_wait.ended")
            await answers_so_far(scheduler, SENTENCE_MS / 1000, second)

        [wait] = logs.events("sentence_wait.ended")
        assert (waits_while_waiting, wait["outcome"], wait["room_ref"]) == (
            [],
            Outcome.OK,
            room_reference(room_id),
        )

    async def test_call_60_a_sentence_whose_speaker_gave_up_waiting_still_starts_in_order_and_the_queue_goes_on(
        self, participation, call, scheduler
    ):
        """CALL-60."""
        host, *_ = call
        room_id = room_of(host)
        await speak(participation, "one", room_id=room_id)
        gave_up = await waiting_to_speak(participation, "two", room_id=room_id)
        behind = await waiting_to_speak(participation, "three", room_id=room_id)
        gave_up.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await gave_up

        seconds = SENTENCE_MS / 1000
        await scheduler.advance(seconds)
        await scheduler.advance(seconds)
        await behind
        await scheduler.advance(seconds)
        later = await speak(participation, "four", room_id=room_id)

        assert ([frame["text"] for frame in host.frames(LINE)], behind.result(), later) == (
            ["one", "two", "three", "four"],
            SpeakStarted.SPOKEN,
            SpeakStarted.SPOKEN,
        )

    async def test_call_60_an_idle_agents_first_sentence_answers_while_a_browser_write_blocks(
        self, participation, call
    ):
        """CALL-60."""
        host, *_ = call
        held = HeldWrite(host.socket, first_only=True)
        speaking = asyncio.create_task(participation.speak(GUEST, room_of(host), "Guten Tag", voicing(rendering())))
        await held.reached()

        answered, _ = await asyncio.wait({speaking}, timeout=SETTLE_TIMEOUT_SECONDS)
        answered_while_blocked = bool(answered)
        held.release.set()
        await speaking

        assert answered_while_blocked

    async def test_call_60_a_refusal_answers_while_the_agents_sentences_still_wait(self, participation, call):
        """CALL-60, CALL-118."""
        host, *_ = call
        room_id = room_of(host)
        await speak(participation, room_id=room_id, render=LONG)
        waiting = await waiting_to_speak(participation, room_id=room_id, render=LONG)

        refusals = [
            await speak(participation, "", room_id=room_id),
            await speak(participation, room_id=room_id, who=person_named("stranger")),
        ]

        assert (refusals, waiting.done()) == ([AgentRefusal.UNAVAILABLE, AgentRefusal.GONE], False)


class TestTheOrder:
    async def test_call_60_three_sentences_start_in_order_each_when_the_previous_ones_length_has_run_out(
        self, participation, call, scheduler, voices
    ):
        """CALL-60, CALL-119."""
        host, *_ = call
        sounds = [b"one", b"two", b"three"]
        await speak(participation, "one", room_id=room_of(host), render=rendering(b"one"))
        for sound in sounds[1:]:
            await waiting_to_speak(participation, sound.decode(), room_id=room_of(host), render=rendering(sound))
        started = [len(voice_ids(host))]

        for _ in range(2):
            await scheduler.advance(SENTENCE_MS / 1000 - 0.001)
            started.append(len(voice_ids(host)))
            await scheduler.advance(0.001)
            started.append(len(voice_ids(host)))

        assert started == [1, 1, 2, 2, 3]
        assert [await sound_of(voices.get(voice_id)) for voice_id in voice_ids(host)] == sounds
        assert [frame["text"] for frame in host.frames(LINE)] == ["one", "two", "three"]

    async def test_call_60_a_sentence_waits_for_the_previous_ones_whole_length_even_when_it_is_longer(
        self, participation, call, scheduler
    ):
        """CALL-60, CALL-121."""
        host, *_ = call
        await speak(participation, room_id=room_of(host), render=rendering(duration_ms=5000))
        await waiting_to_speak(participation, room_id=room_of(host))

        await scheduler.advance(4.999)
        before = len(voice_ids(host))
        await scheduler.advance(0.001)

        assert (before, len(voice_ids(host))) == (1, 2)


async def stops_the_sentence(participation, room_id, sentence):
    await participation.stop_speaking(GUEST, room_id)


async def breaks_the_voice_off(participation, room_id, sentence):
    await sentence.breaks_off()
    await until_every_other_task_is_blocked()


class TestASentenceThatPlayedToItsEnd:
    @pytest.mark.parametrize(
        ("after_its_end", "served"),
        [
            pytest.param(1, b"sound", id="a_second_later"),
            pytest.param(PLAYED_VOICE_KEPT_SECONDS - 0.001, b"sound", id="just_before_the_time_runs_out"),
            pytest.param(PLAYED_VOICE_KEPT_SECONDS, None, id="once_the_time_ran_out"),
        ],
    )
    async def test_call_131_its_sound_stays_fetchable_for_a_moment(
        self, participation, call, scheduler, voices, after_its_end, served
    ):
        """CALL-130, CALL-131."""
        host, *_ = call
        await speak(participation, room_id=room_of(host))
        [voice_id] = voice_ids(host)

        await scheduler.advance(SENTENCE_MS / 1000)
        await scheduler.advance(after_its_end)

        assert await sound_of(voices.get(voice_id)) == served

    async def test_call_131_a_sentence_continued_into_the_next_one_keeps_its_sound_while_the_next_plays(
        self, participation, call, scheduler, voices
    ):
        """CALL-126, CALL-131."""
        host, *_ = call
        room_id = room_of(host)
        await speak(participation, room_id=room_id, render=rendering(b"one"))
        await waiting_to_speak(participation, room_id=room_id, render=rendering(b"two", LONG_MS))

        await scheduler.advance(SENTENCE_MS / 1000)
        at_the_next_start = [await sound_of(voices.get(voice_id)) for voice_id in voice_ids(host)]
        await scheduler.advance(PLAYED_VOICE_KEPT_SECONDS)

        assert (at_the_next_start, [await sound_of(voices.get(voice_id)) for voice_id in voice_ids(host)]) == (
            [b"one", b"two"],
            [None, b"two"],
        )

    @pytest.mark.parametrize(
        "cut",
        [pytest.param(stops_the_sentence, id="stopped"), pytest.param(breaks_the_voice_off, id="voice_broke_off")],
    )
    async def test_call_131_a_sentence_that_is_cut_has_its_sound_released_at_once(
        self, participation, call, voices, cut
    ):
        """CALL-130, CALL-131."""
        host, *_ = call
        room_id = room_of(host)
        sentence = StreamedSentence()
        await speak(participation, room_id=room_id, render=sentence.render)
        [voice_id] = voice_ids(host)

        await cut(participation, room_id, sentence)

        assert voices.get(voice_id) is None

    @pytest.mark.parametrize(
        "end",
        [
            pytest.param(leave_by_the_agent, id="leave"),
            pytest.param(end_by_the_host, id="call_end"),
            pytest.param(shut_down, id="shutdown"),
        ],
    )
    async def test_call_131_an_end_releases_its_sound_at_once_and_leaves_no_deadline(
        self, participation, call, scheduler, voices, deadlines, end
    ):
        """CALL-130, CALL-131."""
        host, guest, mozart, _ = call
        await speak(participation, room_id=room_of(host))
        [voice_id] = voice_ids(host)
        await scheduler.advance(SENTENCE_MS / 1000)

        await end(participation, host, guest, mozart)

        assert (voices.get(voice_id), [kind for kind, key in deadlines.pending_keys if key == voice_id]) == (None, [])

    async def test_call_131_an_agent_that_joins_again_keeps_its_new_sound_past_the_old_ones_time(
        self, participation, call, scheduler, voices
    ):
        """CALL-131."""
        host, guest, mozart, _ = call
        room_id = room_of(host)
        await speak(participation, room_id=room_id)
        await scheduler.advance(SENTENCE_MS / 1000)
        await leave_by_the_agent(participation, host, guest, mozart)
        await participation.dial_in(GUEST, room_id, "Mozart")
        await speak(participation, room_id=room_id, render=rendering(b"new", LONG_MS))

        await scheduler.advance(PLAYED_VOICE_KEPT_SECONDS)
        await scheduler.run_cancelled()  # a timer that had fired before its cancel

        assert await sound_of(voices.get(voice_ids(host)[-1])) == b"new"

    async def test_call_131_the_sentence_behind_a_broken_voice_is_served_whole_to_a_late_seat(
        self, participation, call, scheduler, voices
    ):
        """CALL-60, CALL-131."""
        host, *_ = call
        room_id = room_of(host)
        broken = StreamedSentence()
        await speak(participation, room_id=room_id, render=broken.render)
        await waiting_to_speak(participation, room_id=room_id, render=rendering(b"next", 1000))

        await broken.breaks_off()
        await until_every_other_task_is_blocked()
        await scheduler.advance(1.5)

        assert await sound_of(voices.get(voice_ids(host)[-1])) == b"next"


SHORT_WAIT = 10 * SENTENCE_MS / 1000
OPEN_STATES = [
    pytest.param(queued_behind_a_playing_sentence, id="queued"),
    pytest.param(waiting_behind_a_hold, id="held", marks=pytest.mark.hears),
    pytest.param(rendering_behind_a_playing_sentence, id="rendering"),
    pytest.param(rendering_while_held, id="rendering_held", marks=pytest.mark.hears),
]
END_STATES = [*OPEN_STATES, pytest.param(waiting_continue_over_a_hold, id="continue_waiting", marks=pytest.mark.hears)]


class TestEveryEndDropsTheQueue:
    @pytest.mark.parametrize("open_speak", END_STATES)
    @pytest.mark.parametrize(
        ("end", "next_refusal", "passes"),
        [
            pytest.param(remove_by_the_host, AgentRefusal.GONE, SHORT_WAIT, id="removal"),
            pytest.param(remove_by_the_sponsor, AgentRefusal.GONE, SHORT_WAIT, id="sponsor_removal"),
            pytest.param(leave_by_the_agent, AgentRefusal.GONE, SHORT_WAIT, id="leave"),
            pytest.param(pause_with_the_sponsors_seat, AgentRefusal.SPONSOR_AWAY, SHORT_WAIT, id="pause"),
            pytest.param(leave_by_the_sponsor, AgentRefusal.GONE, SHORT_WAIT, id="sponsor_leaves"),
            pytest.param(lease_runs_out, AgentRefusal.GONE, LEASE_SECONDS, id="lease_end"),
            pytest.param(end_by_the_host, AgentRefusal.GONE, SHORT_WAIT, id="call_end"),
            pytest.param(shut_down, AgentRefusal.GONE, SHORT_WAIT, id="shutdown"),
        ],
    )
    async def test_call_60_the_open_speak_answers_not_active_its_sound_is_gone_and_the_next_speak_is_refused(
        self, participation, hops, call, scheduler, voices, open_speak, end, next_refusal, passes
    ):
        """CALL-60, CALL-153, CALL-154, CALL-260."""
        host, guest, mozart, _ = call
        room_id = room_of(host)
        open_one = await open_speak(participation, hops, host, guest)
        [playing] = voice_ids(host)

        await end(participation, host, guest, mozart)
        await scheduler.advance(passes)
        await scheduler.run_cancelled()  # a timer that had fired before its cancel
        open_one.release.set()
        async with asyncio.timeout(SETTLE_TIMEOUT_SECONDS):
            answer = await open_one.answer

        assert (
            voice_ids(host),
            voices.get(playing),
            answer,
            await speak(participation, room_id=room_id),
        ) == ([playing], None, AgentRefusal.GONE, next_refusal)

    @pytest.mark.parametrize("open_speak", OPEN_STATES)
    async def test_call_60_a_stop_answers_the_open_speak_stopped(self, participation, hops, call, open_speak):
        """CALL-60, CALL-153."""
        host, guest, *_ = call
        open_one = await open_speak(participation, hops, host, guest)

        await participation.stop_speaking(GUEST, room_of(host))
        open_one.release.set()
        async with asyncio.timeout(SETTLE_TIMEOUT_SECONDS):
            answer = await open_one.answer

        assert answer == SpeakRefusal.STOPPED


def stop_frames(browser):
    return [frame["agent_id"] for frame in browser.frames(ParticipationSignal.AGENT_STOP)]


class TestAStopCutsTheSentenceAndDropsTheQueue:
    async def test_call_60_it_answers_the_text_of_the_cut_sentence_and_tells_every_seat_to_stop_that_agents_player(
        self, participation, call
    ):
        """CALL-60, CALL-144, CALL-145."""
        host, guest, mozart, _ = call
        room_id = room_of(host)
        await speak(participation, "Guten Tag", room_id=room_id, render=LONG)

        cut = await participation.stop_speaking(GUEST, room_id)

        assert (cut, [stop_frames(seat) for seat in (host, guest)]) == ("Guten Tag", [[mozart.agent_id]] * 2)

    async def test_call_60_a_stop_in_the_turn_after_the_answer_shows_the_line_and_tells_no_voice(
        self, participation, call
    ):
        """CALL-60."""
        host, guest, *_ = call
        room_id = room_of(host)
        stopping = []

        async def render_then_stop_next_turn(sentence, voice):
            stopping.append(asyncio.ensure_future(participation.stop_speaking(GUEST, room_id)))
            return a_sentence(b"sound", SENTENCE_MS)

        await participation.speak(GUEST, room_id, "Guten Tag", voicing(render_then_stop_next_turn))
        await asyncio.gather(*stopping)

        assert [([frame["text"] for frame in seat.frames(LINE)], seat.frames(VOICE)) for seat in (host, guest)] == [
            (["Guten Tag"], [])
        ] * 2

    async def test_call_60_the_cut_sentence_enters_every_window_as_a_cut_spoken_line_before_the_stop_answers(
        self, participation, call
    ):
        """CALL-60, CALL-125."""
        host, *_ = call
        room_id = room_of(host)
        await speak(participation, "Guten Tag", room_id=room_id, render=LONG)

        await participation.stop_speaking(GUEST, room_id)

        assert [window_texts(participation, person, room_id) for person in (GUEST, HOST)] == [
            [("Guten Tag", True, True)],
            [("Guten Tag", False, True)],
        ]

    async def test_call_60_every_waiting_sentence_answers_stopped_and_its_sound_is_gone(
        self, participation, call, voices
    ):
        """CALL-60, CALL-144."""
        host, *_ = call
        room_id = room_of(host)
        await speak(participation, room_id=room_id, render=LONG)
        waiting = [await waiting_to_speak(participation, room_id=room_id, render=LONG) for _ in range(2)]
        playing, *_ = voice_ids(host)

        await participation.stop_speaking(GUEST, room_id)

        assert ([await answer for answer in waiting], voices.get(playing), voice_ids(host)) == (
            [SpeakRefusal.STOPPED] * 2,
            None,
            [playing],
        )

    async def test_call_60_a_sentence_still_rendering_when_the_stop_comes_answers_stopped_and_never_starts(
        self, participation, call
    ):
        """CALL-60, CALL-143."""
        host, *_ = call
        room_id = room_of(host)
        await speak(participation, room_id=room_id, render=LONG)
        entered, release = asyncio.Event(), asyncio.Event()
        rendering_now = asyncio.create_task(
            participation.speak(GUEST, room_id, "Guten Tag", voicing(still_rendering(release, entered)))
        )
        await entered.wait()

        await participation.stop_speaking(GUEST, room_id)
        release.set()

        assert (await rendering_now, len(voice_ids(host))) == (SpeakRefusal.STOPPED, 1)

    async def test_call_60_the_agent_speaks_again_at_its_next_sentence_and_the_cut_one_adds_no_second_line(
        self, participation, call, scheduler
    ):
        """CALL-60, CALL-149."""
        host, *_ = call
        room_id = room_of(host)
        await speak(participation, "Eins", room_id=room_id, render=LONG)
        await participation.stop_speaking(GUEST, room_id)

        again = await speak(participation, "Zwei", room_id=room_id)
        await scheduler.advance(SENTENCE_MS / 1000)

        assert (again, window_texts(participation, GUEST, room_id)) == (
            SpeakStarted.SPOKEN,
            [("Eins", True, True), ("Zwei", True, False)],
        )

    async def test_call_60_with_nothing_playing_it_answers_nothing_playing_and_tells_no_seat(self, participation, call):
        """CALL-60, CALL-147."""
        host, *_ = call
        room_id = room_of(host)

        answer = await participation.stop_speaking(GUEST, room_id)

        assert (answer, stop_frames(host)) == (StopSpeakingRefusal.NOTHING_PLAYING, [])

    async def test_call_60_a_stop_with_only_sentences_still_rendering_answers_dropped_and_drops_them(
        self, participation, call
    ):
        """CALL-60, CALL-146."""
        host, _, mozart, _ = call
        room_id = room_of(host)
        entered, release = asyncio.Event(), asyncio.Event()
        rendering_now = asyncio.create_task(
            participation.speak(GUEST, room_id, "Guten Tag", voicing(still_rendering(release, entered)))
        )
        await entered.wait()

        answer = await participation.stop_speaking(GUEST, room_id)
        release.set()

        assert (answer, await rendering_now, voice_ids(host), stop_frames(host)) == (
            DroppedSpeaking(dropped=True),
            SpeakRefusal.STOPPED,
            [],
            [mozart.agent_id],
        )

    async def test_call_60_with_the_sentence_played_to_its_end_it_answers_nothing_playing(
        self, participation, call, scheduler
    ):
        """CALL-60."""
        host, *_ = call
        room_id = room_of(host)
        await speak(participation, room_id=room_id)
        await scheduler.advance(SENTENCE_MS / 1000)

        assert await participation.stop_speaking(GUEST, room_id) == StopSpeakingRefusal.NOTHING_PLAYING

    async def test_call_60_an_agent_without_a_joined_place_or_with_its_sponsor_away_is_not_active(
        self, participation, call
    ):
        """CALL-60, CALL-136."""
        host, guest, *_ = call
        room_id = room_of(host)
        never_joined = await participation.stop_speaking(person_named("nobody"), room_id)
        await guest.drop()

        paused = await participation.stop_speaking(GUEST, room_id)

        assert (never_joined, paused) == (AgentRefusal.GONE, AgentRefusal.SPONSOR_AWAY)

    async def test_call_60_an_agent_removed_while_its_sentence_plays_leaves_it_cut_in_the_other_windows(
        self, participation, call
    ):
        """CALL-60, CALL-151."""
        host, guest, mozart, _ = call
        room_id = room_of(host)
        await speak(participation, "Guten Tag", room_id=room_id, render=LONG)

        await remove_by_the_host(participation, host, guest, mozart)

        assert window_texts(participation, HOST, room_id) == [("Guten Tag", False, True)]


class TestASentenceThatIsNotSpoken:
    async def test_call_60_a_person_with_no_joined_agent_there_is_refused(self, participation, call):
        """CALL-60."""
        host, *_ = call

        refused = await speak(participation, room_id=room_of(host), who=person_named("stranger"))

        assert refused is AgentRefusal.GONE

    @pytest.mark.parametrize("text", ["", "   ", "\n\t"])
    async def test_call_60_a_sentence_with_no_text_is_refused_not_rendered_and_logs_no_text(
        self, participation, call, text
    ):
        """CALL-60, CALL-134."""
        host, *_ = call
        rendered = []

        with captured("hopin") as logs:
            refused = await speak(participation, text, render=renders_noted(rendered), room_id=room_of(host))

        assert (refused, rendered, host.frames(VOICE), speak_failures(logs)) == (
            AgentRefusal.UNAVAILABLE,
            [],
            [],
            ["no_text"],
        )

    async def test_call_60_a_renderer_with_no_sound_refuses_unavailable_and_nothing_is_shown(self, participation, call):
        """CALL-60."""
        host, *_ = call

        refused = await speak(participation, render=renders_nothing, room_id=room_of(host))

        assert (refused, host.frames(VOICE, LINE)) == (AgentRefusal.UNAVAILABLE, [])

    async def test_call_60_with_no_renderer_it_refuses_unavailable_logs_speaking_off_after_the_place_is_checked(
        self, participation, call
    ):
        """CALL-60, CALL-134."""
        host, *_ = call

        with captured("hopin") as logs:
            unavailable = await participation.speak(GUEST, room_of(host), "Hallo", None)
            gone = await participation.speak(person_named("stranger"), room_of(host), "Hallo", None)

        assert (unavailable, gone, speak_failures(logs)) == (
            AgentRefusal.UNAVAILABLE,
            AgentRefusal.GONE,
            ["speaking_off"],
        )

    async def test_call_60_an_agent_removed_while_its_sentence_renders_is_refused_and_nothing_is_shown(
        self, participation, call, scheduler
    ):
        """CALL-60."""
        host, guest, mozart, _ = call

        async def render_while_removed(sentence, voice):
            await remove_by_the_host(participation, host, guest, mozart)
            return a_sentence(b"sound", SENTENCE_MS)

        refused = await speak(participation, render=render_while_removed, room_id=room_of(host))
        await scheduler.advance(10)

        assert (refused, host.frames(VOICE, LINE)) == (AgentRefusal.GONE, [])


class TestTheBounds:
    async def test_call_60_a_sentence_over_the_queue_is_refused_not_rendered_and_logs_its_outcome(
        self, participation, call, scheduler
    ):
        """CALL-60, CALL-120, CALL-133."""
        room_id = await a_full_queue(participation, room_of(call[0]), scheduler)
        rendered = []

        async def render(sentence, voice):
            rendered.append(sentence)

        with captured("hopin") as logs:
            refused = await speak(participation, render=render, room_id=room_id)

        assert (refused, rendered, speak_failures(logs)) == (
            AgentRefusal.UNAVAILABLE,
            [],
            ["queue_full"],
        )

    async def test_call_60_sentences_rendering_at_once_never_leave_more_than_the_queue_allows_waiting(
        self, participation, nine_waiting
    ):
        """CALL-60, CALL-120."""
        room_id = nine_waiting

        entered = asyncio.Event()

        async def render_held(sentence, voice):
            entered.set()
            await asyncio.Event().wait()

        with captured("hopin") as logs:
            held = asyncio.create_task(participation.speak(GUEST, room_id, "Guten Tag", voicing(render_held)))
            await entered.wait()
            second = await speak(participation, render=LONG, room_id=room_id)
        held.cancel()

        assert (second, speak_failures(logs)) == (AgentRefusal.UNAVAILABLE, ["queue_full"])

    @pytest.mark.parametrize("failing", [renders_nothing, renders_cancelled, renders_broken])
    async def test_call_60_a_sentence_that_fails_to_render_leaves_its_place_in_the_queue_free(
        self, participation, nine_waiting, failing
    ):
        """CALL-60, CALL-135."""
        room_id = nine_waiting
        with contextlib.suppress(Exception, asyncio.CancelledError):
            await speak(participation, render=failing, room_id=room_id)
        rendered = []

        async def render_noting(sentence, voice):
            rendered.append(sentence)
            return await LONG(sentence, voice)

        await waiting_to_speak(participation, render=render_noting, room_id=room_id)

        assert rendered == ["Guten Tag"]
