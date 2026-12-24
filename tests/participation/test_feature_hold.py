"""A person the agent hears whose voice lasts the bound while a sentence of the agent plays or waits holds the agent,
and the hold states where it stopped it, at participation's real feature and the agents library's real record of who
may hear whom."""

import asyncio

import pytest
import pytest_asyncio
from agents.member import (
    CONTINUE_SPEAKING_TOOL,
    STOP_SPEAKING_TOOL,
    DroppedSpeaking,
    HoldPlace,
    HoldPoint,
    SpeakRefusal,
    StopSpeakingRefusal,
)

from hopin.agent.tools import CALL_KIND, participation_tools
from hopin.participation.participants import Caller
from hopin.participation.vocabulary import (
    HOLD_REPORT_BOUND_SECONDS,
    SENTENCES_WAITING_PER_AGENT,
    AgentRefusal,
    NamedHold,
    SpeakStarted,
    VoiceFailure,
)
from hopin.signaling.transition import Calls
from tests.participation.support.people import person_named, room_of
from tests.participation.support.speaking import (
    CONTINUED,
    HELD,
    HOST,
    LONG,
    SENTENCE_MS,
    STOP,
    VOICE,
    StreamedSentence,
    announced_since,
    continues_after_the_talk_over,
    ends_a_turn_with_a_word,
    hold_id,
    hold_of_a_playing_sentence,
    hold_with_a_sentence_waiting,
    holds,
    rendering,
    renders_failing,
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
from tests.signaling.support.browsers import HeldWrite
from tests.support.settling import until_every_other_task_is_blocked

pytestmark = [pytest.mark.integration, pytest.mark.asyncio, pytest.mark.hears]

GUEST = person_named("guest")


class TestAPersonStartsSpeaking:
    async def test_call_69_a_person_starting_to_speak_where_no_sentence_plays_commits_no_transition(
        self, participation, hops, call, monkeypatch
    ):
        """CALL-69, CALL-173."""
        host, guest, *_ = call
        committed = []
        commit = Calls.commit_in_room

        async def noting(store, room_id, change):
            committed.append(change)
            return await commit(store, room_id, change)

        monkeypatch.setattr(Calls, "commit_in_room", noting)

        await talks_over(participation, hops, room_of(host), guest.peer_id)

        assert (committed, holds(host)) == ([], [])

    async def test_call_69_every_seat_is_told_the_hold_once_and_no_stop(self, participation, hops, call):
        """CALL-69."""
        host, guest, mozart, _ = call
        room_id = room_of(host)
        await speak(participation, room_id=room_id, render=LONG)

        await talks_over(participation, hops, room_id, guest.peer_id)

        assert [(holds(seat), stops(seat)) for seat in (host, guest)] == [([mozart.agent_id], [])] * 2

    async def test_call_69_every_seat_is_told_the_hold_also_when_no_sentence_had_started(
        self, participation, hops, call
    ):
        """CALL-69, CALL-179."""
        host, guest, mozart, _ = call
        room_id = room_of(host)
        rendered, entered = asyncio.Event(), asyncio.Event()
        rendering_sentence = asyncio.create_task(
            participation.speak(GUEST, room_id, "Eins", voicing(still_rendering(rendered, entered)))
        )
        try:
            await entered.wait()

            await talks_over(participation, hops, room_id, guest.peer_id)

            assert [holds(seat) for seat in (host, guest)] == [[mozart.agent_id]] * 2
        finally:
            rendering_sentence.cancel()

    async def test_call_69_the_sentence_that_waits_does_not_start_when_the_played_one_would_have_ended(
        self, participation, hops, call, scheduler
    ):
        """CALL-69, CALL-181."""
        host, guest, *_ = call
        room_id = room_of(host)
        await speak(participation, "Eins", room_id=room_id)
        waiting = await waiting_to_speak(participation, "Zwei", room_id=room_id)
        await talks_over(participation, hops, room_id, guest.peer_id, seats=(host, guest))

        await scheduler.advance(10 * SENTENCE_MS / 1000)

        assert (waiting.done(), len(voice_ids(host)), window_texts(participation, GUEST, room_id)) == (False, 1, [])

    async def test_call_69_a_sentence_still_rendering_counts_as_waiting_and_does_not_start_while_held(
        self, participation, hops, call
    ):
        """CALL-69, CALL-171."""
        host, guest, *_ = call
        room_id = room_of(host)
        rendered, entered = asyncio.Event(), asyncio.Event()
        rendering_sentence = asyncio.create_task(
            participation.speak(GUEST, room_id, "Eins", voicing(still_rendering(rendered, entered)))
        )
        try:
            await entered.wait()
            await talks_over(participation, hops, room_id, guest.peer_id)

            rendered.set()
            await until_every_other_task_is_blocked()

            assert (standing(participation, room_id), rendering_sentence.done(), voice_ids(host), stops(host)) == (
                ("1", False),
                False,
                [],
                [],
            )
        finally:
            rendering_sentence.cancel()

    async def test_call_69_a_hold_over_a_playing_sentence_without_marks_states_the_sentence_and_no_heard_to(
        self, participation, hops, call
    ):
        """CALL-69, CALL-176."""
        room_id = await hold_of_a_playing_sentence(participation, hops, call, "Guten Tag")

        interrupted = participation.read_window(GUEST, room_id).interrupted

        assert interrupted.place == HoldPlace(at=HoldPoint.IN_SENTENCE, sentence="Guten Tag")

    async def test_call_69_a_hold_over_a_sentence_that_only_renders_states_between_sentences(
        self, participation, hops, call
    ):
        """CALL-69, CALL-177."""
        host, guest, *_ = call
        room_id = room_of(host)
        rendered, entered = asyncio.Event(), asyncio.Event()
        rendering_sentence = asyncio.create_task(
            participation.speak(GUEST, room_id, "Eins", voicing(still_rendering(rendered, entered)))
        )
        try:
            await entered.wait()

            await talks_over(participation, hops, room_id, guest.peer_id)

            interrupted = participation.read_window(GUEST, room_id).interrupted
            assert interrupted.place == HoldPlace(at=HoldPoint.BETWEEN_SENTENCES)
        finally:
            rendering_sentence.cancel()

    async def test_call_69_the_place_stays_as_it_was_while_the_hold_stands(self, participation, hops, call):
        """CALL-69, CALL-178."""
        _, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call, "Guten Tag")
        first = participation.read_window(GUEST, room_id).interrupted.place
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)

        await talks_over(participation, hops, room_id, guest.peer_id)

        assert participation.read_window(GUEST, room_id).interrupted.place == first

    async def test_call_69_nothing_is_held_while_the_agent_is_silent(self, participation, hops, call):
        """CALL-69, CALL-173."""
        host, guest, *_ = call
        room_id = room_of(host)

        await talks_over(participation, hops, room_id, guest.peer_id)

        assert (standing(participation, room_id), stops(host)) == ((None, None), [])

    async def test_call_69_an_agent_that_does_not_hear_the_person_is_not_held(self, participation, hops, call):
        """CALL-69."""
        host, guest, *_ = call
        room_id = room_of(host)
        await speak(participation, room_id=room_id, render=LONG, who=HOST)

        await talks_over(participation, hops, room_id, guest.peer_id, seats=(host, guest))

        assert (standing(participation, room_id, HOST), stops(host), holds(host)) == ((None, None), [], [])

    async def test_call_69_a_person_starting_while_the_agent_is_held_opens_no_second_hold_and_tells_no_second_frame(
        self, participation, hops, call
    ):
        """CALL-69, CALL-184."""
        host, guest, mozart, _ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)

        await talks_over(participation, hops, room_id, guest.peer_id)

        assert (standing(participation, room_id), holds(host), stops(host)) == (("1", False), [mozart.agent_id], [])

    async def test_call_69_the_hold_outlives_its_record_and_a_person_starting_afresh_opens_no_new_hold(
        self, participation, hops, call
    ):
        """CALL-69, CALL-184."""
        _, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        gone = participation.read_window(GUEST, room_id)

        await talks_over(participation, hops, room_id, guest.peer_id)

        window = participation.read_window(GUEST, room_id)
        assert (hold_id(gone), gone.talked_over, hold_id(window), window.talked_over.id) == ("1", None, "1", "2")

    async def test_call_69_a_hold_with_a_heard_word_stays_and_no_timer_ends_it(
        self, participation, hops, call, scheduler
    ):
        """CALL-69, CALL-187."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)

        await scheduler.advance(10 * SENTENCE_MS / 1000)

        assert (
            hold_id(participation.read_window(GUEST, room_id)),
            window_texts(participation, GUEST, room_id),
            len(voice_ids(host)),
        ) == ("1", [], 1)


class TestASpeakWhileHeld:
    @pytest.mark.parametrize(
        ("interrupted", "refusal"),
        [
            pytest.param(None, SpeakRefusal.HELD, id="no id"),
            pytest.param("0", SpeakRefusal.NOT_INTERRUPTED, id="an id before the hold"),
            pytest.param("2", SpeakRefusal.NOT_INTERRUPTED, id="an id after the hold"),
            pytest.param("x", SpeakRefusal.NOT_INTERRUPTED, id="an id that is no number"),
        ],
    )
    async def test_call_69_a_speak_that_names_no_hold_or_another_is_refused_and_changes_nothing(
        self, participation, hops, call, interrupted, refusal
    ):
        """CALL-69, CALL-148, CALL-191, CALL-246."""
        host, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)

        refused = await speak(participation, "Zwei", room_id=room_id, interrupted=interrupted)

        assert (refused, hold_id(participation.read_window(GUEST, room_id)), len(voice_ids(host))) == (
            refusal,
            "1",
            1,
        )

    async def test_call_69_a_speak_with_an_id_while_no_hold_stands_is_refused_not_interrupted(
        self, participation, call
    ):
        """CALL-69."""
        host, *_ = call

        refused = await speak(participation, room_id=room_of(host), interrupted="1")

        assert refused == SpeakRefusal.NOT_INTERRUPTED

    async def test_call_69_a_speak_with_the_hold_enters_the_cut_line_first_then_plays_once_the_talk_over_has_ended(
        self, participation, hops, call
    ):
        """CALL-69, CALL-196, CALL-246, CALL-253."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call, "Eins")
        voice_before = voice_ids(host)

        answered = await speak(
            participation, "Zwei", room_id=room_id, interrupted="1", after=await hops.of(guest.peer_id)
        )

        assert (
            answered,
            hold_id(participation.read_window(GUEST, room_id)),
            window_texts(participation, GUEST, room_id),
        ) == (SpeakStarted.SPOKEN, None, [("Eins", True, True)])
        assert (len(voice_ids(host)), voice_ids(host)[: len(voice_before)]) == (2, voice_before)

    async def test_call_69_a_speak_with_the_hold_plays_after_the_talk_over_although_the_queue_behind_it_is_full(
        self, participation, hops, call
    ):
        """CALL-69, CALL-196, CALL-253."""
        host, guest, *_ = call
        room_id = room_of(host)
        await speak(participation, room_id=room_id, render=LONG)
        for _ in range(SENTENCES_WAITING_PER_AGENT):
            await waiting_to_speak(participation, room_id=room_id, render=LONG)
        await talks_over(participation, hops, room_id, guest.peer_id, seats=(host, guest))

        answered = await speak(
            participation, "Zwei", room_id=room_id, interrupted="1", after=await hops.of(guest.peer_id)
        )

        assert answered == SpeakStarted.SPOKEN

    async def test_call_69_a_speak_with_the_hold_answers_the_queued_speaks_stopped(self, participation, hops, call):
        """CALL-69, CALL-196."""
        room_id, [waiting] = await hold_with_a_sentence_waiting(participation, hops, call)

        await speak(participation, "Drei", room_id=room_id, interrupted="1", after=await hops.of(call[1].peer_id))

        assert await waiting == SpeakRefusal.STOPPED

    async def test_call_69_a_speak_the_agents_contract_refuses_leaves_the_hold_and_its_rest(
        self, participation, hops, call
    ):
        """CALL-69, CALL-137, CALL-192."""
        room_id = await hold_of_a_playing_sentence(participation, hops, call)

        refused = await participation.speak(GUEST, room_id, "   ", None, interrupted=NamedHold("1"))

        assert (refused, hold_id(participation.read_window(GUEST, room_id))) == (AgentRefusal.UNAVAILABLE, "1")


