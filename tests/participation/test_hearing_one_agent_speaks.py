"""Of several agents in one call only one speaks at a time: two agents of one seat at HopIn's real `/mcp` and `/ws`,
with fake speech services on loopback ports, and a person who talks over them through the hearing route."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from functools import partial

import pytest
from agents.member import CONTINUE_SPEAKING_TOOL, LEASE_SECONDS, SET_TURN_STATE_TOOL, STOP_SPEAKING_TOOL
from speech_client.testing import AudioAnswer, Close, RefusalAnswer, Sentence
from speech_client.wire import SPEECH_PATH, RefusalCode, VoiceId, refusal

from hopin.agent.tools import SPEAK_MAX_CHARACTERS
from hopin.participation.vocabulary import ParticipationSignal
from hopin.signaling.call_store import CallStore
from tests.participation.support.hearing_scene import lasts, says_a_word, talks_over_until_held
from tests.participation.support.speaking_scene import (
    ANSWER_SECONDS,
    LINE,
    SOUND,
    VOICE,
    drained,
    refusal_of,
    still_waiting,
)
from tests.participation.support.tool_calls import call_in
from tests.support.agent_speak import SENTENCE_SECONDS, TEXT, speak
from tests.support.call_state import carrying
from tests.support.dialed_call import RESOURCE_UPDATED, window_uri
from tests.support.hearing_socket import SOUND as HEARD_SOUND
from tests.support.hearing_socket import closed_with, hop, session_number
from tests.support.loopback_origin import http_response
from tests.support.speech_origin import (
    split_wav,
)
from tests.support.waiting import wait_for

pytestmark = [pytest.mark.integration, pytest.mark.hears_through_fake_speech, pytest.mark.speaks_through_fake_speech]

SECOND_TEXT = "Und ich"
TAKEN = (True, {"refused": "taken"})
SPOKEN = {"spoken": True}
HELD = ParticipationSignal.AGENT_HELD.value
STOP = ParticipationSignal.AGENT_STOP.value
THINKING = ParticipationSignal.AGENT_THINKING.value
TURN_STATE = ParticipationSignal.AGENT_TURN_STATE.value
PLAYED_AT_THE_HOLD_SECONDS = 0.5
BRIEF_TOKEN_SECONDS = LEASE_SECONDS // 2


@pytest.fixture
def two_agents(joined_agent):
    """The scene whose owner added a second agent of its own, both joined and hearing the owner."""
    joined_agent.add_second_agent()
    return joined_agent


def second_speaks(scene, **named):
    """The second agent's `speak` call."""
    return speak(scene, SECOND_TEXT, token=scene.second_token, **named)


def frames_about_agents(scene, seat, *types):
    """The frames of these types the seat was sent until now, each as its type and the agent it names: `first` or
    `second`."""
    agents = {scene.agent_id: "first", scene.second_agent_id: "second"}
    return [(frame["type"], agents[frame["agent_id"]]) for frame in seat.received if frame["type"] in types]


def refused_instructions():
    """The wire's refusal of a style, as bytes for the raw origin, which can hold it."""
    wired = refusal(RefusalCode.INVALID_REQUEST, "instructions")
    status = f"{wired.status.value} {wired.status.phrase}"
    return http_response(status, wired.model_dump_json().encode())


def lines_of(window):
    return [(line["text"], line.get("cut", False)) for line in window["entries"]]


def holds_the_speech(fake_speech):
    """The speech service speaks no sentence until it is released; the number of sentences it was asked for before."""
    fake_speech.answer_speech(AudioAnswer(Sentence((SOUND,)), held_before=0))
    return len(fake_speech.speech_requests)


def asked_for_the_speech(fake_speech, asked_before):
    wait_for(lambda: len(fake_speech.speech_requests), lambda asked: asked > asked_before, ANSWER_SECONDS)


