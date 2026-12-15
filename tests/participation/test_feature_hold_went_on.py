"""A hold through whose talk-over no word was heard carries `wordless` and ends by itself once nobody the agent hears
speaks: the held rest plays on, then the queue, and the window says `went_on`; a hold with a heard word waits for the
agent's decision, at participation's real feature and the agents library's real floor and hearing record."""

import asyncio

import pytest
from agents.member import ContinueSpeakingRefusal, SpeakRefusal, StopSpeakingRefusal
from logline.testing import configured

from hopin.participation.vocabulary import HoldEnd, HoldOutcome, NamedHold, SpeakStarted, VoiceFailure
from tests.participation.support.hearing_scene import heard
from tests.participation.support.people import person_named, room_of
from tests.participation.support.speaking import (
    CONTINUED,
    HELD,
    HOST,
    STOP,
    VOICE,
    StreamedSentence,
    announced_since,
    continues,
    hears_the_host,
    hold_id,
    hold_lines,
    hold_of_a_playing_sentence,
    marked,
    rendering,
    seat_reports,
    seats_stop,
    settled,
    sounds,
    speak,
    still_rendering,
    talked_over_at,
    talks_over,
    turn_ends,
    voice_ids,
    word_marks,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio, pytest.mark.hears]

GUEST = person_named("guest")
WORDS = word_marks((5, 400), (11, 800), (16, 2000))
PLAYED_SECONDS = 0.5


class WindowAtEachChange(list):
    """What the guest's agent's window says at each change it is told of: the hold it states and whether that hold
    is wordless, and the hold that went on by itself."""

    def __init__(self):
        super().__init__()
        self.reader = None

    def append(self, change):
        person, room_id = change
        window = self.reader(person, room_id)
        interrupted = window.interrupted
        super().append(
            (
                None if interrupted is None else (interrupted.id, interrupted.wordless),
                went_on_id(window),
            )
        )


@pytest.fixture
def window_changes():
    return WindowAtEachChange()


@pytest.fixture(autouse=True)
def reads_the_window_at_each_change(participation, window_changes):
    window_changes.reader = participation.read_window


def window_of(participation, room_id):
    return participation.read_window(GUEST, room_id)


def wordless_of(participation, room_id):
    return window_of(participation, room_id).interrupted.wordless


def went_on_id(window):
    return None if window.went_on is None else window.went_on.id


def went_on_of(participation, room_id):
    return went_on_id(window_of(participation, room_id))


