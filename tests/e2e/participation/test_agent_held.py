"""A person's lasting voice holds the agent in real browsers and the window states where it stopped it, a voice that
ends sooner holds nothing, and the agent goes on or ends silent, through a speech service that hears the sponsor's
microphone and speaks the agent's sentences on one origin."""

import json
import time
from typing import TYPE_CHECKING, Any

import pytest
from agents.member import (
    CONTINUE_SPEAKING_TOOL,
    STOP_SPEAKING_TOOL,
    HoldPlace,
    HoldPoint,
    Interrupted,
    PlaceWindow,
    Spoken,
    WentOn,
)
from playwright.sync_api import Page, expect
from speech_client.wire import VoiceId, Word

from hopin.participation.vocabulary import HOLD_STOP_BOUND_SECONDS
from tests.e2e.support.dialed_agent import (
    AGENT_HEARING_SWITCH,
    AGENT_TILE,
    REQUEST_SECONDS,
    call_place,
    refusal_of,
)
from tests.e2e.support.hearing_hops import open_person, settle, until  # noqa: F401 - the fixture is used by name
from tests.e2e.support.people import FORM_FACTORS
from tests.e2e.support.speaker import SPEAKING_TILE, Speaker, speaking_hopin
from tests.support.fake_speech import ITEM, FakeSpeech, a_sentence, a_voice_that_lasts, completed
from tests.support.loopback_origin import Origin
from tests.support.speech_origin import offering

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from concurrent.futures import Future

    from agents.member import SpeakAnswer, SpeakRefusal
    from agents.tools import ToolOutcome

    from tests.e2e.support.server import RunningServer
    from tests.support.fake_speech import Session

pytestmark = pytest.mark.e2e

SENTENCE_SECONDS = 4.0
# A sentence the hold finds with this much of it left is let finish: half the stop bound, which leaves as much on each
# side for the lasting voice's latency and a runner's jitter.
LEFT_AT_THE_HOLD_SECONDS = HOLD_STOP_BOUND_SECONDS / 2
FINISHING_SENTENCE_SECONDS = 3.0
HELD_SENTENCE = "Guten Tag zusammen"
ANSWERING_SENTENCE = "Moment, ich höre"
PLAYBACK_WAIT_MILLISECONDS = 15_000
HOLD_ENDED = "agent_hold.ended"


@pytest.fixture(scope="module")
def speech_origin() -> Iterator[Origin]:
    origin = Origin()
    offering(origin, *VoiceId)
    yield origin
    origin.close()


@pytest.fixture(scope="module")
def speech_service(speech_origin: Origin) -> Iterator[FakeSpeech]:
    """The speech service: it hears through its Realtime endpoint and speaks through `speech_origin`, on one origin."""
    service = FakeSpeech(speech_origin.port)
    service.start()
    yield service
    service.stop()


@pytest.fixture(scope="module")
def holding_server(tmp_path_factory: pytest.TempPathFactory, speech_service: FakeSpeech) -> Iterator[RunningServer]:
    """HopIn with participation, hearing and speaking on, through `speech_service`."""
    with speaking_hopin(tmp_path_factory, "hold", speech_service.origin, hears=True) as server:
        yield server


@pytest.fixture
def e2e_server(holding_server: RunningServer) -> RunningServer:
    return holding_server


def held_in_the_sentence(hold: str, heard_to: int | None = None) -> Interrupted:
    """The hold the window states over the agent's first sentence, `heard_to` how far every seat heard it, wordless as
    long as the sponsor says none."""
    return Interrupted(
        id=hold, place=HoldPlace(at=HoldPoint.IN_SENTENCE, sentence=HELD_SENTENCE, heard_to=heard_to), wordless=True
    )


def marked_words(*ends_in_seconds: float) -> tuple[Word, ...]:
    """The marks of `HELD_SENTENCE` with each of its words ending at the second given for it."""
    words = HELD_SENTENCE.split()
    starts = [HELD_SENTENCE.index(word) for word in words]
    begins = [0.0, *ends_in_seconds[:-1]]
    return tuple(
        Word(text=word, start_char=start, end_char=start + len(word), start=begin, end=end)
        for word, start, begin, end in zip(words, starts, begins, ends_in_seconds, strict=True)
    )


