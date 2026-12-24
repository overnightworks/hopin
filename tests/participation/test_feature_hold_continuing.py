"""A person the agent hears keeps speaking over a sentence of the agent, and the agent continues or stops at the
hold, at participation's real feature and the agents library's real record of who may hear whom."""

import asyncio

import pytest
from agents.member import ContinueSpeakingRefusal, SpeakRefusal

from hopin.participation.vocabulary import (
    AgentRefusal,
    NamedHold,
    SpeakStarted,
)
from tests.participation.support.people import person_named, room_of
from tests.participation.support.speaking import (
    CONTINUED,
    GUEST,
    HELD,
    LONG,
    SENTENCE_MS,
    VOICE,
    StreamedSentence,
    announced_since,
    continues,
    continues_after_the_talk_over,
    hears_the_host,
    hold_of_a_playing_sentence,
    hold_with_a_sentence_waiting,
    holds,
    rendering,
    seats_stop,
    sounds,
    speak,
    standing,
    still_rendering,
    talks_over,
    turn_ends,
    voice_ids,
    voicing,
    window_texts,
)
from tests.support.settling import until_every_other_task_is_blocked

pytestmark = [pytest.mark.integration, pytest.mark.asyncio, pytest.mark.hears]


HOLD_ENDINGS = [
    pytest.param(continues_after_the_talk_over, id="a continue after the talk-over"),
    pytest.param(
        lambda participation, hops, room_id, seat: turn_ends(participation, hops, seat),
        id="the hold going on by itself",
    ),
]


