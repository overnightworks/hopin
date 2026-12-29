import json
import logging
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import pytest
from agents.member import CONTINUE_SPEAKING_TOOL
from playwright.sync_api import expect
from video_client.wire import RefusalCode

from hopin.config.constants import ICE_SERVERS_PATH
from hopin.participation.vocabulary import VIDEO_VIEWER_PATH, VideoEnd
from tests.e2e.support.calls import open_more
from tests.e2e.support.client_manifest import LOADED_FILES, url_of_the_video_chunk
from tests.e2e.support.dialed_agent import AGENT_TILE, REQUEST_SECONDS, send_away_button
from tests.e2e.support.drawn_figure import DRAWABLE, DRAWABLE_URL, WAIT_FOR_THE_FIGURE_MILLISECONDS
from tests.e2e.support.held_agent import HeldAgent
from tests.e2e.support.mesh_pair import SignalingTap, cut_signaling, pump_until
from tests.e2e.support.people import DESKTOP
from tests.e2e.support.signaling import RECORD_SOCKET_FRAMES
from tests.e2e.support.speaker import SPEAKING_TILE, Speaker
from tests.participation.support.figure_scene import figure_look
from tests.participation.support.figures import FigureOrigin, ok
from tests.participation.support.speaking import SOUND_FORMAT
from tests.participation.support.video_scene import ESTABLISHED
from tests.support.fake_video import refused_reply

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from concurrent.futures import Future

    from agents.member import SpeakAnswer, SpeakRefusal
    from playwright.sync_api import Locator, Page
    from speech_client.testing import FakeSpeechService

    from tests.e2e.support.participation_scene import Scene
    from tests.e2e.support.server import RunningServer
    from tests.support.fake_video import FakeVideo, Session

pytestmark = pytest.mark.e2e

LOOKS = [{"kind": "video", "name": ESTABLISHED}, figure_look(DRAWABLE_URL, DRAWABLE)]
REPORT_EVENT = "video_viewer.ended"
# A look is out of sight, its opacity zero, until its first picture is painted.
FACE = ".figure-host > video"
FIGURE = ".figure-host > canvas"
CLOSE_THE_FACES_PEERS = "() => window.facePeers.forEach((peer) => peer.close())"
REPORTED_THE_FACE_SHOWN = """
() => window.socketFrames.some((frame) => JSON.parse(frame).type === "agent_video_shown")
"""
TOLD_OF_THE_VOICE = """
() => window.socketFrames.some((frame) => JSON.parse(frame).type === "agent_voice")
"""
TOLD_TO_GO_ON = """
() => window.socketFrames.some((frame) => JSON.parse(frame).type === "agent_continued")
"""
TOLD_THE_FACE_IS_GONE = """
() => window.socketFrames
    .map((frame) => JSON.parse(frame))
    .some((frame) => frame.type === "agent_video" && !frame.video)
"""
FACE_IS_PLAYING = """
(video) => video.videoWidth > 0 && !video.paused && video.muted
"""
# Stands in for the video service's side of a viewer: the route is called as the package calls it, and its 201 is kept
# but for the body, the answer of a second peer in this page to the page's own offer, which sends a picture and a tone.
ANSWERING_PEER = f"""
window.facePeers = [];
window.faceOffers = [];
const fetched = window.fetch.bind(window);
window.fetch = async (input, init) => {{
    const response = await fetched(input, init);
    const isOffer = init?.method === "POST" && String(input).startsWith("{VIDEO_VIEWER_PATH}/");
    if (!isOffer) return response;
    window.faceOffers.push(String(input));
    if (response.status !== 201) return response;
    const peer = new RTCPeerConnection();
    window.facePeers.push(peer);
    const canvas = Object.assign(document.createElement("canvas"), {{ width: 256, height: 256 }});
    const context = canvas.getContext("2d");
    let picture = 0;
    setInterval(() => {{
        context.fillStyle = picture++ % 2 ? "#2a6" : "#297";
        context.fillRect(0, 0, 256, 256);
        context.fillStyle = "#fd9";
        context.beginPath();
        context.arc(128, 128, 90, 0, 7);
        context.fill();
    }}, 40);
    const audio = new AudioContext();
    const tone = audio.createOscillator();
    const sink = audio.createMediaStreamDestination();
    tone.connect(sink);
    tone.start();
    await peer.setRemoteDescription({{ type: "offer", sdp: init.body }});
    const sent = new MediaStream([...canvas.captureStream(25).getTracks(), ...sink.stream.getTracks()]);
    for (const track of sent.getTracks()) peer.addTrack(track, sent);
    await peer.setLocalDescription(await peer.createAnswer());
    await new Promise((resolve) => {{
        if (peer.iceGatheringState === "complete") resolve();
        else peer.onicegatheringstatechange = () => peer.iceGatheringState === "complete" && resolve();
    }});
    return new Response(peer.localDescription.sdp, {{ status: 201, headers: response.headers }});
}};
"""


