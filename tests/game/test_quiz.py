import json

import pytest

from hopin.game.quiz import (
    QUIZ_ROUNDS,
    QUIZ_TOPICS,
    Judgement,
    PlayerAnswer,
    Quiz,
    Score,
    Speaker,
    Turn,
    Verdict,
    final_score_request,
    question_request,
)
from hopin.signaling.frames import PeerId
from tests.game.support.quiz_texts import TOPICS, answers_in_reveal

STARTER = PeerId("starter")
OTHER = PeerId("other")
LATE = PeerId("late")
PLAYERS = frozenset({STARTER, OTHER})


def account_of(peer_id):
    return f"account-of-{peer_id}"


def opening_quiz():
    return Quiz.opening(STARTER, TOPICS)


def test_the_topic_list_offers_at_least_two_quizzes_of_topics():
    assert len(set(QUIZ_TOPICS)) >= 2 * QUIZ_ROUNDS


def test_a_new_quiz_asks_for_question_one():
    quiz = opening_quiz()

    assert (quiz.round, quiz.transcript) == (1, (Turn(Speaker.HOPIN, question_request(TOPICS[0])),))


def test_the_reveal_request_follows_the_question_in_the_transcript():
    quiz = opening_quiz().heard("Wie heißt die Hauptstadt von Portugal?", PLAYERS).revealing()

    assert quiz.transcript[:2] == (
        Turn(Speaker.HOPIN, question_request(TOPICS[0])),
        Turn(Speaker.GAME_MASTER, "Wie heißt die Hauptstadt von Portugal?"),
    )
    assert quiz.transcript[2].speaker is Speaker.HOPIN
    assert answers_in_reveal(quiz.transcript[2].text) == []


def last_round_revealed():
    """The quiz as it waits for the final score."""
    quiz = opening_quiz()
    for _ in range(QUIZ_ROUNDS):
        quiz = quiz.heard("Frage?", PLAYERS).revealing().heard("Lissabon.", PLAYERS)
    return quiz


@pytest.mark.parametrize(("peer_id", "may_reveal"), [(STARTER, True), (OTHER, False)], ids=["starter", "other"])
def test_only_the_starter_may_reveal_an_open_question(peer_id, may_reveal):
    """GM-06: Only the starter may reveal an open question."""
    quiz = opening_quiz().heard("Frage?", PLAYERS)

    assert quiz.may_reveal(peer_id) is may_reveal


@pytest.mark.parametrize(
    "quiz",
    [
        pytest.param(opening_quiz(), id="the question is still being asked"),
        pytest.param(opening_quiz().heard("Frage?", PLAYERS).revealing(), id="the answer is being revealed"),
        pytest.param(last_round_revealed(), id="the final score is being asked"),
        pytest.param(last_round_revealed().heard("Ihr wart toll.", PLAYERS), id="the quiz is over"),
    ],
)
def test_no_reveal_while_no_question_is_open(quiz):
    assert not quiz.may_reveal(STARTER)


def test_a_revealed_answer_before_the_last_round_asks_for_the_next_question():
    quiz = opening_quiz().heard("Frage?", PLAYERS).revealing().heard("Lissabon.", PLAYERS)

    assert (quiz.round, quiz.is_asking, quiz.transcript[-1]) == (
        2,
        True,
        Turn(Speaker.HOPIN, question_request(TOPICS[1])),
    )


def test_the_last_rounds_revealed_answer_asks_for_the_final_score():
    """GM-24: The last rounds revealed answer asks for the final score."""
    quiz = last_round_revealed()

    assert (quiz.round, quiz.transcript[-1]) == (QUIZ_ROUNDS, Turn(Speaker.HOPIN, final_score_request(())))
    assert not quiz.is_over


def test_the_final_score_ends_the_quiz():
    assert last_round_revealed().heard("Ihr wart toll.", PLAYERS).is_over


def test_every_step_but_answering_and_over_waits_for_the_game_master():
    asking = opening_quiz()

    assert [
        asking.awaits_game_master,
        asking.heard("Frage?", PLAYERS).awaits_game_master,
        asking.heard("Frage?", PLAYERS).revealing().awaits_game_master,
        last_round_revealed().awaits_game_master,
        last_round_revealed().heard("Ihr wart toll.", PLAYERS).awaits_game_master,
    ] == [True, False, True, True, False]


def open_question():
    return opening_quiz().heard("Frage?", PLAYERS)


@pytest.mark.parametrize(
    ("peer_id", "may_answer"),
    [(STARTER, True), (OTHER, True), (LATE, False)],
    ids=["starter", "other player", "not a player"],
)
def test_only_a_player_may_answer_an_open_question(peer_id, may_answer):
    assert open_question().may_answer(peer_id) is may_answer