class HeldAgent:
    """The call of three people whose agent plays a first of two sentences and waits to play the second, while its
    sponsor's hop to the speech service is open and the sponsor speaks."""

    def __init__(
        self,
        speaker: Speaker,
        speech_service: FakeSpeech,
        sentence_seconds: float = SENTENCE_SECONDS,
        words: tuple[Word, ...] | None = None,
    ) -> None:
        self.sentence_seconds = sentence_seconds
        self.speaker = speaker
        self.everyone = speaker.scene.everyone
        sessions_before = len(speech_service.sessions)
        speaker.scene.owner.locator(AGENT_HEARING_SWITCH).click()
        self.session: Session = speech_service.next_session(sessions_before + 1)
        self.session.wait_for_audio(1)
        speaker.speak(sentence_seconds, HELD_SENTENCE, words=words)
        self.started_at = time.monotonic()
        self.second_answer = speaker.speak_behind(sentence_seconds, "Zweiter Satz")
        for person in self.everyone:
            expect(person.locator(AGENT_TILE)).to_have_class(SPEAKING_TILE)

    def sponsor_voice_lasts_in_the_last_second(self) -> None:
        """The sponsor's voice lasts when about half the stop bound of the first sentence is left on the server's clock,
        timed from the answer of its `speak`, which the server gives as the sentence starts."""
        time.sleep(max(0.0, self.started_at + self.sentence_seconds - LEFT_AT_THE_HOLD_SECONDS - time.monotonic()))
        self._voice_lasts(ITEM)

    def _voice_lasts(self, item_id: str) -> None:
        for event in a_voice_that_lasts(item_id=item_id):
            self.session.say(event)

    def sponsor_voice_lasts(self, item_id: str = ITEM, hold: str = "1", heard_to: int | None = None) -> None:
        self._voice_lasts(item_id)
        until(
            self.speaker.scene.owner,
            lambda: self.speaker.window().interrupted == held_in_the_sentence(hold, heard_to),
            f"the agent's hold {hold}",
        )

    def sponsor_says_a_short_sound(self, text: str) -> None:
        """A voice that ends before the bound: the service sends its start and transcript, never the lasting voice."""
        for event in a_sentence(text):
            self.session.say(event)
        until(
            self.speaker.scene.owner,
            lambda: [line.text for line in self.speaker.window().entries] == [text],
            "the short sound's line",
        )

    def sponsor_finishes_speaking(self, *item_ids: str) -> None:
        """The sponsor's turn ends with a word: each item they began, the first one when none is named, is finished,
        the last of them last."""
        for item_id in item_ids or (ITEM,):
            self.session.say(completed("Ich bin fertig", item_id=item_id))
        until(self.speaker.scene.owner, lambda: self.speaker.window().talked_over is None, "the end of the turn")

    def told_changes(self) -> int:
        """The `worded_changes` of the hold the window states, which an agent that decides on that hold tells its
        choice."""
        hold = self.speaker.window().interrupted
        assert hold is not None
        return hold.worded_changes or 0

    def sponsor_coughs(self) -> None:
        """The sponsor's turn ends with no word in it: the service's transcript of the sound is empty."""
        self.session.say(completed(""))

    def speak(
        self, text: str, interrupted: str | None = None, told_changes: int | None = None
    ) -> SpeakAnswer | SpeakRefusal:
        return self.speaker.scene.agent.speak(self.speaker.room, text, interrupted, told_changes)

    def call(self, tool: str, **named: Any) -> dict[str, Any]:
        place = call_place(self.speaker.room)
        return self.speaker.scene.agent.call(tool, {"place": place.model_dump(), **named})

    def call_unawaited(self, tool: str, **named: Any) -> Future[ToolOutcome]:
        """The call of a tool that waits while the sponsor talks over the agent, its outcome to come."""
        place = call_place(self.speaker.room)
        return self.speaker.scene.agent.invoke_unawaited(tool, {"place": place.model_dump(), **named})

    def sounds_started(self, person: Page) -> list[float]:
        return self.speaker.started(person)


