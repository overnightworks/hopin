"""A hold that arises over a sentence with less than the stop bound left lets it play to its end: the agent is
Stopping until that sentence has ended and the seats stopped, then Held between sentences, at participation's real
feature and the agents library's floor."""

import asyncio

import pytest
from agents.member import DroppedSpeaking, HoldPlace, HoldPoint
from logline.testing import configured

from hopin.participation.vocabulary import (
    HOLD_REPORT_BOUND_SECONDS,
    HOLD_STOP_BOUND_SECONDS,
    HoldEnd,
)
from hopin.participation.voice import PLAYED_VOICE_KEPT_SECONDS
from tests.participation.support.people import person_named, room_of
from tests.participation.support.speaking import (
    HELD,
    LEFT_AT_THE_HOLD_SECONDS,
    PLAYED_BEFORE_THE_HOLD_SECONDS,
    SENTENCE_MS,
    SENTENCE_SECONDS,
    VOICE,
    StreamedSentence,
    announced_since,
    continues_after_the_talk_over,
    hold_lines,
    holds,
    seats_stop,
    sounds,
    speak,
    standing,
    stops,
    talked_over_in_the_last_second,
    talks_over,
    voice_ids,
    voicing,
    waiting_to_speak,
    window_texts,
)
from tests.support.stores import sound_of

pytestmark = [pytest.mark.integration, pytest.mark.asyncio, pytest.mark.hears]

GUEST = person_named("guest")
PLAYING = (None, True)
HELD_NOT_PLAYING = ("1", False)
BETWEEN_SENTENCES = HoldPlace(at=HoldPoint.BETWEEN_SENTENCES)
WHOLE_LINE = [("Guten Tag", True, False)]
CUT_LINE = [("Guten Tag", True, True)]


