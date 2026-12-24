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
from logline.testing import captured, configured

from hopin.config.constants import ErrorReason, SignalType
from hopin.participation.vocabulary import (
    HOLD_REPORT_BOUND_SECONDS,
    HoldEnd,
    HoldOutcome,
    NamedHold,
    ParticipationSignal,
)
from tests.participation.support.people import person_named, room_of
from tests.participation.support.speaking import (
    HELD,
    LONG,
    STOP,
    VOICE,
    StreamedSentence,
    announced_since,
    continues_after_the_talk_over,
    ends_a_turn_with_a_word,
    hold_id,
    hold_lines,
    hold_of_a_playing_sentence,
    hold_report,
    holds,
    seats_stop,
    sounds,
    speak,
    standing,
    still_rendering,
    stops,
    talks_over,
    voice_ids,
    voicing,
    waiting_to_speak,
    window_texts,
)
from tests.support.settling import until_every_other_task_is_blocked
from tests.support.signaling_fakes import RoomReadGate

pytestmark = [pytest.mark.integration, pytest.mark.asyncio, pytest.mark.hears]

GUEST = person_named("guest")
STOPPING = (None, True)
HELD_NOT_PLAYING = ("1", False)
JUST_BEFORE_THE_BOUND_SECONDS = HOLD_REPORT_BOUND_SECONDS - 0.1


