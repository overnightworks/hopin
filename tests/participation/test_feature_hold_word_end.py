"""A hold over a playing sentence with word marks stops its sound at the sentence's next word end on the server's clock,
tells the seats the ends known, and lets the sentence play to its end when little of its words remains, at
participation's real feature and the agents library's real floor."""

import pytest
from logline.testing import configured

from hopin.participation.vocabulary import HOLD_REPORT_BOUND_SECONDS, HOLD_STOP_BOUND_SECONDS, HoldOutcome
from tests.participation.support.people import room_of
from tests.participation.support.speaking import (
    GUEST,
    HELD,
    StreamedSentence,
    hold_lines,
    rendering,
    seat_reports,
    speak,
    standing,
    talks_over,
    word_marks,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio, pytest.mark.hears]

TEXT = "Hallo liebe Welt heute."
# "Hallo" ends at 5 code points and 400 ms, "liebe" at 11 and 800 ms, "Welt" at 16 and 1200 ms, "heute" at 22 and
# 1600 ms.
WORDS = word_marks((5, 400), (11, 800), (16, 1200), (22, 1600))
ENDS_MS = [400, 800, 1200, 1600]
LONG_SENTENCE_MS = 4000
PLAYING = (None, True)
HELD_NOT_PLAYING = ("1", False)


def marked(*voice_sentences, duration_ms=LONG_SENTENCE_MS):
    return rendering(duration_ms=duration_ms, marks=voice_sentences)


async def talked_over_at(participation, call, scheduler, seconds, render=None):
    """The call's room where the agent played `TEXT` for `seconds` when the guest's voice lasted; no seat reported."""
    host, guest, *_ = call
    room_id = room_of(host)
    await speak(participation, TEXT, room_id=room_id, render=marked(WORDS) if render is None else render)
    await scheduler.advance(seconds)
    await talks_over(participation, room_id, guest.peer_id)
    return room_id


async def heard_to_after(participation, call, room_id, reported_seconds):
    """How far every seat heard the sentence when both seats reported `reported_seconds`."""
    for seat in call[:2]:
        await seat_reports(seat, HoldOutcome.HELD, reported_seconds)
    return participation.read_window(GUEST, room_id).interrupted.place.heard_to


class TestTheServerStopsAtTheNextWordEnd:
    async def test_call_240_241_every_seat_is_told_the_known_ends_and_that_the_sentence_stops(
        self, participation, call, scheduler
    ):
        """CALL-179, CALL-240, CALL-241."""
        host, guest, *_ = call
        await talked_over_at(participation, call, scheduler, 0.5)

        assert [
            (frame["plays_out"], frame["word_ends_ms"]) for seat in (host, guest) for frame in seat.frames(HELD)
        ] == [(False, ENDS_MS)] * 2

    @pytest.mark.parametrize(
        ("played_seconds", "reported_seconds", "heard_to"),
        [
            pytest.param(0.5, 0.8, 11, id="a seat that stopped at the word end"),
            pytest.param(0.5, 0.83, 11, id="a seat that stopped just past the word end"),
            pytest.param(0.5, 60, 11, id="a seat ahead is cut down to the word end"),
            pytest.param(0.5, 0.5, 5, id="a seat behind the word end heard less"),
        ],
    )
    async def test_call_240_208_the_played_time_stands_at_the_next_word_end_after_the_time_played(
        self, participation, call, scheduler, played_seconds, reported_seconds, heard_to
    ):
        """CALL-208, CALL-240."""
        room_id = await talked_over_at(participation, call, scheduler, played_seconds)

        assert await heard_to_after(participation, call, room_id, reported_seconds) == heard_to

    async def test_call_182_240_the_report_bound_counts_from_the_word_end_the_sound_is_due_to_stop(
        self, participation, call, scheduler
    ):
        """CALL-182, CALL-240."""
        room_id = await talked_over_at(participation, call, scheduler, 0.5)
        word_end_seconds = 0.8 - 0.5
        await scheduler.advance(word_end_seconds + HOLD_REPORT_BOUND_SECONDS - 0.1)
        before = standing(participation, room_id)

        await scheduler.advance(0.1)

        assert (before, standing(participation, room_id)) == (PLAYING, HELD_NOT_PLAYING)

    async def test_call_240_the_played_time_of_the_hold_line_is_the_word_end(
        self, participation, call, scheduler, capsys
    ):
        """CALL-240."""
        with configured("hopin"):
            room_id = await talked_over_at(participation, call, scheduler, 0.5)

            await participation.stop_speaking(GUEST, room_id)

        assert [line["played_ms"] for line in hold_lines(capsys)] == [800]


