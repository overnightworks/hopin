import base64
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import pytest
from agents.member import SET_FRAMING_TOOL, SPEAK_TOOL, PlaceRef
from playwright.sync_api import expect
from speech_client.testing import AudioAnswer, Sentence
from speech_client.wire import Sound

from hopin.agent.tools import CALL_KIND
from hopin.participation.figures import CLIP_FILES
from hopin.participation.vocabulary import FIGURE_MODULE, VOICE_PATH, FigureMood
from tests.e2e.support.client_manifest import entry_of, urls_of_the_chunks_of, urls_of_the_chunks_shared_within
from tests.e2e.support.dialed_agent import AGENT_TILE, OWN_TILE, room_of_link
from tests.e2e.support.media import LOUD, SILENCE, SPEAK_ON_DEMAND
from tests.e2e.support.people import DESKTOP, FORM_FACTORS
from tests.e2e.support.speaker import SPEAKING_TILE, Speaker
from tests.participation.support.figure_scene import figure_look, figure_of
from tests.participation.support.figures import Answer, FigureOrigin, figure_url, glb, ok
from tests.support.speech_origin import silent_wav

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Page
    from speech_client.testing import FakeSpeechService

    from tests.e2e.support.participation_scene import Scene
    from tests.e2e.support.server import RunningServer

pytestmark = pytest.mark.e2e

LOADED_FILES = "() => performance.getEntriesByType('resource').map((entry) => entry.name)"
FIGURE_FILES = Path(__file__).parent / "figure_files"
# Both files pass figure v0.8.0's own checks: the figure is its conformant synthetic one, with green arms, and the
# clip holds the right upper arm straight up for eight seconds, far past the length of figure's own wave.
DRAWABLE = (FIGURE_FILES / "drawable.vrm").read_bytes()
HOLDING_WAVE = (FIGURE_FILES / "holding_wave.vrma").read_bytes()
DRAWABLE_URL = figure_url("drawable.vrm")
HOLDING_WAVE_URL = figure_url("holding_wave.vrma")
MISSING_WAVE_URL = figure_url("missing_wave.vrma")
REFUSED_WAVE_URL = figure_url("refused_wave.vrma")
WAVE = "wave"
UNDRAWABLE = glb(b"mozart" * 8)
# The server passes it as a clip, it has a glTF binary header; figure's own check refuses it, it is no animation.
REFUSED_WAVE = glb(b"salieri" * 8)
UNDRAWABLE_URL = figure_url("undrawable.glb")
MISSING_URL = figure_url("missing.glb")


@pytest.fixture(scope="module")
def figure_origin() -> FigureOrigin:
    """The far side of the figure transport: a file the figure cannot draw and a file the source does not hold."""
    origin = FigureOrigin()
    origin.serve(UNDRAWABLE_URL, ok(UNDRAWABLE))
    origin.serve(MISSING_URL, Answer(404))
    origin.serve(DRAWABLE_URL, ok(DRAWABLE))
    origin.serve(HOLDING_WAVE_URL, ok(HOLDING_WAVE))
    origin.serve(MISSING_WAVE_URL, Answer(404))
    origin.serve(REFUSED_WAVE_URL, ok(REFUSED_WAVE))
    return origin


@pytest.fixture
def figures_on() -> bool:
    return True


@pytest.fixture
def e2e_server(figures_on: bool, figure_server: RunningServer, participation_server: RunningServer) -> RunningServer:
    return figure_server if figures_on else participation_server


@pytest.fixture
def clock_faked() -> bool:
    return False


@pytest.fixture
def figure_faked() -> bool:
    return False


