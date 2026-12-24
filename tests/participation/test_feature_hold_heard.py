"""A hold over a playing sentence states how far every seat heard it, read from the sentence's word marks and the
smallest time a seat that played it reported; the lines, the stop's answer and the continue follow that place, at
participation's real feature and the agents library's real floor."""

import pytest
from agents.member import DroppedSpeaking, HoldPoint

from hopin.participation.vocabulary import HOLD_REPORT_BOUND_SECONDS, HoldOutcome, VoiceFailure
from tests.participation.support.people import room_of
from tests.participation.support.speaking import (
    CONTINUED,
    GUEST,
    HELD,
    LONG_SENTENCE_MS,
    SENTENCE_MS,
    STOP,
    VOICE,
    StreamedSentence,
    continues_after_the_talk_over,
    hold_id,
    marked,
    rendering,
    seat_reports,
    sounds,
    speak,
    talked_over_at,
    talks_over,
    voice_ids,
    voicing,
    window_texts,
    word_marks,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio, pytest.mark.hears]

TEXT = "Hallo liebe Welt."
HEARD_WORDS = "Hallo liebe"
# "Hallo" ends at 5 code points and 400 ms, "liebe" at 11 and 800 ms, "Welt" at 16 and 2000 ms.
WORDS = word_marks((5, 400), (11, 800), (16, 2000))
PLAYED_SECONDS = 0.5
# The server stops the sound at the next word end after the time played: the end of "liebe".
STOPPED_AT_SECONDS = 0.8
# The seats' report bound counts from there.
REPORT_BOUND_SECONDS = STOPPED_AT_SECONDS - PLAYED_SECONDS + HOLD_REPORT_BOUND_SECONDS
HELD_AT = (HoldOutcome.HELD, STOPPED_AT_SECONDS)
OVERTAKEN = (HoldOutcome.OVERTAKEN, None)


async def held_over(participation, hops, call, scheduler, reports, render=None, text=TEXT):
    """The call's room where the agent played `text` for a second when the guest started speaking, and the host and the
    guest then reported what `reports` give: an outcome and the seconds their player had played."""
    room_id = await talked_over_at(
        participation, hops, call, scheduler, PLAYED_SECONDS, text, marked(WORDS) if render is None else render
    )
    for seat, (outcome, seconds) in zip(call[:2], reports, strict=True):
        await seat_reports(seat, outcome, seconds)
    return room_id


def place_of(participation, room_id):
    return participation.read_window(GUEST, room_id).interrupted.place


