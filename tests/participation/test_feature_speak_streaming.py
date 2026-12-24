"""An agent's sentence that plays through the browser's stream while the speech service still renders it."""

import asyncio
from dataclasses import dataclass

import pytest
import pytest_asyncio
from logline.testing import captured

from hopin.participation.vocabulary import AgentRefusal, SpeakStarted
from tests.participation.support.people import person_named, room_of
from tests.participation.support.speaking import (
    LONG_MS,
    SENTENCE_MS,
    StreamedSentence,
    announced_since,
    answers_so_far,
    renders_failing,
    speak,
    voice_ids,
    waiting_to_speak,
    window_texts,
)
from tests.support.signaling_fakes import SeatReadGate
from tests.support.speech_origin import failures_in

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

HOST = person_named("host")
GUEST = person_named("guest")


async def first_chunk_of(voices, voice_id):
    return await anext(voices.get(voice_id).read())


@dataclass
class Streaming:
    """The guest's agent playing "Eins", a sentence whose stream the test hands out, in the host's call."""

    room_id: str
    streamed: StreamedSentence
    answer: object


@pytest.fixture
def room_id(call):
    host, *_ = call
    return room_of(host)


@pytest_asyncio.fixture
async def streaming(participation, room_id):
    streamed = StreamedSentence()
    answer = await speak(participation, "Eins", room_id=room_id, render=streamed.render)
    return Streaming(room_id, streamed, answer)


@pytest_asyncio.fixture
async def behind(participation, streaming):
    """The task of the agent's sentence "Zwei", which waits in its queue behind the streamed one."""
    return await waiting_to_speak(participation, "Zwei", room_id=streaming.room_id)