class TestAStopWhileHeld:
    @pytest.mark.parametrize("interrupted", ["1", None], ids=["with the standing id", "with none"])
    async def test_call_69_a_stop_ends_the_hold_silent_and_answers_the_text_of_the_cut_sentence(
        self, participation, hops, call, interrupted
    ):
        """CALL-69, CALL-148, CALL-194."""
        room_id = await hold_of_a_playing_sentence(participation, hops, call, "Guten Tag")

        answered = await participation.stop_speaking(GUEST, room_id, interrupted)

        assert (answered, hold_id(participation.read_window(GUEST, room_id))) == ("Guten Tag", None)
        assert window_texts(participation, GUEST, room_id) == [("Guten Tag", True, True)]

    async def test_call_69_a_stop_of_a_hold_with_no_started_sentence_answers_dropped_and_enters_no_line(
        self, participation, hops, call
    ):
        """CALL-69, CALL-194, CALL-198."""
        host, guest, *_ = call
        room_id = room_of(host)
        rendered, entered = asyncio.Event(), asyncio.Event()
        rendering_sentence = asyncio.create_task(
            participation.speak(GUEST, room_id, "Eins", voicing(still_rendering(rendered, entered)))
        )
        await entered.wait()
        await talks_over(participation, hops, room_id, guest.peer_id)

        answered = await participation.stop_speaking(GUEST, room_id, "1")
        rendered.set()

        assert (
            answered,
            hold_id(participation.read_window(GUEST, room_id)),
            window_texts(participation, GUEST, room_id),
            await rendering_sentence,
        ) == (DroppedSpeaking(dropped=True), None, [], SpeakRefusal.STOPPED)

    async def test_call_69_a_stop_with_a_stale_id_is_refused_not_interrupted_and_changes_nothing(
        self, participation, hops, call
    ):
        """CALL-69, CALL-195."""
        room_id = await hold_of_a_playing_sentence(participation, hops, call)

        refused = await participation.stop_speaking(GUEST, room_id, "7")

        assert (refused, hold_id(participation.read_window(GUEST, room_id))) == (
            StopSpeakingRefusal.NOT_INTERRUPTED,
            "1",
        )

    @pytest.mark.parametrize("sentence_plays", [True, False], ids=["a sentence plays", "the agent never spoke"])
    async def test_call_69_a_stop_with_an_id_while_no_hold_stands_is_refused_not_interrupted(
        self, participation, call, sentence_plays
    ):
        """CALL-69, CALL-195."""
        host, *_ = call
        room_id = room_of(host)
        if sentence_plays:
            await speak(participation, room_id=room_id, render=LONG)

        refused = await participation.stop_speaking(GUEST, room_id, "1")

        assert refused == StopSpeakingRefusal.NOT_INTERRUPTED

    async def test_call_69_a_stop_drops_the_queue_behind_the_hold(self, participation, hops, call):
        """CALL-69."""
        room_id, [waiting] = await hold_with_a_sentence_waiting(participation, hops, call)

        await participation.stop_speaking(GUEST, room_id, "1")

        assert await waiting == SpeakRefusal.STOPPED