class TestThePlaceStatesHowFarEverySeatHeard:
    @pytest.mark.parametrize(
        ("reports", "heard_to"),
        [
            pytest.param([HELD_AT, (HoldOutcome.HELD, 0.9)], 11, id="the smallest time of the seats"),
            pytest.param([HELD_AT, (HoldOutcome.HELD, 0.7)], 5, id="a seat that heard less than a word further"),
            pytest.param([HELD_AT, (HoldOutcome.HELD_AFTER_END, 0.5)], 5, id="a seat whose sound ended counts"),
            pytest.param([HELD_AT, (HoldOutcome.HELD, 0.3)], 0, id="a seat that heard no whole word"),
            pytest.param([HELD_AT, OVERTAKEN], 11, id="a seat that played none does not count"),
            pytest.param([(HoldOutcome.HELD, 60), (HoldOutcome.HELD, 60)], 11, id="a time above the server's clock"),
        ],
    )
    async def test_call_176_234_235_the_place_states_the_end_of_the_last_word_by_the_smallest_counted_time(
        self, participation, hops, call, scheduler, reports, heard_to
    ):
        """CALL-176, CALL-234, CALL-235."""
        room_id = await held_over(participation, hops, call, scheduler, reports)

        place = place_of(participation, room_id)

        assert (place.at, place.sentence, place.heard_to) == (HoldPoint.IN_SENTENCE, TEXT, heard_to)

    @pytest.mark.parametrize(
        "render",
        [
            pytest.param(None, id="with valid marks"),
            pytest.param(rendering(duration_ms=LONG_SENTENCE_MS), id="without marks"),
            pytest.param(marked(word_marks((99, 400))), id="with marks that fail the check"),
        ],
    )
    async def test_call_235_when_every_seat_played_none_of_the_sentence_heard_to_is_0_whatever_the_marks(
        self, participation, hops, call, scheduler, render
    ):
        """CALL-235."""
        room_id = await held_over(participation, hops, call, scheduler, [OVERTAKEN, OVERTAKEN], render)

        assert place_of(participation, room_id).heard_to == 0

    @pytest.mark.parametrize(
        "render",
        [
            pytest.param(rendering(duration_ms=LONG_SENTENCE_MS), id="no word marks"),
            pytest.param(marked(word_marks((99, 400))), id="marks whose end lies outside the text"),
            pytest.param(marked(word_marks((11, 800), (5, 1200))), id="marks whose ends fall in code points"),
            pytest.param(marked(word_marks((5, 800), (11, 400))), id="marks whose ends fall in time"),
            pytest.param(marked(word_marks()), id="a voice sentence whose words speech could not prove"),
        ],
    )
    async def test_call_236_heard_to_is_absent_without_marks_that_read_and_the_hold_is_placed_all_the_same(
        self, participation, hops, call, scheduler, render
    ):
        """CALL-236."""
        room_id = await held_over(participation, hops, call, scheduler, [HELD_AT, HELD_AT], render)

        place = place_of(participation, room_id)

        assert (place.at, place.heard_to, hold_id(participation.read_window(GUEST, room_id))) == (
            HoldPoint.IN_SENTENCE,
            None,
            "1",
        )

    async def test_call_236_heard_to_is_absent_when_the_marks_stop_before_the_played_time(
        self, participation, hops, call, scheduler
    ):
        """CALL-236."""
        host, guest, *_ = call
        room_id = room_of(host)
        streamed = StreamedSentence()
        await participation.speak(GUEST, room_id, TEXT, voicing(streamed.render))
        await streamed.marked(word_marks((5, 400)))
        await scheduler.advance(PLAYED_SECONDS)
        await talks_over(participation, hops, room_id, guest.peer_id)

        await seat_reports(host, HoldOutcome.HELD, STOPPED_AT_SECONDS)
        await seat_reports(guest, HoldOutcome.HELD, STOPPED_AT_SECONDS)

        assert place_of(participation, room_id).heard_to is None

    async def test_heard_to_is_absent_when_a_seat_reports_the_sound_of_another_voice(
        self, participation, hops, call, scheduler
    ):
        """A held report that names another voice than the sentence's gives no heard_to."""
        host, guest, *_ = call
        room_id = room_of(host)
        await speak(participation, TEXT, room_id=room_id, render=marked(WORDS))
        await scheduler.advance(PLAYED_SECONDS)
        await talks_over(participation, hops, room_id, guest.peer_id)
        await seat_reports(host, HoldOutcome.HELD, STOPPED_AT_SECONDS)

        held = guest.frames(HELD)[-1]
        await guest.say(
            {
                "type": "agent_hold_played",
                "agent_id": held["agent_id"],
                "hold_id": held["hold_id"],
                "outcome": HoldOutcome.HELD.value,
                "voice_id": "another",
                "played_seconds": STOPPED_AT_SECONDS,
            }
        )

        assert place_of(participation, room_id).heard_to is None

    @pytest.mark.parametrize(
        "reports",
        [
            pytest.param([OVERTAKEN, None], id="a seat that played none and a seat that never reported"),
            pytest.param([HELD_AT, None], id="a seat that never reported"),
        ],
    )
    async def test_call_236_the_report_bound_places_the_hold_with_no_heard_to(
        self, participation, hops, call, scheduler, reports
    ):
        """CALL-236."""
        host, guest, *_ = call
        room_id = room_of(host)
        await speak(participation, TEXT, room_id=room_id, render=marked(WORDS))
        await scheduler.advance(PLAYED_SECONDS)
        await talks_over(participation, hops, room_id, guest.peer_id)
        outcome, seconds = reports[0]
        await seat_reports(host, outcome, seconds)

        await scheduler.advance(REPORT_BOUND_SECONDS)

        assert (place_of(participation, room_id).heard_to, window_texts(participation, GUEST, room_id)) == (None, [])

    async def test_call_236_a_report_after_the_placement_leaves_the_place(self, participation, hops, call, scheduler):
        """CALL-236."""
        host, guest, *_ = call
        room_id = room_of(host)
        await speak(participation, TEXT, room_id=room_id, render=marked(WORDS))
        await scheduler.advance(PLAYED_SECONDS)
        await talks_over(participation, hops, room_id, guest.peer_id)
        await seat_reports(host, HoldOutcome.HELD, STOPPED_AT_SECONDS)
        await scheduler.advance(REPORT_BOUND_SECONDS)

        await seat_reports(guest, HoldOutcome.HELD, 0.3)

        assert place_of(participation, room_id).heard_to is None


async def hold_stopped_at(participation, hops, call, scheduler, heard_word):
    """A hold over the marked sentence that every seat heard to its second word (`True`) or to no word (`False`)."""
    seconds = STOPPED_AT_SECONDS if heard_word else 0.3
    return await held_over(participation, hops, call, scheduler, [(HoldOutcome.HELD, seconds)] * 2)


HEARD_OR_NOT = pytest.mark.parametrize(
    ("heard_word", "line"),
    [pytest.param(True, [(HEARD_WORDS, True, True)], id="a part heard"), pytest.param(False, [], id="no word heard")],
)


