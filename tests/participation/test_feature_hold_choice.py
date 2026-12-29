"""The agent's choice at a hold (`continue_speaking`, or `speak` with the hold's id) waits while a person of the hold's
talk-over speaks and plays in the step their turn ends, at participation's real feature and the agents library's real
floor and hearing record."""

import asyncio

import pytest
from agents.member import ContinueSpeakingRefusal, SpeakRefusal, StopSpeakingRefusal
from logline.testing import configured

from hopin.participation.vocabulary import (
    SENTENCES_WAITING_PER_AGENT,
    AgentRefusal,
    HoldEnd,
    NamedHold,
    SpeakFallback,
    SpeakStarted,
)
from hopin.participation.voice import PLAYED_VOICE_KEPT_SECONDS
from tests.participation.support.ends import end_by_the_host
from tests.participation.support.people import room_of
from tests.participation.support.speaking import (
    GUEST,
    HELD,
    LONG,
    SENTENCE_MS,
    STOP,
    VOICE,
    continues,
    continues_after_the_talk_over,
    ends_a_turn_with_a_word,
    hears_the_host,
    hold_lines,
    hold_of_a_playing_sentence,
    hold_with_a_sentence_waiting,
    rendering,
    renders_failing,
    renders_noted,
    sounds,
    speak,
    standing,
    still_rendering,
    talks_over,
    voice_ids,
    voicing,
    waiting_to_speak,
    window_texts,
)
from tests.support.settling import until_every_other_task_is_blocked

pytestmark = [pytest.mark.integration, pytest.mark.asyncio, pytest.mark.hears]


def says_a_word(participation, room_id, seat, text="Moment"):
    """The person's words so far, while their turn stands."""
    participation.speech.words_heard(room_id, seat, text)