@pytest.fixture(scope="module")
def figure_origin() -> FigureOrigin:
    origin = FigureOrigin()
    origin.serve(DRAWABLE_URL, ok(DRAWABLE))
    return origin


@pytest.fixture
def video_on() -> bool:
    return True


@pytest.fixture
def e2e_server(request: pytest.FixtureRequest, video_on: bool) -> RunningServer:
    return request.getfixturevalue("video_server" if video_on else "figure_server")


@pytest.fixture
def refusing_service(face_service: FakeVideo) -> Iterator[None]:
    """The video service refuses each viewer as busy."""
    face_service.add_reply = refused_reply(RefusalCode.BUSY)
    yield
    face_service.add_reply = None


@pytest.fixture
def open_person(open_person: Callable[..., Page]) -> Callable[..., Page]:
    """Opens each page with a peer of its own that answers its offers for a face, and with no ICE server to gather
    from: the fake TURN provider's hosts answer nobody."""

    def open_answering(**options: Any) -> Page:
        page = open_person(**options)
        page.add_init_script(ANSWERING_PEER)
        page.add_init_script(RECORD_SOCKET_FRAMES)
        page.route(f"**{ICE_SERVERS_PATH}", lambda route: route.fulfill(json={"iceServers": []}))
        return page

    return open_answering


@pytest.fixture
def reports(caplog: pytest.LogCaptureFixture) -> Callable[[], list[str]]:
    """The closed code of each line the server has written for a face whose end a seat reported."""
    caplog.set_level(logging.INFO, logger="hopin.participation.video_looks")
    return lambda: [vars(record)["code"] for record in caplog.records if record.getMessage() == REPORT_EVENT]


def expect_face(tile: Locator) -> None:
    expect(tile.locator(FACE)).to_have_count(1, timeout=WAIT_FOR_THE_FIGURE_MILLISECONDS)
    expect(tile.locator(FACE)).to_have_css("opacity", "1", timeout=WAIT_FOR_THE_FIGURE_MILLISECONDS)
    expect(tile.locator(".vid")).to_have_attribute("data-figure", "drawn")
    expect(tile.locator(FIGURE)).to_have_count(0)


def expect_figure(tile: Locator) -> None:
    expect(tile.locator(FIGURE)).to_have_css("opacity", "1", timeout=WAIT_FOR_THE_FIGURE_MILLISECONDS)
    expect(tile.locator(".vid")).to_have_attribute("data-figure", "drawn")
    expect(tile.locator(FACE)).to_have_count(0)


def loaded_paths(page: Page) -> set[str]:
    return {urlsplit(url).path for url in page.evaluate(LOADED_FILES)}