# Stands in for figure's drawing chunk: it draws nothing and records the framing it is mounted in and each the page
# hands `frame`, the id of each element the page hands `listen`, null for nobody, of each sentence the page hands
# `speak` whether its voice is an audio node, its mood, null for none, and where it has sounds their IPA, and each value
# it hands `think`. It keeps each sentence's read of the played seconds, in the order first handed. Like a figure, it
# takes the framing it already has and the end of a sentence it does not speak as nothing to show.
FAKE_FIGURE = """
export async function mount(canvas, bytes, options) {
    window.figureListens = [];
    window.figureSentences = [];
    window.figureThoughts = [];
    window.figurePlays = [];
    window.figureFramings = [options.framing ?? null];
    options.onSignal?.("drawn");
    const ignore = () => undefined;
    return {
        signal: "drawn",
        dispose: ignore,
        think: (working) => void window.figureThoughts.push(working),
        speak: (sentence) => {
            if (sentence === null) {
                if (window.figureSentences.at(-1)) window.figureSentences.push(null);
                return;
            }
            const told = { voice: sentence.voice instanceof AudioNode, mood: sentence.mood ?? null };
            if (sentence.sounds) {
                const { played } = sentence.sounds;
                if (!window.figurePlays.includes(played)) window.figurePlays.push(played);
                told.sounds = sentence.sounds.sounds.map((sound) => sound.ipa);
            }
            window.figureSentences.push(told);
        },
        gesture: ignore,
        frame: (name) => {
            if (window.figureFramings.at(-1) !== name) window.figureFramings.push(name);
        },
        listen: (speaker) => void window.figureListens.push(speaker === null ? null : speaker.id),
    };
}
"""
LISTENS_LAST_TO = "(tileId) => window.figureListens?.at(-1) === tileId"
THINKS_LAST = "(working) => window.figureThoughts?.at(-1) === working"


def figure_drawing_chunk_urls(base_url: str) -> set[str]:
    """The URLs of the page build's files the feature imports on demand, which hold figure's drawing code."""
    on_demand = urls_of_the_chunks_of(FIGURE_MODULE) - {f"/{entry_of(FIGURE_MODULE)['file']}"}
    return {f"{base_url}{url}" for url in on_demand}


@pytest.fixture
def clip_answers() -> dict[Page, list[int]]:
    """The statuses each page got for the clips it asked the server for. A faked page clock fakes the page's resource
    timing, so they are taken from the responses."""
    return {}


@pytest.fixture
def open_person(
    open_person: Callable[..., Page],
    clock_faked: bool,
    figure_faked: bool,
    clip_answers: dict[Page, list[int]],
    e2e_server: RunningServer,
) -> Callable[..., Page]:
    """Opens each page recording its clip answers and, when `clock_faked`, with the page clock faked from its first
    load, so the figure's animation keeps one time base when the test later holds the clock; the faked clock runs with
    real time until then. When `figure_faked`, figure's drawing chunk is `FAKE_FIGURE` and the microphone speaks on
    demand."""

    def open_recording(**options: Any) -> Page:
        page = open_person(**options)
        answers = clip_answers.setdefault(page, [])
        page.on(
            "response",
            lambda response: (
                answers.append(response.status) if urlsplit(response.url).path.startswith(CLIP_FILES.path) else None
            ),
        )
        if clock_faked:
            page.clock.install()
        if figure_faked:
            for url in figure_drawing_chunk_urls(e2e_server.base_url):
                page.route(url, lambda route: route.fulfill(content_type="text/javascript", body=FAKE_FIGURE))
            page.add_init_script(SPEAK_ON_DEMAND)
        return page

    return open_recording


def figure_chunk_urls(base_url: str) -> set[str]:
    """The URLs of the page build's files that hold the figure code: the feature's chunk and the package's."""
    urls = urls_of_the_chunks_of(FIGURE_MODULE) | urls_of_the_chunks_shared_within(FIGURE_MODULE)
    return {f"{base_url}{url}" for url in urls}


@pytest.mark.parametrize(
    "figure",
    [
        pytest.param(figure_look(UNDRAWABLE_URL, UNDRAWABLE), id="a file the figure cannot draw"),
        pytest.param(figure_look(MISSING_URL, b""), id="a file the source does not hold"),
    ],
)
def test_a_failed_figure_leaves_the_symbol_and_no_canvas(
    scene_of: Callable[[dict[str, Any]], Scene], e2e_server: RunningServer, figure: dict[str, str]
) -> None:
    """CALL-56: A figure that cannot be drawn or fetched ends, and the tile shows its symbol with no canvas."""
    scene = scene_of(DESKTOP)

    scene.member_adds_and_the_agent_accepts(looks=[figure])

    for person in scene.everyone:
        tile = person.locator(AGENT_TILE)
        expect(tile.locator(".vid")).to_have_attribute("data-figure", "ended")
        expect(tile.locator(".av")).to_be_visible()
        expect(tile.locator("canvas")).to_have_count(0)
        assert figure_chunk_urls(e2e_server.base_url) <= set(person.evaluate(LOADED_FILES))