class TestAStopThatOnlyDropsDuringAHold:
    async def test_call_69_a_stop_that_drops_without_a_cut_ends_the_sound_in_every_seat(
        self, participation, hops, call
    ):
        """CALL-69, CALL-193, CALL-246."""
        host, guest, mozart, _ = call
        room_id = room_of(host)
        rendered, entered = asyncio.Event(), asyncio.Event()
        rendering_sentence = asyncio.create_task(
            participation.speak(GUEST, room_id, "Eins", voicing(still_rendering(rendered, entered)))
        )
        await entered.wait()
        await talks_over(participation, hops, room_id, guest.peer_id)

        answered = await participation.stop_speaking(GUEST, room_id, "1")
        rendered.set()
        await rendering_sentence

        assert (answered, [stops(seat) for seat in (host, guest)]) == (
            DroppedSpeaking(dropped=True),
            [[mozart.agent_id]] * 2,
        )


class TestTheStopToolOverAHoldWithNoStartedSentence:
    async def test_call_69_it_answers_dropped_true_through_the_tool(self, participation, hops, call):
        """CALL-69."""
        host, guest, *_ = call
        room_id = room_of(host)
        rendered, entered = asyncio.Event(), asyncio.Event()
        rendering_sentence = asyncio.create_task(
            participation.speak(GUEST, room_id, "Eins", voicing(still_rendering(rendered, entered)))
        )
        try:
            await entered.wait()
            await talks_over(participation, hops, room_id, guest.peer_id)
            [stop] = [
                tool
                for tool in participation_tools(lambda: participation, None)
                if tool.declaration.name == STOP_SPEAKING_TOOL
            ]

            answered = await stop.handler(Caller(GUEST), {"place": {"kind": CALL_KIND, "id": room_id}})

            assert (answered.is_error, answered.content) == (False, '{"dropped":true}')
        finally:
            rendering_sentence.cancel()