# The pause's ramp ends when the context's clock passes its end; a frozen clock keeps every player in the ramp until
# `window.clockFrozen` is false again, with the context not yet suspended.
FREEZE_CONTEXT_CLOCKS = """
() => {
    const currentTime = Object.getOwnPropertyDescriptor(BaseAudioContext.prototype, 'currentTime').get;
    const frozenAt = new WeakMap();
    window.clockFrozen = false;
    Object.defineProperty(BaseAudioContext.prototype, 'currentTime', {
        configurable: true,
        get() {
            if (!window.clockFrozen) return currentTime.call(this);
            if (!frozenAt.has(this)) frozenAt.set(this, currentTime.call(this));
            return frozenAt.get(this);
        },
    });
}
"""


# A page that withholds its `agent_hold_played` reports, as a seat that went away or fails would.
WITHHOLD_HOLD_REPORTS = """
() => {
    const send = WebSocket.prototype.send;
    WebSocket.prototype.send = function (data) {
        if (typeof data === 'string' && JSON.parse(data).type === 'agent_hold_played') return;
        return send.call(this, data);
    };
}
"""


@pytest.fixture
def speaking(speaker: Speaker, speech_service: FakeSpeech) -> HeldAgent:
    """The call whose agent plays its first sentence and has a second waiting, the sponsor silent."""
    return HeldAgent(speaker, speech_service)


@pytest.fixture
def near_its_end(speaker: Speaker, speech_service: FakeSpeech) -> HeldAgent:
    """The call whose agent plays a first sentence of which a lasting voice will find its last second, and has a second
    waiting."""
    return HeldAgent(speaker, speech_service, FINISHING_SENTENCE_SECONDS)


@pytest.fixture
def held(speaking: HeldAgent) -> HeldAgent:
    speaking.sponsor_voice_lasts()
    return speaking