class TestASentenceWithLittleOfItsWordsLeftPlaysToItsEnd:
    @pytest.mark.parametrize(
        ("render", "played_seconds"),
        [
            pytest.param(
                marked(WORDS),
                1.6 - HOLD_STOP_BOUND_SECONDS + 0.1,
                id="less than the bound to the last word while the finished stream has more",
            ),
            pytest.param(
                marked(word_marks((5, 400), (11, 800), (16, 3000))),
                1.0,
                id="the next end is the last word's end with more than the bound left",
            ),
            pytest.param(
                marked(WORDS, word_marks(), duration_ms=1500),
                0.6,
                id="an unmarked voice sentence keeps the finished stream's remainder",
            ),
        ],
    )
    async def test_call_226_240_the_sentence_plays_out_and_every_seat_is_told_no_ends(
        self, participation, call, scheduler, render, played_seconds
    ):
        """CALL-226, CALL-240, CALL-241."""
        host, guest, *_ = call
        await talked_over_at(participation, call, scheduler, played_seconds, render)

        assert [
            (frame["plays_out"], frame["word_ends_ms"]) for seat in (host, guest) for frame in seat.frames(HELD)
        ] == [(True, [])] * 2

    async def test_call_226_a_finished_stream_with_an_unmarked_voice_sentence_stops_at_a_known_end(
        self, participation, call, scheduler
    ):
        """CALL-226, CALL-240."""
        host, *_ = call
        room_id = await talked_over_at(participation, call, scheduler, 0.5, marked(WORDS, word_marks()))

        assert (
            [(frame["plays_out"], frame["word_ends_ms"]) for frame in host.frames(HELD)],
            await heard_to_after(participation, call, room_id, 60),
        ) == ([(False, ENDS_MS)], 11)


class TestWhatTheMarksGiveWhileTheStreamIsUnfinishedOrUnmarked:
    async def test_call_240_243_a_stream_that_has_not_finished_stops_at_the_next_end_its_marks_name(
        self, participation, call, scheduler
    ):
        """CALL-240, CALL-243."""
        host, guest, *_ = call
        room_id = room_of(host)
        streamed = StreamedSentence()
        await participation.speak(GUEST, room_id, TEXT, streamed.render)
        await streamed.marked(WORDS)
        await scheduler.advance(0.5)
        await talks_over(participation, room_id, guest.peer_id)

        assert (
            [(frame["plays_out"], frame["word_ends_ms"]) for frame in host.frames(HELD)],
            await heard_to_after(participation, call, room_id, 60),
        ) == ([(False, ENDS_MS)], 11)

    @pytest.mark.parametrize(
        "render",
        [
            pytest.param(rendering(duration_ms=LONG_SENTENCE_MS), id="a voice without marks"),
            pytest.param(marked(word_marks(), duration_ms=LONG_SENTENCE_MS), id="marks speech could not prove"),
        ],
    )
    async def test_call_240_243_a_sentence_without_marked_ends_stops_at_once_and_tells_no_ends(
        self, participation, call, scheduler, render
    ):
        """CALL-240, CALL-243."""
        host, *_ = call
        room_id = await talked_over_at(participation, call, scheduler, 0.5, render)

        assert (
            [(frame["plays_out"], frame["word_ends_ms"]) for frame in host.frames(HELD)],
            participation.read_window(GUEST, room_id).interrupted,
            standing(participation, room_id),
        ) == ([(False, [])], None, PLAYING)

    async def test_call_240_a_sentence_past_its_last_marked_end_stops_at_once_and_counts_the_bound_from_the_hold(
        self, participation, call, scheduler, capsys
    ):
        """CALL-182, CALL-240, CALL-243."""
        host, guest, *_ = call
        room_id = room_of(host)
        streamed = StreamedSentence()
        await participation.speak(GUEST, room_id, TEXT, streamed.render)
        await streamed.marked(WORDS)
        await scheduler.advance(1.7)
        with configured("hopin"):
            await talks_over(participation, room_id, guest.peer_id)
            await scheduler.advance(HOLD_REPORT_BOUND_SECONDS)
            held = standing(participation, room_id)

            await participation.stop_speaking(GUEST, room_id)

        assert (held, [line["played_ms"] for line in hold_lines(capsys)]) == (HELD_NOT_PLAYING, [1700])