class TestTheContinueTool:
    async def test_call_70_it_refuses_not_active_for_a_place_that_is_no_call(self, participation):
        """CALL-70."""
        [continue_tool] = [
            tool
            for tool in participation_tools(lambda: participation, None)
            if tool.declaration.name == CONTINUE_SPEAKING_TOOL
        ]

        answered = await continue_tool.handler(
            Caller(GUEST), {"place": {"kind": "elsewhere", "id": "1"}, "interrupted": "1"}
        )

        assert (answered.is_error, answered.content) == (True, '{"refused":"not_active"}')


class TestTheToolsWithTheSponsorParked:
    @pytest.mark.parametrize(
        ("tool_name", "arguments"),
        [(STOP_SPEAKING_TOOL, {}), (CONTINUE_SPEAKING_TOOL, {"interrupted": "1"})],
    )
    async def test_call_69_70_the_tool_refuses_not_active_while_the_sponsor_is_parked(
        self, participation, call, tool_name, arguments
    ):
        """CALL-69, CALL-70."""
        host, guest, *_ = call
        room_id = room_of(host)
        [tool] = [
            tool for tool in participation_tools(lambda: participation, None) if tool.declaration.name == tool_name
        ]
        await guest.drop()

        answered = await tool.handler(Caller(GUEST), {"place": {"kind": CALL_KIND, "id": room_id}, **arguments})

        assert (answered.is_error, answered.content) == (True, '{"refused":"not_active"}')


