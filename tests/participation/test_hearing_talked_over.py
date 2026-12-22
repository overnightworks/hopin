"""A person talking over an agent's sentence through HopIn's real `/ws` hearing route, with fake
speech services on loopback ports, and the talked-over record read through the real `/mcp`."""

from concurrent.futures import ThreadPoolExecutor, wait

import pytest
from agents.member import CONTINUE_SPEAKING_TOOL, STOP_SPEAKING_TOOL
from speech_client.realtime_wire import SpeechStarted, TranscriptDelta
from speech_client.wire import VoiceId, Word

from hopin.participation.vocabulary import HOLD_STOP_BOUND_SECONDS, HoldOutcome, ParticipationSignal
from tests.participation.support.speaking import hold_report
from tests.participation.support.speaking_scene import refusal_of
from tests.participation.support.tool_calls import call_in
from tests.support.agent_speak import SENTENCE_SECONDS, TEXT, speak
from tests.support.fake_speech import ITEM, WAIT_SECONDS, a_sentence, a_voice_that_lasts, completed
from tests.support.hearing_socket import SOUND, closed_with, hop
from tests.support.loopback_origin import Origin
from tests.support.speech_origin import event_stream, offering, silent_wav, speaking
from tests.support.waiting import wait_for

pytestmark = [pytest.mark.integration, pytest.mark.hears_through_fake_speech, pytest.mark.speaks_through_speech_origin]


LATER_ITEM = "item_two"
# How long a call that must not be answered yet is watched, a bound on the check and no wait for an answer.
ASKED_SECONDS = 0.3
IN_THE_SENTENCE = {"at": "in_sentence", "sentence": TEXT}
LEFT_AT_THE_HOLD_SECONDS = HOLD_STOP_BOUND_SECONDS / 2
HEARD_FIRST_WORD_SECONDS = 0.4  # after the first word ends and before the second, with more left than the stop bound


@pytest.fixture
def sentence_words():
    """The words speech proves for the agent's sentence: none, as a voice that marks nothing."""
    return


@pytest.fixture
def speech_origin(sentence_words):
    origin = Origin()
    offering(origin, *VoiceId)
    speaking(origin, event_stream(silent_wav(SENTENCE_SECONDS), words=sentence_words))
    yield origin
    origin.close()


@pytest.fixture
def agent_speaking(joined_agent):
    """The scene with its owner's agent joined, hearing the owner, and one of its sentences playing."""
    joined_agent.owner.frame_of_type(ParticipationSignal.AGENT_HEARING.value)
    speak(joined_agent)
    return joined_agent


def window_when(scene, condition):
    """The agent's window once `condition` holds of it; the server handles the service's events on its own thread."""
    return wait_for(scene.window, condition)


def lasts(session):
    """The service's events of a person's voice that has lasted its bound."""
    for event in a_voice_that_lasts():
        session.say(event)


def seat_stops(scene, played_seconds=0.0):
    """Each seat of the call reports that its player holds the sound of the hold it was told, `played_seconds` in."""
    for seat in (scene.owner, scene.member):
        held = seat.frame_of_type(ParticipationSignal.AGENT_HELD.value)
        outcome = HoldOutcome.HELD_AFTER_END if held["plays_out"] else HoldOutcome.HELD
        seat.send(hold_report(held, outcome, voice_id=held["voice_id"], played_seconds=played_seconds))


def partial_of(scene, text):
    return lambda window: "talked_over" in window and window["talked_over"]["speech"][0]["text"] == text


def says_a_word(scene, session, word="Moment"):
    """The person says a word in the turn that talks over the agent, which the window shows as their partial, so no
    hold of that talk-over goes on by itself."""
    session.say(TranscriptDelta(item_id=ITEM, delta=word))
    window_when(scene, partial_of(scene, word))