@pytest.fixture
def held_in_the_pausing_ramp(speaker: Speaker, speech_service: FakeSpeech) -> HeldAgent:
    """The held agent, with every browser's players still in the ramp of their pause, not yet suspended."""
    held_agent = HeldAgent(speaker, speech_service)
    for person in held_agent.everyone:
        person.wait_for_function(
            f"() => window.soundsStarted[0] > {SENTENCE_SECONDS - 0.1}", timeout=PLAYBACK_WAIT_MILLISECONDS
        )
        person.evaluate(FREEZE_CONTEXT_CLOCKS)
        person.evaluate("() => { window.clockFrozen = true; }")
    held_agent.sponsor_voice_lasts()
    for person in held_agent.everyone:
        expect(person.locator(AGENT_TILE)).not_to_have_class(SPEAKING_TILE)
        assert person.evaluate("() => window.contextsSuspended") == 0
    return held_agent


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_a_person_whose_voice_lasts_pauses_the_agents_sound_in_every_browser_and_nothing_more_sounds(
    held: HeldAgent,
) -> None:
    """CALL-69, CALL-180: When the sponsor's voice lasts the bound while the agent's first sentence plays and a second
    waits, its
    sound pauses in every browser and its tile shows present, the window shows the hold with the sentence it stopped
    in and `talked_over.playing` false in one read, and the second sentence never sounds and never answers without the
    agent's decision."""
    for person in held.everyone:
        expect(person.locator(AGENT_TILE)).not_to_have_class(SPEAKING_TILE)
        person.wait_for_function("() => window.contextsSuspended > 0", timeout=PLAYBACK_WAIT_MILLISECONDS)
        assert person.evaluate("() => window.soundsStopped") == 0
    window = held.speaker.window()

    assert window.talked_over is not None
    assert (window.interrupted, window.talked_over.playing, window.entries) == (held_in_the_sentence("1"), False, ())

    settle(held.speaker.scene.owner)
    held.speaker.scene.owner.wait_for_timeout(int(SENTENCE_SECONDS * 1000))
    assert [held.sounds_started(person) for person in held.everyone] == [[SENTENCE_SECONDS]] * len(held.everyone)
    assert not held.second_answer.done()


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_a_sentence_talked_over_in_its_last_second_is_not_cut_and_the_hold_stands_once_it_ended(
    near_its_end: HeldAgent,
) -> None:
    """CALL-69, CALL-180, CALL-225, CALL-227: When the sponsor's voice lasts the bound with less than the stop bound of
    the agent's first sentence left, no browser cuts its sound, the second sentence never sounds, the window shows no
    hold until the sentence has ended and then the hold between sentences, and the whole line enters uncut."""
    near_its_end.sponsor_voice_lasts_in_the_last_second()
    until(
        near_its_end.speaker.scene.owner,
        lambda: (
            near_its_end.speaker.window().interrupted
            == Interrupted(id="1", place=HoldPlace(at=HoldPoint.BETWEEN_SENTENCES), wordless=True)
        ),
        "the hold between sentences",
    )
    window = near_its_end.speaker.window()
    for person in near_its_end.everyone:
        person.wait_for_function("() => window.contextsSuspended > 0", timeout=PLAYBACK_WAIT_MILLISECONDS)
        expect(person.locator(AGENT_TILE)).not_to_have_class(SPEAKING_TILE)
    settle(near_its_end.speaker.scene.owner)
    near_its_end.speaker.scene.owner.wait_for_timeout(int(HOLD_STOP_BOUND_SECONDS * 1000))

    assert window.talked_over is not None
    assert (window.talked_over.playing, [(line.text, line.cut) for line in window.entries]) == (
        False,
        [(HELD_SENTENCE, False)],
    )
    assert [near_its_end.sounds_started(person) for person in near_its_end.everyone] == [
        [FINISHING_SENTENCE_SECONDS]
    ] * len(near_its_end.everyone)
    assert [person.evaluate("() => window.soundsStopped") for person in near_its_end.everyone] == [0] * len(
        near_its_end.everyone
    )
    assert not near_its_end.second_answer.done()


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_a_hold_is_placed_only_once_the_seats_reported_or_the_report_bound_passed(speaking: HeldAgent) -> None:
    """CALL-69, CALL-182: When the sponsor's voice lasts the bound while the agent's sentence plays, every browser stops
    the
    sound at once, and with no browser reporting, the window shows no hold and `talked_over.playing` true until the
    report bound passes, then the hold in the sentence and `playing` false."""
    for person in speaking.everyone:
        person.evaluate(WITHHOLD_HOLD_REPORTS)
    for event in a_voice_that_lasts():
        speaking.session.say(event)
    for person in speaking.everyone:
        person.wait_for_function("() => window.contextsSuspended > 0", timeout=PLAYBACK_WAIT_MILLISECONDS)
    stopping = speaking.speaker.window()

    until(
        speaking.speaker.scene.owner,
        lambda: speaking.speaker.window().interrupted == held_in_the_sentence("1"),
        "the hold placed at the report bound",
    )
    placed = speaking.speaker.window()

    assert stopping.talked_over is not None
    assert placed.talked_over is not None
    assert (stopping.interrupted, stopping.talked_over.playing, placed.talked_over.playing) == (None, True, False)


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_a_voice_that_ends_before_the_bound_pauses_no_browser_and_the_second_sentence_sounds(
    speaking: HeldAgent,
) -> None:
    """CALL-69, CALL-172: A sponsor's voice that ends before it has lasted the bound holds no agent: no browser's sound
    pauses,
    the window states no hold and no record, the sound's line enters, and the second sentence sounds after the first."""
    speaking.sponsor_says_a_short_sound("Ja")

    for person in speaking.everyone:
        person.wait_for_function("() => window.soundsStarted.length === 2", timeout=PLAYBACK_WAIT_MILLISECONDS)
        assert person.evaluate("() => window.contextsSuspended") == 0
    window = speaking.speaker.window()
    assert (window.interrupted, window.talked_over) == (None, None)
    assert speaking.second_answer.result(REQUEST_SECONDS) == Spoken(spoken=True)


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_while_held_a_speak_with_the_hold_plays_after_the_cut_line(held: HeldAgent) -> None:
    """CALL-69, CALL-197: A `speak` with the hold's id, sent once the sponsor's turn has ended, drops the held rest,
    plays at once in every browser and enters its line after the cut line of the held sentence."""
    held.sponsor_finishes_speaking()
    answered = held.speak(ANSWERING_SENTENCE, interrupted="1", told_changes=held.told_changes())

    for person in held.everyone:
        person.wait_for_function("() => window.soundsStarted.length === 2", timeout=PLAYBACK_WAIT_MILLISECONDS)
        assert person.evaluate("() => window.soundsStopped") > 0
    window = held.speaker.window()
    assert answered == Spoken(spoken=True)
    assert (window.interrupted is not None, [(line.text, line.cut) for line in window.entries]) == (
        False,
        [(HELD_SENTENCE, True)],
    )


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_while_held_a_stop_with_the_hold_ends_silent_and_a_later_speak_sounds(held: HeldAgent) -> None:
    """CALL-69 and CALL-70, CALL-193: A `stop_speaking` with the hold's id ends it silent in every browser and answers
    the text
    of the cut sentence, the second sentence never sounds, and a `speak` after it sounds in every browser, which a
    player left paused would not do."""
    stopped = held.call(STOP_SPEAKING_TOOL, interrupted="1")
    window = held.speaker.window()
    settle(held.speaker.scene.owner)
    silent = [held.sounds_started(person) for person in held.everyone]
    held.speak(ANSWERING_SENTENCE)

    for person in held.everyone:
        person.wait_for_function("() => window.soundsStarted.length === 2", timeout=PLAYBACK_WAIT_MILLISECONDS)
        expect(person.locator(AGENT_TILE)).to_have_class(SPEAKING_TILE)
    assert stopped == {"cut": HELD_SENTENCE}
    assert (window.interrupted is not None, silent) == (False, [[SENTENCE_SECONDS]] * len(held.everyone))