class TestTheHoldEnds:
    async def test_call_69_a_voice_failure_while_held_enters_the_started_sentence_cut_and_the_hold_stands(
        self, participation, hops, call
    ):
        """CALL-69, CALL-199."""
        host, guest, *_ = call
        room_id = room_of(host)
        streamed = StreamedSentence()
        await participation.speak(GUEST, room_id, "Eins", voicing(streamed.render))
        await talks_over(participation, hops, room_id, guest.peer_id, seats=(host, guest))

        await streamed.breaks_off(VoiceFailure.CUT)

        assert (hold_id(participation.read_window(GUEST, room_id)), window_texts(participation, GUEST, room_id)) == (
            "1",
            [("Eins", True, True)],
        )

    async def test_call_69_a_held_sentence_whose_sound_runs_out_changes_nothing_and_the_hold_stands(
        self, participation, hops, call, scheduler
    ):
        """CALL-69, CALL-187."""
        host, guest, *_ = call
        room_id = room_of(host)
        streamed = StreamedSentence()
        await participation.speak(GUEST, room_id, "Eins", voicing(streamed.render))
        await talks_over(participation, hops, room_id, guest.peer_id, seats=(host, guest))

        await streamed.ends_after(SENTENCE_MS)
        await scheduler.advance(10 * SENTENCE_MS / 1000)

        assert (hold_id(participation.read_window(GUEST, room_id)), window_texts(participation, GUEST, room_id)) == (
            "1",
            [],
        )

    async def test_call_69_a_pause_ends_the_hold_and_the_cut_line_enters(self, participation, hops, call):
        """CALL-69, CALL-200."""
        _, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)

        await guest.drop()

        window = participation.read_window(GUEST, room_id)
        assert (window.interrupted, [(line.text, line.cut) for line in window.lines]) == (None, [("Guten Tag", True)])

    async def test_call_69_a_cut_line_is_never_marked_continues(self, participation, hops, call):
        """CALL-69, CALL-198."""
        _, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)

        await guest.drop()

        window = participation.read_window(GUEST, room_id)
        assert [(line.cut, line.continues) for line in window.lines] == [(True, False)]

    async def test_call_69_a_hold_that_arises_while_the_line_is_announced_still_gives_the_seats_the_voice_behind_it(
        self, participation, hops, call
    ):
        """CALL-69, CALL-185."""
        host, guest, *_ = call
        room_id = room_of(host)
        entered = asyncio.Event()

        async def noting_long(text, voice):
            entered.set()
            return await LONG(text, voice)

        started = asyncio.create_task(speak(participation, room_id=room_id, render=noting_long))
        await entered.wait()
        await talks_over(participation, hops, room_id, guest.peer_id, seats=(host, guest))
        await started

        assert (sorted(sounds(host)), standing(participation, room_id)) == (
            sorted([HELD.value, VOICE.value]),
            ("1", False),
        )