class TestAHoldOverAPlayingSentenceStopsItInEverySeat:
    async def test_call_69_every_seat_is_told_the_hold_with_its_id_and_the_voice_it_stops_in_one_transition(
        self, participation, hops, call
    ):
        """CALL-69, CALL-179."""
        host, guest, mozart, _ = call
        await hold_of_a_playing_sentence(participation, hops, call, seats=())

        [voice] = voice_ids(host)

        assert [
            [(frame["agent_id"], frame["hold_id"], frame["voice_id"]) for frame in seat.frames(HELD)]
            for seat in (host, guest)
        ] == [[(mozart.agent_id, "1", voice)]] * 2

    async def test_call_69_the_window_shows_no_hold_and_playing_until_every_seat_stopped(
        self, participation, hops, call
    ):
        """CALL-69, CALL-98, CALL-178."""
        host, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call, seats=())
        await seats_stop(host)

        assert standing(participation, room_id) == STOPPING

    async def test_call_69_the_hold_is_placed_in_one_change_once_every_seat_stopped_with_the_place_and_no_heard_to(
        self, participation, hops, call, window_changes
    ):
        """CALL-69, CALL-99, CALL-175, CALL-183."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call, "Guten Tag", seats=())
        await seats_stop(host)
        window_changes.clear()

        await seats_stop(guest)

        assert (
            standing(participation, room_id),
            participation.read_window(GUEST, room_id).interrupted.place,
            window_changes,
        ) == (HELD_NOT_PLAYING, HoldPlace(at=HoldPoint.IN_SENTENCE, sentence="Guten Tag"), [(GUEST, room_id)])

    async def test_call_69_the_hold_is_placed_at_the_report_bound_when_a_seat_never_reports(
        self, participation, hops, call, scheduler
    ):
        """CALL-69, CALL-182."""
        host, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call, "Guten Tag", seats=())
        await seats_stop(host)

        await scheduler.advance(JUST_BEFORE_THE_BOUND_SECONDS)
        before = standing(participation, room_id)
        await scheduler.advance(HOLD_REPORT_BOUND_SECONDS - JUST_BEFORE_THE_BOUND_SECONDS)

        assert (before, standing(participation, room_id)) == (STOPPING, HELD_NOT_PLAYING)
        assert participation.read_window(GUEST, room_id).interrupted.place == HoldPlace(
            at=HoldPoint.IN_SENTENCE, sentence="Guten Tag"
        )

    async def test_call_69_a_seat_that_reports_after_the_bound_placed_the_hold_changes_nothing(
        self, participation, hops, call, scheduler, window_changes
    ):
        """CALL-69, CALL-182."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call, "Guten Tag", seats=())
        await seats_stop(host)
        await scheduler.advance(HOLD_REPORT_BOUND_SECONDS)
        placed = (standing(participation, room_id), participation.read_window(GUEST, room_id).interrupted.place)
        window_changes.clear()

        await seats_stop(guest)

        assert (
            standing(participation, room_id),
            participation.read_window(GUEST, room_id).interrupted.place,
            window_changes,
        ) == (*placed, [])

    async def test_call_69_a_hold_while_no_sentence_plays_is_placed_at_once_and_tells_no_voice(
        self, participation, hops, call
    ):
        """CALL-69, CALL-100, CALL-174."""
        host, guest, *_ = call
        room_id = room_of(host)
        rendered, entered = asyncio.Event(), asyncio.Event()
        rendering_sentence = asyncio.create_task(
            participation.speak(GUEST, room_id, "Eins", voicing(still_rendering(rendered, entered)))
        )
        try:
            await entered.wait()

            await talks_over(participation, hops, room_id, guest.peer_id)

            assert (
                standing(participation, room_id),
                participation.read_window(GUEST, room_id).interrupted.place,
                [["voice_id" in frame for frame in seat.frames(HELD)] for seat in (host, guest)],
            ) == (HELD_NOT_PLAYING, HoldPlace(at=HoldPoint.BETWEEN_SENTENCES), [[False]] * 2)
        finally:
            rendering_sentence.cancel()

    async def test_call_69_the_sentences_line_waits_for_the_end_of_the_hold_and_enters_cut_then(
        self, participation, hops, call
    ):
        """CALL-69."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call, "Guten Tag", seats=())

        await seats_stop(host, guest)
        placed = window_texts(participation, GUEST, room_id)
        await participation.stop_speaking(GUEST, room_id, "1")

        assert (placed, window_texts(participation, GUEST, room_id)) == ([], [("Guten Tag", True, True)])


class TestWhileTheAgentIsStopping:
    async def test_call_69_a_speak_without_an_id_queues_and_is_not_refused_held(self, participation, hops, call):
        """CALL-69, CALL-188."""
        host, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call, seats=())

        waiting = await waiting_to_speak(participation, "Zwei", room_id=room_id)

        assert (waiting.done(), len(voice_ids(host))) == (False, 1)

    @pytest.mark.parametrize(
        ("tool", "refusal"),
        [
            pytest.param(
                lambda participation, room_id: participation.speak(
                    GUEST, room_id, "Zwei", None, interrupted=NamedHold("1")
                ),
                SpeakRefusal.NOT_INTERRUPTED,
                id="a speak",
            ),
            pytest.param(
                lambda participation, room_id: participation.stop_speaking(GUEST, room_id, "1"),
                StopSpeakingRefusal.NOT_INTERRUPTED,
                id="a stop",
            ),
            pytest.param(
                lambda participation, room_id: participation.continue_speaking(GUEST, room_id, NamedHold("1")),
                ContinueSpeakingRefusal.NOT_INTERRUPTED,
                id="a continue",
            ),
        ],
    )
    async def test_call_69_70_a_tool_that_names_a_hold_is_refused_not_interrupted_and_changes_nothing(
        self, participation, hops, call, tool, refusal
    ):
        """CALL-69, CALL-70, CALL-189."""
        room_id = await hold_of_a_playing_sentence(participation, hops, call, seats=())

        refused = await tool(participation, room_id)

        assert (refused, standing(participation, room_id)) == (refusal, STOPPING)

    async def test_call_69_a_stop_without_an_id_cuts_the_sentence_leaves_the_agent_silent_and_places_no_hold(
        self, participation, hops, call, scheduler
    ):
        """CALL-69, CALL-190."""
        host, guest, mozart, _ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call, "Guten Tag", seats=())

        answered = await participation.stop_speaking(GUEST, room_id)
        await seats_stop(host, guest)
        await scheduler.advance(2 * HOLD_REPORT_BOUND_SECONDS)

        assert (answered, standing(participation, room_id), window_texts(participation, GUEST, room_id)) == (
            "Guten Tag",
            (None, False),
            [("Guten Tag", True, True)],
        )
        assert [stops(seat) for seat in (host, guest)] == [[mozart.agent_id]] * 2

    async def test_call_69_a_stop_in_the_turn_the_hold_arose_leaves_no_seat_told_of_it(
        self, participation, hops, call, call_store, monkeypatch
    ):
        """CALL-69, CALL-179."""
        host, guest, *_ = call
        room_id = room_of(host)
        await speak(participation, room_id=room_id, render=LONG)
        participation.person_started(await hops.of(guest.peer_id))
        gate = RoomReadGate(call_store, monkeypatch, room_id, parks=1)
        stop = asyncio.create_task(participation.stop_speaking(GUEST, room_id))
        await gate.until_held(1)

        with captured("hopin") as logs:
            asyncio.get_running_loop().call_soon(gate.open)
            await participation.voice_lasted(room_id, guest.peer_id)
            await stop
            await until_every_other_task_is_blocked()

        assert (
            [seat.frames(HELD) for seat in (host, guest)],
            bool(logs.events("agent_announcement.failed")),
        ) == (
            [[], []],
            False,
        )

    async def test_call_69_a_stop_ends_the_hold_line_with_the_reports_so_far_and_clears_the_reports(
        self, participation, hops, call, capsys
    ):
        """CALL-69."""
        host, *_ = call
        with configured("hopin"):
            room_id = await hold_of_a_playing_sentence(participation, hops, call, seats=())
            await seats_stop(host)

            await participation.stop_speaking(GUEST, room_id)

        [line] = hold_lines(capsys)
        assert (line["reason"], line["seat_report_count"]) == (HoldEnd.STOPPED.value, 1)

    async def test_call_69_a_person_whose_voice_lasts_again_joins_the_record_and_starts_no_second_hold(
        self, participation, hops, call
    ):
        """CALL-69."""
        host, guest, mozart, _ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call, seats=())
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)

        await talks_over(participation, hops, room_id, guest.peer_id)
        await seats_stop(host, guest)

        window = participation.read_window(GUEST, room_id)
        assert (hold_id(window), window.talked_over.id, holds(host)) == ("1", "2", [mozart.agent_id])

    async def test_call_69_a_sentence_a_voice_failure_ends_enters_its_line_when_the_hold_is_placed(
        self, participation, hops, call
    ):
        """CALL-69, CALL-199."""
        host, guest, *_ = call
        room_id = room_of(host)
        streamed = StreamedSentence()
        await participation.speak(GUEST, room_id, "Eins", voicing(streamed.render))
        await talks_over(participation, hops, room_id, guest.peer_id)

        await streamed.breaks_off()
        while_stopping = (standing(participation, room_id), window_texts(participation, GUEST, room_id))
        await seats_stop(host, guest)

        assert (while_stopping, standing(participation, room_id), window_texts(participation, GUEST, room_id)) == (
            (STOPPING, []),
            HELD_NOT_PLAYING,
            [("Eins", True, True)],
        )

    async def test_call_69_a_sentence_whose_sound_runs_out_meanwhile_stays_playing_until_the_hold_is_placed(
        self, participation, hops, call, scheduler
    ):
        """CALL-69."""
        host, guest, *_ = call
        room_id = room_of(host)
        streamed = StreamedSentence()
        await participation.speak(GUEST, room_id, "Eins", voicing(streamed.render))
        await talks_over(participation, hops, room_id, guest.peer_id)

        await streamed.ends_after(500)
        await scheduler.advance(JUST_BEFORE_THE_BOUND_SECONDS)

        assert (standing(participation, room_id), window_texts(participation, GUEST, room_id)) == (STOPPING, [])

    async def test_call_69_a_pause_tells_the_seats_to_stop_ends_the_hold_line_and_places_no_hold_later(
        self, participation, hops, call, scheduler, capsys
    ):
        """CALL-69, CALL-200."""
        host, guest, *_ = call
        with configured("hopin"):
            room_id = await hold_of_a_playing_sentence(participation, hops, call, seats=())
            known = asyncio.all_tasks()

            await guest.drop()
            await announced_since(known)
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
        self, participation, hops, call, link
    ):
        """CALL-69, CALL-186."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call, seats=())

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

    async def test_call_69_a_seat_that_left_is_no_longer_waited_for(self, participation, hops, call, link):
        """CALL-69, CALL-182."""
        host, guest, *_ = call
        room_id = room_of(host)
        late = await link.join("late", room_id)
        await speak(participation, room_id=room_id, render=LONG)
        await talks_over(participation, hops, room_id, guest.peer_id)
        await late.drop(code=1000)

        await seats_stop(host, guest)

        assert standing(participation, room_id) == HELD_NOT_PLAYING