def speaks_again(fake_speech):
    """The speech service speaks the sentences it holds and every later one."""
    fake_speech.answer_speech(AudioAnswer(Sentence((SOUND,))))
    fake_speech.release()


@pytest.fixture(params=["its sentence plays", "a sentence of it waits", "its sentence renders", "it is stopping"])
def first_has_the_floor(request, two_agents, fake_speech):
    """The scene whose first agent keeps the floor in the way the param says."""
    match request.param:
        case "its sentence plays":
            speak(two_agents)
            yield two_agents
        case "a sentence of it waits":
            speak(two_agents)
            request.getfixturevalue("speaking_behind")()
            yield two_agents
        case "its sentence renders":
            asked = holds_the_speech(fake_speech)
            with ThreadPoolExecutor(max_workers=1) as pool:
                first = pool.submit(speak, two_agents)
                asked_for_the_speech(fake_speech, asked)
                yield two_agents
                speaks_again(fake_speech)
                assert first.result(ANSWER_SECONDS).outcome == SPOKEN
        case _:
            speak(two_agents)
            with hop(two_agents) as socket:
                socket.send_bytes(HEARD_SOUND)
                lasts(session_number(fake_speech, 1))
                two_agents.owner.frame_of_type(HELD)
                yield two_agents
                session_number(fake_speech, 1).play(Close())
                closed_with(socket)


class TestAnotherAgentHasTheFloor:
    def test_call_167_a_speak_is_refused_taken_and_nothing_of_it_sounds_or_is_written(
        self, first_has_the_floor, fake_speech
    ):
        """CALL-167, CALL-432, CALL-458; rows 1, 11 and 14 of the scenario matrix."""
        requests_before = len(fake_speech.speech_requests)

        refused = second_speaks(first_has_the_floor)

        drained(first_has_the_floor)
        told = frames_about_agents(first_has_the_floor, first_has_the_floor.owner, VOICE, LINE, STOP)
        windows = [first_has_the_floor.window(), first_has_the_floor.window(first_has_the_floor.second_token)]
        assert (
            refusal_of(refused),
            [about for about in told if about[1] == "second" or about[0] == STOP],
            len(fake_speech.speech_requests),
            [SECOND_TEXT in [text for text, _ in lines_of(window)] for window in windows],
            [window["place_floor"] for window in windows],
        ) == (TAKEN, [], requests_before, [False, False], ["free", "taken"])

    def test_call_167_of_two_speaks_at_once_the_first_handled_is_spoken_and_the_other_refused(
        self, two_agents, fake_speech
    ):
        """CALL-167; row 2 of the scenario matrix."""
        holds_the_speech(fake_speech)
        with ThreadPoolExecutor(max_workers=2) as pool:
            calls = [pool.submit(speak, two_agents), pool.submit(second_speaks, two_agents)]
            answered, unanswered = wait(calls, ANSWER_SECONDS, return_when=FIRST_COMPLETED)
            speaks_again(fake_speech)
            [refused], [handled] = answered, unanswered
            outcomes = (refusal_of(refused.result()), handled.result(ANSWER_SECONDS).outcome)

        assert (outcomes, len(fake_speech.speech_requests)) == ((TAKEN, SPOKEN), 1)

    def test_call_167_a_person_talking_over_the_speaker_holds_it_alone(self, two_agents, fake_speech):
        """CALL-167, CALL-69; row 4 of the scenario matrix."""
        speak(two_agents)
        second_speaks(two_agents)

        talks_over_until_held(two_agents, fake_speech)

        drained(two_agents)
        assert (
            "interrupted" in two_agents.window(),
            "interrupted" in two_agents.window(two_agents.second_token),
            frames_about_agents(two_agents, two_agents.owner, HELD),
        ) == (True, False, [(HELD, "first")])