class TestAHoldBeingToldWhileASeatsWriteBlocks:
    @pytest_asyncio.fixture
    async def held_while_the_host_seat_blocks(self, participation, hops, call):
        """The room, the blocked write and the guest's voice lasting, which waits on that write."""
        host, guest, *_ = call
        room_id = room_of(host)
        await speak(participation, room_id=room_id, render=LONG)
        held = HeldWrite(host.socket, first_only=True)
        starting = asyncio.create_task(talks_over(participation, hops, room_id, guest.peer_id))
        await held.reached()
        yield room_id, held, starting
        held.release.set()
        await asyncio.gather(starting, return_exceptions=True)

    async def test_call_69_the_agent_is_not_held_once_paused(
        self, participation, call, held_while_the_host_seat_blocks
    ):
        """CALL-69."""
        _, guest, *_ = call
        room_id, held, starting = held_while_the_host_seat_blocks

        await guest.drop()
        held.release.set()
        started = await asyncio.gather(starting, return_exceptions=True)

        window = participation.read_window(GUEST, room_id)
        assert (window.interrupted, started) == (None, [None])

    @pytest.mark.parametrize(
        ("choose", "answer", "told"),
        [
            pytest.param(
                lambda participation, room_id: participation.speak(
                    GUEST, room_id, "Neu", voicing(rendering()), interrupted=NamedHold("1")
                ),
                SpeakStarted.SPOKEN,
                [HELD.value, STOP.value, VOICE.value],
                id="speaks naming it",
            ),
            pytest.param(
                lambda participation, room_id: participation.continue_speaking(GUEST, room_id, NamedHold("1")),
                None,
                [HELD.value, CONTINUED.value],
                id="continues",
            ),
        ],
    )
    async def test_call_69_a_choice_naming_the_hold_is_accepted_and_told_after_the_hold(
        self, participation, hops, call, held_while_the_host_seat_blocks, scheduler, choose, answer, told
    ):
        """CALL-69, CALL-185."""
        _, guest, *_ = call
        room_id, held, starting = held_while_the_host_seat_blocks
        known = asyncio.all_tasks()
        await scheduler.advance(HOLD_REPORT_BOUND_SECONDS)

        choosing = asyncio.create_task(choose(participation, room_id))
        await until_every_other_task_is_blocked()
        held.release.set()
        await starting
        await until_every_other_task_is_blocked()
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        answered = await choosing
        await announced_since(known)

        # The first sound is the voice of the sentence that played before the hold.
        assert (answered, sounds(guest)[1:]) == (answer, told)