class TestASentenceWithLittleLeftPlaysToItsEnd:
    async def test_call_226_every_seat_is_told_the_hold_with_plays_out_and_no_next_voice(
        self, participation, hops, call, scheduler
    ):
        """CALL-226, CALL-179."""
        host, guest, *_ = call
        room_id = room_of(host)
        await speak(participation, room_id=room_id)
        await waiting_to_speak(participation, "Zwei", room_id=room_id)
        await scheduler.advance(PLAYED_BEFORE_THE_HOLD_SECONDS)

        await talks_over(participation, hops, room_id, guest.peer_id)
        await scheduler.advance(LEFT_AT_THE_HOLD_SECONDS)

        assert [([frame["plays_out"] for frame in seat.frames(HELD)], sounds(seat)) for seat in (host, guest)] == [
            ([True], [VOICE.value, HELD.value])
        ] * 2

    async def test_call_98_226_227_the_window_shows_no_hold_and_playing_until_the_end_and_the_seats_then_places_it(
        self, participation, hops, call, scheduler
    ):
        """CALL-98, CALL-108, CALL-177, CALL-226, CALL-227, CALL-230."""
        host, guest, *_ = call
        room_id = await talked_over_in_the_last_second(participation, hops, call, scheduler)
        await seats_stop(host, guest)
        before_the_end = (standing(participation, room_id), window_texts(participation, GUEST, room_id))

        await scheduler.advance(LEFT_AT_THE_HOLD_SECONDS)

        window = participation.read_window(GUEST, room_id)
        assert (before_the_end, standing(participation, room_id), window.interrupted.place) == (
            (PLAYING, []),
            HELD_NOT_PLAYING,
            BETWEEN_SENTENCES,
        )
        assert window_texts(participation, GUEST, room_id) == WHOLE_LINE

    async def test_call_98_226_the_agent_stays_playing_after_the_end_until_the_report_bound_from_the_end_passed(
        self, participation, hops, call, scheduler
    ):
        """CALL-98, CALL-182, CALL-226."""
        host, *_ = call
        room_id = await talked_over_in_the_last_second(participation, hops, call, scheduler)
        await seats_stop(host)
        await scheduler.advance(LEFT_AT_THE_HOLD_SECONDS)
        just_before = HOLD_REPORT_BOUND_SECONDS - 0.1

        await scheduler.advance(just_before)
        before = (standing(participation, room_id), window_texts(participation, GUEST, room_id))
        await scheduler.advance(HOLD_REPORT_BOUND_SECONDS - just_before)

        assert (before, standing(participation, room_id)) == (
            (PLAYING, []),
            HELD_NOT_PLAYING,
        )

    async def test_call_227_a_sentence_that_waited_behind_the_played_out_one_does_not_make_its_line_continue(
        self, participation, hops, call, scheduler
    ):
        """CALL-227."""
        host, guest, *_ = call
        room_id = room_of(host)
        await speak(participation, room_id=room_id)
        await waiting_to_speak(participation, "Zwei", room_id=room_id)
        await scheduler.advance(PLAYED_BEFORE_THE_HOLD_SECONDS)
        await talks_over(participation, hops, room_id, guest.peer_id, seats=(host, guest))

        await scheduler.advance(LEFT_AT_THE_HOLD_SECONDS)

        [line] = participation.read_window(GUEST, room_id).lines
        assert (line.text, line.cut, line.continues, standing(participation, room_id)) == (
            "Guten Tag",
            False,
            False,
            HELD_NOT_PLAYING,
        )

    async def test_call_131_the_sentence_let_play_to_its_end_stays_fetchable_for_a_moment(
        self, participation, hops, call, scheduler, voices
    ):
        """CALL-131, CALL-226."""
        host, guest, *_ = call
        room_id = room_of(host)
        await speak(participation, room_id=room_id)
        [voice_id] = voice_ids(host)
        await scheduler.advance(PLAYED_BEFORE_THE_HOLD_SECONDS)
        await talks_over(participation, hops, room_id, guest.peer_id)

        await scheduler.advance(LEFT_AT_THE_HOLD_SECONDS)
        at_its_end = await sound_of(voices.get(voice_id))
        await scheduler.advance(PLAYED_VOICE_KEPT_SECONDS)

        assert (at_its_end, voices.get(voice_id)) == (b"sound", None)

    async def test_call_226_a_sentence_waiting_behind_a_let_finish_one_never_starts(
        self, participation, hops, call, scheduler
    ):
        """CALL-226."""
        host, *_ = call
        room_id = await talked_over_in_the_last_second(participation, hops, call, scheduler)
        await waiting_to_speak(participation, "Zwei", room_id=room_id)

        await scheduler.advance(SENTENCE_SECONDS)

        assert len(host.frames(VOICE)) == 1

    @pytest.mark.parametrize(
        "played_seconds",
        [
            pytest.param(SENTENCE_SECONDS - HOLD_STOP_BOUND_SECONDS - 0.25, id="more than the bound left"),
            pytest.param(SENTENCE_SECONDS - HOLD_STOP_BOUND_SECONDS, id="exactly the bound left"),
        ],
    )
    async def test_call_226_a_sentence_with_the_bound_or_more_left_stops_at_once_and_tells_no_play_out(
        self, participation, hops, call, scheduler, played_seconds
    ):
        """CALL-226."""
        host, guest, *_ = call
        room_id = room_of(host)
        await speak(participation, room_id=room_id)
        await scheduler.advance(played_seconds)

        await talks_over(participation, hops, room_id, guest.peer_id, seats=(host, guest))
        await scheduler.advance(SENTENCE_SECONDS)

        window = participation.read_window(GUEST, room_id)
        assert (
            [frame["plays_out"] for frame in host.frames(HELD)],
            standing(participation, room_id),
            window.interrupted.place.at,
        ) == ([False], HELD_NOT_PLAYING, HoldPoint.IN_SENTENCE)

    async def test_call_226_a_sentence_whose_stream_is_unfinished_stops_at_once_and_a_late_finish_changes_nothing(
        self, participation, hops, call, scheduler
    ):
        """CALL-226."""
        host, guest, *_ = call
        room_id = room_of(host)
        streamed = StreamedSentence()
        await participation.speak(GUEST, room_id, "Guten Tag", voicing(streamed.render))
        await scheduler.advance(PLAYED_BEFORE_THE_HOLD_SECONDS)
        await talks_over(participation, hops, room_id, guest.peer_id)

        await streamed.ends_after(SENTENCE_MS)
        await scheduler.advance(LEFT_AT_THE_HOLD_SECONDS)
        await seats_stop(host, guest)

        assert (
            [frame["plays_out"] for frame in host.frames(HELD)],
            participation.read_window(GUEST, room_id).interrupted.place.at,
        ) == ([False], HoldPoint.IN_SENTENCE)

    async def test_call_226_227_a_stream_that_finishes_in_the_loop_turn_of_the_hold_still_plays_to_its_end(
        self, participation, hops, call, scheduler
    ):
        """CALL-226, CALL-227."""
        host, guest, *_ = call
        room_id = room_of(host)
        streamed = StreamedSentence()
        await participation.speak(GUEST, room_id, "Guten Tag", voicing(streamed.render))
        await scheduler.advance(PLAYED_BEFORE_THE_HOLD_SECONDS)
        participation.person_started(await hops.of(guest.peer_id))
        hold = []

        await streamed.ends_after(
            SENTENCE_MS,
            then=lambda: hold.append(
                asyncio.create_task(participation.voice_lasted(room_id, guest.peer_id), eager_start=True)
            ),
        )
        await hold[0]
        await seats_stop(host, guest)
        before_the_end = standing(participation, room_id)
        await scheduler.advance(LEFT_AT_THE_HOLD_SECONDS)

        window = participation.read_window(GUEST, room_id)
        assert (
            [frame["plays_out"] for frame in host.frames(HELD)],
            before_the_end,
            standing(participation, room_id),
            window.interrupted.place,
            window_texts(participation, GUEST, room_id),
        ) == ([True], PLAYING, HELD_NOT_PLAYING, BETWEEN_SENTENCES, WHOLE_LINE)

    async def test_call_182_226_a_hold_placed_after_the_end_has_no_played_ms_in_its_line(
        self, participation, hops, call, scheduler, capsys
    ):
        """CALL-212, CALL-226."""
        host, guest, *_ = call
        with configured("hopin"):
            room_id = await talked_over_in_the_last_second(participation, hops, call, scheduler)
            await scheduler.advance(LEFT_AT_THE_HOLD_SECONDS)
            await seats_stop(host, guest)

            await continues_after_the_talk_over(participation, hops, room_id, guest.peer_id)

        [line] = hold_lines(capsys)
        assert ("played_ms" in line, line["reason"]) == (False, HoldEnd.CONTINUED.value)