@pytest.fixture
def first_gave_way(two_agents, fake_speech, speaking_behind):
    """The first agent is held with a sentence waiting and nobody speaks; then the second speaks. The scene, the answer
    of the waiting sentence and the second's."""
    speak(two_agents)
    waiting = speaking_behind()
    talks_over_until_held(two_agents, fake_speech, PLAYED_AT_THE_HOLD_SECONDS)
    spoken = second_speaks(two_agents)
    return two_agents, waiting, spoken


class TestAHeldAgentThatGivesWay:
    def test_call_433_it_ends_as_at_its_own_stop(self, first_gave_way):
        """CALL-433, CALL-167; rows 6 and 11 of the scenario matrix."""
        scene, waiting, spoken = first_gave_way

        windows = [scene.window(), scene.window(scene.second_token)]

        drained(scene)
        stands = [name for window in windows for name in ("interrupted", "went_on") if name in window]
        assert (
            spoken.outcome,
            refusal_of(waiting.result(ANSWER_SECONDS)),
            stands,
            [lines_of(window) for window in windows],
            [frames_about_agents(scene, seat, VOICE, HELD, STOP) for seat in (scene.owner, scene.member)],
        ) == (
            SPOKEN,
            (True, {"refused": "stopped"}),
            [],
            [[(TEXT, True)]] * 2,
            [[(VOICE, "first"), (HELD, "first"), (STOP, "first"), (VOICE, "second")]] * 2,
        )

    def test_call_167_the_new_speaker_is_not_refused_its_next_sentence(self, first_gave_way, speaking_behind):
        """CALL-167, CALL-433, CALL-458: the floor hears at once that the dropped sentence ended."""
        scene, *_ = first_gave_way
        floors = [scene.window(token)["place_floor"] for token in (scene.token, scene.second_token)]

        behind = speaking_behind(token=scene.second_token)

        assert (floors, still_waiting(scene, behind)) == (["taken", "free"], True)

    @pytest.mark.parametrize(
        ("decides", "refusal"),
        [
            pytest.param(
                partial(call_in, tool=CONTINUE_SPEAKING_TOOL, interrupted="1"), "not_interrupted", id="continues"
            ),
            pytest.param(partial(call_in, tool=STOP_SPEAKING_TOOL, interrupted="1"), "not_interrupted", id="stops"),
            pytest.param(partial(speak, interrupted="1", seconds=None), "not_interrupted", id="speaks naming it"),
            pytest.param(partial(call_in, tool=STOP_SPEAKING_TOOL), "nothing_playing", id="stops with no id"),
            pytest.param(partial(speak, seconds=None), "taken", id="speaks with no id"),
        ],
    )
    def test_call_433_its_hold_is_gone_for_its_later_calls(self, first_gave_way, decides, refusal):
        """CALL-433; row 7 of the scenario matrix."""
        scene, *_ = first_gave_way

        refused = decides(scene)

        assert (refusal_of(refused), lines_of(scene.window())) == (
            (True, {"refused": refusal}),
            [(TEXT, True)],
        )

    @pytest.mark.parametrize(
        ("accepted", "answer", "named", "outcome"),
        [
            pytest.param(
                {"voices": [VoiceId.RYAN]},
                RefusalAnswer(refusal(RefusalCode.INVALID_REQUEST, "instructions")),
                {"style": "whispering"},
                {"refused": "style_unavailable"},
                id="speech refuses its style",
            ),
            pytest.param(
                {}, RefusalAnswer(refusal(RefusalCode.UNAVAILABLE)), {}, {"written": True}, id="no sound comes"
            ),
        ],
    )
    def test_call_433_the_floor_is_free_when_the_speak_it_gave_way_to_makes_no_sound(
        self, joined_agent, fake_speech, speaking_behind, accepted, answer, named, outcome
    ):
        """CALL-433; row 9 of the scenario matrix."""
        joined_agent.add_second_agent(**accepted)
        speak(joined_agent)
        waiting = speaking_behind()
        talks_over_until_held(joined_agent, fake_speech, PLAYED_AT_THE_HOLD_SECONDS)
        fake_speech.answer_speech(answer)

        unspoken = second_speaks(joined_agent, **named)

        fake_speech.answer_speech(AudioAnswer(Sentence((SOUND,))))
        again = speak(joined_agent)
        assert (
            unspoken.outcome,
            again.outcome,
            refusal_of(waiting.result(ANSWER_SECONDS)),
            "interrupted" in joined_agent.window(),
        ) == (outcome, SPOKEN, (True, {"refused": "stopped"}), False)