def check_the_same_sound_goes_on(
    held: HeldAgent, window: PlaceWindow, after_it: Callable[[Page], None] = lambda person: None
) -> None:
    """The hold of `window`, read as it ended, is gone, and the held sound goes on where it paused in every browser,
    plays to its end, its whole line enters uncut and the second sentence plays after it."""
    for person in held.everyone:
        expect(person.locator(AGENT_TILE)).to_have_class(SPEAKING_TILE)
        after_it(person)
    until(
        held.speaker.scene.owner,
        lambda: [line.text for line in held.speaker.window().entries] == [HELD_SENTENCE],
        "the held sentence's line",
    )
    for person in held.everyone:
        person.wait_for_function("() => window.soundsStarted.length === 2", timeout=PLAYBACK_WAIT_MILLISECONDS)
    entries = held.speaker.window().entries
    assert (window.interrupted is not None, [(line.text, line.cut) for line in entries]) == (
        (False, [(HELD_SENTENCE, False)])
    )
    assert held.second_answer.result(REQUEST_SECONDS) == Spoken(spoken=True)
    assert [held.sounds_started(person) for person in held.everyone] == [[SENTENCE_SECONDS] * 2] * len(held.everyone)
    assert [person.evaluate("() => window.soundsStopped") for person in held.everyone] == [0] * len(held.everyone)


