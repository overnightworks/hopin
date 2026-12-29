"""The call with participation wired in, its owner's agent and the fake services it hears and speaks through: the
fixtures a `conftest.py` imports for the tests that drive HopIn's real `/mcp` and `/ws`."""

import threading
import time
from dataclasses import dataclass

import pytest
from speech_client.testing import AudioAnswer, Sentence
from speech_client.wire import VoiceId

from hopin.agent.speech_settings import SpeechService
from hopin.participation.settings import ParticipationSettings
from hopin.participation.vocabulary import ParticipationSignal
from tests.participation.support.figures import FigureOrigin
from tests.participation.support.speaking_scene import SOUND
from tests.participation.support.video_scene import ESTABLISHED, OTHER
from tests.support.dialed_call import serving_dialed_call
from tests.support.fake_turn import turn_on
from tests.support.fake_video import FakeVideo
from tests.support.in_thread_stores import in_thread_stores
from tests.support.issuer import build_issuer, next_token
from tests.support.own_account_scene import Scene
from tests.support.sign_in_settings import TEST_REALM
from tests.support.signaling_fakes import (
    RecordingFeature,
    WitnessFeatureBuilder,
)
from tests.support.speech_origin import AUDIENCE_SCOPE, UNREACHABLE_HEARING


@pytest.fixture
def hearing_service(request):
    """The speech service agents hear through, which also names the scope of the token HopIn exchanges for an agent
    that hears; none until a module names one: the `hears_through_fake_speech` marker names the fake speech service,
    the `hears_through_unreachable_speech` marker one nothing answers."""
    if request.node.get_closest_marker("hears_through_fake_speech"):
        return request.getfixturevalue("fake_speech_hearing")
    if request.node.get_closest_marker("hears_through_unreachable_speech"):
        return UNREACHABLE_HEARING
    return None


@pytest.fixture
def fake_speech_hearing(fake_speech):
    """The hearing setting that points at the fake speech service."""
    return SpeechService(fake_speech.origin, VoiceId.THORSTEN, AUDIENCE_SCOPE)


@pytest.fixture
def speaking_service(request):
    """The speech service agents speak through; none until a module names one: the `speaks_through_fake_speech`
    marker names the fake speech service, the `speaks_through_raw_origin` marker, which wins, the raw origin."""
    if request.node.get_closest_marker("speaks_through_raw_origin"):
        origin = request.getfixturevalue("raw_speech_origin").base_url
    elif request.node.get_closest_marker("speaks_through_fake_speech"):
        origin = request.getfixturevalue("fake_speech").origin
    else:
        return None
    return SpeechService(origin, VoiceId.THORSTEN, AUDIENCE_SCOPE)


def running_fake_video(*, says_started=False):
    """The video service on a loopback port, with two looks ready, which `says_started` has say on its own that a
    sentence's first frame left."""
    service = FakeVideo({ESTABLISHED: True, OTHER: True})
    service.says_started = says_started
    service.start()
    yield service
    service.stop()


@pytest.fixture
def fake_video():
    """The video service of `running_fake_video`; a module about video names it as `video_service`."""
    yield from running_fake_video()


@pytest.fixture
def video_service():
    """The video service agents open sessions on; none until a module about video names one."""
    return


@pytest.fixture
def turn_provider():
    """The TURN provider behind the transport port; none leaves TURN off."""
    return


@dataclass(eq=False)
class SeatChangeWitness(RecordingFeature):
    """A call feature that sets `announced` when the call core announces a seat's change."""

    announced: threading.Event | None = None

    def seat_changed(self, view, peer_id, change):
        self.announced.set()


@pytest.fixture
def seat_changes():
    """Set whenever the call core announces a change of a seat; the test clears it before it causes one."""
    return threading.Event()


@pytest.fixture
def sources():
    """The figure sources the adding call allows, none unless a module about figures names its own."""
    return []


@pytest.fixture
def figure_sources(sources):
    """The figure sources as the settings read them from `sources`."""
    return ParticipationSettings(figure_sources=sources).figure_sources


@pytest.fixture
def figure_transport(figure_origin):
    """The figures' source behind the transport port: the `figure_origin`."""
    return figure_origin


@pytest.fixture
def figure_origin():
    """The figure origin a module about figures serves from and hands its `figure_transport`."""
    return FigureOrigin()


class MonotonicClock:
    """The clock the relying party measures a token's lifetime on, which a test moves on by hand."""

    def __init__(self) -> None:
        self._seconds = time.monotonic()

    def __call__(self) -> float:
        return self._seconds

    def advance(self, seconds: float) -> None:
        self._seconds += seconds


@pytest.fixture
def issuer_clock():
    """The relying party's monotonic clock; it stands still until a test advances it."""
    return MonotonicClock()


@pytest.fixture
def shared_stores():
    """The shared stores the call runs on."""
    return in_thread_stores()


@pytest.fixture
def realm():
    """The realm the call is created with; a module that calls the people routes names one with the people client."""
    return TEST_REALM


@pytest.fixture
def person_token(adding_call):
    """The access token the agent's exchange is answered with while the scene is built."""
    return next_token(adding_call.issuer.exchange_answer_members)


@pytest.fixture
def call_feature(seat_changes):
    """The call feature the adding call wires beside participation; a module that needs another names its own."""
    return SeatChangeWitness(announced=seat_changes)


@pytest.fixture
def adding_call(
    shared_stores,
    issuer_clock,
    sign_in_settings,
    call_feature,
    figure_sources,
    figure_transport,
    hearing_service,
    speaking_service,
    video_service,
    turn_provider,
    realm,
    tmp_path,
):
    """HopIn with participation wired into its calls."""
    sign_in = sign_in_settings(**({} if turn_provider is None else turn_on(tmp_path)))
    with serving_dialed_call(
        sign_in,
        build_issuer(sign_in),
        more_call_features=(WitnessFeatureBuilder(call_feature),),
        figure_sources=figure_sources,
        figure_transport=figure_transport,
        hearing=hearing_service,
        speaking=speaking_service,
        video=video_service,
        turn_transport=turn_provider,
        monotonic_clock=issuer_clock,
        shared_stores=shared_stores,
        realm=realm,
    ) as call:
        yield call


@pytest.fixture
def scene_of(adding_call):
    """The scene, with the options its arrangement takes."""

    def build(**options):
        return Scene(adding_call, **options)

    return build


@pytest.fixture
def scene(scene_of):
    return scene_of()


@pytest.fixture
def accepted_voices():
    """The voices, first choice first, the owner's agent names in its accept; none until a module about voices names
    some."""
    return ()


@pytest.fixture
def joined_agent(scene, accepted_voices):
    """The scene with its owner's agent added from the owner's own seat and accepted, so the agent holds a joined place
    in the owner's call; `agent_id` is the id the seats are told."""
    scene.agent_id = scene.agent_joins(**({"voices": list(accepted_voices)} if accepted_voices else {}))
    return scene


@pytest.fixture
def fake_speech(fake_speech):
    """The fake speech service, which speaks the scenes' sentence."""
    fake_speech.answer_speech(AudioAnswer(Sentence((SOUND,))))
    return fake_speech


@pytest.fixture
def sponsored(joined_agent):
    """The scene with its owner's agent joined, so the agent hears the owner; the sponsor's switch is told on."""
    joined_agent.owner.frame_of_type(ParticipationSignal.AGENT_HEARING.value)
    return joined_agent