class TestTheRefusedAgentIsWoken:
    @pytest.mark.speaks_through_raw_origin
    def test_call_459_its_open_listen_is_told_when_speech_refuses_the_speakers_style(
        self, joined_agent, raw_speech_origin
    ):
        """CALL-459; row 23 of the scenario matrix."""
        joined_agent.add_second_agent(voices=[VoiceId.RYAN])
        raw_speech_origin.serve(SPEECH_PATH, refused_instructions(), held=True)
        with ThreadPoolExecutor(max_workers=1) as pool:
            unspoken = pool.submit(second_speaks, joined_agent, style="whispering")
            assert raw_speech_origin.received[SPEECH_PATH].wait(ANSWER_SECONDS), "the sentence never reached speech"
            refused = speak(joined_agent)
            while_it_renders = joined_agent.window()["place_floor"]
            uri = window_uri(joined_agent.owner.room_id)
            with joined_agent.call.open_listen(joined_agent.token, [uri]) as listen:
                raw_speech_origin.release[SPEECH_PATH].set()
                told = listen.wait_for(RESOURCE_UPDATED, ANSWER_SECONDS)
            outcome = unspoken.result(ANSWER_SECONDS).outcome

        window = joined_agent.window()
        assert (refusal_of(refused), while_it_renders, outcome, told, window["place_floor"], window["entries"]) == (
            TAKEN,
            "taken",
            {"refused": "style_unavailable"},
            True,
            "free",
            [],
        )


def it_is_silent(scene, fake_speech):
    """The first agent, which has said nothing. Its token and its id."""
    return scene.token, scene.agent_id


def another_has_the_floor(scene, fake_speech):
    """The second agent while the first one's sentence plays. Its token and its id."""
    speak(scene)
    return scene.second_token, scene.second_agent_id


def it_is_held(scene, fake_speech):
    """The first agent, held over its playing sentence after a person's word. Its token and its id."""
    speak(scene)
    talks_over_until_held(scene, fake_speech, PLAYED_AT_THE_HOLD_SECONDS)
    return scene.token, scene.agent_id


def it_is_held_after_two_words(scene, fake_speech):
    """The held first agent after the person's next turn said another word. Its token and its id."""
    token, agent_id = it_is_held(scene, fake_speech)
    with hop(scene) as socket:
        socket.send_bytes(HEARD_SOUND)
        session = session_number(fake_speech, 2)
        lasts(session)
        says_a_word(scene, session, "Halt")
        session.play(Close())
        closed_with(socket)
    return token, agent_id


