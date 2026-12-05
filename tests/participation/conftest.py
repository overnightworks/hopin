import asyncio
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import NamedTuple

import pytest
import pytest_asyncio
from agents.mcp_server.hearing import MemberHearing
from agents.member import ACCEPT_INVITATION_TOOL, LEASE_SECONDS, STANDING_URI
from speech_client.wire import VoiceId

from hopin.agent.hearing import MemberHearingRecord
from hopin.agent.speech_settings import SpeechService
from hopin.participation.feature import Participation
from hopin.participation.hearing import Hearing
from hopin.participation.memberships import AGENT_ADDERS_GROUP
from hopin.participation.settings import ParticipationSettings
from hopin.participation.vocabulary import ParticipationSignal
from hopin.participation.voice import VoiceStore
from hopin.signaling.handler import SignalingHandler
from tests.participation.support.figure_scene import FILE, JOINED, joined_with
from tests.participation.support.figures import FigureOrigin, figure_url, ok
from tests.participation.support.hearing_scene import AUDIENCE_SCOPE
from tests.participation.support.own_accounts import GroupReadLog, HeldRead, WallClock
from tests.participation.support.people import person_named, room_of
from tests.participation.support.speaking_scene import SOUND
from tests.signaling.support.browsers import Link, host_and_guest
from tests.support.agent_speak import speak
from tests.support.dialed_call import accept_arguments, serving_dialed_call
from tests.support.fake_speech import FakeSpeech
from tests.support.fake_turn import turn_on
from tests.support.in_thread_stores import in_thread_stores
from tests.support.issuer import build_issuer, next_token
from tests.support.loopback_origin import Origin
from tests.support.sign_in_settings import TEST_REALM
from tests.support.signaling_fakes import (
    HeldHearingFake,
    RecordingFeature,
    SocketAccountResolver,
    WitnessFeatureBuilder,
)
from tests.support.speech_origin import event_stream, offering, speaking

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
def listeners():
    """The persons whose agents hold an open listen on their standing; a test lets an agent listen by adding it."""
    return set()