@pytest.mark.parametrize("figures_on", [False])
def test_with_figures_off_no_file_that_holds_the_figure_code_is_requested(
    scene_of: Callable[[dict[str, Any]], Scene], e2e_server: RunningServer
) -> None:
    """CALL-56: Without a figure source the page never requests the figure chunk, whoever has a figure to name."""
    scene = scene_of(DESKTOP)

    scene.member_adds_and_the_agent_accepts(looks=[figure_look(UNDRAWABLE_URL, UNDRAWABLE)])

    figure_chunks = figure_chunk_urls(e2e_server.base_url)
    assert figure_chunks
    for person in scene.everyone:
        expect(person.locator(AGENT_TILE)).to_have_count(1)
        assert person.locator(AGENT_TILE + " .vid[data-figure]").count() == 0
        assert not figure_chunks & set(person.evaluate(LOADED_FILES))


# The topmost pixel of the arm, as a share of the picture's height: the synthetic figure's arms are the only green in
# the tile, a darker green where the page's controls dim it.
ARM_TOP_SHARE = """
async (base64) => {
    // The page's policy forbids fetching a data URL, so the bytes become a blob without one.
    const bytes = Uint8Array.from(atob(base64), (character) => character.charCodeAt(0));
    const bitmap = await createImageBitmap(new Blob([bytes], { type: "image/png" }));
    const canvas = new OffscreenCanvas(bitmap.width, bitmap.height);
    const context = canvas.getContext("2d");
    context.drawImage(bitmap, 0, 0);
    const { data, width, height } = context.getImageData(0, 0, bitmap.width, bitmap.height);
    for (let row = 0; row < height; row++) {
        for (let column = 0; column < width; column++) {
            const [red, green, blue, alpha] = data.subarray(4 * (row * width + column));
            if (alpha >= 200 && green > red + 40 && green > blue + 25) return row / height;
        }
    }
    return null;
}
"""
RAISED_SHARE = 0.1
# Figure's neutral wave lifts the arm's top no higher than a third of the picture, the persona's clip holds it straight
# up and out of the picture's top.
PERSONA_ARM_SHARE = 0.15
WAIT_FOR_THE_FIGURE_MILLISECONDS = 30_000
WAIT_FOR_THE_GESTURE_SECONDS = 30
# While a test waits for the arm to stand still or for a persona's clip, the held page clock advances by a step to each
# picture: stillness is judged between pictures one step apart (STILL_STEPS), and the gesture for a persona's clip is
# made again with each picture.
STEP_MILLISECONDS = 100
# The wave's pictures stand further apart to take fewer of them: figure's neutral wave has the arm up for over a second
# and a half, and the persona's clip for eight seconds, so neither falls between two.
WAVE_STEP_MILLISECONDS = 500
WAVE_MILLISECONDS = 20_000
CLOCK_LEAD_MILLISECONDS = 5_000
# The arm's top at rest moves by the pixel grid and the idle sway, a few thousandths of the picture between two figures;
# an arm still easing back 100 ms before it settles stands about 0.05 off.
REST_TOLERANCE = 0.02
# The arm stands at rest when its top has moved no more than the sway through this many steps in a row; a tile that has
# just been laid out draws at its new size with its first pictures.
SWAY = 0.01
STILL_STEPS = 3
SETTLING_STEPS = 100


def arm_top(person: Page) -> float | None:
    canvas = person.locator(f"{AGENT_TILE} canvas")
    canvas.scroll_into_view_if_needed()
    # A clip of the page skips the element screenshot's wait for a stable box, which costs most of a picture's time.
    picture = person.screenshot(clip=canvas.bounding_box())
    return person.evaluate(ARM_TOP_SHARE, base64.b64encode(picture).decode())


def persona_clip_plays(person: Page, gesture: Callable[[], object]) -> bool:
    """Whether the persona's clip holds the arm of the person's figure up. A gesture that plays is not started again and
    one made before the clip is parsed plays the neutral wave, so the gesture is made again with each picture."""
    deadline = time.monotonic() + WAIT_FOR_THE_GESTURE_SECONDS
    while time.monotonic() < deadline:
        gesture()
        top = arm_top_after(person, STEP_MILLISECONDS)
        if top is not None and top < PERSONA_ARM_SHARE:
            return True
    return False


def hold_the_page_clock(person: Page) -> None:
    """The page's clock, and with it the figure's animation, stands until the test advances it."""
    person.clock.pause_at(timedelta(milliseconds=CLOCK_LEAD_MILLISECONDS) + datetime.now(tz=UTC))