class TestARefusalKnownAtTheCall:
    @pytest.mark.parametrize(
        ("stated", "frame_type", "field", "told"),
        [
            pytest.param({"thinking": True}, THINKING, "on", [True], id="thinking"),
            pytest.param({"thinking": False, "stopped": "busy"}, TURN_STATE, "outcome", ["busy"], id="outcome"),
        ],
    )
    @pytest.mark.parametrize(
        ("arranged", "named", "refusal"),
        [
            pytest.param(another_has_the_floor, {}, "taken", id="taken"),
            pytest.param(it_is_held, {}, "held", id="held"),
            pytest.param(it_is_held, {"interrupted": "9"}, "not_interrupted", id="not_interrupted"),
            pytest.param(it_is_held_after_two_words, {"interrupted": "1", "told_changes": 1}, "stale", id="stale"),
            pytest.param(it_is_silent, {"text": "x" * (SPEAK_MAX_CHARACTERS + 1)}, "too_long", id="too_long"),
        ],
    )
    def test_call_436_a_refused_speak_leaves_the_agents_stated_turn_standing(
        self, two_agents, fake_speech, arranged, named, refusal, stated, frame_type, field, told
    ):
        """CALL-432, CALL-436."""
        token, agent_id = arranged(two_agents, fake_speech)
        call_in(two_agents, tool=SET_TURN_STATE_TOOL, token=token, **stated)

        refused = speak(two_agents, token=token, **named)

        drained(two_agents)
        standing = [
            frame[field]
            for frame in two_agents.owner.received
            if frame["type"] == frame_type and frame["agent_id"] == agent_id
        ]
        assert (refusal_of(refused), standing) == ((True, {"refused": refusal}), told)

    @pytest.mark.parametrize(
        ("holds_a_token", "named", "refusal"),
        [
            pytest.param(True, {"language": "xx"}, "language_unavailable", id="a language speech does not know"),
            pytest.param(True, {"style": "louder"}, "style_unavailable", id="a style no voice of its takes"),
            pytest.param(False, {}, "unavailable", id="no token held"),
        ],
    )
    def test_call_434_comes_before_the_floor_is_taken(
        self, joined_agent, fake_speech, speaking_behind, holds_a_token, named, refusal
    ):
        """CALL-434."""
        joined_agent.call.issuer.standard_token_exchange_enabled = holds_a_token
        joined_agent.add_second_agent()
        speak(joined_agent)
        waiting = speaking_behind()

        while_it_plays = second_speaks(joined_agent, **named)
        talks_over_until_held(joined_agent, fake_speech, PLAYED_AT_THE_HOLD_SECONDS)
        while_it_is_held = second_speaks(joined_agent, **named)

        assert (
            [refusal_of(dialed) for dialed in (while_it_plays, while_it_is_held)],
            "interrupted" in joined_agent.window(),
            still_waiting(joined_agent, waiting),
        ) == ([(True, {"refused": refusal})] * 2, True, True)


def its_last_sentence_ends(scene, fake_speech):
    speak(scene)
    scene.call.pass_time(SENTENCE_SECONDS)


def it_stops(scene, fake_speech):
    speak(scene)
    call_in(scene, tool=STOP_SPEAKING_TOOL)


def its_voice_fails(scene, fake_speech):
    fake_speech.answer_speech(RefusalAnswer(refusal(RefusalCode.UNAVAILABLE)))
    assert speak(scene).outcome == {"written": True}
    fake_speech.answer_speech(AudioAnswer(Sentence((SOUND,))))


@pytest.fixture
def tokens_lapse_within_a_lease(adding_call):
    """The issuer grants every agent a token that lapses while its place still stands."""
    adding_call.issuer.exchange_answer_members["expires_in"] = BRIEF_TOKEN_SECONDS


def lapses_the_token_as_the_thinking_ends(monkeypatch, scene):
    """The clock passes the brief tokens' life while the seats are told that an agent no longer thinks."""
    commit = CallStore.commit
    tells_thinking = carrying(THINKING)

    async def commit_after_the_lapse(store, committed):
        if tells_thinking(committed):
            scene.call.scheduler.skip(BRIEF_TOKEN_SECONDS)
        return await commit(store, committed)

    monkeypatch.setattr(CallStore, "commit", commit_after_the_lapse)


def plays_on(_scene, _fake_speech):
    """Nobody talks over the sentence while its sound runs dry."""


def is_held_and_goes_on(scene, fake_speech):
    """A person talks over the sentence while its sound has run dry, and its agent goes on."""
    talks_over_until_held(scene, fake_speech, PLAYED_AT_THE_HOLD_SECONDS)
    call_in(scene, tool=CONTINUE_SPEAKING_TOOL, interrupted="1")