def continue_and_check_the_same_sound_goes_on(
    held: HeldAgent, after_the_continue: Callable[[Page], None] = lambda person: None
) -> None:
    held.sponsor_finishes_speaking()
    continued = held.call(CONTINUE_SPEAKING_TOOL, interrupted="1", told_changes=held.told_changes())
    window = held.speaker.window()

    check_the_same_sound_goes_on(held, window, after_the_continue)
    assert continued == {"continued": True}


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_while_held_a_continue_goes_on_with_the_same_sound_in_every_browser_and_the_queue_plays_after_it(
    held: HeldAgent,
) -> None:
    """CALL-70, CALL-214: A `continue_speaking` with the hold's id answers continued, the window drops `interrupted` in
    that
    change, the same sound goes on where it paused in every browser and plays to its end, its whole line enters
    uncut, and the second sentence plays after it."""
    for person in held.everyone:
        person.wait_for_function("() => window.contextsSuspended > 0", timeout=PLAYBACK_WAIT_MILLISECONDS)
    continue_and_check_the_same_sound_goes_on(held)
    for person in held.everyone:
        assert person.evaluate("() => window.contextsResumed") > 0


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_a_continue_sent_while_the_sponsor_still_speaks_goes_on_only_once_their_turn_ended(held: HeldAgent) -> None:
    """CALL-70, CALL-253, CALL-263: A `continue_speaking` sent while the sponsor's turn stands waits, and the hold and
    the paused sound stay; once the turn ends it answers continued and the same sound goes on in every browser."""
    for person in held.everyone:
        person.wait_for_function("() => window.contextsSuspended > 0", timeout=PLAYBACK_WAIT_MILLISECONDS)
    answer = held.call_unawaited(CONTINUE_SPEAKING_TOOL, interrupted="1")
    settle(held.speaker.scene.owner)

    waiting = (answer.done(), held.speaker.window().interrupted is not None)
    held.sponsor_finishes_speaking()
    continued = json.loads(answer.result(REQUEST_SECONDS).content)

    assert (waiting, continued) == ((False, True), {"continued": True})
    check_the_same_sound_goes_on(held, held.speaker.window())
    for person in held.everyone:
        assert person.evaluate("() => window.contextsResumed") > 0


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_a_continue_voided_by_a_fresh_voice_is_refused_and_the_new_hold_goes_on_from_the_held_place(
    held: HeldAgent,
) -> None:
    """CALL-256, CALL-257: A `continue_speaking` that waits while a fresh voice of the sponsor lasts answers
    `not_interrupted`, the window states a new hold at the same place, and a continue naming it, sent once the turn
    ended, lets the same sound go on."""
    answer = held.call_unawaited(CONTINUE_SPEAKING_TOOL, interrupted="1")

    held.sponsor_voice_lasts("item_two", hold="2")
    voided = refusal_of(answer.result(REQUEST_SECONDS))
    held.sponsor_finishes_speaking(ITEM, "item_two")
    continued = held.call(CONTINUE_SPEAKING_TOOL, interrupted="2", told_changes=held.told_changes())

    assert (voided, continued) == ("not_interrupted", {"continued": True})
    check_the_same_sound_goes_on(held, held.speaker.window())


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_a_continue_during_the_pausing_ramp_goes_on_with_the_same_sound_and_the_queue_plays_after_it(
    held_in_the_pausing_ramp: HeldAgent,
) -> None:
    """CALL-70: A `continue_speaking` that arrives before a browser's player has suspended its context lets the same
    sound go on without a suspend, and the second sentence plays after it."""

    def unfreeze_once_no_sound_has_ended(person: Page) -> None:
        assert person.evaluate("() => window.soundsEnded") == 0
        person.evaluate("() => { window.clockFrozen = false; }")

    continue_and_check_the_same_sound_goes_on(held_in_the_pausing_ramp, unfreeze_once_no_sound_has_ended)
    for person in held_in_the_pausing_ramp.everyone:
        assert person.evaluate("() => window.contextsSuspended") == 0


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_a_person_whose_voice_lasts_afresh_after_a_continue_holds_the_agent_again_under_a_new_id(
    held: HeldAgent,
) -> None:
    """CALL-70, CALL-222: After a `continue_speaking`, a person whose voice lasts the bound afresh holds the agent
    again, with a
    new id, and its sound pauses in every browser again."""
    held.sponsor_finishes_speaking()
    held.call(CONTINUE_SPEAKING_TOOL, interrupted="1", told_changes=held.told_changes())
    for person in held.everyone:
        expect(person.locator(AGENT_TILE)).to_have_class(SPEAKING_TILE)

    held.sponsor_voice_lasts("item_two", hold="2")

    for person in held.everyone:
        expect(person.locator(AGENT_TILE)).not_to_have_class(SPEAKING_TILE)


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_every_seat_of_a_held_agent_reports_where_its_player_stood_once(
    held: HeldAgent, server_logs: list[dict[str, Any]]
) -> None:
    """CALL-69, CALL-202: every browser whose player paused for the hold sends one report of the sentence's voice and
    its played
    seconds, which the hold's line counts once for each seat when the hold ends."""
    for person in held.everyone:
        person.wait_for_function("() => window.contextsSuspended > 0", timeout=PLAYBACK_WAIT_MILLISECONDS)
    settle(held.speaker.scene.owner)

    held.call(STOP_SPEAKING_TOOL, interrupted="1")

    until(
        held.speaker.scene.owner, lambda: any(entry["event"] == HOLD_ENDED for entry in server_logs), "the hold's line"
    )
    [line] = [entry for entry in server_logs if entry["event"] == HOLD_ENDED]
    assert line["seat_report_count"] == len(held.everyone)
    assert line["seat_played_min_ms"] <= line["played_ms"]