def test_a_face_stands_over_the_figure_and_gives_way_to_it_when_its_peer_closes(
    scene_of: Callable[[dict[str, Any]], Scene], reports: Callable[[], list[str]], face_service: FakeVideo
) -> None:
    """CALL-502, CALL-503, CALL-504: Each seat shows the agent's face, silent, and returns to the figure when its
    viewer's peer closes, which that seat alone reports, and its viewer ends."""
    scene = scene_of(DESKTOP)
    ended_before = len(face_service.ends)

    scene.member_adds_and_the_agent_accepts(looks=LOOKS)

    for person in scene.everyone:
        tile = person.locator(AGENT_TILE)
        expect_face(tile)
        assert tile.locator(FACE).evaluate(FACE_IS_PLAYING)
        assert url_of_the_video_chunk() in loaded_paths(person)
    assert reports() == []

    scene.owner.evaluate(CLOSE_THE_FACES_PEERS)

    expect_figure(scene.owner.locator(AGENT_TILE))
    face_service.ends.wait_for(ended_before + 1)
    scene.owner.wait_for_timeout(500)
    assert reports() == [VideoEnd.CLOSED]
    for other in (scene.host, scene.member):
        expect_face(other.locator(AGENT_TILE))


def test_an_agent_without_a_figure_shows_its_symbol_again_when_its_face_ends(
    scene_of: Callable[[dict[str, Any]], Scene], face_service: FakeVideo
) -> None:
    """CALL-502: A face alone stands over the symbol and gives the symbol back when it ends; when the agent is sent
    away, a seat that still shows the face asks for its viewer's end."""
    scene = scene_of(DESKTOP)
    scene.member_adds_and_the_agent_accepts(looks=LOOKS[:1])
    for person in scene.everyone:
        expect_face(person.locator(AGENT_TILE))
    ended_before = len(face_service.ends)

    scene.owner.evaluate(CLOSE_THE_FACES_PEERS)

    tile = scene.owner.locator(AGENT_TILE)
    expect(tile.locator(".vid")).to_have_attribute("data-figure", "ended")
    expect(tile.locator(".av")).to_be_visible()
    expect(tile.locator(FACE)).to_have_count(0)
    face_service.ends.wait_for(ended_before + 1)

    open_more(scene.adder)
    with scene.host.expect_request(lambda request: request.method == "DELETE" and VIDEO_VIEWER_PATH in request.url):
        send_away_button(scene.adder, scene.agent.name).click()

    for person in scene.everyone:
        expect(person.locator(AGENT_TILE)).to_have_count(0)


def test_a_person_who_joins_late_is_shown_the_face(scene_of: Callable[[dict[str, Any]], Scene]) -> None:
    """CALL-502, CALL-503: A seat that takes its place while the agent's session is open shows its face."""
    scene = scene_of(DESKTOP)
    scene.member_adds_and_the_agent_accepts(looks=LOOKS)
    expect_face(scene.member.locator(AGENT_TILE))

    late = scene.person_joins_late()

    expect_face(late.locator(AGENT_TILE))


@pytest.mark.usefixtures("refusing_service")
def test_a_refused_viewer_leaves_the_figure_and_is_reported(
    scene_of: Callable[[dict[str, Any]], Scene], reports: Callable[[], list[str]]
) -> None:
    """CALL-502: A route that refuses the viewer leaves the figure on the tile, and each seat reports the face's end
    once."""
    scene = scene_of(DESKTOP)

    scene.member_adds_and_the_agent_accepts(looks=LOOKS)

    for person in scene.everyone:
        person.wait_for_function("() => window.faceOffers.length === 1")
        expect_figure(person.locator(AGENT_TILE))
        assert person.locator(AGENT_TILE + " .vid[data-figure-end]").count() == 0
    scene.host.wait_for_timeout(500)
    assert reports() == [VideoEnd.CLOSED] * len(scene.everyone)