class TestAChoiceThatNamesTheHold:
    async def test_call_69_a_speak_naming_the_hold_waits_while_the_talk_over_speaks_and_starts_when_their_turn_ends(
        self, participation, hops, call
    ):
        """CALL-69, CALL-115, CALL-196, CALL-253."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        speaking = asyncio.create_task(
            participation.speak(GUEST, room_id, "Neu", voicing(rendering()), interrupted=NamedHold("1"))
        )
        await until_every_other_task_is_blocked()

        waiting = (speaking.done(), standing(participation, room_id), sounds(host))
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        answered = await speaking
        await until_every_other_task_is_blocked()

        assert (waiting, answered, sounds(host), len(voice_ids(host))) == (
            (False, ("1", False), [VOICE.value, HELD.value]),
            SpeakStarted.SPOKEN,
            [VOICE.value, HELD.value, STOP.value, VOICE.value],
            2,
        )

    async def test_call_70_a_continue_sent_when_nobody_of_the_talk_over_speaks_plays_at_once(
        self, participation, hops, call
    ):
        """CALL-70, CALL-220, CALL-253."""
        host, guest, mozart, _ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        await until_every_other_task_is_blocked()
        held_before = standing(participation, room_id)

        continued = await participation.continue_speaking(GUEST, room_id, NamedHold("1"))

        assert (held_before, continued, standing(participation, room_id), continues(host)) == (
            ("1", None),
            None,
            (None, None),
            [mozart.agent_id],
        )

    async def test_call_70_a_continue_with_finish_plays_the_held_rest_and_answers_each_queued_speak_stopped(
        self, participation, hops, call, capsys
    ):
        """CALL-70, CALL-211, CALL-262, CALL-264."""
        host, guest, mozart, _ = call
        with configured("hopin"):
            room_id, [waiting] = await hold_with_a_sentence_waiting(participation, hops, call)

            continued = await continues_after_the_talk_over(participation, hops, room_id, guest.peer_id, finish=True)

        [line] = hold_lines(capsys)
        assert (continued, await waiting, continues(host), line["reason"]) == (
            None,
            SpeakRefusal.STOPPED,
            [mozart.agent_id],
            HoldEnd.FINISHED.value,
        )

    async def test_call_69_a_speak_with_keeps_queue_plays_after_the_cut_line_and_then_the_queue_goes_on(
        self, participation, hops, call, scheduler, capsys
    ):
        """CALL-69, CALL-197, CALL-211, CALL-261, CALL-264."""
        guest = call[1]
        with configured("hopin"):
            room_id, [waiting] = await hold_with_a_sentence_waiting(participation, hops, call, "Eins", ["Drei"])

            answered = await speak(
                participation,
                "Zwei",
                room_id=room_id,
                interrupted="1",
                keeps_queue=True,
                after=await hops.of(guest.peer_id),
            )
        before_its_end = (waiting.done(), window_texts(participation, GUEST, room_id))
        await scheduler.advance(2 * SENTENCE_MS / 1000)

        [line] = hold_lines(capsys)
        assert (
            answered,
            before_its_end,
            await waiting,
            window_texts(participation, GUEST, room_id),
            line["reason"],
        ) == (
            SpeakStarted.SPOKEN,
            (False, [("Eins", True, True)]),
            SpeakStarted.SPOKEN,
            [("Eins", True, True), ("Zwei", True, False), ("Drei", True, False)],
            HoldEnd.SAID_THEN_CONTINUED.value,
        )


class TestAReplyThatKeepsTheQueue:
    @pytest.mark.parametrize("waits", [True, False], ids=["a choice that waited", "a choice that played at once"])
    async def test_call_69_a_speak_sent_while_the_reply_plays_starts_after_the_kept_queue(
        self, participation, hops, call, scheduler, waits
    ):
        """CALL-69, CALL-261."""
        guest = call[1]
        room_id, [kept] = await hold_with_a_sentence_waiting(participation, hops, call, "Eins", ["Drei"])
        if not waits:
            await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
            await until_every_other_task_is_blocked()
        reply = await speak(
            participation,
            "Zwei",
            room_id=room_id,
            interrupted="1",
            keeps_queue=True,
            after=await hops.of(guest.peer_id) if waits else None,
        )
        behind = await waiting_to_speak(participation, "Vier", room_id=room_id)

        await scheduler.advance(3 * SENTENCE_MS / 1000)

        assert (reply, await kept, await behind, window_texts(participation, GUEST, room_id)) == (
            SpeakStarted.SPOKEN,
            SpeakStarted.SPOKEN,
            SpeakStarted.SPOKEN,
            [("Eins", True, True), ("Zwei", True, False), ("Drei", True, False), ("Vier", True, False)],
        )

    @pytest.mark.parametrize("waits", [True, False], ids=["a choice that waited", "a choice that played at once"])
    async def test_call_69_a_reply_whose_voice_failed_is_written_as_the_agents_line_and_the_kept_queue_goes_on(
        self, participation, hops, call, scheduler, waits
    ):
        """CALL-69, CALL-261."""
        guest = call[1]
        room_id, [kept] = await hold_with_a_sentence_waiting(participation, hops, call, "Eins", ["Drei"])
        if not waits:
            await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
            await until_every_other_task_is_blocked()

        reply = await speak(
            participation,
            "Zwei",
            room_id=room_id,
            render=renders_failing,
            interrupted="1",
            keeps_queue=True,
            after=await hops.of(guest.peer_id) if waits else None,
        )
        await scheduler.advance(SENTENCE_MS / 1000)

        assert (reply, await kept, window_texts(participation, GUEST, room_id)) == (
            SpeakFallback.WRITTEN,
            SpeakStarted.SPOKEN,
            [("Eins", True, True), ("Zwei", True, False), ("Drei", True, False)],
        )

    async def test_call_120_the_sentences_a_reply_kept_count_toward_the_bound_of_what_waits(
        self, participation, hops, call
    ):
        """CALL-120, CALL-261."""
        guest = call[1]
        room_id, _ = await hold_with_a_sentence_waiting(
            participation, hops, call, "Eins", ["Wartend"] * SENTENCES_WAITING_PER_AGENT
        )
        await speak(
            participation,
            "Zwei",
            room_id=room_id,
            render=LONG,
            interrupted="1",
            keeps_queue=True,
            after=await hops.of(guest.peer_id),
        )
        rendered = []

        refused = await speak(participation, "Vier", room_id=room_id, render=renders_noted(rendered))

        assert (refused, rendered) == (AgentRefusal.UNAVAILABLE, [])

    async def test_call_153_the_calls_end_answers_each_sentence_the_reply_kept_not_active_and_releases_its_sound(
        self, participation, hops, call, voices
    ):
        """CALL-151, CALL-153, CALL-261."""
        host, guest, mozart, _ = call
        room_id, [kept] = await hold_with_a_sentence_waiting(participation, hops, call, "Eins", ["Drei"])
        await speak(
            participation,
            "Zwei",
            room_id=room_id,
            render=LONG,
            interrupted="1",
            keeps_queue=True,
            after=await hops.of(guest.peer_id),
        )

        await end_by_the_host(participation, host, guest, mozart)

        assert (await kept, voices.still_kept()) == (AgentRefusal.GONE, 0)


async def idless_speak_rendering_over_a_hold(participation, hops, call, *queued_texts):
    """The room where Eins plays with sentences of the `queued_texts` behind it, a `speak` naming no hold still renders
    its sentence, and the guest has held the agent; the render ends when the test sets `rendered`."""
    host, guest, *_ = call
    room_id = room_of(host)
    await speak(participation, "Eins", room_id=room_id)
    for text in queued_texts:
        await waiting_to_speak(participation, text, room_id=room_id)
    rendered, entered = asyncio.Event(), asyncio.Event()
    idless = asyncio.create_task(
        participation.speak(GUEST, room_id, "Ohne", voicing(still_rendering(rendered, entered)))
    )
    await entered.wait()
    await talks_over(participation, hops, room_id, guest.peer_id, seats=(host, guest))
    return room_id, rendered, idless


class TestASpeakThatNamesNoHoldWhileAChoiceWaits:
    async def test_call_188_a_continue_that_plays_lets_it_start_after_the_held_rest_and_its_sound_goes_after_it_played(
        self, participation, hops, call, scheduler, voices
    ):
        """CALL-115, CALL-188, CALL-253."""
        guest = call[1]
        room_id, rendered, idless = await idless_speak_rendering_over_a_hold(participation, hops, call)
        continuing = asyncio.create_task(participation.continue_speaking(GUEST, room_id, NamedHold("1")))
        await until_every_other_task_is_blocked()
        rendered.set()
        await until_every_other_task_is_blocked()
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        await continuing
        await until_every_other_task_is_blocked()

        during_the_rest = (idless.done(), voices.still_kept())
        await scheduler.advance(SENTENCE_MS / 1000)
        at_its_start = (await idless, voices.still_kept())
        await scheduler.advance(SENTENCE_MS / 1000 + PLAYED_VOICE_KEPT_SECONDS)

        assert (during_the_rest, at_its_start, voices.still_kept()) == (
            (False, 2),
            (SpeakStarted.SPOKEN, 2),
            0,
        )

    async def test_call_188_a_fresh_voice_that_voids_the_continue_keeps_it_waiting_until_the_new_hold_is_continued(
        self, participation, hops, call, scheduler, voices, member_hearing
    ):
        """CALL-188, CALL-256."""
        host, guest, *_ = call
        hears_the_host(member_hearing, call)
        room_id, rendered, idless = await idless_speak_rendering_over_a_hold(participation, hops, call)
        continuing = asyncio.create_task(participation.continue_speaking(GUEST, room_id, NamedHold("1")))
        await until_every_other_task_is_blocked()
        rendered.set()
        await until_every_other_task_is_blocked()
        await talks_over(participation, hops, room_id, host.peer_id)
        voided = await continuing

        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        await continues_after_the_talk_over(participation, hops, room_id, host.peer_id, "2")
        await scheduler.advance(SENTENCE_MS / 1000)

        assert (voided, await idless) == (ContinueSpeakingRefusal.NOT_INTERRUPTED, SpeakStarted.SPOKEN)
        await scheduler.advance(SENTENCE_MS / 1000 + PLAYED_VOICE_KEPT_SECONDS)
        assert voices.still_kept() == 0

    async def test_call_188_a_second_continue_that_replaces_a_waiting_speak_lets_it_start_after_the_held_rest(
        self, participation, hops, call, scheduler, voices
    ):
        """CALL-188, CALL-258."""
        guest = call[1]
        room_id, rendered, idless = await idless_speak_rendering_over_a_hold(participation, hops, call)
        replaced = asyncio.create_task(
            participation.speak(GUEST, room_id, "Neu", voicing(rendering()), interrupted=NamedHold("1"))
        )
        await until_every_other_task_is_blocked()
        rendered.set()
        await until_every_other_task_is_blocked()
        continuing = asyncio.create_task(participation.continue_speaking(GUEST, room_id, NamedHold("1")))
        await until_every_other_task_is_blocked()
        released_with_the_replaced = voices.still_kept()
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        await continuing
        await scheduler.advance(SENTENCE_MS / 1000)
        at_its_start = await idless
        await scheduler.advance(SENTENCE_MS / 1000 + PLAYED_VOICE_KEPT_SECONDS)

        assert (await replaced, released_with_the_replaced, at_its_start, voices.still_kept()) == (
            SpeakRefusal.NOT_INTERRUPTED,
            2,
            SpeakStarted.SPOKEN,
            0,
        )

    async def test_call_261_a_reply_that_keeps_the_queue_lets_it_start_after_the_kept_queue(
        self, participation, hops, call, scheduler
    ):
        """CALL-188, CALL-253, CALL-261."""
        guest = call[1]
        room_id, rendered, idless = await idless_speak_rendering_over_a_hold(participation, hops, call, "Drei")
        replying = asyncio.create_task(
            participation.speak(
                GUEST, room_id, "Zwei", voicing(rendering()), interrupted=NamedHold("1"), keeps_queue=True
            )
        )
        await until_every_other_task_is_blocked()
        rendered.set()
        await until_every_other_task_is_blocked()
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        replied = await replying

        await scheduler.advance(3 * SENTENCE_MS / 1000)

        assert (replied, await idless, window_texts(participation, GUEST, room_id)) == (
            SpeakStarted.SPOKEN,
            SpeakStarted.SPOKEN,
            [("Eins", True, True), ("Zwei", True, False), ("Drei", True, False), ("Ohne", True, False)],
        )

    @pytest.mark.parametrize(
        "choice",
        [
            pytest.param(
                lambda participation, room_id: participation.speak(
                    GUEST, room_id, "Neu", voicing(rendering()), interrupted=NamedHold("1")
                ),
                id="answered",
            ),
            pytest.param(
                lambda participation, room_id: participation.continue_speaking(
                    GUEST, room_id, NamedHold("1"), finish=True
                ),
                id="finished",
            ),
        ],
    )
    async def test_call_188_a_choice_that_drops_the_queue_answers_it_stopped_and_releases_its_sound_at_once(
        self, participation, hops, call, voices, choice
    ):
        """CALL-188, CALL-196, CALL-262."""
        guest = call[1]
        room_id, rendered, idless = await idless_speak_rendering_over_a_hold(participation, hops, call)
        choosing = asyncio.create_task(choice(participation, room_id))
        await until_every_other_task_is_blocked()
        rendered.set()
        await until_every_other_task_is_blocked()

        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        await choosing
        await until_every_other_task_is_blocked()

        assert (await idless, voices.still_kept()) == (SpeakRefusal.STOPPED, 1)


def interrupted_of(participation, room_id):
    return participation.read_window(GUEST, room_id).interrupted


def held_frames_of(seat, agent):
    """Whether each `agent_held` frame the seat was told of the agent names a voice."""
    return ["voice_id" in frame for frame in seat.frames(HELD) if frame["agent_id"] == agent.agent_id]


class TestAFreshVoiceVoidsTheWaitingChoice:
    async def test_call_70_a_voice_that_began_after_a_waiting_continue_voids_it_and_holds_the_agent_again_in_place(
        self, participation, hops, call, member_hearing, capsys
    ):
        """CALL-70, CALL-211, CALL-256, CALL-257, CALL-264."""
        host, guest, mozart, _ = call
        hears_the_host(member_hearing, call)
        with configured("hopin"):
            room_id = await hold_of_a_playing_sentence(participation, hops, call)
            first = interrupted_of(participation, room_id)
            continuing = asyncio.create_task(participation.continue_speaking(GUEST, room_id, NamedHold("1")))
            await until_every_other_task_is_blocked()

            await talks_over(participation, hops, room_id, host.peer_id)
            voided = await continuing

        second = interrupted_of(participation, room_id)
        [line] = hold_lines(capsys)
        assert (
            voided,
            (second.id, second.place == first.place, second.wordless),
            [held_frames_of(seat, mozart) for seat in (host, guest)],
            line["reason"],
        ) == (
            ContinueSpeakingRefusal.NOT_INTERRUPTED,
            ("2", True, True),
            [[True, False]] * 2,
            HoldEnd.VOIDED.value,
        )

    async def test_call_70_the_new_hold_carries_the_count_of_the_words_a_standing_partial_holds(
        self, participation, hops, call, member_hearing
    ):
        """CALL-254, CALL-257."""
        guest = call[1]
        hears_the_host(member_hearing, call)
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        says_a_word(participation, room_id, guest.peer_id)
        continuing = asyncio.create_task(participation.continue_speaking(GUEST, room_id, NamedHold("1")))
        await until_every_other_task_is_blocked()

        await talks_over(participation, hops, room_id, call[0].peer_id)
        await continuing

        assert interrupted_of(participation, room_id).model_dump(exclude={"place"}) == {
            "id": "2",
            "worded_changes": 1,
        }

    async def test_call_70_a_waiting_speak_is_answered_not_interrupted_and_its_sound_is_released(
        self, participation, hops, call, member_hearing, voices
    ):
        """CALL-256, CALL-258."""
        hears_the_host(member_hearing, call)
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        speaking = asyncio.create_task(
            participation.speak(GUEST, room_id, "Neu", voicing(rendering()), interrupted=NamedHold("1"))
        )
        await until_every_other_task_is_blocked()
        waiting = voices.still_kept()

        await talks_over(participation, hops, room_id, call[0].peer_id)

        assert (await speaking, waiting, voices.still_kept()) == (SpeakRefusal.NOT_INTERRUPTED, 2, 1)


class TestALaterChoiceOrAStopWhileAChoiceWaits:
    async def test_call_70_a_second_choice_replaces_the_waiting_one_which_answers_not_interrupted(
        self, participation, hops, call
    ):
        """CALL-70, CALL-258."""
        host, guest, mozart, _ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        first = asyncio.create_task(participation.continue_speaking(GUEST, room_id, NamedHold("1")))
        await until_every_other_task_is_blocked()

        replaced = asyncio.create_task(participation.continue_speaking(GUEST, room_id, NamedHold("1"), finish=True))
        await until_every_other_task_is_blocked()
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        answers = (await first, await replaced)
        await until_every_other_task_is_blocked()

        assert (*answers, continues(host)) == (
            ContinueSpeakingRefusal.NOT_INTERRUPTED,
            None,
            [mozart.agent_id],
        )

    async def test_call_70_a_stale_second_choice_is_refused_at_once_and_the_first_plays(
        self, participation, hops, call
    ):
        """CALL-255, CALL-258."""
        host, guest, mozart, _ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        says_a_word(participation, room_id, guest.peer_id)
        first = asyncio.create_task(participation.continue_speaking(GUEST, room_id, NamedHold("1", 1)))
        await until_every_other_task_is_blocked()

        stale = await participation.continue_speaking(GUEST, room_id, NamedHold("1", 0), finish=True)
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        played = await first
        await until_every_other_task_is_blocked()

        assert (stale, played, continues(host)) == (ContinueSpeakingRefusal.STALE, None, [mozart.agent_id])

    @pytest.mark.parametrize(
        ("choice", "answer"),
        [
            pytest.param(
                lambda participation, room_id: participation.continue_speaking(GUEST, room_id, NamedHold("1")),
                ContinueSpeakingRefusal.NOT_INTERRUPTED,
                id="a continue answers not_interrupted",
            ),
            pytest.param(
                lambda participation, room_id: participation.speak(
                    GUEST, room_id, "Neu", voicing(rendering()), interrupted=NamedHold("1")
                ),
                SpeakRefusal.STOPPED,
                id="a speak answers stopped",
            ),
        ],
    )
    async def test_call_69_a_stop_while_a_choice_waits_ends_the_hold_and_answers_the_choice(
        self, participation, hops, call, choice, answer, voices
    ):
        """CALL-193, CALL-259."""
        host, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        waiting = asyncio.create_task(choice(participation, room_id))
        await until_every_other_task_is_blocked()

        await participation.stop_speaking(GUEST, room_id, "1")

        assert (await waiting, standing(participation, room_id), sounds(host), voices.still_kept()) == (
            answer,
            (None, False),
            [VOICE.value, HELD.value, STOP.value],
            0,
        )

    async def test_call_70_a_caller_that_gave_up_waiting_leaves_its_continue_to_play_when_the_turn_ends(
        self, participation, hops, call
    ):
        """CALL-70, CALL-253, CALL-265."""
        host, guest, mozart, _ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        continuing = asyncio.create_task(participation.continue_speaking(GUEST, room_id, NamedHold("1")))
        await until_every_other_task_is_blocked()
        continuing.cancel()
        await until_every_other_task_is_blocked()
        standing_while_waiting = standing(participation, room_id)

        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        await until_every_other_task_is_blocked()

        assert (standing_while_waiting, standing(participation, room_id), continues(host)) == (
            ("1", False),
            (None, None),
            [mozart.agent_id],
        )


class TestAChoiceToldFewerChangesThanCounted:
    @pytest.mark.parametrize(
        ("choice", "refusal"),
        [
            pytest.param(
                lambda participation, room_id: participation.continue_speaking(GUEST, room_id, NamedHold("1", 0)),
                ContinueSpeakingRefusal.STALE,
                id="a continue",
            ),
            pytest.param(
                lambda participation, room_id: participation.speak(
                    GUEST, room_id, "Neu", voicing(rendering()), interrupted=NamedHold("1", 0)
                ),
                SpeakRefusal.STALE,
                id="a speak that names the hold",
            ),
            pytest.param(
                lambda participation, room_id: participation.stop_speaking(GUEST, room_id, "1", 0),
                StopSpeakingRefusal.STALE,
                id="a stop that names the hold",
            ),
            pytest.param(
                lambda participation, room_id: participation.stop_speaking(GUEST, room_id, None, 0),
                StopSpeakingRefusal.STALE,
                id="a stop that names none",
            ),
        ],
    )
    async def test_call_70_it_is_refused_stale_at_once_and_changes_nothing(
        self, participation, hops, call, voices, choice, refusal
    ):
        """CALL-255."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        says_a_word(participation, room_id, guest.peer_id)

        refused = await choice(participation, room_id)

        assert (refused, standing(participation, room_id), continues(host), sounds(host), voices.still_kept()) == (
            refusal,
            ("1", False),
            [],
            [VOICE.value, HELD.value],
            1,
        )

    async def test_call_70_a_speak_naming_the_hold_is_refused_stale_when_words_changed_while_it_rendered(
        self, participation, hops, call, voices
    ):
        """CALL-255."""
        guest = call[1]
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        says_a_word(participation, room_id, guest.peer_id)
        rendered, entered = asyncio.Event(), asyncio.Event()
        speaking = asyncio.create_task(
            participation.speak(
                GUEST, room_id, "Neu", voicing(still_rendering(rendered, entered)), interrupted=NamedHold("1", 1)
            )
        )
        await entered.wait()
        says_a_word(participation, room_id, guest.peer_id, "Moment mal")

        rendered.set()

        assert (await speaking, voices.still_kept()) == (SpeakRefusal.STALE, 1)