def arm_top_after(person: Page, milliseconds: int) -> float | None:
    person.clock.run_for(milliseconds)
    return arm_top(person)


def arm_top_seen_after(person: Page, milliseconds: int) -> float:
    top = arm_top_after(person, milliseconds)
    assert top is not None, "the figure is not drawn"
    return top


def held_once_drawn(person: Page) -> None:
    """Holds the page clock, then waits for the person's tile to show the figure drawn: a figure whose frames run in
    real time ends as too slow when a loaded machine draws every browser's figure at once, and a wait that sees the
    drawn state late finds the figure ended."""
    hold_the_page_clock(person)
    expect(person.locator(AGENT_TILE).locator(".vid")).to_have_attribute(
        "data-figure", "drawn", timeout=WAIT_FOR_THE_FIGURE_MILLISECONDS
    )


def arm_top_at_rest(person: Page) -> float:
    """The arm's top of the figure on the held page clock once it stands still."""
    previous = None
    still = 0
    for _ in range(SETTLING_STEPS):
        top = arm_top_after(person, STEP_MILLISECONDS)
        still = still + 1 if top is not None and previous is not None and abs(top - previous) <= SWAY else 0
        if still == STILL_STEPS and top is not None:
            return top
        previous = top
    pytest.fail(f"the arm did not stand still within {SETTLING_STEPS} steps of the page's clock")


