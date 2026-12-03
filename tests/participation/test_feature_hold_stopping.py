"""A hold that arises while a sentence of the agent plays leaves the agent Stopping: the sentence stops in every seat,
and the hold is placed, with its id and place, once every seat told reported that its sound stopped or the report bound
passed, at participation's real feature and the agents library's floor."""

import asyncio

import pytest
from agents.member import (
    ContinueSpeakingRefusal,
    HoldPlace,
    HoldPoint,
    SpeakRefusal,
    StopSpeakingRefusal,
)
from logline.testing import configured

from hopin.config.constants import ErrorReason, SignalType
from hopin.participation.vocabulary import HOLD_REPORT_BOUND_SECONDS, HoldEnd, HoldOutcome, ParticipationSignal
from tests.participation.support.people import person_named, room_of
from tests.participation.support.speaking import (
    HELD,
    LONG,
    STOP,
    VOICE,
    StreamedSentence,
    hold_id,
    hold_lines,
    hold_report,
    holds,
    seats_stop,
    sounds,
    speak,
    standing,
    still_rendering,
    talks_over,
    voice_ids,
    waiting_to_speak,
    window_texts,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio, pytest.mark.hears]

GUEST = person_named("guest")
STOPPING = (None, True)
HELD_NOT_PLAYING = ("1", False)
JUST_BEFORE_THE_BOUND_SECONDS = HOLD_REPORT_BOUND_SECONDS - 0.1


async def stopping_over_a_playing_sentence(participation, call, text="Guten Tag", render=LONG):
    """The call's room where the guest's agent plays `text` and the guest's voice has lasted: no seat has reported."""
    host, guest, *_ = call
    room_id = room_of(host)
    await speak(participation, text, room_id=room_id, render=render)
    await talks_over(participation, room_id, guest.peer_id)
    return room_id


def stops(browser):
    return [frame["agent_id"] for frame in browser.frames(STOP)]


class TestAHoldOverAPlayingSentenceStopsItInEverySeat:
    async def test_call_69_every_seat_is_told_the_hold_with_its_id_and_the_voice_it_stops_in_one_transition(
        self, participation, call
    ):
        """CALL-69."""
        host, guest, mozart, _ = call
        await stopping_over_a_playing_sentence(participation, call)

        [voice] = voice_ids(host)

        assert [
            [(frame["agent_id"], frame["hold_id"], frame["voice_id"]) for frame in seat.frames(HELD)]
            for seat in (host, guest)
        ] == [[(mozart.agent_id, "1", voice)]] * 2

    async def test_call_69_the_window_shows_no_hold_and_playing_until_every_seat_stopped(self, participation, call):
        """CALL-69."""
        host, guest, *_ = call
        room_id = await stopping_over_a_playing_sentence(participation, call)
        await seats_stop(host)

        assert standing(participation, room_id) == STOPPING

    async def test_call_69_the_hold_is_placed_in_one_change_once_every_seat_stopped_with_the_place_and_no_heard_to(
        self, participation, call, window_changes
    ):
        """CALL-69."""
        host, guest, *_ = call
        room_id = await stopping_over_a_playing_sentence(participation, call, "Guten Tag")
        await seats_stop(host)
        window_changes.clear()

        await seats_stop(guest)

        assert (
            standing(participation, room_id),
            participation.read_window(GUEST, room_id).interrupted.place,
            window_changes,
        ) == (HELD_NOT_PLAYING, HoldPlace(at=HoldPoint.IN_SENTENCE, sentence="Guten Tag"), [(GUEST, room_id)])

    async def test_call_69_the_hold_is_placed_at_the_report_bound_when_a_seat_never_reports(
        self, participation, call, scheduler
    ):
        """CALL-69."""
        host, *_ = call
        room_id = await stopping_over_a_playing_sentence(participation, call, "Guten Tag")
        await seats_stop(host)

        await scheduler.advance(JUST_BEFORE_THE_BOUND_SECONDS)
        before = standing(participation, room_id)
        await scheduler.advance(HOLD_REPORT_BOUND_SECONDS - JUST_BEFORE_THE_BOUND_SECONDS)

        assert (before, standing(participation, room_id)) == (STOPPING, HELD_NOT_PLAYING)
        assert participation.read_window(GUEST, room_id).interrupted.place == HoldPlace(
            at=HoldPoint.IN_SENTENCE, sentence="Guten Tag"
        )

    async def test_call_69_a_hold_while_no_sentence_plays_is_placed_at_once_and_tells_no_voice(
        self, participation, call
    ):
        """CALL-69."""
        host, guest, *_ = call
        room_id = room_of(host)
        rendered = asyncio.Event()
        rendering_sentence = asyncio.create_task(participation.speak(GUEST, room_id, "Eins", still_rendering(rendered)))
        try:
            await asyncio.sleep(0)

            await talks_over(participation, room_id, guest.peer_id)

            assert (
                standing(participation, room_id),
                participation.read_window(GUEST, room_id).interrupted.place,
                [["voice_id" in frame for frame in seat.frames(HELD)] for seat in (host, guest)],
            ) == (HELD_NOT_PLAYING, HoldPlace(at=HoldPoint.BETWEEN_SENTENCES), [[False]] * 2)
        finally:
            rendering_sentence.cancel()

    async def test_call_69_the_sentences_line_waits_for_the_end_of_the_hold_and_enters_cut_then(
        self, participation, call
    ):
        """CALL-69."""
        host, guest, *_ = call
        room_id = await stopping_over_a_playing_sentence(participation, call, "Guten Tag")

        await seats_stop(host, guest)
        placed = window_texts(participation, GUEST, room_id)
        await participation.stop_speaking(GUEST, room_id, "1")

        assert (placed, window_texts(participation, GUEST, room_id)) == ([], [("Guten Tag", True, True)])


