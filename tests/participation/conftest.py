import asyncio
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from typing import NamedTuple

import pytest
import pytest_asyncio
from agents.calling import row_key
from agents.mcp_server.hearing import MemberHearing
from agents.mcp_server.redis_place_store import RedisPlaceStore
from agents.member import LEASE_SECONDS
from speech_client.testing import AudioAnswer, Sentence
from speech_client.wire import VoiceId

from hopin.agent.hearing import MemberHearingRecord
from hopin.agent.speech_settings import SpeechService
from hopin.participation.feature import Participation
from hopin.participation.hearing import Hearing
from hopin.participation.sentence_clock import AT_ONCE
from hopin.participation.settings import ParticipationSettings
from hopin.participation.video_looks import VideoLooks
from hopin.participation.vocabulary import ParticipationSignal
from hopin.signaling.handler import SignalingHandler
from tests.participation.support.figure_scene import FILE, JOINED, joined_with
from tests.participation.support.figures import FigureOrigin, figure_url, ok
from tests.participation.support.own_accounts import OWNER, GroupReadLog, HeldRead, WallClock
from tests.participation.support.people import person_named, room_of
from tests.participation.support.speaking import OpenedHops, RecordedVoices
from tests.participation.support.speaking_scene import SOUND
from tests.participation.support.video_scene import ESTABLISHED, OTHER
from tests.signaling.support.browsers import host_and_guest
from tests.support.agent_speak import speak
from tests.support.callers import callers_of
from tests.support.dialed_call import serving_dialed_call
from tests.support.fake_turn import turn_on
from tests.support.fake_video import FakeVideo
from tests.support.in_thread_stores import in_thread_stores
from tests.support.issuer import build_issuer, next_token
from tests.support.own_account_scene import Scene
from tests.support.sign_in_settings import TEST_REALM
from tests.support.signaling_fakes import (
    HeldHearingFake,
    RecordingDeadlines,
    RecordingFeature,
    SocketAccountResolver,
    WitnessFeatureBuilder,
)
from tests.support.speech_origin import AUDIENCE_SCOPE, UNREACHABLE_HEARING

HOST = person_named("host")
GUEST = person_named("guest")


class Change(NamedTuple):
    person: object
    states: tuple


class Changes(list):
    """What each `on_changed` call named, in order: the person and the states of that person's standings, read once the
    signal arrived. A record lands when its read ends, so a test awaits `settled` before it counts or reads them.
    `watch` names the feature whose standings are read."""

    feature = None

    def __init__(self):
        super().__init__()
        self._reading = set()

    def watch(self, feature):
        self.feature = feature

    def __call__(self, person):
        reading = asyncio.get_running_loop().create_task(self.record(person), eager_start=True)
        if not reading.done():
            self._reading.add(reading)
            reading.add_done_callback(self._reading.discard)

    async def record(self, person):
        self.append(Change(person, tuple(standing.state for standing in await self.feature.standings_of(person))))

    async def settled(self):
        """Wait until every signal heard so far is recorded."""
        await asyncio.gather(*self._reading)


@pytest.fixture
def changes():
    return Changes()


@pytest.fixture
def window_changes():
    """The (person, room) each `on_window_changed` call named, in order."""
    return []


@pytest.fixture
def row_key_of():
    """The key function the connector builds from the session secret, over a secret of the test's own."""
    return partial(row_key, secrets.token_bytes(32))


@pytest.fixture
def listeners():
    """The persons whose agents hold an open listen on their standing; a test lets an agent listen by adding it."""
    return set()


@pytest.fixture
def groups_of_seat():
    """The groups the issuer holds for the seat of each name; `None` is a read that fails and a `HeldRead` a read that
    waits for it to be set and then finds its groups. A seat never named holds none."""
    return {}


@pytest.fixture
def guest_may_call_the_owners_agents(groups_of_seat):
    """The seat of `guest` belongs to the callers group of the owner, who needs no group."""
    groups_of_seat["guest"] = callers_of(OWNER)


@pytest.fixture
def deadlines(scheduler):
    """Deadlines that say which are still pending."""
    return RecordingDeadlines(scheduler)


@pytest.fixture
def group_reads(groups_of_seat):
    """How many times a seat's groups were read."""
    return GroupReadLog()


@pytest.fixture
def hears(request):
    """Whether participation lets an agent hear; a module about hearing turns it on with the `hears` marker."""
    return request.node.get_closest_marker("hears") is not None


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


@pytest.fixture
def fake_video():
    """The video service on a loopback port, with two looks ready; a module about video names it as `video_service`."""
    service = FakeVideo({ESTABLISHED: True, OTHER: True})
    service.start()
    yield service
    service.stop()


@pytest.fixture
def openings_started(monkeypatch):
    """One permit per opening that has passed its health read, after which it asks for its token in the same turn of
    the app's loop."""
    started = threading.Semaphore(0)
    attempt = VideoLooks.attempt

    def counted(agent):
        started.release()
        return attempt(agent)

    monkeypatch.setattr(VideoLooks, "attempt", staticmethod(counted))
    return started