@pytest.fixture
def groups_of_seat():
    """The groups the issuer holds for the seat of each name; `None` is a read that fails and a `HeldRead` a read that
    waits for it to be set and then finds its groups. A seat never named holds none."""
    return {}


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
    that hears; none until a module names one, as a module that hears through the fake speech service does with the
    `hears_through_fake_speech` marker."""
    if request.node.get_closest_marker("hears_through_fake_speech"):
        return request.getfixturevalue("fake_speech_hearing")
    return None


@pytest.fixture
def fake_speech_hearing(fake_speech):
    """The hearing setting that points at the fake speech service."""
    return SpeechService(fake_speech.origin, VoiceId.THORSTEN, AUDIENCE_SCOPE)


@pytest.fixture
def speaking_service():
    """The speech service agents speak through; none until a module about speaking names one."""
    return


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
    return VoiceStore()


@pytest.fixture
def wall_clock(scheduler):
    """The wall clock invitations end by; a test steps it on its own with `step`."""
    return WallClock(scheduler)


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
            )
        ],
    )
    [host] = handler.features
    changes.watch(host.feature)
    return handler


@pytest.fixture
def participation(handler) -> Participation:
    [host] = handler.features
    return host.feature


@pytest_asyncio.fixture
async def link(handler):
    link = Link(handler)
    yield link
    await link.close_all()


OWNER_SUBJECT = "subject-owner"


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
def adding_call(
    shared_stores,
    issuer_clock,
    sign_in_settings,
    seat_changes,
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
        more_call_features=(WitnessFeatureBuilder(SeatChangeWitness(announced=seat_changes)),),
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


class Scene:
    """The owner in a call, a member of the adders group in it, and the owner's agent that has called and listened on
    its standing once."""

    agent_name = "Mozart"
    agent_username = "agent-subject-username"
    agent_subject = "agent-subject"
    owner_subject = OWNER_SUBJECT

    def __init__(self, call, *, member_groups=(AGENT_ADDERS_GROUP,)):
        self.call = call
        self.owner_account, self.owner_login = call.member(subject=OWNER_SUBJECT, groups=(AGENT_ADDERS_GROUP,))
        self.owner = call.seat(self.owner_login)
        self.member_account, self.member_login = call.member(groups=member_groups)
        self.member = call.seat(self.member_login, self.owner.room_id)
        self.token = call.agent_token(
            owner=OWNER_SUBJECT,
            subject=self.agent_subject,
            agent_name=self.agent_name,
            preferred_username=self.agent_username,
        )
        call.standing(self.token)  # the first call registers the agent
        call.listen(self.token, [STANDING_URI])  # its listen on the standing is what offers it

    def offered(self):
        """The offers of the next `agent_offers` frame that lists any; the frames that show the control with none pass
        over."""
        while not (offers := self.member.frame_of_type(ParticipationSignal.AGENT_OFFERS.value)["offers"]):
            pass
        return offers

    def key_of_offer(self):
        [offer] = self.offered()
        return offer["agent_key"]

    def key_of_offer_named(self, name):
        """The key of the offer of that name in the next frame that lists it."""
        while True:
            for offer in self.offered():
                if offer["name"] == name:
                    return offer["agent_key"]

    def add(self, key):
        self.member.send({"type": ParticipationSignal.AGENT_ADD.value, "agent_key": key})

    def invite(self):
        """The member adds the agent, and the invitation is open once the offers have been told again."""
        self.add(self.key_of_offer())
        self.member.frame_of_type(ParticipationSignal.AGENT_OFFERS.value)

    def standings(self):
        return self.call.standing(self.token)

    def owner_parks(self, seat_changes):
        """The owner's seat drops and is parked once the call has told the change."""
        seat_changes.clear()
        self.owner.drop()
        assert seat_changes.wait(timeout=10)

    def window(self):
        """The agent's chat window in the owner's call, as the agent reads it."""
        answer = self.call.window(self.token, self.owner.room_id)
        return json.loads(answer["result"]["contents"][0]["text"])

    def entries(self):
        """The lines of the agent's chat window in the owner's call."""
        return self.window()["entries"]

    def accept(self, standing, **more):
        """The agent accepts the invitation; `more` is what else its accept names, such as its voice."""
        return self.call.call(self.token, ACCEPT_INVITATION_TOOL, accept_arguments(standing) | more)

    def add_second_agent(self, **more):
        """The owner also adds a second agent of an account of its own, Leonardo, from its own seat and it accepts with
        `more`; `second_token` is the second agent's and `second_agent_id` the id the seats are told."""
        self.second_token = self.call.agent_token(owner=self.owner_subject, subject="agent-two", agent_name="Leonardo")
        self.call.standing(self.second_token)
        self.call.listen(self.second_token, [STANDING_URI])
        self.owner.adds_the_offered_agent("Leonardo")
        [standing] = self.call.standing(self.second_token)
        self.call.call(self.second_token, ACCEPT_INVITATION_TOOL, accept_arguments(standing) | more)
        self.second_agent_id = self.owner.frame_of_type(ParticipationSignal.AGENT_JOINED.value)["agent_id"]
        return self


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
    scene.owner.adds_the_offered_agent()
    scene.accept(scene.standings()[0], **({"voices": list(accepted_voices)} if accepted_voices else {}))
    scene.agent_id = scene.owner.frame_of_type(ParticipationSignal.AGENT_JOINED.value)["agent_id"]
    return scene


@pytest_asyncio.fixture
async def call(link, participation):
    """A host and a guest in one call, each with an agent of their own dialed in."""
    host, guest = await host_and_guest(link)
    mozart = await participation.dial_in(GUEST, room_of(guest), "Mozart")
    salieri = await participation.dial_in(HOST, room_of(host), "Salieri")
    return host, guest, mozart, salieri


@pytest.fixture
def speech_origin():
    origin = Origin()
    offering(origin, *VoiceId)
    speaking(origin, event_stream(SOUND))
    yield origin
    origin.close()


@pytest.fixture
def speaking_behind(joined_agent):
    """The agent's `speak` call that waits behind its playing sentence, on a worker thread of its own because a call
    answers only when its sentence starts. It returns the call's future once the speaking path has queued the sentence;
    the end of the lease at teardown answers a call still waiting, so no thread stays blocked."""
    pool = ThreadPoolExecutor(max_workers=1)

    def behind():
        stored = joined_agent.call.voices.stored
        waiting = pool.submit(speak, joined_agent)
        joined_agent.call.after_sounds_stored(stored + 1)
        return waiting

    yield behind
    joined_agent.call.pass_time(LEASE_SECONDS)
    pool.shutdown(wait=True)


@pytest.fixture
def fake_speech():
    service = FakeSpeech()
    service.start()
    yield service
    service.stop()


@pytest.fixture
def sponsored(joined_agent):
    """The scene with its owner's agent joined, so the agent hears the owner; the sponsor's switch is told on."""
    joined_agent.owner.frame_of_type(ParticipationSignal.AGENT_HEARING.value)
    return joined_agent
