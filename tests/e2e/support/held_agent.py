"""The talk-over of an agent in real browsers: the call whose agent plays a first of two sentences while the hop of
its owner is open to the speech service, and what the owner's voice then does to it."""

import time
from typing import TYPE_CHECKING, Any

from agents.member import HoldPlace, HoldPoint, Interrupted
from playwright.sync_api import expect
from speech_client.testing import Say

from tests.e2e.support.dialed_agent import AGENT_TILE, REQUEST_SECONDS, call_place
from tests.e2e.support.speaker import SPEAKING_TILE, Speaker
from tests.participation.support.speaking import LEFT_AT_THE_HOLD_SECONDS
from tests.support.hearing_socket import ITEM, a_sentence, a_voice_that_lasts, completed, session_number, wait_for_audio

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from concurrent.futures import Future

    from agents.member import SpeakAnswer, SpeakRefusal
    from agents.tools import ToolOutcome
    from playwright.sync_api import Page
    from speech_client.testing import FakeSpeechService, ServedSession
    from speech_client.wire import Word

    from tests.e2e.support.participation_scene import Scene

    type SayFirst = Callable[[Speaker, Callable[[], Future[SpeakAnswer | SpeakRefusal]]], None]
    """Has the first sentence said, by calling what it is given, and returns once the sentence started."""

SENTENCE_SECONDS = 4.0
HELD_SENTENCE = "Guten Tag zusammen"
PLAYBACK_WAIT_MILLISECONDS = 15_000


def held_in_the_sentence(hold: str, heard_to: int | None = None) -> Interrupted:
    """The hold the window states over the agent's first sentence, `heard_to` how far every seat heard it, wordless as
    long as the sponsor says none."""
    return Interrupted(
        id=hold, place=HoldPlace(at=HoldPoint.IN_SENTENCE, sentence=HELD_SENTENCE, heard_to=heard_to), wordless=True
    )


def said_and_started(speaker: Speaker, say: Callable[[], Future[SpeakAnswer | SpeakRefusal]]) -> None:
    say().result(REQUEST_SECONDS)


class HeldAgent:
    """The call of three people whose agent plays a first of two sentences and waits to play the second, while the hop
    of its owner, who brought it and so is the one person it hears, is open to the speech service and the owner
    speaks."""

    def __init__(
        self,
        scene_of: Callable[..., Scene],
        speech_service: FakeSpeechService,
        form_factor: dict[str, Any],
        sentence_seconds: float = SENTENCE_SECONDS,
        words: tuple[Word, ...] | None = None,
        *,
        looks: Sequence[dict[str, Any]] | None = None,
        rate: int | None = None,
        say_first: SayFirst = said_and_started,
    ) -> None:
        self.sentence_seconds = sentence_seconds
        sessions_before = len(speech_service.sessions)
        speaker = Speaker(scene_of(form_factor, owner_adds=True), speech_service, looks=looks)
        self.speaker = speaker
        self.everyone = speaker.scene.everyone
        self.session: ServedSession = session_number(speech_service, sessions_before + 1)
        wait_for_audio(self.session, 1)
        say_first(speaker, lambda: speaker.speak_behind(sentence_seconds, HELD_SENTENCE, words=words, rate=rate))
        self.started_at = time.monotonic()
        self.second_answer = speaker.speak_behind(sentence_seconds, "Zweiter Satz", rate=rate)
        for person in self.everyone:
            expect(person.locator(AGENT_TILE)).to_have_class(SPEAKING_TILE)

    def wait_until_every_seat_played_past(self, seconds: float) -> None:
        """Returns once every browser's own audio clock is more than `seconds` into the agent's first sound."""
        for person in self.everyone:
            person.wait_for_function(
                "(seconds) => window.firstSound.context.currentTime - window.firstSound.start > seconds",
                arg=seconds,
                timeout=PLAYBACK_WAIT_MILLISECONDS,
            )

    def sponsor_voice_lasts_in_the_last_second(self) -> None:
        """The sponsor's voice lasts when about half the stop bound of the first sentence is left on the server's clock,
        timed from the answer of its `speak`, which the server gives as the sentence starts."""
        time.sleep(max(0.0, self.started_at + self.sentence_seconds - LEFT_AT_THE_HOLD_SECONDS - time.monotonic()))
        self._voice_lasts(ITEM)

    def _voice_lasts(self, item_id: str) -> None:
        self.session.play(Say(*a_voice_that_lasts(item_id=item_id)))

    def sponsor_voice_lasts(self, item_id: str = ITEM, hold: str = "1", heard_to: int | None = None) -> None:
        self._voice_lasts(item_id)
        self.speaker.until_window(
            lambda window: window.interrupted == held_in_the_sentence(hold, heard_to), f"the agent's hold {hold}"
        )

    def sponsor_says_a_short_sound(self, text: str) -> None:
        """A voice that ends before the bound: the service sends its start and transcript, never the lasting voice."""
        self.session.play(Say(*a_sentence(text)))
        self.speaker.until_window(
            lambda window: [line.text for line in window.entries] == [text], "the short sound's line"
        )

    def sponsor_finishes_speaking(self) -> None:
        """The sponsor's turn ends with a word."""
        self.session.play(Say(completed("Ich bin fertig")))
        self.speaker.until_window(lambda window: window.talked_over is None, "the end of the turn")

    def told_changes(self) -> int:
        """The `worded_changes` of the hold the window states, which an agent that decides on that hold tells its
        choice."""
        hold = self.speaker.window().interrupted
        assert hold is not None
        return hold.worded_changes or 0

    def sponsor_coughs(self) -> None:
        """The sponsor's turn ends with no word in it: the service's transcript of the sound is empty."""
        self.session.play(Say(completed("")))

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