class TestTheReportsOfTheSeats:
    @pytest.mark.parametrize(
        ("outcome_of_host", "outcome_of_guest"),
        [
            pytest.param(HoldOutcome.HELD, HoldOutcome.HELD_AFTER_END, id="held and held after the end"),
            pytest.param(HoldOutcome.OVERTAKEN, HoldOutcome.OVERTAKEN, id="overtaken in both"),
        ],
    )
    async def test_call_69_a_report_of_any_outcome_counts_as_stopped_whatever_its_voice(
        self, participation, hops, call, outcome_of_host, outcome_of_guest
    ):
        """CALL-69, CALL-205."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call, seats=())

        for seat, outcome in ((host, outcome_of_host), (guest, outcome_of_guest)):
            fields = {} if outcome is HoldOutcome.OVERTAKEN else {"voice_id": "another", "played_seconds": 0}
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
            pytest.param(
                {"outcome": "held_after_end", "played_seconds": None},
                id="a held after the end outcome with no played seconds",
            ),
            pytest.param(
                {"outcome": "held_after_end", "voice_id": None}, id="a held after the end outcome with no voice"
            ),
            pytest.param(
                {"hold_id": None, "outcome": None, "played_seconds": 0.1},
                id="the old shape without hold id and outcome",
            ),
        ],
    )
    async def test_call_69_a_report_that_breaks_the_grammar_is_an_invalid_message_and_counts_not(
        self, participation, hops, call, fields
    ):
        """CALL-69, CALL-206."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call, seats=())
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

    async def test_call_69_a_report_for_another_hold_is_dropped_without_an_answer_and_counts_not(
        self, participation, hops, call
    ):
        """CALL-69, CALL-207."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call, seats=())
        errors_before = len(host.frames(SignalType.ERROR))

        await host.say(hold_report({**host.frames(HELD)[0], "hold_id": "9"}, HoldOutcome.OVERTAKEN))
        await seats_stop(guest)

        assert (len(host.frames(SignalType.ERROR)), standing(participation, room_id)) == (errors_before, STOPPING)

    async def test_call_69_a_seat_that_reports_twice_counts_once(self, participation, hops, call):
        """CALL-69."""
        host, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call, seats=())

        await seats_stop(host)
        await seats_stop(host)

        assert standing(participation, room_id) == STOPPING

    async def test_call_69_a_stop_and_a_new_hold_within_the_bound_wait_for_the_new_holds_reports(
        self, participation, hops, call
    ):
        """CALL-69, CALL-210."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call, seats=())
        first = host.frames(HELD)[0]
        await participation.stop_speaking(GUEST, room_id)
        participation.speech.turn_ended(await hops.of(guest.peer_id))
        await speak(participation, "Zwei", room_id=room_id, render=LONG)
        await talks_over(participation, hops, room_id, guest.peer_id)

        await host.say(hold_report(first, HoldOutcome.OVERTAKEN))
        await guest.say(hold_report(first, HoldOutcome.OVERTAKEN))
        before = standing(participation, room_id)
        await seats_stop(host, guest)

        assert (before, standing(participation, room_id)) == (STOPPING, ("2", False))

    async def test_call_69_every_seats_report_counts_in_the_hold_line_and_only_a_seat_that_played_gives_played_seconds(
        self, participation, hops, call, capsys
    ):
        """CALL-69, CALL-212."""
        host, guest, *_ = call
        with configured("hopin"):
            room_id = await hold_of_a_playing_sentence(participation, hops, call, seats=())
            await host.say(
                hold_report(host.frames(HELD)[0], HoldOutcome.HELD, voice_id=voice_ids(host)[0], played_seconds=0)
            )
            await guest.say(hold_report(guest.frames(HELD)[0], HoldOutcome.OVERTAKEN))

            await continues_after_the_talk_over(participation, hops, room_id, guest.peer_id)

        [line] = hold_lines(capsys)
        assert (line["seat_report_count"], line["seat_played_min_ms"]) == (2, 0)

    async def test_call_69_a_report_after_the_bound_still_counts_in_the_line_while_the_hold_stands(
        self, participation, hops, call, scheduler, capsys
    ):
        """CALL-69, CALL-209."""
        host, guest, *_ = call
        with configured("hopin"):
            room_id = await hold_of_a_playing_sentence(participation, hops, call, seats=())
            await scheduler.advance(HOLD_REPORT_BOUND_SECONDS)
            await seats_stop(host)

            await continues_after_the_talk_over(participation, hops, room_id, guest.peer_id)

        [line] = hold_lines(capsys)
        assert line["seat_report_count"] == 1