class TestWhileTheAgentIsStopping:
    async def test_call_69_a_speak_without_an_id_queues_and_is_not_refused_held(self, participation, call):
        """CALL-69."""
        host, *_ = call
        room_id = await stopping_over_a_playing_sentence(participation, call)

        waiting = await waiting_to_speak(participation, "Zwei", room_id=room_id)

        assert (waiting.done(), len(voice_ids(host))) == (False, 1)

    @pytest.mark.parametrize(
        ("tool", "refusal"),
        [
            pytest.param(
                lambda participation, room_id: participation.speak(GUEST, room_id, "Zwei", None, interrupted="1"),
                SpeakRefusal.NOT_INTERRUPTED,
                id="a speak",
            ),
            pytest.param(
                lambda participation, room_id: participation.stop_speaking(GUEST, room_id, "1"),
                StopSpeakingRefusal.NOT_INTERRUPTED,
                id="a stop",
            ),
            pytest.param(
                lambda participation, room_id: participation.continue_speaking(GUEST, room_id, "1"),
                ContinueSpeakingRefusal.NOT_INTERRUPTED,
                id="a continue",
            ),
        ],
    )
    async def test_call_69_70_a_tool_that_names_a_hold_is_refused_not_interrupted_and_changes_nothing(
        self, participation, call, tool, refusal
    ):
        """CALL-69, CALL-70."""
        room_id = await stopping_over_a_playing_sentence(participation, call)

        refused = await tool(participation, room_id)

        assert (refused, standing(participation, room_id)) == (refusal, STOPPING)

    async def test_call_69_a_stop_without_an_id_cuts_the_sentence_leaves_the_agent_silent_and_places_no_hold(
        self, participation, call, scheduler
    ):
        """CALL-69."""
        host, guest, mozart, _ = call
        room_id = await stopping_over_a_playing_sentence(participation, call, "Guten Tag")

        answered = await participation.stop_speaking(GUEST, room_id)
        await seats_stop(host, guest)
        await scheduler.advance(2 * HOLD_REPORT_BOUND_SECONDS)

        assert (answered, standing(participation, room_id), window_texts(participation, GUEST, room_id)) == (
            "Guten Tag",
            (None, False),
            [("Guten Tag", True, True)],
        )
        assert [stops(seat) for seat in (host, guest)] == [[mozart.agent_id]] * 2

    async def test_call_69_a_stop_ends_the_hold_line_with_the_reports_so_far_and_clears_the_reports(
        self, participation, call, capsys
    ):
        """CALL-69."""
        host, *_ = call
        with configured("hopin"):
            room_id = await stopping_over_a_playing_sentence(participation, call)
            await seats_stop(host)

            await participation.stop_speaking(GUEST, room_id)

        [line] = hold_lines(capsys)
        assert (line["reason"], line["seat_report_count"]) == (HoldEnd.STOPPED.value, 1)

    async def test_call_69_a_person_whose_voice_lasts_again_joins_the_record_and_starts_no_second_hold(
        self, participation, call
    ):
        """CALL-69."""
        host, guest, mozart, _ = call
        room_id = await stopping_over_a_playing_sentence(participation, call)
        participation.speech.turn_ended(room_id, guest.peer_id)

        await talks_over(participation, room_id, guest.peer_id)
        await seats_stop(host, guest)

        window = participation.read_window(GUEST, room_id)
        assert (hold_id(window), window.talked_over.id, holds(host)) == ("1", "2", [mozart.agent_id])

    async def test_call_69_a_sentence_a_voice_failure_ends_enters_its_line_when_the_hold_is_placed(
        self, participation, call
    ):
        """CALL-69."""
        host, guest, *_ = call
        room_id = room_of(host)
        streamed = StreamedSentence()
        await participation.speak(GUEST, room_id, "Eins", streamed.render)
        await talks_over(participation, room_id, guest.peer_id)

        await streamed.breaks_off()
        while_stopping = (standing(participation, room_id), window_texts(participation, GUEST, room_id))
        await seats_stop(host, guest)

        assert (while_stopping, standing(participation, room_id), window_texts(participation, GUEST, room_id)) == (
            (STOPPING, []),
            HELD_NOT_PLAYING,
            [("Eins", True, True)],
        )

    async def test_call_69_a_sentence_whose_sound_runs_out_meanwhile_stays_playing_until_the_hold_is_placed(
        self, participation, call, scheduler
    ):
        """CALL-69."""
        host, guest, *_ = call
        room_id = room_of(host)
        streamed = StreamedSentence()
        await participation.speak(GUEST, room_id, "Eins", streamed.render)
        await talks_over(participation, room_id, guest.peer_id)

        await streamed.ends_after(500)
        await scheduler.advance(JUST_BEFORE_THE_BOUND_SECONDS)

        assert (standing(participation, room_id), window_texts(participation, GUEST, room_id)) == (STOPPING, [])

    async def test_call_70_a_pause_tells_the_seats_to_stop_ends_the_hold_line_and_places_no_hold_later(
        self, participation, call, scheduler, capsys
    ):
        """CALL-70."""
        host, guest, *_ = call
        with configured("hopin"):
            room_id = await stopping_over_a_playing_sentence(participation, call)

            await guest.drop()
            await scheduler.advance(2 * HOLD_REPORT_BOUND_SECONDS)

        [line] = hold_lines(capsys)
        window = participation.read_window(GUEST, room_id)
        assert (
            sounds(host),
            line["reason"],
            window.interrupted,
            [(text, cut) for text, _, cut in window_texts(participation, GUEST, room_id)],
        ) == (
            [VOICE.value, HELD.value, STOP.value],
            HoldEnd.ENDED.value,
            None,
            [("Guten Tag", True)],
        )