# The first word ends at once, the second well before the third, which ends near the sentence's end: a hold that comes
# in the first seconds finds more than the stop bound left and stops every seat at the second word's end, so every seat
# has heard two words and none the third.
TWO_WORDS_HEARD = len("Guten Tag")
HEARD_TWO_WORDS = marked_words(0.01, 2.5, SENTENCE_SECONDS - 0.1)


@pytest.fixture
def held_after_two_words(speaker: Speaker, speech_service: FakeSpeech) -> HeldAgent:
    """The held agent whose first sentence is marked so that the seats hold at the end of its second word."""
    held_agent = HeldAgent(speaker, speech_service, words=HEARD_TWO_WORDS)
    held_agent.sponsor_voice_lasts(heard_to=TWO_WORDS_HEARD)
    return held_agent


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_a_stop_over_a_sentence_every_seat_held_at_a_word_end_of_enters_the_line_of_that_part(
    held_after_two_words: HeldAgent,
) -> None:
    """CALL-163, CALL-176, CALL-180, CALL-198, CALL-234, CALL-240: The agent's sound stops at the end of a marked word
    in every browser, the window states how far every seat heard the held sentence, and a `stop_speaking` answers and
    enters the cut line of that part only."""
    for person in held_after_two_words.everyone:
        person.wait_for_function("() => window.contextsSuspended > 0", timeout=PLAYBACK_WAIT_MILLISECONDS)

    stopped = held_after_two_words.call(STOP_SPEAKING_TOOL, interrupted="1")
    entries = held_after_two_words.speaker.window().entries

    assert (stopped, [(line.text, line.cut) for line in entries]) == (
        {"cut": HELD_SENTENCE[:TWO_WORDS_HEARD]},
        [(HELD_SENTENCE[:TWO_WORDS_HEARD], True)],
    )


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_a_hold_through_whose_talk_over_no_word_was_heard_goes_on_with_the_same_sound_in_every_browser(
    held: HeldAgent,
) -> None:
    """CALL-246, CALL-247, CALL-248: When the sponsor's voice that held the agent ends with no word in it, the same
    sound goes on where it paused in every browser with no tool call of the agent, the window says `went_on` with the
    hold's id in place of the hold, and the second sentence plays after it."""
    for person in held.everyone:
        person.wait_for_function("() => window.contextsSuspended > 0", timeout=PLAYBACK_WAIT_MILLISECONDS)
    wordless = held.speaker.window()

    held.sponsor_coughs()
    until(
        held.speaker.scene.owner,
        lambda: held.speaker.window().went_on == WentOn(id="1"),
        "the hold that went on by itself",
    )

    assert wordless.interrupted == held_in_the_sentence("1")
    check_the_same_sound_goes_on(held, held.speaker.window())
    for person in held.everyone:
        assert person.evaluate("() => window.contextsResumed") > 0