class TestASentenceThatPlaysWhileItRenders:
    async def test_call_60_the_speaker_is_answered_and_every_seat_is_told_the_voice_at_the_first_chunk(
        self, call, streaming, voices
    ):
        """CALL-60, CALL-115, CALL-116."""
        host, guest, *_ = call

        assert (streaming.answer, [len(voice_ids(seat)) for seat in (host, guest)]) == (SpeakStarted.SPOKEN, [1, 1])
        assert await first_chunk_of(voices, voice_ids(host)[0]) == b"first"

    async def test_call_60_a_sentence_ends_when_its_length_has_run_out_since_its_first_chunk_whenever_it_was_told(
        self, streaming, behind, scheduler
    ):
        """CALL-60, CALL-118."""
        await scheduler.advance(1)
        await streaming.streamed.ends_after(1500)
        done = [await answers_so_far(scheduler, 0.499, behind), await answers_so_far(scheduler, 0.001, behind)]

        assert (done, behind.result()) == ([[False], [True]], SpeakStarted.SPOKEN)

    async def test_call_60_the_next_sentence_is_told_only_after_the_one_that_still_renders_has_ended(
        self, call, streaming, behind, scheduler
    ):
        """CALL-60, CALL-121."""
        host, *_ = call

        await scheduler.advance(LONG_MS / 1000)

        assert len(voice_ids(host)) == 1

    async def test_call_61_a_stream_that_breaks_off_after_the_first_chunk_cuts_the_sentence_and_the_queue_goes_on(
        self, participation, call, streaming, behind
    ):
        """CALL-61, CALL-462."""
        host, *_ = call
        known = asyncio.all_tasks()

        await streaming.streamed.breaks_off()
        answer = await behind
        await announced_since(known)

        assert (
            answer,
            [window_texts(participation, person, streaming.room_id) for person in (GUEST, HOST)],
            len(voice_ids(host)),
        ) == (SpeakStarted.SPOKEN, [[("Eins", True, True)], [("Eins", False, True)]], 2)

    async def test_call_61_a_stream_that_crashes_cuts_the_sentence_logs_only_a_closed_code_and_the_queue_goes_on(
        self, participation, streaming, behind
    ):
        """CALL-61."""
        with captured("hopin") as logs:
            await streaming.streamed.crashes()
            answer = await behind

        assert (
            answer,
            window_texts(participation, GUEST, streaming.room_id)[0],
            failures_in(logs, "voice_stream.failed"),
        ) == (
            SpeakStarted.SPOKEN,
            ("Eins", True, True),
            [{"reason": "cut"}],
        )
        assert "exception" not in [key for log in logs.all() for key in log]

    @pytest.mark.parametrize(
        ("arrive", "gate_opens_first"),
        [
            pytest.param(lambda streamed: streamed.ends_after(SENTENCE_MS), True, id="before_the_end_is_set"),
            pytest.param(lambda streamed: streamed.breaks_off(), False, id="before_the_cut_is_shown"),
        ],
    )
    async def test_call_60_a_stop_in_the_turns_after_a_stream_ended_cuts_the_sentence_once_and_sets_no_timer(
        self, participation, call, streaming, scheduler, call_store, monkeypatch, arrive, gate_opens_first
    ):
        """CALL-60."""
        _, guest, *_ = call
        known = asyncio.all_tasks()
        timers_before = len(scheduler.pending_timers())
        gate = SeatReadGate(call_store, monkeypatch, guest.peer_id, parks=1)
        stop = asyncio.create_task(participation.stop_speaking(GUEST, streaming.room_id))
        await gate.until_held(1)

        # The answer the stop waits for takes the same number of turns to reach it whenever the gate opens, so the order
        # of the two decides whether the stop resumes ahead of the callbacks the arrival makes due or behind them.
        with captured("hopin") as logs:
            if gate_opens_first:
                gate.open()
            arrival = asyncio.create_task(arrive(streaming.streamed))
            if not gate_opens_first:
                gate.open()
            await asyncio.gather(stop, arrival)
            await announced_since(known)

        assert (
            window_texts(participation, GUEST, streaming.room_id),
            len(scheduler.pending_timers()) - timers_before,
            [log["event"] for log in logs.all() if log["level"] == "error"],
        ) == ([("Eins", True, True)], 0, [])

    async def test_call_60_an_end_of_the_agent_in_the_turn_after_a_stream_ended_sets_no_timer(
        self, participation, streaming, scheduler, room_id
    ):
        """CALL-60."""
        known = asyncio.all_tasks()
        timers_before = len(scheduler.pending_timers())
        leaves = []

        def leave():
            leaves.append(asyncio.create_task(participation.leave(GUEST, room_id), eager_start=True))

        await streaming.streamed.ends_after(SENTENCE_MS, then=leave)
        await asyncio.gather(*leaves)
        await announced_since(known)

        assert (len(leaves), len(scheduler.pending_timers()) - timers_before) == (1, 0)

    async def test_call_60_an_end_of_the_agent_answers_a_written_sentence_waiting_behind_its_sound_as_gone(
        self, participation, room_id
    ):
        """CALL-60, CALL-153."""
        await speak(participation, room_id=room_id)
        written = await waiting_to_speak(participation, "Zwei", render=renders_failing, room_id=room_id)

        await participation.leave(GUEST, room_id)

        assert await written == AgentRefusal.GONE

    async def test_call_61_a_sentence_whose_stream_broke_off_while_it_waited_is_cut_at_its_turn(
        self, participation, room_id, scheduler
    ):
        """CALL-61, CALL-462."""
        streamed = StreamedSentence()
        await speak(participation, "Eins", room_id=room_id)
        waiting = await waiting_to_speak(participation, "Zwei", room_id=room_id, render=streamed.render)
        await streamed.breaks_off()
        known = asyncio.all_tasks()

        await scheduler.advance(SENTENCE_MS / 1000)
        answer = await waiting
        await announced_since(known)

        assert (answer, window_texts(participation, GUEST, room_id)) == (
            SpeakStarted.SPOKEN,
            [("Eins", True, False), ("Zwei", True, True)],
        )

    async def test_call_60_a_stop_ends_the_rendering_of_the_cut_sentence(self, participation, streaming):
        """CALL-60, CALL-129."""
        await participation.stop_speaking(GUEST, streaming.room_id)
        await streaming.streamed.until_closed()

        assert streaming.streamed.closed

    async def test_call_60_an_end_of_the_agent_ends_the_rendering_of_its_sentences(
        self, participation, streaming, room_id
    ):
        """CALL-60, CALL-152."""
        waiting = StreamedSentence()
        await waiting_to_speak(participation, room_id=room_id, render=waiting.render)

        await participation.leave(GUEST, room_id)
        await asyncio.gather(streaming.streamed.until_closed(), waiting.until_closed())

        assert (streaming.streamed.closed, waiting.closed) == (True, True)