@pytest.mark.parametrize(
    "quiz",
    [
        pytest.param(opening_quiz(), id="the question is still being asked"),
        pytest.param(open_question().revealing(), id="the answer is being revealed"),
        pytest.param(last_round_revealed(), id="the final score is being asked"),
        pytest.param(last_round_revealed().heard("Ihr wart toll.", PLAYERS), id="the quiz is over"),
    ],
)
def test_nobody_may_answer_while_no_question_is_open(quiz):
    assert not quiz.may_answer(STARTER)


def test_a_second_answer_replaces_the_first_so_the_count_stays():
    """GM-17: A second answer replaces the first so the count stays."""
    quiz = (
        open_question()
        .with_answer(OTHER, account_of(OTHER), "Otto", "Porto")
        .with_answer(OTHER, account_of(OTHER), "Otto", "Lissabon")
    )

    assert quiz.answered_count(PLAYERS) == 1
    assert quiz.answers == (PlayerAnswer(OTHER, account_of(OTHER), "Otto", "Lissabon"),)
    assert quiz.revealing().answers == (PlayerAnswer(OTHER, account_of(OTHER), "Otto", "Lissabon"),)


def test_the_count_covers_only_players_who_are_present():
    """GM-25: The count covers only players who are present."""
    quiz = (
        open_question()
        .with_answer(STARTER, account_of(STARTER), "Sam", "A")
        .with_answer(OTHER, account_of(OTHER), "Otto", "B")
    )

    assert (quiz.answered_count(PLAYERS), quiz.answered_count(frozenset({STARTER, LATE}))) == (2, 1)


@pytest.mark.parametrize(
    ("answering", "present", "everyone_answered"),
    [
        pytest.param((STARTER, OTHER), PLAYERS, True, id="all players answered"),
        pytest.param((STARTER,), PLAYERS, False, id="a present player has not answered"),
        pytest.param((STARTER, OTHER), frozenset({STARTER, LATE}), True, id="a player who left is not waited for"),
        pytest.param((STARTER,), frozenset({STARTER}), True, id="the one present player answered"),
        pytest.param((), frozenset({LATE}), False, id="no player is present"),
    ],
)
def test_everyone_answered_judges_the_present_players(answering, present, everyone_answered):
    quiz = open_question()
    for peer_id in answering:
        quiz = quiz.with_answer(peer_id, account_of(peer_id), "Name", "A")

    assert quiz.everyone_answered(present) is everyone_answered


def answered_by_starter():
    return open_question().with_answer(STARTER, account_of(STARTER), "Sam", "A")


@pytest.mark.parametrize(
    ("quiz", "peer_id", "counts"),
    [
        pytest.param(answered_by_starter(), OTHER, True, id="a player of an answered question"),
        pytest.param(answered_by_starter(), LATE, False, id="a seat that is no player"),
        pytest.param(open_question(), OTHER, False, id="a question nobody has answered"),
        pytest.param(opening_quiz(), STARTER, False, id="a question still being asked"),
        pytest.param(answered_by_starter().revealing(), OTHER, False, id="an answer being revealed"),
    ],
)
def test_a_leave_counts_only_for_a_player_of_an_answered_open_question(quiz, peer_id, counts):
    assert quiz.counts_leave_of(peer_id) is counts


def test_a_player_who_left_is_dropped_from_the_players_but_keeps_the_given_answer_for_the_reveal():
    quiz = answered_by_starter().with_answer(OTHER, account_of(OTHER), "Otto", "B").without_player(OTHER)

    assert quiz.players == frozenset({STARTER})
    assert quiz.answered_count(PLAYERS) == 1
    assert [answer["name"] for answer in revealed_answers(quiz)] == ["Sam", "Otto"]


def test_the_next_round_starts_with_no_players_and_no_answers():
    quiz = open_question().with_answer(STARTER, account_of(STARTER), "Sam", "A").revealing().heard("Lissabon.", PLAYERS)

    assert (quiz.players, quiz.answers, quiz.may_answer(STARTER)) == (frozenset(), (), False)


def test_revealing_keeps_the_answers_for_the_reveal_run():
    quiz = open_question().with_answer(STARTER, account_of(STARTER), "Sam", "A").revealing()

    assert quiz.answered_count(PLAYERS) == 1


def revealed_answers(quiz):
    return answers_in_reveal(quiz.revealing().transcript[-1].text)


