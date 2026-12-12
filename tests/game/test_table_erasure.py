"""What the game does when the person a quiz names is erased: the quiz ends for everyone, and the counts say so."""

import pytest
from redis.exceptions import RedisError

from hopin.game.table import TABLE, Line
from hopin.game.voice import GAME_SPEAKER
from tests.game.support.table_world import (
    ENDED,
    IDLE,
    answer,
    answer_count,
    answering,
    asked,
    call_of,
    game_frames,
    let_every_task_run,
    open_a_question,
    script_two_questions,
    sent,
    sent_to_all,
    start_and_hold,
    thinking,
)
from tests.support.call_state import fail_next_commit
from tests.support.people_export import counted

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


def withheld_of(holdings):
    """The quiz transcripts the export withholds, by count."""
    return {entry.kind: entry.count for entry in holdings.features.withheld}


async def game_of(handler, browser):
    return (await handler.calls.load(browser.room_id)).section(TABLE)


async def in_round_two_with_a_point(link, game_master, *names):
    """A call of `names` whose first named starts a quiz and in which every seat answered the first question and
    scored a point, so the quiz waits for answers to the second."""
    call = await call_of(link, *names)
    script_two_questions(game_master)
    await open_a_question(call, call[0])
    for browser in call:
        await browser.say(answer(f"Antwort von {browser.name}"))
    await sent_to_all(call, answering(call[0], 2))
    return call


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


class TestAnErasureWhoseCommitFails:
    async def test_an_erasure_take_out_whose_commit_fails_keeps_the_game_voice(
        self, link, handler, voices, call_store, monkeypatch
    ):
        host, guest = await call_of(link, "host", "guest")
        await open_a_question([host, guest], guest)
        kept_voice = voices.put(host.room_id, GAME_SPEAKER, b"sound")
        fail_next_commit(call_store, monkeypatch, when=lambda commit: bool(commit.frames))

        with pytest.raises(RedisError):
            await handler.erase("guest")
        kept_after_the_failure = voices.get(kept_voice.id) is not None
        await handler.erase("guest")

        assert (kept_after_the_failure, voices.get(kept_voice.id)) == (True, None)


class TestWhatTheCensusAndTheExportHoldOfAQuiz:
    async def test_the_export_lists_each_persons_answer_and_points_and_withholds_the_transcript(
        self, link, handler, game_master
    ):
        """The export lists the quiz of each person that names them with their own answer and points."""
        host, guest = await in_round_two_with_a_point(link, game_master, "host", "guest")
        await guest.say(answer("Faro"))
        await sent(host, answer_count(1, 2))

        guests = await handler.holdings_of("guest")
        hosts = await handler.holdings_of("host")

        assert dict(guests.features.data) == {"quizzes": [{"call_id": host.room_id, "answer": "Faro", "correct": 1}]}
        assert dict(hosts.features.data) == {"quizzes": [{"call_id": host.room_id, "answer": None, "correct": 1}]}
        assert withheld_of(guests) == {"quiz_transcript": 1}

    async def test_the_export_adds_up_the_points_of_the_seats_a_person_held_in_the_quiz(
        self, link, handler, game_master
    ):
        """A person who left and came back during a quiz has the points of every seat they held counted."""
        host, guest = await call_of(link, "host", "guest")
        game_master.answer_next(Line("Frage?"), Line("Lissabon."), Line("Zweite?"), Line("Porto."), Line("Dritte?"))
        await open_a_question([host, guest], host)
        await guest.say(answer("Porto"))
        await guest.drop(code=1000)
        returned = await link.join("guest", host.room_id)
        await host.say(answer("Lissabon"))
        await sent_to_all([host, returned], answering(host, 2))
        await returned.say(answer("Faro"))
        await host.say(answer("Tejo"))
        await sent_to_all([host, returned], answering(host, 3))

        holdings = await handler.holdings_of("guest")

        assert dict(holdings.features.data) == {"quizzes": [{"call_id": host.room_id, "answer": None, "correct": 2}]}

    async def test_the_export_lists_the_later_answer_when_two_seats_of_one_person_answer_the_same_round(
        self, link, handler, game_master
    ):
        """A person who holds two seats among a round's players is exported with the answer they gave last."""
        host, guest = await call_of(link, "host", "guest")
        second_seat = await link.join("guest", host.room_id)
        game_master.answer_next(Line("Frage?"), Line("Lissabon."))
        await open_a_question([host, guest, second_seat], host)
        await guest.say(answer("Porto"))
        await sent(host, answer_count(1, 3))
        await second_seat.say(answer("Faro"))
        await sent(host, answer_count(2, 3))

        holdings = await handler.holdings_of("guest")

        assert dict(holdings.features.data) == {"quizzes": [{"call_id": host.room_id, "answer": "Faro", "correct": 0}]}

    async def test_the_export_lists_a_quiz_of_each_call_a_person_sits_in(self, link, handler, game_master):
        """The export drops no quiz of a person who sits in two calls."""
        first_host, first_guest = await call_of(link, "host", "guest")
        second_host, second_guest = await call_of(link, "other", "guest")
        game_master.answer_next(Line("Erste?"), Line("Zweite?"))
        await open_a_question([first_host, first_guest], first_host)
        await open_a_question([second_host, second_guest], second_host)
        await first_guest.say(answer("Porto"))
        await second_guest.say(answer("Faro"))
        await sent(first_host, answer_count(1, 2))
        await sent(second_host, answer_count(1, 2))

        holdings = await handler.holdings_of("guest")

        assert sorted(entry["call_id"] for entry in holdings.features.data["quizzes"]) == sorted(
            [first_host.room_id, second_host.room_id]
        )
        assert withheld_of(holdings) == {"quiz_transcript": 2}
        assert counted(holdings)[0] == {"quiz_part": 2}

    @pytest.mark.parametrize(
        ("erased", "ends_for_others", "hosted_calls"),
        [
            pytest.param("host", 0, 1, id="a call the person hosts with a guest ends with its quiz"),
            pytest.param("guest", 1, 0, id="another starter's quiz the person answered in ends alone"),
        ],
    )
    async def test_a_census_counts_what_the_erasure_after_it_counts_and_changes_nothing(
        self, link, handler, game_master, erased, ends_for_others, hosted_calls
    ):
        """A dry run answers the quiz kinds the real run answers, and the quiz goes on after it."""
        host, guest = await call_of(link, "host", "guest")
        await open_a_question([host, guest], host)
        await guest.say(answer("Porto"))
        await sent(host, answer_count(1, 2))

        census = await handler.holdings_of(erased)

        assert (await game_of(handler, host)).quiz is not None
        erased_holdings = await handler.erase(erased)
        assert counted(census) == counted(erased_holdings) == ({"quiz_part": 1}, {("quiz", "end"): ends_for_others})
        assert census.calls == erased_holdings.calls == hosted_calls