class TestASeatThatLeavesOrJoinsWhileTheAgentIsStopping:
    async def test_call_69_a_seat_that_joins_is_told_the_hold_with_the_same_id_and_voice_and_is_not_waited_for(
        self, participation, call, link
    ):
        """CALL-69."""
        host, guest, *_ = call
        room_id = await stopping_over_a_playing_sentence(participation, call)

        late = await link.join("late", room_id)
        await seats_stop(host, guest)

        assert (
            standing(participation, room_id),
            late.frames(HELD)[0]["hold_id"],
            late.frames(HELD)[0]["voice_id"],
        ) == (
            HELD_NOT_PLAYING,
            "1",
            voice_ids(host)[0],
        )

    async def test_call_69_a_seat_that_left_is_no_longer_waited_for(self, participation, call, link):
        """CALL-69."""
        host, guest, *_ = call
        room_id = room_of(host)
        late = await link.join("late", room_id)
        await speak(participation, room_id=room_id, render=LONG)
        await talks_over(participation, room_id, guest.peer_id)
        await late.drop(code=1000)

        await seats_stop(host, guest)

        assert standing(participation, room_id) == HELD_NOT_PLAYING

    async def test_call_69_a_seat_that_reports_after_leaving_the_room_does_not_place_the_hold(
        self, participation, call, link
    ):
        """CALL-69."""
        host, guest, *_ = call
        room_id = room_of(host)
        late = await link.join("late", room_id)
        await speak(participation, room_id=room_id, render=LONG)
        await talks_over(participation, room_id, guest.peer_id)

        await seats_stop(host)
        await seats_stop(late)

        assert standing(participation, room_id) == STOPPING


