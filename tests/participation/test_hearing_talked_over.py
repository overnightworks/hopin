"""A person talking over an agent's sentence through HopIn's real `/ws` hearing route, with fake
speech services on loopback ports, and the talked-over record read through the real `/mcp`."""

import time

import pytest
from agents.member import CONTINUE_SPEAKING_TOOL, STOP_SPEAKING_TOOL
from speech_client.realtime_wire import SpeechStarted, TranscriptDelta
from speech_client.wire import VoiceId

from hopin.agent.speech_settings import SpeechService
from hopin.participation.vocabulary import HOLD_STOP_BOUND_SECONDS, HoldOutcome, ParticipationSignal
from tests.participation.support.speaking import hold_report
from tests.participation.support.speaking_scene import refusal_of
from tests.participation.support.tool_calls import call_in
from tests.support.agent_speak import SENTENCE_SECONDS, TEXT, speak
from tests.support.fake_speech import ITEM, WAIT_SECONDS, a_sentence, a_voice_that_lasts, completed
from tests.support.hearing_socket import SOUND, closed_with, hop
from tests.support.loopback_origin import Origin
from tests.support.speech_origin import AUDIENCE_SCOPE, chunked_wav, offering, silent_wav, speaking

pytestmark = [pytest.mark.integration, pytest.mark.hears_through_fake_speech]


POLL_SECONDS = 0.005
LATER_ITEM = "item_two"
IN_THE_SENTENCE = {"at": "in_sentence", "sentence": TEXT}
LEFT_AT_THE_HOLD_SECONDS = HOLD_STOP_BOUND_SECONDS / 2


@pytest.fixture
def speech_origin():
    origin = Origin()
    offering(origin, *VoiceId)
    speaking(origin, chunked_wav(silent_wav(SENTENCE_SECONDS)))
    yield origin
    origin.close()


@pytest.fixture
def speaking_service(speech_origin):
    return SpeechService(speech_origin.base_url, VoiceId.THORSTEN, AUDIENCE_SCOPE)


@pytest.fixture
def agent_speaking(joined_agent):
    """The scene with its owner's agent joined, hearing the owner, and one of its sentences playing."""
    joined_agent.owner.frame_of_type(ParticipationSignal.AGENT_HEARING.value)
    speak(joined_agent)
    return joined_agent


def window_when(scene, condition):
    """The agent's window once `condition` holds of it; the server handles the service's events on its own thread."""
    deadline = time.monotonic() + WAIT_SECONDS
    window = scene.window()
    while not condition(window):
        assert time.monotonic() < deadline, f"the window never came to hold what was awaited: {window}"
        time.sleep(POLL_SECONDS)
        window = scene.window()
    return window


def lasts(session):
    """The service's events of a person's voice that has lasted its bound."""
    for event in a_voice_that_lasts():
        session.say(event)


def seat_stops(scene):
    """Each seat of the call reports that its player holds the sound of the hold it was told."""
    for seat in (scene.owner, scene.member):
        held = seat.frame_of_type(ParticipationSignal.AGENT_HELD.value)
        if held["plays_out"]:
            seat.send(hold_report(held, HoldOutcome.HELD_AFTER_END))
        else:
            seat.send(hold_report(held, HoldOutcome.HELD, voice_id=held["voice_id"], played_seconds=0.0))


def partial_of(scene, text):
    return lambda window: "talked_over" in window and window["talked_over"]["speech"][0]["text"] == text