def test_a_seat_that_parks_and_resumes_starts_a_new_viewer(
    scene_of: Callable[..., Scene], reports: Callable[[], list[str]]
) -> None:
    """CALL-503: A resumed seat shows the face through a new viewer."""
    tap = SignalingTap()
    scene = scene_of(DESKTOP, before_owner_joins=lambda page: page.route_web_socket("**/ws", tap.relay))
    scene.member_adds_and_the_agent_accepts(looks=LOOKS)
    expect_face(scene.owner.locator(AGENT_TILE))

    cut_signaling(tap, scene.owner)

    scene.owner.wait_for_function("() => window.faceOffers.length === 2")
    expect_face(scene.owner.locator(AGENT_TILE))
    expect(scene.owner.locator(AGENT_TILE).locator(FACE)).to_have_count(1)
    scene.owner.wait_for_timeout(500)
    assert reports() == []


def sentence_messages(session: Session) -> list[str]:
    """The sentence events the fake video service has taken, in order."""
    session.settle()
    texts = [message for message in session.client_messages[1:] if isinstance(message, str)]
    return [text for text in texts if json.loads(text)["type"].startswith("sentence.")]


def sentences_taken(session: Session) -> list[str]:
    """The types of the sentence events the fake video service has taken, in order."""
    return [json.loads(message)["type"] for message in sentence_messages(session)]


def sentences_started(session: Session) -> list[str]:
    """The ids of the sentences the fake video service has taken, in the order they started."""
    events = map(json.loads, sentence_messages(session))
    return [event["sentence"] for event in events if event["type"] == "sentence.start"]


def test_the_video_service_gets_no_sentence_before_a_seat_shows_the_face_and_each_one_after(
    scene_of: Callable[[dict[str, Any]], Scene], speech_service: FakeSpeechService, face_service: FakeVideo
) -> None:
    """CALL-506, CALL-517: While no seat shows the face, the service gets nothing of what the agent says; from the
    seat that shows it on, each sentence."""
    face_service.add_reply = refused_reply(RefusalCode.BUSY)
    opened_before = len(face_service.sessions)
    try:
        speaker = Speaker(scene_of(DESKTOP), speech_service, looks=LOOKS)
        scene = speaker.scene
        for person in scene.everyone:
            person.wait_for_function("() => window.faceOffers.length === 1")
            expect_figure(person.locator(AGENT_TILE))
        session = face_service.sessions.wait_for(opened_before + 1)
        speaker.speak(0.3, "Eins", rate=SOUND_FORMAT.sample_rate)
    finally:
        face_service.add_reply = None

    late = scene.person_joins_late()
    expect_face(late.locator(AGENT_TILE))
    late.wait_for_function(REPORTED_THE_FACE_SHOWN)
    speaker.speak(0.3, "Zwei", rate=SOUND_FORMAT.sample_rate)
    pump_until(scene.host, lambda: "sentence.end" in sentences_taken(session))
    # The fake plays only what it is told to: once Zwei has played, it says that Drei's first frame leaves.
    session.play_stopped(sentences_started(session)[0])
    drei = speaker.speak_behind(0.3, "Drei", rate=SOUND_FORMAT.sample_rate)

    pump_until(scene.host, lambda: drei.done() and len(sentences_taken(session)) >= 4)
    assert sentences_taken(session) == ["sentence.start", "sentence.end"] * 2


def test_a_sentence_of_a_watched_agent_starts_when_the_video_service_says_its_first_frame_left(
    scene_of: Callable[[dict[str, Any]], Scene], speech_service: FakeSpeechService, face_service: FakeVideo
) -> None:
    """CALL-519: While a seat shows the face, the agent's speak answers, and the seats are told of its voice, only once
    the service said that the sentence's first frame left, which ends the wait without ending the face."""
    opened_before = len(face_service.sessions)
    face_service.says_started = False
    try:
        speaker = Speaker(scene_of(DESKTOP), speech_service, looks=LOOKS)
        session = face_service.sessions.wait_for(opened_before + 1)
    finally:
        face_service.says_started = True
    owner = speaker.scene.owner
    expect_face(owner.locator(AGENT_TILE))
    owner.wait_for_function(REPORTED_THE_FACE_SHOWN)

    answer = speaker.speak_behind(0.3, "Eins", rate=SOUND_FORMAT.sample_rate)
    pump_until(owner, lambda: "sentence.start" in sentences_taken(session))
    owner.wait_for_timeout(200)

    assert (answer.done(), owner.evaluate(TOLD_OF_THE_VOICE)) == (False, False)
    session.play_started(sentences_started(session)[0])
    answer.result(REQUEST_SECONDS)
    owner.wait_for_function(TOLD_OF_THE_VOICE)
    # The bound would answer too: it ends the session, and the seats are told that the face is gone before the voice.
    assert owner.evaluate(TOLD_THE_FACE_IS_GONE) is False
    expect_face(owner.locator(AGENT_TILE))


