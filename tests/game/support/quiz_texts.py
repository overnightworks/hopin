"""The quiz's texts the tests read: the fixed topics and the answers a reveal request lists."""

import json

from hopin.game.quiz import QUIZ_ROUNDS, QUIZ_TOPICS, REVEAL_REQUEST

TOPICS = QUIZ_TOPICS[:QUIZ_ROUNDS]


def answers_in_reveal(text):
    """The answers a reveal request lists: its first line is the fixed request, its second the JSON list."""
    request, answers = text.split("\n")
    assert request == REVEAL_REQUEST
    return [{key: value for key, value in answer.items() if key != "nr"} for answer in json.loads(answers)]