class TestAPersonTalksOverTheAgentThroughTheRoute:
    def test_call_54_a_voice_that_ends_before_the_bound_holds_nothing_opens_no_record_and_enters_only_as_its_line(
        self, agent_speaking, fake_speech
    ):
        """CALL-54 and CALL-69, CALL-172."""
        with hop(agent_speaking) as socket:
            socket.send_bytes(SOUND)
            session = fake_speech.next_session()
            for event in a_sentence("Ja"):
                session.say(event)
            window = window_when(agent_speaking, lambda read: read["entries"])
            session.hang_up()
            closed_with(socket)

        assert ("talked_over" in window, "interrupted" in window, [entry["text"] for entry in window["entries"]]) == (
            False,
            False,
            ["Ja"],
        )

    def test_call_69_the_final_of_an_earlier_item_arriving_after_a_later_start_does_not_cost_the_lasting_voice_its_hold(
        self, agent_speaking, fake_speech
    ):
        """CALL-54 and CALL-69, CALL-104, CALL-172."""
        starts, lasts_event = a_voice_that_lasts(item_id=LATER_ITEM, started_ms=900)
        with hop(agent_speaking) as socket:
            socket.send_bytes(SOUND)
            session = fake_speech.next_session()
            session.say(SpeechStarted(item_id=ITEM, audio_start_ms=0))
            session.say(starts)
            session.say(completed("Hm"))
            session.say(lasts_event)
            seat_stops(agent_speaking)
            window = window_when(agent_speaking, lambda read: "interrupted" in read)
            session.hang_up()
            closed_with(socket)

        assert (window["interrupted"], [entry["text"] for entry in window["entries"]]) == (
            {"id": "1", "place": IN_THE_SENTENCE},
            ["Hm"],
        )

    def test_call_54_an_item_the_dropped_session_never_finished_leaves_the_next_items_turn_to_end_with_its_final(
        self, agent_speaking, fake_speech
    ):
        """CALL-54 and CALL-58."""
        with hop(agent_speaking) as socket:
            socket.send_bytes(SOUND)
            first = fake_speech.next_session(1)
            first.say(SpeechStarted(item_id=ITEM, audio_start_ms=0))
            first.drop()
            second = fake_speech.next_session(2)
            lasts(second)
            window_when(agent_speaking, lambda read: "talked_over" in read)
            second.say(completed("Moment bitte"))
            window = window_when(agent_speaking, lambda read: read["entries"])
            second.hang_up()
            closed_with(socket)

        assert ("talked_over" in window, [entry["text"] for entry in window["entries"]]) == (False, ["Moment bitte"])

    def test_call_54_the_person_whose_voice_lasts_and_the_words_so_far_stand_in_the_agents_window(
        self, agent_speaking, fake_speech
    ):
        """CALL-54."""
        with hop(agent_speaking) as socket:
            socket.send_bytes(SOUND)
            session = fake_speech.next_session()
            lasts(session)
            started = window_when(agent_speaking, lambda window: "talked_over" in window)
            session.say(TranscriptDelta(item_id=ITEM, delta="Moment"))
            heard = window_when(agent_speaking, partial_of(agent_speaking, "Moment"))
            session.hang_up()
            closed_with(socket)

        name = agent_speaking.owner_account.username
        assert (started["talked_over"], heard["talked_over"]) == (
            {"id": "1", "playing": True, "speech": [{"name": name, "text": ""}]},
            {"id": "1", "playing": True, "speech": [{"name": name, "text": "Moment"}]},
        )

    def test_call_54_the_finished_line_replaces_the_partial_and_the_record_is_gone_with_the_turn(
        self, agent_speaking, fake_speech
    ):
        """CALL-54."""
        with hop(agent_speaking) as socket:
            socket.send_bytes(SOUND)
            session = fake_speech.next_session()
            lasts(session)
            session.say(TranscriptDelta(item_id=ITEM, delta="Moment"))
            window_when(agent_speaking, partial_of(agent_speaking, "Moment"))
            session.say(completed("Moment bitte"))
            window = window_when(agent_speaking, lambda read: read["entries"])
            session.hang_up()
            closed_with(socket)

        assert ("talked_over" in window, [entry["text"] for entry in window["entries"]]) == (False, ["Moment bitte"])

    def test_call_54_a_turn_without_words_removes_the_record(self, agent_speaking, fake_speech):
        """CALL-54, CALL-105."""
        with hop(agent_speaking) as socket:
            socket.send_bytes(SOUND)
            session = fake_speech.next_session()
            lasts(session)
            window_when(agent_speaking, lambda window: "talked_over" in window)
            session.say(completed(""))
            window = window_when(agent_speaking, lambda read: "talked_over" not in read)
            session.hang_up()
            closed_with(socket)

        assert window["entries"] == []

    def test_call_54_the_end_of_the_hop_removes_the_record_of_a_turn_that_never_ended(
        self, agent_speaking, fake_speech
    ):
        """CALL-54, CALL-105."""
        with hop(agent_speaking) as socket:
            socket.send_bytes(SOUND)
            session = fake_speech.next_session()
            lasts(session)
            window_when(agent_speaking, lambda window: "talked_over" in window)
            session.hang_up()
            closed_with(socket)

        assert "talked_over" not in agent_speaking.window()

    def test_call_69_the_agent_is_held_once_its_seat_stopped_the_sound_and_its_sentence_never_ends_by_itself(
        self, agent_speaking, fake_speech
    ):
        """CALL-69."""
        with hop(agent_speaking) as socket:
            socket.send_bytes(SOUND)
            session = fake_speech.next_session()
            lasts(session)
            stopping = window_when(agent_speaking, lambda window: "talked_over" in window)
            seat_stops(agent_speaking)
            started = window_when(agent_speaking, lambda window: "interrupted" in window)

            agent_speaking.call.pass_time(SENTENCE_SECONDS)
            window = agent_speaking.window()
            session.hang_up()
            closed_with(socket)

        assert ("interrupted" in stopping, stopping["talked_over"]["playing"]) == (False, True)
        assert (started["interrupted"], window["interrupted"], window["entries"]) == (
            {"id": "1", "place": IN_THE_SENTENCE},
            {"id": "1", "place": IN_THE_SENTENCE},
            [],
        )