@pytest.fixture
def video_service():
    """The video service agents open sessions on; none until a module about video names one."""
    return


@pytest.fixture
def turn_provider():
    """The TURN provider behind the transport port; none leaves TURN off."""
    return


@pytest.fixture
def member_hearing(deadlines):
    """The agents library's record of who may hear whom, on the scheduler's clock."""
    return MemberHearing(now=deadlines.now)


@pytest.fixture
def hearing(member_hearing, hears):
    return Hearing(MemberHearingRecord(member_hearing), enabled=hears)


@pytest.fixture
def held_hearing():
    """The hearing tokens held for accounts; a test holds one by adding its subject to `accounts`."""
    return HeldHearingFake()


@pytest.fixture
def voices():
    """The store of the sounds agents' sentences wait and play as."""
    return RecordedVoices()


@pytest.fixture
def wall_clock(scheduler):
    """The wall clock invitations end by; a test steps it on its own with `step`."""
    return WallClock(scheduler)


@pytest.fixture
def features_before_participation():
    """The call features the handler places before participation, as the game comes first in the app; none unless a
    module names them."""
    return ()


@pytest.fixture
def sentence_clock():
    """The clock of the agents' sentences, the one that answers now unless a module names its own."""
    return AT_ONCE


@pytest.fixture
def handler(
    call_store,
    scheduler,
    wall_clock,
    deadlines,
    changes,
    window_changes,
    groups_of_seat,
    group_reads,
    listeners,
    hearing,
    voices,
    held_hearing,
    row_key_of,
    features_before_participation,
    sentence_clock,
):
    async def groups_of(connection):
        group_reads.append(connection.account.name)
        groups = groups_of_seat.get(connection.account.name, frozenset())
        if isinstance(groups, HeldRead):
            await groups.wait()
            return groups.groups
        return groups

    handler = SignalingHandler(
        call_store,
        SocketAccountResolver(),
        scheduler,
        deadlines,
        [
            *features_before_participation,
            Participation(
                deadlines=deadlines,
                lease_seconds=LEASE_SECONDS,
                on_changed=changes,
                on_window_changed=lambda person, room_id: window_changes.append((person, room_id)),
                wall_clock=wall_clock,
                groups_of=groups_of,
                figure_sources=(),
                listens_to_standing=lambda person: person in listeners,
                hearing=hearing,
                voices=voices,
                held_hearing=held_hearing,
                row_key_of=row_key_of,
                speech_clock=sentence_clock,
            ),
        ],
    )
    host = handler.features[-1]
    changes.watch(host.feature)
    return handler


@pytest.fixture
def participation(handler) -> Participation:
    host = handler.features[-1]
    return host.feature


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


@pytest.fixture
def gesturing(scene, figure_origin):
    """The scene with the agent joined with a shown figure; the module brings the `figure_sources` and
    `figure_transport` that let the figure through."""
    joined_with(scene, figure_origin.serve(figure_url(), ok(FILE)))
    scene.agent_id = scene.member.frame_of_type(JOINED)["agent_id"]
    return scene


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
def front_dies(monkeypatch):
    """The call that kills the agents' front from the test's thread: the lapse service ends on an exception that is no
    store failure. Request it before the call."""
    dies = asyncio.Event()
    loop_of_front = []
    serve = RedisPlaceStore.serve_stream_lapses

    async def failing_once_told(store, lapsed, *, every):
        loop_of_front.append(asyncio.get_running_loop())
        serving = asyncio.create_task(serve(store, lapsed, every=every))
        try:
            await dies.wait()
        finally:
            serving.cancel()
        raise RuntimeError

    monkeypatch.setattr(RedisPlaceStore, "serve_stream_lapses", failing_once_told)
    return lambda: loop_of_front[0].call_soon_threadsafe(dies.set)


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


@pytest_asyncio.fixture
async def call(link, participation):
    """A host and a guest in one call, each with an agent of their own dialed in."""
    host, guest = await host_and_guest(link)
    mozart = await participation.dial_in(GUEST, room_of(guest), "Mozart")
    salieri = await participation.dial_in(HOST, room_of(host), "Salieri")
    return host, guest, mozart, salieri


@pytest.fixture
def hops(participation, call):
    """The sound sessions the call's seats open, the host's seat under the host's account and the guest's under the
    guest's."""
    host, guest, *_ = call
    return OpenedHops(participation, {host.peer_id: HOST, guest.peer_id: GUEST})


@pytest.fixture
def speaking_behind(joined_agent):
    """The agent's `speak` call that waits behind its playing sentence, or another agent's with `named`, on a worker
    thread of its own because a call answers only when its sentence starts. It returns the call's future once the
    speaking path has queued the sentence; the end of the lease at teardown answers a call still waiting, so no thread
    stays blocked."""
    pool = ThreadPoolExecutor(max_workers=1)

    def behind(**named):
        stored = joined_agent.call.voices.stored
        waiting = pool.submit(speak, joined_agent, **named)
        joined_agent.call.after_sounds_stored(stored + 1)
        return waiting

    yield behind
    joined_agent.call.pass_time(LEASE_SECONDS)
    pool.shutdown(wait=True)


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