class TestEveryDropAfterAHoldEndsTheSoundBeforeAnyNewVoice:
    @pytest.mark.parametrize(
        "ending",
        [
            pytest.param(lambda participation, room_id: participation.stop_speaking(GUEST, room_id, "1"), id="a stop"),
            pytest.param(
                lambda participation, room_id: participation.stop_speaking(GUEST, room_id), id="a stop with no id"
            ),
        ],
    )
    async def test_call_70_a_stop_ends_the_sound_in_every_seat_and_a_later_speak_sounds_after_it(
        self, participation, hops, call, ending
    ):
        """CALL-70."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)

        await ending(participation, room_id)
        await speak(participation, "Zwei", room_id=room_id)

        assert [sounds(seat) for seat in (host, guest)] == [[VOICE.value, HELD.value, STOP.value, VOICE.value]] * 2

    async def test_call_70_a_speak_with_the_hold_ends_the_sound_in_every_seat_before_its_voice(
        self, participation, hops, call
    ):
        """CALL-70."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)

        await speak(participation, "Zwei", room_id=room_id, interrupted="1", after=await hops.of(guest.peer_id))

        assert [sounds(seat) for seat in (host, guest)] == [[VOICE.value, HELD.value, STOP.value, VOICE.value]] * 2

    async def test_call_70_a_speak_with_the_hold_whose_voice_failed_still_ends_the_sound(
        self, participation, hops, call
    ):
        """CALL-70."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)

        await speak(
            participation,
            "Zwei",
            room_id=room_id,
            interrupted="1",
            render=renders_failing,
            after=await hops.of(guest.peer_id),
        )

        assert sounds(host) == [VOICE.value, HELD.value, STOP.value]

    async def test_call_70_the_sponsors_park_ends_the_sound_in_the_seats_that_remain(self, participation, hops, call):
        """CALL-70."""
        host, guest, *_ = call
        await hold_of_a_playing_sentence(participation, hops, call)
        known = asyncio.all_tasks()

        await guest.drop()
        await announced_since(known)

        assert sounds(host) == [VOICE.value, HELD.value, STOP.value]

    @pytest.mark.parametrize(
        ("passes", "heard"),
        [
            pytest.param(0, [VOICE.value, STOP.value], id="its sentence plays"),
            pytest.param(SENTENCE_MS / 1000, [VOICE.value], id="its sentence has ended"),
        ],
    )
    async def test_call_435_a_park_with_no_hold_tells_a_stop_only_for_a_playing_sentence(
        self, participation, call, scheduler, passes, heard
    ):
        """CALL-435."""
        host, guest, *_ = call
        await speak(participation, room_id=room_of(host))
        await scheduler.advance(passes)
        known = asyncio.all_tasks()

        await guest.drop()
        await announced_since(known)

        assert sounds(host) == heard


class TestASeatThatJoinsDuringAHold:
    async def test_call_70_it_is_told_the_hold_and_hears_the_continue(self, participation, hops, call, link):
        """CALL-70."""
        room_id = await hold_of_a_playing_sentence(participation, hops, call)

        late = await link.join("late", room_id)
        await continues_after_the_talk_over(participation, hops, room_id, call[1].peer_id)

        assert sounds(late) == [HELD.value, CONTINUED.value]