class TestTheWindowStatesWhetherNoWordWasHeard:
    async def test_call_246_a_placed_hold_with_no_word_heard_carries_wordless(self, participation, hops, call):
        """CALL-246."""
        room_id = await hold_of_a_playing_sentence(participation, hops, call)

        assert wordless_of(participation, room_id) is True

    async def test_call_246_the_first_word_of_a_partial_removes_wordless_in_that_change(
        self, participation, hops, call, window_changes
    ):
        """CALL-246."""
        _, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        window_changes.clear()

        participation.speech.words_heard(room_id, guest.peer_id, "Moment")

        assert window_changes == [(("1", False), None)]

    async def test_call_246_187_a_hold_whose_word_was_heard_waits_for_the_decision_when_the_turn_ends(
        self, participation, hops, call
    ):
        """CALL-246, CALL-187."""
        _, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        participation.speech.words_heard(room_id, guest.peer_id, "Moment")

        await turn_ends(participation, hops, room_id, guest.peer_id)

        window = window_of(participation, room_id)
        assert (hold_id(window), wordless_of(participation, room_id), went_on_id(window)) == ("1", False, None)

    async def test_call_245_a_worded_final_line_removes_wordless_and_the_hold_stands(self, participation, hops, call):
        """CALL-245."""
        _, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)

        await heard(participation, guest.peer_id, "Moment bitte")
        await turn_ends(participation, hops, room_id, guest.peer_id)

        assert (hold_id(window_of(participation, room_id)), wordless_of(participation, room_id)) == ("1", False)

    async def test_call_245_a_worded_line_after_the_partial_went_removes_wordless(self, participation, hops, call):
        """CALL-245."""
        _, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        await heard(participation, guest.peer_id, "Ja", ends_turn=False)

        await heard(participation, guest.peer_id, "Moment bitte")
        await turn_ends(participation, hops, room_id, guest.peer_id)

        assert (hold_id(window_of(participation, room_id)), wordless_of(participation, room_id)) == ("1", False)

    async def test_call_245_a_line_of_an_earlier_item_leaves_the_later_turn_standing_and_a_waiting_continue_waits(
        self, participation, hops, call
    ):
        """CALL-245, CALL-253."""
        _, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        continuing = asyncio.create_task(participation.continue_speaking(GUEST, room_id, NamedHold("1")))
        await settled()

        await heard(participation, guest.peer_id, "Ja", ends_turn=False)
        waiting = (continuing.done(), hold_id(window_of(participation, room_id)), wordless_of(participation, room_id))
        await turn_ends(participation, hops, room_id, guest.peer_id)

        assert (waiting, await continuing) == ((False, "1", False), None)

    async def test_call_246_a_word_heard_while_the_agent_stops_its_sentence_never_shows_wordless(
        self, participation, hops, call, window_changes
    ):
        """CALL-246."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call, seats=())
        participation.speech.words_heard(room_id, guest.peer_id, "Moment")
        window_changes.clear()

        await seats_stop(host, guest)

        assert window_changes == [(("1", False), None)]


class TestAWordlessHoldGoesOn:
    async def test_call_247_248_the_hold_ends_in_the_window_change_after_the_turn_ends(
        self, participation, hops, call, window_changes
    ):
        """CALL-247, CALL-248."""
        _, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        window_changes.clear()

        await turn_ends(participation, hops, room_id, guest.peer_id)

        assert window_changes == [(("1", True), None), (None, "1")]

    async def test_call_247_a_hold_nobody_heard_a_word_of_replays_the_sentence_from_its_start(
        self, participation, hops, call, scheduler
    ):
        """CALL-247, CALL-238."""
        host, guest, *_ = call
        room_id = await talked_over_at(
            participation, hops, call, scheduler, PLAYED_SECONDS, "Hallo liebe Welt.", marked(WORDS)
        )
        for seat in (host, guest):
            await seat_reports(seat, HoldOutcome.OVERTAKEN)

        await turn_ends(participation, hops, room_id, guest.peer_id)

        assert (sounds(host), len(set(voice_ids(host)))) == ([VOICE.value, HELD.value, STOP.value, VOICE.value], 1)

    async def test_call_247_the_hold_goes_on_in_a_change_after_its_placement_when_the_turn_ended_while_stopping(
        self, participation, hops, call, window_changes
    ):
        """CALL-247."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call, seats=())
        await turn_ends(participation, hops, room_id, guest.peer_id)
        window_changes.clear()

        await seats_stop(host, guest)
        await settled()

        assert window_changes[0] == (("1", True), None)
        assert window_changes[-1] == (None, "1")

    async def test_call_247_another_person_the_agent_hears_who_still_speaks_keeps_the_hold(
        self, participation, hops, call, member_hearing
    ):
        """CALL-247."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        hears_the_host(member_hearing, call)
        participation.person_started(await hops.of(host.peer_id))

        await turn_ends(participation, hops, room_id, guest.peer_id)
        while_the_other_speaks = (hold_id(window_of(participation, room_id)), went_on_of(participation, room_id))
        await turn_ends(participation, hops, room_id, host.peer_id)

        assert (while_the_other_speaks, went_on_of(participation, room_id)) == (("1", None), "1")

    async def test_call_247_a_person_who_began_before_the_agent_spoke_and_has_not_lasted_still_speaks_keeps_the_hold(
        self, participation, hops, call, member_hearing
    ):
        """CALL-247."""
        host, guest, *_ = call
        room_id = room_of(host)
        hears_the_host(member_hearing, call)
        participation.person_started(await hops.of(host.peer_id))
        await speak(participation, room_id=room_id, render=rendering(duration_ms=60 * 60 * 1000))
        await talks_over(participation, hops, room_id, guest.peer_id, seats=(host, guest))

        await turn_ends(participation, hops, room_id, guest.peer_id)
        while_the_other_speaks = (hold_id(window_of(participation, room_id)), went_on_of(participation, room_id))
        await turn_ends(participation, hops, room_id, host.peer_id)

        assert (while_the_other_speaks, went_on_of(participation, room_id)) == (("1", None), "1")

    async def test_call_247_a_person_the_agent_does_not_hear_who_still_speaks_does_not_keep_the_hold(
        self, participation, hops, call
    ):
        """CALL-247."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        participation.person_started(await hops.of(host.peer_id))

        await turn_ends(participation, hops, room_id, guest.peer_id)

        assert went_on_of(participation, room_id) == "1"

    async def test_call_247_a_turn_that_ends_while_no_agent_is_in_the_room_does_not_keep_a_rejoined_agents_hold(
        self, participation, hops, call, member_hearing
    ):
        """CALL-247."""
        host, guest, *_ = call
        room_id = room_of(host)
        participation.person_started(await hops.of(host.peer_id))
        await participation.leave(GUEST, room_id)
        await participation.leave(HOST, room_id)
        participation.speech.turn_ended(await hops.of(host.peer_id))
        await participation.dial_in(GUEST, room_id, "Mozart")
        hears_the_host(member_hearing, call)
        await speak(participation, room_id=room_id, render=rendering(duration_ms=60 * 60 * 1000))
        await talks_over(participation, hops, room_id, guest.peer_id, seats=(host, guest))

        await turn_ends(participation, hops, room_id, guest.peer_id)

        assert went_on_of(participation, room_id) == "1"

    async def test_call_247_a_hold_placed_between_sentences_goes_on_and_starts_the_queue(
        self, participation, hops, call
    ):
        """CALL-247."""
        host, guest, *_ = call
        room_id = room_of(host)
        rendered, entered = asyncio.Event(), asyncio.Event()
        rendering_sentence = asyncio.create_task(
            participation.speak(GUEST, room_id, "Eins", still_rendering(rendered, entered))
        )
        await entered.wait()
        known = asyncio.all_tasks()
        await talks_over(participation, hops, room_id, guest.peer_id)
        rendered.set()
        await announced_since(known)

        await turn_ends(participation, hops, room_id, guest.peer_id)
        answered = await rendering_sentence
        await announced_since(known)

        assert (answered, len(voice_ids(host)), went_on_of(participation, room_id)) == (
            SpeakStarted.SPOKEN,
            1,
            "1",
        )

    async def test_call_247_a_voice_failure_during_the_hold_does_not_keep_the_queue_from_playing(
        self, participation, hops, call
    ):
        """CALL-247, CALL-199."""
        host, guest, *_ = call
        room_id = room_of(host)
        streamed = StreamedSentence()
        await participation.speak(GUEST, room_id, "Eins", streamed.render)
        waiting = asyncio.create_task(participation.speak(GUEST, room_id, "Zwei", rendering()))
        await settled()
        await talks_over(participation, hops, room_id, guest.peer_id, seats=(host, guest))
        await streamed.breaks_off(VoiceFailure.CUT)

        await turn_ends(participation, hops, room_id, guest.peer_id)

        assert (await waiting, len(voice_ids(host))) == (SpeakStarted.SPOKEN, 2)

    async def test_call_247_a_person_who_begins_before_the_scheduled_go_on_runs_keeps_the_hold(
        self, participation, hops, call, member_hearing
    ):
        """CALL-247."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        hears_the_host(member_hearing, call)
        hosts_hop = await hops.of(host.peer_id)
        participation.speech.turn_ended(await hops.of(guest.peer_id))

        participation.person_started(hosts_hop)
        await participation.voice_lasted(room_id, host.peer_id)
        await settled()

        assert (hold_id(window_of(participation, room_id)), went_on_of(participation, room_id), continues(host)) == (
            "1",
            None,
            [],
        )

    async def test_call_211_212_the_hold_ends_as_went_on_and_the_line_carries_its_id(
        self, participation, hops, call, capsys
    ):
        """CALL-211, CALL-212."""
        _, guest, *_ = call
        with configured("hopin"):
            room_id = await hold_of_a_playing_sentence(participation, hops, call)

            await turn_ends(participation, hops, room_id, guest.peer_id)

        [line] = hold_lines(capsys)
        assert (line["reason"], line["hold_id"]) == (HoldEnd.WENT_ON.value, "1")


class TestTheHoldThatWentOn:
    async def test_call_248_went_on_stays_over_a_later_hold_with_a_word_and_a_later_one_replaces_it(
        self, participation, hops, call
    ):
        """CALL-248, CALL-222."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        await turn_ends(participation, hops, room_id, guest.peer_id)
        await talks_over(participation, hops, room_id, guest.peer_id, seats=(host, guest))
        participation.speech.words_heard(room_id, guest.peer_id, "Moment")
        await turn_ends(participation, hops, room_id, guest.peer_id)
        with_a_word = (hold_id(window_of(participation, room_id)), went_on_of(participation, room_id))
        await participation.continue_speaking(GUEST, room_id, NamedHold("2"))
        await talks_over(participation, hops, room_id, guest.peer_id, seats=(host, guest))

        await turn_ends(participation, hops, room_id, guest.peer_id)

        assert (with_a_word, went_on_of(participation, room_id)) == (("2", "1"), "3")

    async def test_call_248_went_on_stays_across_a_pause(self, participation, hops, call):
        """CALL-248."""
        _, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        await turn_ends(participation, hops, room_id, guest.peer_id)

        await guest.drop()

        assert went_on_of(participation, room_id) == "1"

    async def test_call_248_a_new_generation_carries_none(self, participation, hops, call):
        """CALL-248."""
        _, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        await turn_ends(participation, hops, room_id, guest.peer_id)
        generation = window_of(participation, room_id).generation
        await participation.leave(GUEST, room_id)

        await participation.dial_in(GUEST, room_id, "Mozart")

        window = window_of(participation, room_id)
        assert (went_on_id(window), window.generation != generation) == (None, True)

    async def test_call_215_a_continue_with_the_old_id_is_refused_not_interrupted(self, participation, hops, call):
        """CALL-215."""
        _, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        await turn_ends(participation, hops, room_id, guest.peer_id)

        refused = await participation.continue_speaking(GUEST, room_id, NamedHold("1"))

        assert refused == ContinueSpeakingRefusal.NOT_INTERRUPTED

    async def test_call_215_247_a_speak_over_the_go_on_is_refused_and_a_stop_with_the_old_id_changes_nothing(
        self, participation, hops, call
    ):
        """CALL-215, CALL-247."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        rendered, entered = asyncio.Event(), asyncio.Event()
        speaking_over = asyncio.create_task(
            participation.speak(GUEST, room_id, "Zwei", still_rendering(rendered, entered), interrupted=NamedHold("1"))
        )
        await entered.wait()
        await turn_ends(participation, hops, room_id, guest.peer_id)
        rendered.set()

        stopped = await participation.stop_speaking(GUEST, room_id, "1")

        assert (await speaking_over, stopped, sounds(host)) == (
            SpeakRefusal.NOT_INTERRUPTED,
            StopSpeakingRefusal.NOT_INTERRUPTED,
            [VOICE.value, HELD.value, CONTINUED.value],
        )

    async def test_call_249_a_lasting_voice_afterwards_holds_again_under_a_new_id(self, participation, hops, call):
        """CALL-249, CALL-222."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        await turn_ends(participation, hops, room_id, guest.peer_id)

        await talks_over(participation, hops, room_id, guest.peer_id, seats=(host, guest))

        window = window_of(participation, room_id)
        assert (hold_id(window), went_on_id(window), [len(seat.frames(HELD)) for seat in (host, guest)]) == (
            "2",
            "1",
            [2, 2],
        )


async def the_agent_leaves(participation, guest, room_id):
    await participation.leave(GUEST, room_id)


async def the_sponsor_pauses(participation, guest, room_id):
    await guest.drop()


class TestAHoldThatEndsAnotherWay:
    @pytest.mark.parametrize(
        ("ends", "window_after"),
        [
            pytest.param(the_agent_leaves, None, id="the agent leaves"),
            pytest.param(the_sponsor_pauses, (None, None), id="the sponsor pauses"),
        ],
    )
    async def test_call_249_the_end_of_a_wordless_hold_sets_no_went_on(
        self, participation, hops, call, ends, window_after
    ):
        """CALL-249, CALL-200."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)

        await ends(participation, guest, room_id)
        await settled()

        window = window_of(participation, room_id)
        assert (None if window is None else (window.interrupted, window.went_on), continues(host)) == (
            window_after,
            [],
        )