class TestAPersonTalksOverTheAgentThroughTheRoute:
    def test_call_54_a_voice_that_ends_before_the_bound_holds_nothing_opens_no_record_and_enters_only_as_its_line(
        self, agent_speaking, fake_speech
    ):
        """CALL-54 and CALL-69, CALL-172."""
        with hop(agent_speaking) as socket:
            socket.send_bytes(SOUND)
            session = fake_speech.sessions.wait_for(1)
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
            session = fake_speech.sessions.wait_for(1)
            session.say(SpeechStarted(item_id=ITEM, audio_start_ms=0))
            session.say(starts)
            session.say(completed("Hm"))
            session.say(lasts_event)
            seat_stops(agent_speaking)
            window = window_when(agent_speaking, lambda read: "interrupted" in read)
            session.hang_up()
            closed_with(socket)

        assert (window["interrupted"], [entry["text"] for entry in window["entries"]]) == (
            {"id": "1", "place": IN_THE_SENTENCE, "wordless": True},
            ["Hm"],
        )

    def test_call_54_an_item_the_dropped_session_never_finished_leaves_the_next_items_turn_to_end_with_its_final(
        self, agent_speaking, fake_speech
    ):
        """CALL-54 and CALL-58."""
        with hop(agent_speaking) as socket:
            socket.send_bytes(SOUND)
            first = fake_speech.sessions.wait_for(1)
            first.say(SpeechStarted(item_id=ITEM, audio_start_ms=0))
            first.drop()
            second = fake_speech.sessions.wait_for(2)
            lasts(second)
            window_when(agent_speaking, lambda read: "talked_over" in read)
            second.say(completed("Moment bitte"))
            window = window_when(agent_speaking, lambda read: read["entries"])
            second.hang_up()
            closed_with(socket)

        assert ("talked_over" in window, [entry["text"] for entry in window["entries"]]) == (False, ["Moment bitte"])

    @pytest.mark.parametrize(
        ("word", "held", "went_on"),
        [
            pytest.param("", False, {"id": "1"}, id="no word was said, so the agent goes on"),
            pytest.param("Moment", True, None, id="a word was said, so the hold stands"),
        ],
    )
    def test_call_441_a_session_reopened_in_mid_turn_ends_that_turn(
        self, agent_speaking, fake_speech, word, held, went_on
    ):
        """CALL-441, CALL-247."""
        with hop(agent_speaking) as socket:
            socket.send_bytes(SOUND)
            first = fake_speech.sessions.wait_for(1)
            lasts(first)
            if word:
                says_a_word(agent_speaking, first, word)
            seat_stops(agent_speaking)
            window_when(agent_speaking, lambda read: "interrupted" in read)
            first.drop()
            second = fake_speech.sessions.wait_for(2)
            window = window_when(agent_speaking, lambda read: "talked_over" not in read and (held or "went_on" in read))
            second.hang_up()
            closed_with(socket)

        assert ("interrupted" in window, window.get("went_on")) == (held, went_on)

    @pytest.mark.parametrize(
        "finished_before_the_cut",
        [pytest.param(False, id="the turn stood"), pytest.param(True, id="no turn stood")],
    )
    def test_call_441_a_turn_begun_after_the_reopening_holds_and_ends_as_any_turn_does(
        self, agent_speaking, fake_speech, finished_before_the_cut
    ):
        """CALL-441, CALL-222, CALL-247."""
        with hop(agent_speaking) as socket:
            socket.send_bytes(SOUND)
            first = fake_speech.sessions.wait_for(1)
            lasts(first)
            seat_stops(agent_speaking)
            window_when(agent_speaking, lambda read: "interrupted" in read)
            if finished_before_the_cut:
                first.say(completed(""))
                window_when(agent_speaking, lambda read: "went_on" in read)
            first.drop()
            second = fake_speech.sessions.wait_for(2)
            window_when(agent_speaking, lambda read: "went_on" in read)
            lasts(second)
            seat_stops(agent_speaking)
            held = window_when(agent_speaking, lambda read: "interrupted" in read)
            second.say(completed(""))
            went_on = window_when(agent_speaking, lambda read: read.get("went_on") == {"id": "2"})
            second.hang_up()
            closed_with(socket)

        assert (held["interrupted"]["id"], "interrupted" in went_on) == ("2", False)

    def test_call_54_the_person_whose_voice_lasts_and_the_words_so_far_stand_in_the_agents_window(
        self, agent_speaking, fake_speech
    ):
        """CALL-54, CALL-399."""
        with hop(agent_speaking) as socket:
            socket.send_bytes(SOUND)
            session = fake_speech.sessions.wait_for(1)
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
            session = fake_speech.sessions.wait_for(1)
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
            session = fake_speech.sessions.wait_for(1)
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
            session = fake_speech.sessions.wait_for(1)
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
            session = fake_speech.sessions.wait_for(1)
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
            {"id": "1", "place": IN_THE_SENTENCE, "wordless": True},
            {"id": "1", "place": IN_THE_SENTENCE, "wordless": True},
            [],
        )

    def test_call_246_248_a_hold_no_word_was_said_in_goes_on_by_itself_when_the_turn_ends(
        self, agent_speaking, fake_speech
    ):
        """CALL-246, CALL-247, CALL-248."""
        with hop(agent_speaking) as socket:
            socket.send_bytes(SOUND)
            session = fake_speech.sessions.wait_for(1)
            lasts(session)
            seat_stops(agent_speaking)
            held = window_when(agent_speaking, lambda window: "interrupted" in window)
            session.say(completed(""))
            went_on = window_when(agent_speaking, lambda window: "went_on" in window)
            session.hang_up()
            closed_with(socket)

        assert (held["interrupted"]["wordless"], "interrupted" in went_on, went_on["went_on"]) == (
            True,
            False,
            {"id": "1"},
        )