class TestTheReportsOfTheSeats:
    @pytest.mark.parametrize(
        ("outcome_of_host", "outcome_of_guest"),
        [
            pytest.param(HoldOutcome.HELD, HoldOutcome.HELD_AFTER_END, id="held and held after the end"),
            pytest.param(HoldOutcome.OVERTAKEN, HoldOutcome.OVERTAKEN, id="overtaken in both"),
        ],
    )
    async def test_call_69_a_report_of_any_outcome_counts_as_stopped_whatever_its_voice(
        self, participation, call, outcome_of_host, outcome_of_guest
    ):
        """CALL-69."""
        host, guest, *_ = call
        room_id = await stopping_over_a_playing_sentence(participation, call)

        for seat, outcome in ((host, outcome_of_host), (guest, outcome_of_guest)):
            fields = {"voice_id": "another", "played_seconds": 0} if outcome is HoldOutcome.HELD else {}
            await seat.say(hold_report(seat.frames(HELD)[0], outcome, **fields))

        assert standing(participation, room_id) == HELD_NOT_PLAYING

    @pytest.mark.parametrize(
        "fields",
        [
            pytest.param({"hold_id": None, "outcome": "held"}, id="no hold id"),
            pytest.param({"outcome": "stopped"}, id="an unknown outcome"),
            pytest.param({"outcome": None}, id="no outcome"),
            pytest.param({"outcome": "held", "played_seconds": None}, id="a held outcome with no played seconds"),
            pytest.param({"outcome": "held", "voice_id": None}, id="a held outcome with no voice"),
            pytest.param({"outcome": "held", "played_seconds": -1}, id="a held outcome with negative seconds"),
        ],
    )
    async def test_call_69_a_report_that_breaks_the_grammar_is_an_invalid_message_and_counts_not(
        self, participation, call, fields
    ):
        """CALL-69."""
        host, guest, *_ = call
        room_id = await stopping_over_a_playing_sentence(participation, call)
        [voice] = voice_ids(host)
        report = {
            "type": ParticipationSignal.AGENT_HOLD_PLAYED.value,
            "agent_id": host.frames(HELD)[0]["agent_id"],
            "hold_id": "1",
            "voice_id": voice,
            "played_seconds": 0,
            **fields,
        }

        await host.say({key: value for key, value in report.items() if value is not None})
        await seats_stop(guest)

        assert (host.frames(SignalType.ERROR)[-1]["reason"], standing(participation, room_id)) == (
            ErrorReason.INVALID_MESSAGE.value,
            STOPPING,
        )

    async def test_call_69_the_report_of_the_old_shape_is_an_invalid_message(self, participation, call):
        """CALL-69."""
        host, *_ = call
        await stopping_over_a_playing_sentence(participation, call)

        await host.say(
            {
                "type": ParticipationSignal.AGENT_HOLD_PLAYED.value,
                "agent_id": host.frames(HELD)[0]["agent_id"],
                "voice_id": voice_ids(host)[0],
                "played_seconds": 0.1,
            }
        )

        assert host.frames(SignalType.ERROR)[-1]["reason"] == ErrorReason.INVALID_MESSAGE.value

    async def test_call_69_a_report_for_another_hold_is_dropped_without_an_answer_and_counts_not(
        self, participation, call
    ):
        """CALL-69."""
        host, guest, *_ = call
        room_id = await stopping_over_a_playing_sentence(participation, call)
        errors_before = len(host.frames(SignalType.ERROR))

        await host.say(hold_report({**host.frames(HELD)[0], "hold_id": "9"}, HoldOutcome.OVERTAKEN))
        await seats_stop(guest)

        assert (len(host.frames(SignalType.ERROR)), standing(participation, room_id)) == (errors_before, STOPPING)

    async def test_call_69_a_seat_that_reports_twice_counts_once(self, participation, call):
        """CALL-69."""
        host, *_ = call
        room_id = await stopping_over_a_playing_sentence(participation, call)

        await seats_stop(host)
        await seats_stop(host)

        assert standing(participation, room_id) == STOPPING

    async def test_call_69_a_stop_and_a_new_hold_within_the_bound_wait_for_the_new_holds_reports(
        self, participation, call
    ):
        """CALL-69."""
        host, guest, *_ = call
        room_id = await stopping_over_a_playing_sentence(participation, call)
        first = host.frames(HELD)[0]
        await participation.stop_speaking(GUEST, room_id)
        participation.speech.turn_ended(room_id, guest.peer_id)
        await speak(participation, "Zwei", room_id=room_id, render=LONG)
        await talks_over(participation, room_id, guest.peer_id)

        await host.say(hold_report(first, HoldOutcome.OVERTAKEN))
        await guest.say(hold_report(first, HoldOutcome.OVERTAKEN))
        before = standing(participation, room_id)
        await seats_stop(host, guest)

        assert (before, standing(participation, room_id)) == (STOPPING, ("2", False))

    async def test_call_69_every_seats_report_counts_in_the_hold_line_and_only_a_held_one_gives_played_seconds(
        self, participation, call, capsys
    ):
        """CALL-69."""
        host, guest, *_ = call
        with configured("hopin"):
            room_id = await stopping_over_a_playing_sentence(participation, call)
            await host.say(
                hold_report(host.frames(HELD)[0], HoldOutcome.HELD, voice_id=voice_ids(host)[0], played_seconds=0)
            )
            await guest.say(hold_report(guest.frames(HELD)[0], HoldOutcome.OVERTAKEN))

            await participation.continue_speaking(GUEST, room_id, "1")

        [line] = hold_lines(capsys)
        assert (line["seat_report_count"], line["seat_played_min_ms"]) == (2, 0)

    async def test_call_69_a_report_after_the_bound_still_counts_in_the_line_while_the_hold_stands(
        self, participation, call, scheduler, capsys
    ):
        """CALL-69."""
        host, guest, *_ = call
        with configured("hopin"):
            room_id = await stopping_over_a_playing_sentence(participation, call)
            await scheduler.advance(HOLD_REPORT_BOUND_SECONDS)
            await seats_stop(host)

            await participation.continue_speaking(GUEST, room_id, "1")

        [line] = hold_lines(capsys)
        assert line["seat_report_count"] == 1
