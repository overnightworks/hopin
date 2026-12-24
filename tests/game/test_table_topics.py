import pytest

from hopin.game.quiz import QUIZ_ROUNDS, QUIZ_TOPICS, question_request
from hopin.game.table import Game, Line
from tests.game.support.table_world import END, IDLE, call_of, open_a_question, sent_to_all
from tests.support.settling import until_every_other_task_is_blocked

pytestmark = pytest.mark.integration

FIRST_QUIZ = tuple(QUIZ_TOPICS[:QUIZ_ROUNDS])
SECOND_QUIZ = tuple(QUIZ_TOPICS[QUIZ_ROUNDS : 2 * QUIZ_ROUNDS])


@pytest.fixture
def game(deadlines, game_master, voice, voices):
    drawn = iter([FIRST_QUIZ, SECOND_QUIZ])

    return Game(
        deadlines=deadlines,
        game_master=game_master,
        topic_drawer=lambda: next(drawn),
        voice=voice,
        voices=voices,
    )


@pytest.mark.asyncio
async def test_each_quiz_started_in_a_room_draws_its_own_topics(link, game_master):
    """GM-30: Each quiz started in a room draws its own topics."""
    host, guest = await call_of(link, "host", "guest")
    game_master.answer_next(Line("Frage?"), Line("Frage?"))
    await open_a_question([host, guest], host)
    await host.say(END)
    await sent_to_all([host, guest], IDLE)
    await until_every_other_task_is_blocked()
    await open_a_question([host, guest], host, times=2)

    first, second = game_master.calls
    assert first.transcript[0].text == question_request(FIRST_QUIZ[0])
    assert second.transcript[0].text == question_request(SECOND_QUIZ[0])