class TestTheWordsOfTheTalkOver:
    async def test_call_246_a_hold_states_no_count_while_wordless_and_the_count_from_its_first_word_on(
        self, participation, hops, call
    ):
        """CALL-246, CALL-254."""
        guest = call[1]
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        counts = [interrupted_of(participation, room_id).worded_changes]

        for text in ("Moment", "Moment mal", "Moment mal", "Moment mal eben"):
            says_a_word(participation, room_id, guest.peer_id, text)
            counts.append(interrupted_of(participation, room_id).worded_changes)

        assert counts == [None, 1, 2, 2, 3]

    async def test_call_246_a_later_hold_that_hears_no_word_is_wordless_again_and_its_first_word_brings_the_count(
        self, participation, hops, call
    ):
        """CALL-246, CALL-254."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        says_a_word(participation, room_id, guest.peer_id)
        await continues_after_the_talk_over(participation, hops, room_id, guest.peer_id)

        await talks_over(participation, hops, room_id, guest.peer_id, seats=(host, guest))
        wordless = interrupted_of(participation, room_id)
        says_a_word(participation, room_id, guest.peer_id)

        worded = interrupted_of(participation, room_id)

        assert (
            wordless.id,
            wordless.wordless,
            wordless.worded_changes,
            worded.wordless,
            worded.worded_changes is not None,
        ) == (
            "2",
            True,
            None,
            False,
            True,
        )