class TestAPersonTalksOverTheEndOfASentenceThroughTheRoute:
    @pytest.fixture
    def played_out_agent(self, agent_speaking, fake_speech):
        """The scene whose agent was talked over in the last second of its sentence, the seats stopped and the sentence
        ended before the placement."""
        agent_speaking.call.pass_time(SENTENCE_SECONDS - LEFT_AT_THE_HOLD_SECONDS)
        with hop(agent_speaking) as socket:
            socket.send_bytes(SOUND)
            session = fake_speech.next_session()
            lasts(session)
            window_when(agent_speaking, lambda window: "talked_over" in window)
            session.hang_up()
            closed_with(socket)
        return agent_speaking

    def test_call_227_the_played_out_sentence_enters_whole_in_the_change_that_places_the_hold_between_sentences(
        self, played_out_agent
    ):
        """CALL-227."""
        seat_stops(played_out_agent)
        stopping = played_out_agent.window()

        played_out_agent.call.pass_time(LEFT_AT_THE_HOLD_SECONDS)
        window = window_when(played_out_agent, lambda read: "interrupted" in read)

        assert ("interrupted" in stopping, stopping["entries"]) == (False, [])
        assert (window["interrupted"], [(e["text"], e.get("cut", False)) for e in window["entries"]]) == (
            {"id": "1", "place": {"at": "between_sentences"}},
            [(TEXT, False)],
        )

    def test_call_228_a_stop_after_the_end_answers_dropped_and_enters_the_whole_line(self, played_out_agent):
        """CALL-228."""
        played_out_agent.call.pass_time(LEFT_AT_THE_HOLD_SECONDS)

        stopped = call_in(played_out_agent, tool=STOP_SPEAKING_TOOL)

        window = played_out_agent.window()
        assert (
            (stopped.is_error, stopped.outcome),
            "interrupted" in window,
            [(e["text"], e.get("cut", False)) for e in window["entries"]],
        ) == (
            (False, {"dropped": True}),
            False,
            [(TEXT, False)],
        )


@pytest.fixture
def held_agent(agent_speaking, fake_speech):
    """The scene whose agent's sentence plays and who is held, the owner's hop gone."""
    with hop(agent_speaking) as socket:
        socket.send_bytes(SOUND)
        session = fake_speech.next_session()
        lasts(session)
        seat_stops(agent_speaking)
        window_when(agent_speaking, lambda window: "interrupted" in window)
        session.hang_up()
        closed_with(socket)
    return agent_speaking


class TestTheAgentDecidesWhileHeld:
    @pytest.mark.parametrize(
        ("interrupted", "refusal"),
        [pytest.param(None, "held", id="no id"), pytest.param("9", "not_interrupted", id="a stale id")],
    )
    def test_call_69_a_speak_that_names_no_hold_or_a_stale_one_is_refused(self, held_agent, interrupted, refusal):
        """CALL-69, CALL-191."""
        assert refusal_of(speak(held_agent, seconds=None, interrupted=interrupted)) == (True, {"refused": refusal})

    def test_call_69_a_stop_with_a_stale_hold_is_refused_not_interrupted_and_the_hold_stands(self, held_agent):
        """CALL-69, CALL-195."""
        refused = call_in(held_agent, tool=STOP_SPEAKING_TOOL, interrupted="9")

        assert (refusal_of(refused), held_agent.window()["interrupted"]) == (
            (True, {"refused": "not_interrupted"}),
            {"id": "1", "place": IN_THE_SENTENCE},
        )

    def test_call_69_a_stop_with_the_hold_answers_the_cut_text_and_the_window_leaves_the_hold_with_the_cut_line(
        self, held_agent
    ):
        """CALL-69, CALL-198."""
        stopped = call_in(held_agent, tool=STOP_SPEAKING_TOOL, interrupted="1")

        window = held_agent.window()
        assert (
            (stopped.is_error, stopped.outcome),
            "interrupted" in window,
            [(e["text"], e["cut"]) for e in window["entries"]],
        ) == (
            (False, {"cut": TEXT}),
            False,
            [(TEXT, True)],
        )


class TestTheAgentContinuesWhileHeld:
    def test_call_70_a_continue_with_the_hold_answers_continued_and_the_window_leaves_the_hold(self, held_agent):
        """CALL-70, CALL-213."""
        continued = call_in(held_agent, tool=CONTINUE_SPEAKING_TOOL, interrupted="1")

        window = held_agent.window()
        assert ((continued.is_error, continued.outcome), "interrupted" in window, window["entries"]) == (
            (False, {"continued": True}),
            False,
            [],
        )

    def test_call_70_a_continue_with_a_stale_hold_is_refused_not_interrupted_and_the_hold_stands(self, held_agent):
        """CALL-70, CALL-215."""
        refused = call_in(held_agent, tool=CONTINUE_SPEAKING_TOOL, interrupted="9")

        assert (refusal_of(refused), held_agent.window()["interrupted"]) == (
            (True, {"refused": "not_interrupted"}),
            {"id": "1", "place": IN_THE_SENTENCE},
        )

    def test_call_70_a_continue_at_a_place_the_agent_does_not_hold_is_not_active(self, held_agent):
        """CALL-70, CALL-216."""
        refused = call_in(held_agent, "no-such-room", tool=CONTINUE_SPEAKING_TOOL, interrupted="1")

        assert refusal_of(refused) == (True, {"refused": "not_active"})