class TestASoundThatRanDry:
    @pytest.mark.parametrize("meanwhile", [plays_on, is_held_and_goes_on], ids=lambda case: case.__name__)
    def test_call_167_the_floor_is_kept_until_a_late_rest_has_had_its_time_to_play(
        self, two_agents, fake_speech, meanwhile
    ):
        """CALL-160, CALL-442, CALL-167, CALL-118, CALL-218: the second half arrives after the first played out, and
        sounds from then."""
        half = SENTENCE_SECONDS / 2
        fake_speech.answer_speech(AudioAnswer(Sentence(split_wav(SOUND)), held_before=1))
        speak(two_agents, seconds=None)
        two_agents.call.pass_time(SENTENCE_SECONDS)
        meanwhile(two_agents, fake_speech)
        fake_speech.release()
        assert two_agents.call.scheduler.wait_for_timer(half)

        two_agents.call.pass_time(half / 2)
        while_the_rest_plays = second_speaks(two_agents, seconds=None)
        two_agents.call.pass_time(half / 2)
        drained(two_agents)
        fake_speech.answer_speech(AudioAnswer(Sentence((SOUND,))))
        after_it = second_speaks(two_agents)

        assert (refusal_of(while_the_rest_plays), after_it.outcome) == (TAKEN, SPOKEN)


class TestTheFloorIsFree:
    @pytest.mark.parametrize(
        "falls_silent",
        [its_last_sentence_ends, it_stops, its_voice_fails],
        ids=lambda case: case.__name__,
    )
    def test_call_167_once_the_speaker_is_silent(self, two_agents, fake_speech, falls_silent):
        """CALL-167; rows 8 and 11 of the scenario matrix."""
        falls_silent(two_agents, fake_speech)

        assert second_speaks(two_agents).outcome == SPOKEN

    def test_call_167_to_the_speakers_next_sentence_once_the_other_ended_before_it(self, two_agents):
        """CALL-167; row 12 of the scenario matrix."""
        answers = []
        for speaks in (speak, second_speaks, speak):
            answers.append(speaks(two_agents).outcome)
            two_agents.call.pass_time(SENTENCE_SECONDS)

        assert answers == [SPOKEN] * 3

    def test_call_167_not_between_two_sentences_while_the_speakers_next_one_renders(self, two_agents, fake_speech):
        """CALL-167, CALL-458; rows 12 and 29 of the scenario matrix."""
        speak(two_agents)
        asked = holds_the_speech(fake_speech)
        with ThreadPoolExecutor(max_workers=1) as pool:
            next_one = pool.submit(speak, two_agents)
            asked_for_the_speech(fake_speech, asked)
            two_agents.call.pass_time(SENTENCE_SECONDS)

            refused = second_speaks(two_agents)

            floor = two_agents.window(two_agents.second_token)["place_floor"]
            waits = still_waiting(two_agents, next_one)
            speaks_again(fake_speech)
            assert (refusal_of(refused), floor, waits, next_one.result(ANSWER_SECONDS).outcome) == (
                TAKEN,
                "taken",
                True,
                SPOKEN,
            )

    @pytest.mark.usefixtures("tokens_lapse_within_a_lease")
    def test_call_167_when_the_speakers_token_lapses_after_it_took_the_floor(
        self, two_agents, fake_speech, monkeypatch
    ):
        """CALL-167, CALL-133: speech is never asked on a token that lapsed since the take."""
        call_in(two_agents, tool=SET_TURN_STATE_TOOL, thinking=True)
        lapses_the_token_as_the_thinking_ends(monkeypatch, two_agents)

        refused = speak(two_agents)

        asked = len(fake_speech.speech_requests)
        assert (refusal_of(refused), asked, second_speaks(two_agents).outcome) == (
            (True, {"refused": "unavailable"}),
            0,
            SPOKEN,
        )