def test_a_watched_agent_talked_over_goes_on_when_the_video_service_says_its_rests_first_frame_left(
    scene_of: Callable[..., Scene], speech_service: FakeSpeechService, face_service: FakeVideo
) -> None:
    """CALL-525, CALL-526: While a seat shows the face, a continued agent's rest goes to the video service, and the
    continue answers and the seats' sound goes on only once the service said that the rest's first frame left."""
    opened_before = len(face_service.sessions)

    def said_to_a_watching_seat(speaker: Speaker, say: Callable[[], Future[SpeakAnswer | SpeakRefusal]]) -> None:
        owner = speaker.scene.owner
        expect_face(owner.locator(AGENT_TILE))
        owner.wait_for_function(REPORTED_THE_FACE_SHOWN)
        answer = say()
        session = face_service.sessions.wait_for(opened_before + 1)
        pump_until(owner, lambda: "sentence.start" in sentences_taken(session))
        session.play_started(sentences_started(session)[0])
        answer.result(REQUEST_SECONDS)

    face_service.says_started = False
    try:
        held = HeldAgent(
            scene_of,
            speech_service,
            DESKTOP,
            looks=LOOKS,
            rate=SOUND_FORMAT.sample_rate,
            say_first=said_to_a_watching_seat,
        )
    finally:
        face_service.says_started = True
    session = face_service.sessions.wait_for(opened_before + 1)
    owner = held.speaker.scene.owner
    held.sponsor_voice_lasts()
    held.sponsor_finishes_speaking()
    for person in held.everyone:
        person.wait_for_function("() => window.contextsSuspended > 0")
    resumed_before = [person.evaluate("() => window.contextsResumed") for person in held.everyone]
    started_before = len(sentences_started(session))

    continued = held.call_unawaited(CONTINUE_SPEAKING_TOOL, interrupted="1", told_changes=held.told_changes())
    pump_until(owner, lambda: len(sentences_started(session)) > started_before)
    owner.wait_for_timeout(200)

    assert not continued.done()
    assert [person.evaluate(TOLD_TO_GO_ON) for person in held.everyone] == [False] * len(held.everyone)
    session.play_started(sentences_started(session)[started_before])
    assert json.loads(continued.result(REQUEST_SECONDS).content) == {"continued": True}
    for person, resumed in zip(held.everyone, resumed_before, strict=True):
        person.wait_for_function("(before) => window.contextsResumed > before", arg=resumed)
        expect(person.locator(AGENT_TILE)).to_have_class(SPEAKING_TILE)
    # The bound would let it go on too: it ends the session, and the seats are told that the face is gone.
    assert owner.evaluate(TOLD_THE_FACE_IS_GONE) is False


@pytest.mark.parametrize("video_on", [False])
def test_with_video_off_no_file_that_holds_videos_code_is_requested(
    scene_of: Callable[[dict[str, Any]], Scene],
) -> None:
    """CALL-502: Without a video origin the seats show the figure, start no viewer and never request video's code."""
    scene = scene_of(DESKTOP)

    scene.member_adds_and_the_agent_accepts(looks=LOOKS)

    for person in scene.everyone:
        expect_figure(person.locator(AGENT_TILE))
        assert url_of_the_video_chunk() not in loaded_paths(person)
        assert person.evaluate("() => window.faceOffers") == []