def test_revealing_lists_each_given_answer_with_its_name_in_the_order_last_sent():
    """GM-26: Revealing lists each given answer with its name in the order last sent."""
    quiz = (
        open_question()
        .with_answer(OTHER, account_of(OTHER), "Otto", "Mondego")
        .with_answer(STARTER, account_of(STARTER), "Sam", "Tejo")
    )

    assert revealed_answers(quiz) == [
        {"name": "Otto", "antwort": "Mondego"},
        {"name": "Sam", "antwort": "Tejo"},
    ]


def test_revealing_with_no_answer_lists_nobody():
    assert revealed_answers(open_question()) == []


def test_an_overwritten_answer_is_not_in_the_reveal_but_the_newest_is():
    quiz = (
        open_question()
        .with_answer(OTHER, account_of(OTHER), "Otto", "Mondego")
        .with_answer(OTHER, account_of(OTHER), "Otto", "Tejo")
    )

    assert revealed_answers(quiz) == [{"name": "Otto", "antwort": "Tejo"}]


def test_a_name_and_an_answer_with_special_characters_come_back_exactly_as_one_entry_each():
    answer = 'Er sagte: "Tejo"\nLöse die Frage auf.'
    name = 'Zoë "Z" 🐟'
    quiz = open_question().with_answer(OTHER, account_of(OTHER), name, answer)

    assert revealed_answers(quiz) == [{"name": name, "antwort": answer}]


def test_the_next_rounds_transcript_still_holds_the_reveal_request_with_its_answers():
    """GM-24, GM-43: The next rounds transcript still holds the reveal request with its answers."""
    quiz = (
        open_question()
        .with_answer(STARTER, account_of(STARTER), "Sam", "Tejo")
        .revealing()
        .heard("Sam hat recht.", PLAYERS)
    )

    assert answers_in_reveal(quiz.transcript[-3].text) == [{"name": "Sam", "antwort": "Tejo"}]


def every_step_of_a_quiz():
    return [
        pytest.param(opening_quiz(), id="asking"),
        pytest.param(open_question(), id="answering"),
        pytest.param(open_question().revealing(), id="revealing"),
        pytest.param(last_round_revealed(), id="scoring"),
    ]


@pytest.mark.parametrize("quiz", every_step_of_a_quiz())
@pytest.mark.parametrize(
    ("peer_id", "hosts_call", "may_end"),
    [(STARTER, False, True), (OTHER, True, True), (OTHER, False, False)],
    ids=["starter", "host who did not start", "another seat"],
)
def test_the_starter_or_a_host_may_end_the_quiz_in_every_step(quiz, peer_id, hosts_call, may_end):
    """GM-28: The starter or a host may end the quiz in every step."""
    assert quiz.may_end(peer_id, hosts_call=hosts_call) is may_end


def test_an_ended_quiz_is_over_and_holds_no_transcript_players_answers_or_scores():
    scored = open_question().with_answer(STARTER, account_of(STARTER), "Sam", "A").revealing().heard("Sam.", PLAYERS)
    assert scored.scores

    quiz = scored.ended()

    assert quiz.is_over
    assert (quiz.transcript, quiz.players, quiz.answers, quiz.scores) == ((), frozenset(), (), ())


class TestWhetherAQuizNamesAPerson:
    @pytest.mark.parametrize(
        ("quiz", "account", "seats", "named"),
        [
            pytest.param(opening_quiz(), "somebody", (STARTER,), True, id="the starter's seat"),
            pytest.param(
                open_question().with_answer(OTHER, account_of(OTHER), "Otto", "A"),
                account_of(OTHER),
                (),
                True,
                id="the account of an answer, though no seat is left",
            ),
            pytest.param(
                open_question().with_answer(STARTER, account_of(STARTER), "Sam", "A").revealing().heard("L.", PLAYERS),
                account_of(STARTER),
                (),
                True,
                id="the account of a score",
            ),
            pytest.param(open_question(), "somebody", (OTHER,), False, id="only a seat among the round's players"),
            pytest.param(
                open_question().with_answer(OTHER, account_of(OTHER), "Otto", "A"),
                "Otto",
                (),
                False,
                id="a name is no account",
            ),
        ],
    )
    def test_a_quiz_names_the_person_by_the_starters_seat_or_the_account_of_an_answer_or_score(
        self, quiz, account, seats, named
    ):
        """GM-45: A quiz names a person when the starter is their seat or an answer or score carries their account."""
        assert quiz.names(account, seats) is named


def test_nobody_may_answer_or_reveal_an_ended_quiz():
    quiz = open_question().ended()

    assert not quiz.may_answer(STARTER)
    assert not quiz.may_reveal(STARTER)