class TestReportsAndSeatsOfAHoldThatPlaysOut:
    async def test_call_230_reports_before_the_end_wait_for_it(self, participation, hops, call, scheduler):
        """CALL-179, CALL-230."""
        host, guest, *_ = call
        room_id = await talked_over_in_the_last_second(participation, hops, call, scheduler)

        await seats_stop(host, guest)

        assert standing(participation, room_id) == PLAYING

    async def test_call_230_a_seat_that_joins_is_told_plays_out(self, participation, hops, call, scheduler, link):
        """CALL-179, CALL-230."""
        room_id = await talked_over_in_the_last_second(participation, hops, call, scheduler)

        late = await link.join("late", room_id)

        assert [frame["plays_out"] for frame in late.frames(HELD)] == [True]

    async def test_call_226_a_stop_and_a_new_hold_within_the_bound_wait_for_the_new_holds_own_end(
        self, participation, hops, call, scheduler
    ):
        """CALL-226."""
        host, guest, *_ = call
        room_id = await talked_over_in_the_last_second(participation, hops, call, scheduler)
        await participation.stop_speaking(GUEST, room_id)
        participation.speech.turn_ended(await hops.of(guest.peer_id))
        await speak(participation, "Zwei", room_id=room_id)
        await scheduler.advance(PLAYED_BEFORE_THE_HOLD_SECONDS)
        await talks_over(participation, hops, room_id, guest.peer_id)

        await scheduler.advance(LEFT_AT_THE_HOLD_SECONDS)
        await seats_stop(host, guest)

        assert (standing(participation, room_id), len(holds(host))) == (("2", False), 2)