def tops_of_one_wave(person: Page, at_rest: float, gesture: Callable[[], object]) -> list[float]:
    """The tops of the arm in the pictures from the first with the arm raised to the first with the arm drawn at rest
    again, one picture to each wave step of the held page clock. Fails when the arm is not seen raised before the
    gesture's wait is over, or not back at rest within the clock time of the wave."""
    deadline = time.monotonic() + WAIT_FOR_THE_GESTURE_SECONDS
    top = at_rest
    while top >= at_rest - RAISED_SHARE:
        assert time.monotonic() < deadline, f"the arm was not seen raised within {WAIT_FOR_THE_GESTURE_SECONDS} s"
        gesture()
        top = arm_top_seen_after(person, WAVE_STEP_MILLISECONDS)
    tops = [top]
    for _ in range(WAVE_MILLISECONDS // WAVE_STEP_MILLISECONDS):
        top = arm_top_seen_after(person, WAVE_STEP_MILLISECONDS)
        if abs(top - at_rest) <= REST_TOLERANCE:
            return tops
        tops.append(top)
    pytest.fail(f"the arm did not return to {at_rest} within {WAVE_MILLISECONDS} ms of the page's clock: {tops}")


def everyone_with_the_figure_drawn(scene: Scene, clip: dict[str, str]) -> dict[Page, float]:
    """The persona's figure with `clip` as its wave is accepted and a late joiner is in: each browser of the call with
    its page clock held and the arm's top at rest."""
    figure = figure_look(DRAWABLE_URL, DRAWABLE) | {"gestures": {WAVE: clip}}
    scene.member_adds_and_the_agent_accepts(looks=[figure])
    for person in scene.everyone:
        held_once_drawn(person)
    late = scene.person_joins_late()
    held_once_drawn(late)
    return {person: arm_top_at_rest(person) for person in [*scene.everyone, late]}


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
@pytest.mark.parametrize("clock_faked", [True])
def test_a_personas_clip_plays_on_its_figure_in_every_browser_the_late_joiner_included(
    scene_of: Callable[..., Scene], clip_answers: dict[Page, list[int]], form_factor: dict[str, Any]
) -> None:
    """CALL-65: A clip the agent brings plays for its gesture on its tile in every browser of the call, late joiners
    included."""
    scene = scene_of(form_factor)

    everyone = list(everyone_with_the_figure_drawn(scene, figure_of(HOLDING_WAVE_URL, HOLDING_WAVE)))

    assert [persona_clip_plays(person, lambda: scene.agent.gesture(WAVE)) for person in everyone] == [True] * len(
        everyone
    )
    assert [clip_answers[person] for person in everyone] == [[200]] * len(everyone)


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
@pytest.mark.parametrize("clock_faked", [True])
@pytest.mark.parametrize(
    ("clip", "answer"),
    [
        pytest.param(figure_of(MISSING_WAVE_URL, b""), 502, id="a clip the server cannot fetch"),
        pytest.param(figure_of(REFUSED_WAVE_URL, REFUSED_WAVE), 200, id="a clip figure refuses"),
    ],
)
def test_a_clip_that_cannot_play_leaves_the_neutral_wave_and_the_figure_drawn(
    scene_of: Callable[..., Scene],
    clip_answers: dict[Page, list[int]],
    form_factor: dict[str, Any],
    clip: dict[str, str],
    answer: int,
) -> None:
    """CALL-65: A clip that cannot be fetched, or that figure refuses, leaves the neutral gesture and the figure is
    drawn all the same."""
    scene = scene_of(form_factor)

    at_rest = everyone_with_the_figure_drawn(scene, clip)
    answers = [clip_answers[person] for person in at_rest]
    waves = [tops_of_one_wave(person, rest, lambda: scene.agent.gesture(WAVE)) for person, rest in at_rest.items()]

    assert answers == [[answer]] * len(at_rest)
    assert min(top for wave in waves for top in wave) > PERSONA_ARM_SHARE


# The tile of a person that rings as speaking on another seat's page, never an agent's.
SPEAKING_PERSON_TILE = "#videoGrid .tile.speaking:not(.agent):not(.self)"


@pytest.mark.parametrize("figure_faked", [True])
def test_the_figure_turns_toward_the_tile_of_whoever_speaks_on_every_page_and_toward_nobody_in_silence(
    scene_of: Callable[[dict[str, Any]], Scene],
) -> None:
    """CALL-66: While a person speaks, the figure on each seat's page listens to that person's tile, the own tile on
    the speaker's page, and to nobody once they are silent."""
    scene = scene_of(DESKTOP)
    scene.member_adds_and_the_agent_accepts(looks=[figure_look(DRAWABLE_URL, DRAWABLE)])
    for person in scene.everyone:
        expect(person.locator(AGENT_TILE).locator(".vid")).to_have_attribute("data-figure", "drawn")
    listeners = [scene.host, scene.member]

    scene.owner.evaluate(f"window.speak({LOUD})")

    scene.owner.wait_for_function(LISTENS_LAST_TO, arg=scene.owner.locator(OWN_TILE).get_attribute("id"))
    for person in listeners:
        expect(person.locator(SPEAKING_PERSON_TILE)).to_have_count(1)
        person.wait_for_function(LISTENS_LAST_TO, arg=person.locator(SPEAKING_PERSON_TILE).get_attribute("id"))

    scene.owner.evaluate(f"window.speak({SILENCE})")

    for person in scene.everyone:
        person.wait_for_function(LISTENS_LAST_TO, arg=None)


SENTENCE_SECONDS = 1.0
SPOKEN_WAIT_MILLISECONDS = 15_000
SENTENCES_SEEN = "() => window.figureSentences"
SOUNDING = {"voice": True, "mood": None}


@pytest.mark.parametrize("figure_faked", [True])
def test_the_figure_speaks_an_agents_sentence_with_its_voice_and_mood_on_every_page_and_stops_at_its_end(
    scene_of: Callable[[dict[str, Any]], Scene], speech_service: FakeSpeechService
) -> None:
    """CALL-67: While an agent's sentence plays, its figure on every seat's page is handed the sound's audio node and
    the mood the agent named, and once the sentence ended, no sentence."""
    scene = scene_of(DESKTOP)
    scene.member_adds_and_the_agent_accepts(looks=[figure_look(DRAWABLE_URL, DRAWABLE)])
    for person in scene.everyone:
        expect(person.locator(AGENT_TILE).locator(".vid")).to_have_attribute("data-figure", "drawn")
    speech_service.answer_speech(AudioAnswer(Sentence((silent_wav(SENTENCE_SECONDS),))))
    place = PlaceRef(kind=CALL_KIND, id=room_of_link(scene.link))

    spoken = scene.agent.call(
        SPEAK_TOOL, {"place": place.model_dump(), "text": "Guten Tag", "mood": FigureMood.HAPPY.value}
    )

    assert spoken == {"spoken": True}
    for person in scene.everyone:
        person.wait_for_function("() => window.figureSentences.length === 2", timeout=SPOKEN_WAIT_MILLISECONDS)
        assert person.evaluate(SENTENCES_SEEN) == [
            {"voice": True, "mood": FigureMood.HAPPY.value},
            None,
        ]


FIRST_SOUNDS_SECONDS = 3.0
FIRST_SOUNDS = (Sound(ipa="h", start=0.0, end=1.5), Sound(ipa="a", start=1.5, end=FIRST_SOUNDS_SECONDS))
# HopIn drops a sound once its length has played, so this one lasts long enough for a page that asks for it late.
SECOND_SOUNDS_SECONDS = 5.0
SECOND_SOUNDS = (Sound(ipa="m", start=0.0, end=0.5), Sound(ipa="o", start=0.5, end=SECOND_SOUNDS_SECONDS))
PLAYED_SECONDS_OF_EACH = "() => window.figurePlays.map((played) => played())"
# The second sentence's sounds were told and then its end.
BOTH_SENTENCES_ENDED = (
    "() => window.figureSentences.at(-1) === null && window.figureSentences.some((told) => told?.sounds?.[0] === 'm')"
)


def speaker_with_a_figure(scene: Scene, speech_service: FakeSpeechService) -> Speaker:
    """The call where the agent shows a figure, drawn on every page."""
    speaker = Speaker(scene, speech_service, looks=[figure_look(DRAWABLE_URL, DRAWABLE)])
    for person in scene.everyone:
        expect(person.locator(AGENT_TILE).locator(".vid")).to_have_attribute("data-figure", "drawn")
    return speaker


@pytest.mark.parametrize("figure_faked", [True])
def test_the_figure_gets_each_sentences_sounds_and_the_seconds_of_it_that_have_played_on_every_page(
    scene_of: Callable[[dict[str, Any]], Scene], speech_service: FakeSpeechService
) -> None:
    """CALL-466: Of two sentences, the second waiting behind the first, the figure on every seat's page is handed each
    one's sounds with a read of its own played seconds, which rises while it sounds."""
    scene = scene_of(DESKTOP)
    speaker = speaker_with_a_figure(scene, speech_service)

    speaker.speak(FIRST_SOUNDS_SECONDS, sounds=FIRST_SOUNDS)
    second = speaker.speak_behind(SECOND_SOUNDS_SECONDS, "Zwei", sounds=SECOND_SOUNDS)

    for person in scene.everyone:
        person.wait_for_function("() => window.figurePlays[0]?.() > 1", timeout=SPOKEN_WAIT_MILLISECONDS)
    second.result(SPOKEN_WAIT_MILLISECONDS / 1000)
    for person in scene.everyone:
        person.wait_for_function(BOTH_SENTENCES_ENDED, timeout=SPOKEN_WAIT_MILLISECONDS)
        timed = [told for told in person.evaluate(SENTENCES_SEEN) if told is not None and "sounds" in told]
        assert [told["sounds"] for told in timed] == [["h", "a"], ["m", "o"]]
        assert person.evaluate(PLAYED_SECONDS_OF_EACH) == pytest.approx(
            [FIRST_SOUNDS_SECONDS, SECOND_SOUNDS_SECONDS], abs=0.1
        )


@pytest.mark.parametrize("figure_faked", [True])
def test_the_figure_of_a_playing_sentence_gets_its_sounds_as_speech_sends_them_on_every_page(
    scene_of: Callable[[dict[str, Any]], Scene], speech_service: FakeSpeechService
) -> None:
    """CALL-464, CALL-466: While speech withholds the second half of a sentence with its marks, the figure on every
    seat's page speaks it without sounds, then with them once speech sends them, with no end between."""
    scene = scene_of(DESKTOP)
    speaker = speaker_with_a_figure(scene, speech_service)
    answered = speaker.speak_while_speech_pauses(FIRST_SOUNDS_SECONDS, sounds=FIRST_SOUNDS)
    for person in scene.everyone:
        person.wait_for_function("() => window.figureSentences.length === 1", timeout=SPOKEN_WAIT_MILLISECONDS)
        assert person.evaluate(SENTENCES_SEEN) == [SOUNDING]

    speaker.finish_rendering()

    answered.result(SPOKEN_WAIT_MILLISECONDS / 1000)
    for person in scene.everyone:
        person.wait_for_function("() => window.figureSentences.at(-1) === null", timeout=SPOKEN_WAIT_MILLISECONDS)
        without_sounds, with_sounds, end = person.evaluate(SENTENCES_SEEN)
        assert (without_sounds, with_sounds["sounds"], end) == (SOUNDING, ["h", "a"], None)


# Far longer than the test looks at the figure: the sound ends when the agent is told to stop. A sentence whose second
# half speech withholds does not last: the tile stops speaking once the page played the first half.
LONG_SENTENCE_SECONDS = 120.0
THINKING_TILE = re.compile(r"\bactivity-thinking\b")


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
@pytest.mark.parametrize("figure_faked", [True])
def test_an_agent_that_states_thinking_while_its_sentence_sounds_keeps_speaking_and_thinks_once_it_ended(
    scene_of: Callable[..., Scene],
    speech_service: FakeSpeechService,
    form_factor: dict[str, Any],
    e2e_server: RunningServer,
    expected_request_failures: list[str],
) -> None:
    """CALL-68: An agent that states thinking while a sentence of it sounds has every seat's figure told to think while
    it still holds the sentence, and its tile keeps speaking; once the sound ended, the sentence is taken from the
    figure, which stays told to think, and the tile shows thinking. A seat that joined meanwhile, where nothing plays,
    has its figure told to think with no sentence and its tile thinking at once. The agent ending the thought is told
    to every seat's figure."""
    expected_request_failures.append(f"{e2e_server.base_url}{VOICE_PATH}/")
    scene = scene_of(form_factor)
    speaker = speaker_with_a_figure(scene, speech_service)
    speaker.speak(LONG_SENTENCE_SECONDS)
    for person in scene.everyone:
        expect(person.locator(AGENT_TILE)).to_have_class(SPEAKING_TILE)

    scene.agent.state_turn(thinking=True)
    for person in scene.everyone:
        person.wait_for_function(THINKS_LAST, arg=True)
    late = scene.person_joins_late()
    late.wait_for_function(THINKS_LAST, arg=True)

    expect(late.locator(AGENT_TILE)).to_have_class(THINKING_TILE)
    expect(late.locator(AGENT_TILE)).not_to_have_class(SPEAKING_TILE)
    assert late.evaluate(SENTENCES_SEEN) == []
    for person in scene.everyone:
        expect(person.locator(AGENT_TILE)).to_have_class(SPEAKING_TILE)
        expect(person.locator(AGENT_TILE)).not_to_have_class(THINKING_TILE)
        assert person.evaluate(SENTENCES_SEEN) == [SOUNDING]

    speaker.stop()

    for person in scene.everyone:
        expect(person.locator(AGENT_TILE)).to_have_class(THINKING_TILE)
        expect(person.locator(AGENT_TILE)).not_to_have_class(SPEAKING_TILE)
        person.wait_for_function("() => window.figureSentences.at(-1) === null")
        assert person.evaluate(THINKS_LAST, True)

    scene.agent.state_turn(thinking=False)

    for person in [*scene.everyone, late]:
        person.wait_for_function(THINKS_LAST, arg=False)


FRAMINGS = ["face", "shoulders", "upperBody", "fullBody"]
FRAMINGS_SEEN = "() => window.figureFramings"


@pytest.mark.parametrize("figure_faked", [True])
def test_a_framing_the_agent_sets_reaches_every_figure_and_a_late_joiners_mounts_in_it(
    scene_of: Callable[[dict[str, Any]], Scene],
) -> None:
    """CALL-77, CALL-78: Each of the four framings the agent sets reaches the figure on every seat's page, a seat that
    joins later mounts its figure in the current one, and a framing at a place the agent does not hold is refused as
    not_active."""
    scene = scene_of(DESKTOP)
    scene.member_adds_and_the_agent_accepts(looks=[figure_look(DRAWABLE_URL, DRAWABLE)])
    for person in scene.everyone:
        expect(person.locator(AGENT_TILE).locator(".vid")).to_have_attribute("data-figure", "drawn")

    for framing in FRAMINGS:
        assert scene.agent.set_framing(framing) == {}
        for person in scene.everyone:
            person.wait_for_function("(name) => window.figureFramings.at(-1) === name", arg=framing)
    late = scene.person_joins_late()
    expect(late.locator(AGENT_TILE).locator(".vid")).to_have_attribute("data-figure", "drawn")

    assert late.evaluate(FRAMINGS_SEEN) == [FRAMINGS[-1]]
    place = PlaceRef(kind="table", id=room_of_link(scene.link)).model_dump()
    assert scene.agent.refusal_of(SET_FRAMING_TOOL, {"place": place, "framing": "face"}) == "not_active"
