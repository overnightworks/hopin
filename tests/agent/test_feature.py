import pytest

from hopin.agent.feature import draw_quiz_topics
from hopin.game.quiz import QUIZ_ROUNDS, QUIZ_TOPICS

pytestmark = pytest.mark.integration


def test_a_draw_gives_one_listed_topic_per_round_and_none_twice():
    topics = draw_quiz_topics()

    assert len(set(topics)) == QUIZ_ROUNDS
    assert set(topics) <= set(QUIZ_TOPICS)