class TestAnEndOfTheAgentWhileItsSentencePlaysOut:
    async def test_call_190_a_stop_before_the_end_cuts_the_sentence_and_answers_its_text(
        self, participation, hops, call, scheduler
    ):
        """CALL-190."""
        host, guest, mozart, _ = call
        room_id = await talked_over_in_the_last_second(participation, hops, call, scheduler)

        answered = await participation.stop_speaking(GUEST, room_id)
        await scheduler.advance(2 * SENTENCE_SECONDS)

        assert (
            answered,
            standing(participation, room_id),
            window_texts(participation, GUEST, room_id),
            [stops(seat) for seat in (host, guest)],
        ) == ("Guten Tag", (None, False), CUT_LINE, [[mozart.agent_id]] * 2)

    async def test_call_228_a_stop_after_the_end_answers_dropped_enters_the_whole_line_and_places_no_hold(
        self, participation, hops, call, scheduler, capsys
    ):
        """CALL-190, CALL-212, CALL-228."""
        host, guest, mozart, _ = call
        with configured("hopin"):
            room_id = await talked_over_in_the_last_second(participation, hops, call, scheduler)
            await scheduler.advance(LEFT_AT_THE_HOLD_SECONDS)

            answered = await participation.stop_speaking(GUEST, room_id)
            await seats_stop(host, guest)
            await scheduler.advance(2 * HOLD_REPORT_BOUND_SECONDS)

        [line] = hold_lines(capsys)
        assert (
            answered,
            standing(participation, room_id),
            window_texts(participation, GUEST, room_id),
            [stops(seat) for seat in (host, guest)],
            (line["reason"], line["played_ms"]),
        ) == (
            DroppedSpeaking(dropped=True),
            (None, False),
            WHOLE_LINE,
            [[mozart.agent_id]] * 2,
            (HoldEnd.STOPPED.value, SENTENCE_MS),
        )

    async def test_call_151_a_pause_before_the_sentences_end_cuts_it(self, participation, hops, call, scheduler):
        """CALL-151."""
        _, guest, *_ = call
        room_id = await talked_over_in_the_last_second(participation, hops, call, scheduler)

        known = asyncio.all_tasks()

        await guest.drop()
        await announced_since(known)

        assert window_texts(participation, GUEST, room_id) == CUT_LINE

    async def test_call_229_a_pause_after_the_sentences_end_enters_it_whole_places_no_hold_and_ends_the_hold_line(
        self, participation, hops, call, scheduler, capsys
    ):
        """CALL-212, CALL-229."""
        host, guest, *_ = call
        with configured("hopin"):
            room_id = await talked_over_in_the_last_second(participation, hops, call, scheduler)
            await scheduler.advance(LEFT_AT_THE_HOLD_SECONDS)
            known = asyncio.all_tasks()

            await guest.drop()
            await announced_since(known)
            await seats_stop(host)
            await scheduler.advance(2 * HOLD_REPORT_BOUND_SECONDS)

        [line] = hold_lines(capsys)
        assert (
            participation.read_window(GUEST, room_id).interrupted,
            window_texts(participation, GUEST, room_id),
            (line["reason"], line["played_ms"]),
        ) == (None, WHOLE_LINE, (HoldEnd.ENDED.value, SENTENCE_MS))