class TestEveryEndOfAHeldSentenceEntersTheHeardPart:
    @pytest.mark.parametrize(
        ("heard_word", "answer", "line"),
        [
            pytest.param(True, HEARD_WORDS, [(HEARD_WORDS, True, True)], id="a part heard"),
            pytest.param(False, DroppedSpeaking(dropped=True), [], id="no word heard"),
        ],
    )
    @pytest.mark.parametrize("interrupted", ["1", None], ids=["with the standing id", "with none"])
    async def test_call_108_194_198_239_a_stop_enters_the_heard_part_and_answers_it_or_that_it_dropped(
        self, participation, hops, call, scheduler, heard_word, answer, line, interrupted
    ):
        """CALL-108, CALL-194, CALL-198, CALL-239."""
        room_id = await hold_stopped_at(participation, hops, call, scheduler, heard_word)

        answered = await participation.stop_speaking(GUEST, room_id, interrupted)

        assert (answered, window_texts(participation, GUEST, room_id)) == (answer, line)

    @HEARD_OR_NOT
    async def test_call_197_198_239_a_speak_with_the_id_enters_its_line_after_the_heard_part_when_one_entered(
        self, participation, hops, call, scheduler, heard_word, line
    ):
        """CALL-197, CALL-198, CALL-239."""
        room_id = await hold_stopped_at(participation, hops, call, scheduler, heard_word)

        await speak(participation, "Zwei", room_id=room_id, interrupted="1", after=await hops.of(call[1].peer_id))
        await scheduler.advance(2 * SENTENCE_MS / 1000)

        assert window_texts(participation, GUEST, room_id) == [*line, ("Zwei", True, False)]

    @HEARD_OR_NOT
    async def test_call_199_239_a_voice_failure_while_held_enters_the_heard_part_and_the_hold_stands(
        self, participation, hops, call, scheduler, heard_word, line
    ):
        """CALL-199, CALL-239."""
        host, guest, *_ = call
        room_id = room_of(host)
        streamed = StreamedSentence()
        await participation.speak(GUEST, room_id, TEXT, voicing(streamed.render))
        await streamed.marked(WORDS)
        await scheduler.advance(PLAYED_SECONDS)
        await talks_over(participation, hops, room_id, guest.peer_id)
        for seat in (host, guest):
            await seat_reports(seat, HoldOutcome.HELD, STOPPED_AT_SECONDS if heard_word else 0.3)

        await streamed.breaks_off(VoiceFailure.CUT)

        assert (hold_id(participation.read_window(GUEST, room_id)), window_texts(participation, GUEST, room_id)) == (
            "1",
            line,
        )

    @HEARD_OR_NOT
    async def test_call_151_239_a_pause_enters_the_heard_part_and_ends_the_hold(
        self, participation, hops, call, scheduler, heard_word, line
    ):
        """CALL-151, CALL-239."""
        _, guest, *_ = call
        room_id = await hold_stopped_at(participation, hops, call, scheduler, heard_word)

        await guest.drop()

        assert (participation.read_window(GUEST, room_id).interrupted, window_texts(participation, GUEST, room_id)) == (
            None,
            line,
        )


class TestAContinueOverAHeldSentence:
    async def test_call_214_217_218_a_continue_over_a_heard_part_goes_on_and_ends_when_its_rest_has_run_out(
        self, participation, hops, call, scheduler
    ):
        """CALL-214, CALL-217, CALL-218."""
        host, guest, *_ = call
        room_id = await hold_stopped_at(participation, hops, call, scheduler, heard_word=True)

        await continues_after_the_talk_over(participation, hops, room_id, guest.peer_id)
        await scheduler.advance(LONG_SENTENCE_MS / 1000 - STOPPED_AT_SECONDS - 0.1)
        before_its_end = window_texts(participation, GUEST, room_id)
        await scheduler.advance(0.2)

        assert (sounds(host), before_its_end, window_texts(participation, GUEST, room_id)) == (
            [VOICE.value, HELD.value, CONTINUED.value],
            [],
            [(TEXT, True, False)],
        )

    async def test_call_214_217_218_238_a_continue_over_a_sentence_no_seat_heard_a_word_of_plays_it_again(
        self, participation, hops, call, scheduler
    ):
        """CALL-214, CALL-217, CALL-218, CALL-238."""
        host, guest, *_ = call
        room_id = await hold_stopped_at(participation, hops, call, scheduler, heard_word=False)

        await continues_after_the_talk_over(participation, hops, room_id, guest.peer_id)
        await scheduler.advance(LONG_SENTENCE_MS / 1000 - 0.1)
        before_its_end = window_texts(participation, GUEST, room_id)
        await scheduler.advance(0.2)

        assert (
            sounds(host),
            len(set(voice_ids(host))),
            before_its_end,
            window_texts(participation, GUEST, room_id),
        ) == (
            [VOICE.value, HELD.value, STOP.value, VOICE.value],
            1,
            [],
            [(TEXT, True, False)],
        )