class TestAPersonTalksOverTheEndOfASentenceThroughTheRoute:
    @pytest.fixture
    def played_out_agent(self, agent_speaking, fake_speech):
        """The scene whose agent was talked over in the last second of its sentence, the seats stopped and the sentence
        ended before the placement."""
        agent_speaking.call.pass_time(SENTENCE_SECONDS - LEFT_AT_THE_HOLD_SECONDS)
        with hop(agent_speaking) as socket:
            socket.send_bytes(SOUND)
            session = fake_speech.sessions.wait_for(1)
            lasts(session)
            window_when(agent_speaking, lambda window: "talked_over" in window)
            says_a_word(agent_speaking, session)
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
            {"id": "1", "place": {"at": "between_sentences"}, "worded_changes": 1},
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


class TestTheAgentIsToldHowFarEverySeatHeard:
    @pytest.fixture
    def sentence_words(self):
        # "Ein geheimer Satz": the first word ends at 3 code points, the second at 12; the last ends with the sound.
        return (
            Word(text="Ein", start_char=0, end_char=3, start=0.0, end=0.3),
            Word(text="geheimer", start_char=4, end_char=12, start=0.4, end=0.8),
            Word(text="Satz", start_char=13, end_char=17, start=0.9, end=1.5),
        )

    @pytest.fixture
    def talked_over_after(self, agent_speaking, fake_speech):
        """Seconds the sentence played and the seats reported, then the window once the hold is placed."""

        def talked_over(played_seconds):
            agent_speaking.call.pass_time(played_seconds)
            with hop(agent_speaking) as socket:
                socket.send_bytes(SOUND)
                session = fake_speech.sessions.wait_for(1)
                lasts(session)
                says_a_word(agent_speaking, session)
                seat_stops(agent_speaking, played_seconds)
                window_when(agent_speaking, lambda window: "interrupted" in window)
                session.hang_up()
                closed_with(socket)
            return agent_speaking

        return talked_over

    def test_call_176_234_the_window_states_the_end_of_the_last_word_the_seats_heard(self, talked_over_after):
        """CALL-176, CALL-234."""
        scene = talked_over_after(HEARD_FIRST_WORD_SECONDS)

        assert scene.window()["interrupted"]["place"] == {**IN_THE_SENTENCE, "heard_to": 3}

    def test_call_194_239_a_sentence_no_seat_heard_a_word_of_states_0_and_a_stop_answers_dropped(
        self, talked_over_after
    ):
        """CALL-194, CALL-239."""
        scene = talked_over_after(0.1)

        stopped = call_in(scene, tool=STOP_SPEAKING_TOOL, interrupted="1")

        assert (scene.window()["entries"], (stopped.is_error, stopped.outcome)) == ([], (False, {"dropped": True}))

    def test_call_194_a_stop_over_a_heard_part_answers_it_and_enters_it_cut(self, talked_over_after):
        """CALL-194."""
        scene = talked_over_after(HEARD_FIRST_WORD_SECONDS)

        stopped = call_in(scene, tool=STOP_SPEAKING_TOOL, interrupted="1")

        assert ((stopped.is_error, stopped.outcome), [(e["text"], e["cut"]) for e in scene.window()["entries"]]) == (
            (False, {"cut": "Ein"}),
            [("Ein", True)],
        )