class TestContinuingSpeaking:
    async def test_call_213_the_hold_leaves_the_window_in_the_step_in_which_the_last_turn_of_the_talk_over_ends(
        self, participation, hops, call, window_changes
    ):
        """CALL-70, CALL-213, CALL-246."""
        guest = call[1]
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        continuing = asyncio.create_task(participation.continue_speaking(GUEST, room_id, NamedHold("1")))
        await until_every_other_task_is_blocked()
        participation.speech.words_heard(room_id, guest.peer_id, "Moment")
        window_changes.clear()

        participation.speech.turn_ended(await hops.of(guest.peer_id))

        assert (standing(participation, room_id), window_changes) == ((None, None), [(GUEST, room_id)] * 2)
        assert await continuing is None

    @pytest.mark.parametrize("ends_the_hold", HOLD_ENDINGS)
    async def test_call_70_every_seat_is_told_the_hold_then_the_continue_and_no_stop_in_between(
        self, participation, hops, call, ends_the_hold
    ):
        """CALL-70, CALL-217, CALL-247."""
        host, guest, mozart, _ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)

        await ends_the_hold(participation, hops, room_id, guest.peer_id)

        assert [(sounds(seat), continues(seat)) for seat in (host, guest)] == [
            ([VOICE.value, HELD.value, CONTINUED.value], [mozart.agent_id])
        ] * 2

    async def test_call_70_the_held_sentence_ends_when_the_time_it_played_has_run_out(
        self, participation, hops, call, scheduler
    ):
        """CALL-70, CALL-218."""
        host, guest, *_ = call
        room_id = room_of(host)
        await speak(participation, "Eins", room_id=room_id)
        await scheduler.advance(0.25)
        await talks_over(participation, hops, room_id, guest.peer_id, seats=(host, guest))
        await scheduler.advance(100)
        await continues_after_the_talk_over(participation, hops, room_id, guest.peer_id)

        await scheduler.advance(1.15)
        before_its_end = window_texts(participation, GUEST, room_id)
        await scheduler.advance(0.2)

        assert (before_its_end, window_texts(participation, GUEST, room_id)) == ([], [("Eins", True, False)])

    @pytest.mark.parametrize("streamed_at", ["during the hold", "after the continue"])
    async def test_call_70_a_sentence_still_streaming_at_the_hold_ends_when_the_time_it_played_has_run_out(
        self, participation, hops, call, scheduler, streamed_at
    ):
        """CALL-70, CALL-218, CALL-219: the time held between two chunks of the sound is none it has played."""
        host, guest, *_ = call
        room_id = room_of(host)
        streamed = StreamedSentence()
        await participation.speak(GUEST, room_id, "Eins", voicing(streamed.render))
        await scheduler.advance(0.5)
        await talks_over(participation, hops, room_id, guest.peer_id, seats=(host, guest))
        if streamed_at == "during the hold":
            await streamed.chunk(b"more")
            await scheduler.advance(100)
            await streamed.chunk(b"last")
            await streamed.ends_after(SENTENCE_MS)
        await scheduler.advance(100)
        await continues_after_the_talk_over(participation, hops, room_id, guest.peer_id)
        if streamed_at == "after the continue":
            await streamed.ends_after(SENTENCE_MS)

        await scheduler.advance(0.9)
        before_its_end = window_texts(participation, GUEST, room_id)
        await scheduler.advance(0.2)

        assert (before_its_end, window_texts(participation, GUEST, room_id)) == ([], [("Eins", True, False)])

    @pytest.mark.parametrize("ends_the_hold", HOLD_ENDINGS)
    async def test_call_70_the_queue_plays_after_the_continued_sentence(
        self, participation, hops, call, scheduler, ends_the_hold
    ):
        """CALL-70, CALL-214, CALL-247."""
        host, guest, *_ = call
        room_id, [waiting] = await hold_with_a_sentence_waiting(
            participation, hops, call, "Eins", ["Zwei"], render=rendering()
        )
        await ends_the_hold(participation, hops, room_id, guest.peer_id)
        before_its_end = (waiting.done(), len(voice_ids(host)))

        await scheduler.advance(2 * SENTENCE_MS / 1000)

        assert (before_its_end, await waiting, len(voice_ids(host))) == ((False, 1), SpeakStarted.SPOKEN, 2)

    async def test_call_70_a_hold_over_a_sentence_that_never_started_lets_the_queue_start_at_the_continue(
        self, participation, hops, call
    ):
        """CALL-70, CALL-220."""
        host, guest, *_ = call
        room_id = room_of(host)
        rendered, entered = asyncio.Event(), asyncio.Event()
        rendering_sentence = asyncio.create_task(
            participation.speak(GUEST, room_id, "Eins", voicing(still_rendering(rendered, entered)))
        )
        await entered.wait()
        known = asyncio.all_tasks()
        await talks_over(participation, hops, room_id, guest.peer_id)
        rendered.set()
        await announced_since(known)

        continued = await continues_after_the_talk_over(participation, hops, room_id, guest.peer_id)
        answered = await rendering_sentence
        await announced_since(known)

        assert (continued, answered, len(voice_ids(host)), standing(participation, room_id)) == (
            None,
            SpeakStarted.SPOKEN,
            1,
            (None, None),
        )

    async def test_call_70_a_continue_while_the_only_sentence_still_renders_ends_the_hold_and_it_plays_when_rendered(
        self, participation, hops, call
    ):
        """CALL-70."""
        host, guest, *_ = call
        room_id = room_of(host)
        rendered, entered = asyncio.Event(), asyncio.Event()
        rendering_sentence = asyncio.create_task(
            participation.speak(GUEST, room_id, "Eins", voicing(still_rendering(rendered, entered)))
        )
        await entered.wait()
        await talks_over(participation, hops, room_id, guest.peer_id)

        continued = await continues_after_the_talk_over(participation, hops, room_id, guest.peer_id)
        rendered.set()

        assert (continued, await rendering_sentence, standing(participation, room_id)) == (
            None,
            SpeakStarted.SPOKEN,
            (None, None),
        )

    @pytest.mark.parametrize("interrupted", ["0", "2", "x"])
    async def test_call_70_a_continue_that_names_another_hold_is_refused_and_changes_nothing(
        self, participation, hops, call, interrupted
    ):
        """CALL-70, CALL-215."""
        host, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)

        refused = await participation.continue_speaking(GUEST, room_id, NamedHold(interrupted))

        assert (refused, standing(participation, room_id), continues(host)) == (
            ContinueSpeakingRefusal.NOT_INTERRUPTED,
            ("1", False),
            [],
        )

    @pytest.mark.parametrize("sentence_plays", [True, False], ids=["a sentence plays", "the agent never spoke"])
    async def test_call_70_a_continue_while_no_hold_stands_is_refused_not_interrupted(
        self, participation, call, sentence_plays
    ):
        """CALL-70, CALL-215."""
        host, *_ = call
        room_id = room_of(host)
        if sentence_plays:
            await speak(participation, room_id=room_id, render=LONG)

        refused = await participation.continue_speaking(GUEST, room_id, NamedHold("1"))

        assert (refused, continues(host)) == (ContinueSpeakingRefusal.NOT_INTERRUPTED, [])

    async def test_call_70_a_speak_with_the_hold_that_a_continue_ended_meanwhile_is_refused_not_interrupted(
        self, participation, hops, call
    ):
        """CALL-70, CALL-197."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        rendered, entered = asyncio.Event(), asyncio.Event()
        speaking_over = asyncio.create_task(
            participation.speak(
                GUEST, room_id, "Zwei", voicing(still_rendering(rendered, entered)), interrupted=NamedHold("1")
            )
        )
        await entered.wait()
        await continues_after_the_talk_over(participation, hops, room_id, guest.peer_id)

        rendered.set()

        assert (await speaking_over, sounds(host)) == (
            SpeakRefusal.NOT_INTERRUPTED,
            [VOICE.value, HELD.value, CONTINUED.value],
        )

    async def test_call_70_a_continue_of_an_agent_with_no_active_place_is_refused(self, participation, call):
        """CALL-70, CALL-216."""
        host, *_ = call

        refused = await participation.continue_speaking(person_named("stranger"), room_of(host), NamedHold("1"))

        assert refused == AgentRefusal.GONE

    async def test_call_70_a_continue_while_the_talk_over_speaks_waits_and_their_words_hold_no_new_hold(
        self, participation, hops, call
    ):
        """CALL-70, CALL-221, CALL-253, CALL-263."""
        host, guest, mozart, _ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        continuing = asyncio.create_task(participation.continue_speaking(GUEST, room_id, NamedHold("1")))
        await until_every_other_task_is_blocked()

        participation.speech.words_heard(room_id, guest.peer_id, "weiter")
        waiting = (continuing.done(), standing(participation, room_id), holds(host), continues(host))
        participation.speech.turn_ended(await hops.of(guest.peer_id))
        answered = await continuing
        await until_every_other_task_is_blocked()

        assert (waiting, answered, standing(participation, room_id), holds(host), continues(host)) == (
            (False, ("1", False), [mozart.agent_id], []),
            None,
            (None, None),
            [mozart.agent_id],
            [mozart.agent_id],
        )

    async def test_call_70_a_person_who_starts_afresh_holds_the_agent_again_under_a_new_id_and_every_seat_hears_it(
        self, participation, hops, call
    ):
        """CALL-70, CALL-201, CALL-222."""
        host, guest, mozart, _ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        await continues_after_the_talk_over(participation, hops, room_id, guest.peer_id)

        await talks_over(participation, hops, room_id, guest.peer_id, seats=(host, guest))

        assert (standing(participation, room_id), [holds(seat) for seat in (host, guest)]) == (
            ("2", False),
            [[mozart.agent_id] * 2] * 2,
        )

    async def test_call_70_a_person_below_the_bound_when_the_choice_plays_holds_the_agent_again_once_their_voice_lasts(
        self, participation, hops, call, member_hearing
    ):
        """CALL-70, CALL-201, CALL-221."""
        host, guest, mozart, _ = call
        hears_the_host(member_hearing, call)
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        participation.person_started(await hops.of(host.peer_id))

        await continues_after_the_talk_over(participation, hops, room_id, guest.peer_id)
        playing = standing(participation, room_id)
        await participation.voice_lasted(room_id, host.peer_id)
        await seats_stop(host, guest)

        assert (playing, standing(participation, room_id), [holds(seat) for seat in (host, guest)]) == (
            (None, None),
            ("2", False),
            [[mozart.agent_id] * 2] * 2,
        )

    async def test_call_70_the_second_hold_is_continued_under_its_own_id_only(self, participation, hops, call):
        """CALL-70, CALL-222."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        await continues_after_the_talk_over(participation, hops, room_id, guest.peer_id)
        await talks_over(participation, hops, room_id, guest.peer_id, seats=(host, guest))

        stale = await participation.continue_speaking(GUEST, room_id, NamedHold("1"))
        continued = await continues_after_the_talk_over(participation, hops, room_id, guest.peer_id, "2")

        assert (stale, continued, len(continues(host))) == (ContinueSpeakingRefusal.NOT_INTERRUPTED, None, 2)
