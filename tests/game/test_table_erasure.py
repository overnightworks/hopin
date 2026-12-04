"""What the game does when the person a quiz names is erased: the quiz ends for everyone, and the counts say so."""

import pytest

from hopin.game.table import TABLE
from hopin.game.voice import GAME_SPEAKER
from tests.game.support.table_world import (
    ENDED,
    IDLE,
    answer,
    answer_count,
    asked,
    call_of,
    game_frames,
    let_every_task_run,
    open_a_question,
    sent,
    sent_to_all,
    start_and_hold,
    thinking,
)

pytestmark = pytest.mark.asyncio


def counted(holdings):
    """The quiz kinds an erasure counted, as words and numbers."""
    features = holdings.features
    return (
        {kind.kind: kind.count for kind in features.kinds},
        {(other.kind, other.action.value): other.count for other in features.affects_others},
    )


async def game_of(handler, browser):
    return (await handler.calls.load(browser.room_id)).section(TABLE)


class TestAnErasureEndsTheQuizThatNamesThePerson:
    async def test_a_quiz_the_person_started_ends_for_everyone_without_a_name_and_counts(self, link, handler):
        """GM-45: An erasure ends every running quiz on its process that the erased person started, answered or
        scored in, for everyone, showing "Quiz beendet." without a name."""
        host, guest, third = await call_of(link, "host", "guest", "third")
        await open_a_question([host, guest, third], guest)

        holdings = await handler.erase("guest")

        await sent_to_all([host, third], IDLE)
        assert counted(holdings) == ({"quiz_part": 1}, {("quiz", "end"): 1})
        for browser in (host, third):
            assert game_frames(browser) == [*asked(guest), ENDED, IDLE]
        assert (await game_of(handler, host)).quiz is None

    async def test_another_starters_quiz_in_which_the_person_answered_ends_the_same_way(self, link, handler):
        """GM-45: An erasure ends every running quiz that the erased person answered in."""
        host, guest, third = await call_of(link, "host", "guest", "third")
        await open_a_question([host, guest, third], host)
        await guest.say(answer("Porto"))
        await sent_to_all([host, third], answer_count(1, 3))

        holdings = await handler.erase("guest")

        await sent_to_all([host, third], IDLE)
        assert counted(holdings) == ({"quiz_part": 1}, {("quiz", "end"): 1})
        assert ENDED in game_frames(third)
        assert (await game_of(handler, host)).quiz is None

    async def test_a_quiz_of_a_call_the_person_left_ends_when_they_answered_in_it(self, link, handler):
        """GM-45: An erasure ends a quiz the erased person answered in, though they left its call."""
        host, guest, third = await call_of(link, "host", "guest", "third")
        await open_a_question([host, guest, third], host)
        await guest.say(answer("Porto"))
        await sent_to_all([host, third], answer_count(1, 3))
        await guest.drop(code=1000)
        await sent_to_all([host, third], answer_count(0, 2))

        holdings = await handler.erase("guest")

        await sent_to_all([host, third], IDLE)
        assert counted(holdings) == ({"quiz_part": 1}, {("quiz", "end"): 1})
        assert (await game_of(handler, host)).quiz is None

    async def test_a_quiz_in_which_the_person_is_only_a_player_without_an_answer_goes_on(self, link, handler):
        """GM-45: A quiz in which the erased person only was among the round's players goes on."""
        host, guest, third = await call_of(link, "host", "guest", "third")
        await open_a_question([host, guest, third], host)
        await host.say(answer("Tejo"))
        await sent(third, answer_count(1, 3))

        holdings = await handler.erase("guest")

        await sent(host, answer_count(1, 2, own=True))
        assert counted(holdings) == ({"quiz_part": 0}, {("quiz", "end"): 0})
        assert ENDED not in game_frames(host)
        assert (await game_of(handler, host)).quiz is not None

    async def test_a_quiz_that_ends_with_the_hosted_call_counts_under_the_call_alone(self, link, handler):
        """GM-45: A quiz of a call the erased person hosts ends with the call and counts no end of its own."""
        host, guest = await call_of(link, "host", "guest")
        await open_a_question([host, guest], host)

        holdings = await handler.erase("host")

        assert counted(holdings) == ({"quiz_part": 1}, {("quiz", "end"): 0})
        assert holdings.calls == 1


class TestWhatTheRoomKeepsAfterTheTakeOut:
    async def test_the_room_keeps_nothing_of_the_person_and_a_run_in_flight_delivers_nothing(
        self, link, handler, game_master, voices
    ):
        """GM-45: Nothing of the erased person stays in the room's game section, and a run in flight delivers
        nothing."""
        host, guest = await call_of(link, "host", "guest")
        held = await start_and_hold(game_master, guest, hold_cleanup=True)
        kept_voice = voices.put(host.room_id, GAME_SPEAKER, b"sound")

        await handler.erase("guest")
        await sent(host, IDLE)

        table = await game_of(handler, host)
        assert table.quiz is None
        [run] = table.runs
        assert (run.ended, run.quiz.answers, run.quiz.scores, run.quiz.transcript) == (True, (), (), ())
        assert voices.get(kept_voice.id) is None
        held.cleanup_release.set()
        await let_every_task_run()
        assert game_frames(host) == [thinking(guest), ENDED, IDLE]