@pytest.fixture
def held_agent(agent_speaking, fake_speech):
    """The scene whose agent's sentence plays and who is held, the owner's hop gone."""
    with hop(agent_speaking) as socket:
        socket.send_bytes(SOUND)
        session = fake_speech.sessions.wait_for(1)
        lasts(session)
        says_a_word(agent_speaking, session)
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
            {"id": "1", "place": IN_THE_SENTENCE, "worded_changes": 1},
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
        assert (
            (continued.is_error, continued.outcome),
            "interrupted" in window,
            "talked_over" in window,
            window["entries"],
        ) == ((False, {"continued": True}), False, False, [])

    def test_call_70_a_continue_sent_while_the_person_still_speaks_answers_once_their_turn_ends(
        self, agent_speaking, fake_speech
    ):
        """CALL-70, CALL-253, CALL-254, CALL-263."""
        with hop(agent_speaking) as socket, ThreadPoolExecutor(max_workers=1) as pool:
            socket.send_bytes(SOUND)
            session = fake_speech.sessions.wait_for(1)
            lasts(session)
            says_a_word(agent_speaking, session)
            seat_stops(agent_speaking)
            held = window_when(agent_speaking, lambda window: "interrupted" in window)["interrupted"]

            continuing = pool.submit(
                call_in, agent_speaking, tool=CONTINUE_SPEAKING_TOOL, interrupted="1", told_changes=1
            )
            answered_while_speaking, _ = wait({continuing}, timeout=ASKED_SECONDS)
            standing = "interrupted" in agent_speaking.window()
            session.say(completed("Moment"))
            continued = continuing.result(timeout=WAIT_SECONDS)
            session.hang_up()
            closed_with(socket)

        assert (held, answered_while_speaking, standing, (continued.is_error, continued.outcome)) == (
            {"id": "1", "place": IN_THE_SENTENCE, "worded_changes": 1},
            set(),
            True,
            (False, {"continued": True}),
        )

    def test_call_384_a_late_end_of_the_seats_older_hop_leaves_the_turn_of_its_newer_hop_standing(
        self, agent_speaking, fake_speech
    ):
        """CALL-384, CALL-253."""
        with hop(agent_speaking) as older, ThreadPoolExecutor(max_workers=1) as pool:
            older.send_bytes(SOUND)
            older_session = fake_speech.sessions.wait_for(1)
            lasts(older_session)
            says_a_word(agent_speaking, older_session)
            seat_stops(agent_speaking)
            window_when(agent_speaking, lambda window: "interrupted" in window)
            older_session.hold_close_reply()

            with hop(agent_speaking) as newer:
                newer.send_bytes(SOUND)
                newer_session = fake_speech.sessions.wait_for(2)
                lasts(newer_session)
                says_a_word(agent_speaking, newer_session, "Again")
                continuing = pool.submit(
                    call_in, agent_speaking, tool=CONTINUE_SPEAKING_TOOL, interrupted="1", told_changes=2
                )
                older_session.wait_for_held_close_reply()
                older_session.release_close_reply()
                closed_with(older)
                answered_after_the_older_hop_ended, _ = wait({continuing}, timeout=ASKED_SECONDS)
                newer_session.say(completed("Moment"))
                continued = continuing.result(timeout=WAIT_SECONDS)
                newer_session.hang_up()
                closed_with(newer)

        assert (answered_after_the_older_hop_ended, (continued.is_error, continued.outcome)) == (
            set(),
            (False, {"continued": True}),
        )

    def test_call_70_a_continue_with_a_stale_hold_is_refused_not_interrupted_and_the_hold_stands(self, held_agent):
        """CALL-70, CALL-215."""
        refused = call_in(held_agent, tool=CONTINUE_SPEAKING_TOOL, interrupted="9")

        assert (refusal_of(refused), held_agent.window()["interrupted"]) == (
            (True, {"refused": "not_interrupted"}),
            {"id": "1", "place": IN_THE_SENTENCE, "worded_changes": 1},
        )

    def test_call_70_a_continue_at_a_place_the_agent_does_not_hold_is_not_active(self, held_agent):
        """CALL-70, CALL-216."""
        refused = call_in(held_agent, "no-such-room", tool=CONTINUE_SPEAKING_TOOL, interrupted="1")

        assert refusal_of(refused) == (True, {"refused": "not_active"})