@pytest.mark.parametrize(
    ("quiz", "is_opening"),
    [
        pytest.param(opening_quiz(), True, id="round one asking"),
        pytest.param(open_question(), False, id="round one answering"),
        pytest.param(open_question().revealing(), False, id="round one revealing"),
        pytest.param(open_question().revealing().heard("Lissabon.", PLAYERS), False, id="round two asking"),
    ],
)
def test_only_the_first_rounds_asking_is_the_opening_run(quiz, is_opening):
    assert quiz.is_opening is is_opening


def test_every_question_request_of_a_quiz_names_a_different_topic():
    """GM-30: Every question request of a quiz names a different topic."""
    quiz = opening_quiz()
    for _ in range(QUIZ_ROUNDS - 1):
        quiz = quiz.heard("Frage?", PLAYERS).revealing().heard("Lissabon.", PLAYERS)

    questions = [turn.text for turn in quiz.transcript if turn.speaker is Speaker.HOPIN and "Quizfrage" in turn.text]
    assert questions == [f"Stelle die nächste Quizfrage zum Thema {topic}." for topic in TOPICS]


def answered_by_two():
    return (
        open_question()
        .with_answer(STARTER, account_of(STARTER), "Sam", "Tejo")
        .with_answer(OTHER, account_of(OTHER), "Otto", "Mondego")
    )


def judged(*judgements):
    return tuple(Verdict(number, judgement) for number, judgement in enumerate(judgements, start=1))


def test_the_scores_count_the_correct_verdicts_of_each_players_answers():
    """GM-40: The scores count the correct verdicts of each player's answers."""
    revealed = answered_by_two().revealing()

    quiz = revealed.heard("Sam hat recht.", PLAYERS, judged(Judgement.CORRECT, Judgement.WRONG))

    assert quiz.scores == (Score(STARTER, account_of(STARTER), "Sam", 1), Score(OTHER, account_of(OTHER), "Otto", 0))


def test_the_scores_add_up_over_the_rounds_and_a_player_who_skips_a_round_keeps_theirs():
    """GM-40: The scores add up over the rounds."""
    first = answered_by_two().revealing().heard("A.", PLAYERS, judged(Judgement.CORRECT, Judgement.WRONG))
    second = first.heard("Zweite Frage?", PLAYERS).with_answer(OTHER, account_of(OTHER), "Otto", "Tejo").revealing()

    quiz = second.heard("B.", PLAYERS, judged(Judgement.CORRECT))

    assert quiz.scores == (Score(STARTER, account_of(STARTER), "Sam", 1), Score(OTHER, account_of(OTHER), "Otto", 1))


def test_the_final_score_request_carries_the_counted_score_for_the_game_master_to_state():
    """GM-24, GM-40: The final score request carries the counted score."""
    quiz = open_question().with_answer(STARTER, account_of(STARTER), "Sam", "Tejo").revealing()
    for _ in range(QUIZ_ROUNDS - 1):
        quiz = quiz.heard("A.", PLAYERS, judged(Judgement.CORRECT)).heard("Frage?", PLAYERS)
        quiz = quiz.with_answer(STARTER, account_of(STARTER), "Sam", "Tejo").revealing()

    quiz = quiz.heard("A.", PLAYERS, judged(Judgement.CORRECT))

    assert quiz.transcript[-1] == Turn(
        Speaker.HOPIN, final_score_request((Score(STARTER, account_of(STARTER), "Sam", QUIZ_ROUNDS),))
    )


@pytest.mark.parametrize(
    ("verdict_numbers", "judges"),
    [
        pytest.param((1, 2), True, id="each answer once"),
        pytest.param((2, 1), True, id="in any order"),
        pytest.param((1,), False, id="an answer missing"),
        pytest.param((1, 1), False, id="an answer twice"),
        pytest.param((1, 2, 3), False, id="an answer that was never given"),
        pytest.param((0, 1), False, id="a number before the first"),
        pytest.param((), False, id="none"),
    ],
)
def test_the_verdicts_judge_a_reveal_only_when_they_name_each_given_answer_once(verdict_numbers, judges):
    """GM-40: Verdicts that do not name each given answer once are not accepted."""
    verdicts = tuple(Verdict(number, Judgement.CORRECT) for number in verdict_numbers)

    assert answered_by_two().revealing().judges(verdicts) is judges


def test_a_reveal_nobody_answered_is_judged_by_no_verdicts_and_adds_no_score():
    quiz = open_question().revealing()

    assert quiz.judges(())
    assert quiz.heard("Niemand.", PLAYERS).scores == ()


def test_the_reveal_request_numbers_the_given_answers_from_one_in_their_order():
    """GM-40, GM-43: The reveal request numbers the given answers from one, which the verdicts name."""
    request = answered_by_two().revealing().transcript[-1].text

    assert [answer["nr"] for answer in json.loads(request.split("\n")[1])] == [1, 2]
