import secrets
from contextlib import contextmanager
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest
from speech_client.wire import VoiceId

from hopin.agent.speech_settings import SpeechService
from hopin.agent.video_settings import VideoService
from hopin.participation.settings import ParticipationSettings
from tests.e2e.support.dialed_agent import (
    AGENT_NAME,
    OWNER_SUBJECT,
    SECOND_AGENT_NAME,
    SECOND_OWNER_SUBJECT,
    OwnAccountAgent,
    OwnAgent,
)
from tests.e2e.support.participation_scene import Scene
from tests.e2e.support.server import RunningServer, loopback_sign_in, running_hopin
from tests.e2e.support.speaker import Speaker, speaking_hopin
from tests.participation.support.figures import SOURCE_PREFIX, FigureOrigin
from tests.participation.support.video_scene import ESTABLISHED, VIDEO_SCOPE
from tests.support.callers import callers_of
from tests.support.fake_turn import FakeTransport, turn_on
from tests.support.fake_video import FakeVideo
from tests.support.issuer import grant_groups
from tests.support.speech_origin import AUDIENCE_SCOPE, UNREACHABLE_HEARING, running_speech_service

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from playwright.sync_api import Page
    from speech_client.testing import FakeSpeechService


@pytest.fixture(scope="session")
def participation_server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[RunningServer]:
    """HopIn with participation wired into its calls."""
    loopback = loopback_sign_in(tmp_path_factory.mktemp("participation-sign-in"))
    with running_hopin(
        loopback,
        tmp_path_factory.mktemp("participation-tls"),
        participation=True,
    ) as server:
        yield server


# The speech service of the server that hears, which records each hop's session and says what a test scripts.
fake_speech = pytest.fixture(running_speech_service, scope="session", name="fake_speech")


@pytest.fixture(scope="session")
def speaking_server(
    tmp_path_factory: pytest.TempPathFactory, fake_speech: FakeSpeechService
) -> Iterator[RunningServer]:
    """A server with the setting that lets agents hear on, whose speech service is `fake_speech`."""
    loopback = loopback_sign_in(tmp_path_factory.mktemp("speaking-sign-in"))
    with running_hopin(
        loopback,
        tmp_path_factory.mktemp("speaking-tls"),
        participation=True,
        hears=True,
        speech=replace(UNREACHABLE_HEARING, origin=fake_speech.origin),
    ) as server:
        yield server


@pytest.fixture
def open_person(request: pytest.FixtureRequest, open_person: Callable[..., Page]) -> Callable[..., Page]:
    """The suite's `open_person`; in a test marked `page_clock` its pages run on the page clock from their first load,
    which `settle` moves."""
    if request.node.get_closest_marker("page_clock") is None:
        return open_person

    def open_clocked(**options: Any) -> Page:
        page = open_person(**options)
        page.clock.install()
        return page

    return open_clocked


@pytest.fixture
def e2e_server(request: pytest.FixtureRequest) -> RunningServer:
    """The server a test runs against, started only when a test asks for it: the `speaking_server` for a test marked
    `speaking`, else the `participation_server`."""
    speaks = request.node.get_closest_marker("speaking") is not None
    return request.getfixturevalue("speaking_server" if speaks else "participation_server")


@pytest.fixture
def own_account_agent(e2e_server: RunningServer) -> Iterator[OwnAccountAgent]:
    """The scripted agent of `OWNER_SUBJECT`, named apart from the agents earlier tests left registered."""
    agent = OwnAccountAgent(e2e_server, OWNER_SUBJECT, f"{AGENT_NAME}-{secrets.token_hex(3)}")
    yield agent
    agent.close()


@pytest.fixture
def second_own_account_agent(e2e_server: RunningServer) -> Iterator[OwnAccountAgent]:
    """Another scripted agent of `OWNER_SUBJECT`, so the owner has two to bring into one call."""
    agent = OwnAccountAgent(e2e_server, OWNER_SUBJECT, f"{SECOND_AGENT_NAME}-{secrets.token_hex(3)}")
    yield agent
    agent.close()


@pytest.fixture
def second_owners_agent(e2e_server: RunningServer) -> Iterator[OwnAccountAgent]:
    """A scripted agent of a second owner, `SECOND_OWNER_SUBJECT`."""
    agent = OwnAccountAgent(e2e_server, SECOND_OWNER_SUBJECT, f"{SECOND_AGENT_NAME}-{secrets.token_hex(3)}")
    yield agent
    agent.close()


@pytest.fixture
def grant_callers(e2e_server: RunningServer) -> Callable[[str], None]:
    """Make the issuer hold the callers group of the owner, `OWNER_SUBJECT` unless one is named, for the subject."""

    def grant(subject: str, owner: str = OWNER_SUBJECT) -> None:
        grant_groups(e2e_server.issuer, subject, tuple(callers_of(owner)))

    return grant


@pytest.fixture
def own_agent_of(e2e_server: RunningServer) -> Iterator[Callable[[str], OwnAgent]]:
    """A person's own scripted agent by the person's account id; each ends with the test."""
    agents: list[OwnAgent] = []

    def make(account_id: str) -> OwnAgent:
        agents.append(OwnAgent(e2e_server, account_id))
        return agents[-1]

    yield make
    for agent in agents:
        agent.close()


# The speech service of a module's server whose agents speak, which offers every voice.
speech_service = pytest.fixture(running_speech_service, scope="module", name="speech_service")


@pytest.fixture(scope="module")
def voicing_server(
    tmp_path_factory: pytest.TempPathFactory, speech_service: FakeSpeechService
) -> Iterator[RunningServer]:
    """HopIn whose agents speak through `speech_service`."""
    with speaking_hopin(tmp_path_factory, "voice", speech_service.origin) as server:
        yield server


@contextmanager
def figure_hopin(
    tmp_path_factory: pytest.TempPathFactory,
    name: str,
    figure_origin: FigureOrigin,
    speech_service: FakeSpeechService,
    *,
    sign_in_settings: dict[str, str | Path] | None = None,
    **server_options: Any,
) -> Iterator[RunningServer]:
    """HopIn with participation that allows figures from the test source, fetched through `figure_origin`, and lets
    agents speak through `speech_service`; its directories are made under `name`, and `sign_in_settings` and
    `server_options` are what one such server has beyond that."""
    loopback = loopback_sign_in(tmp_path_factory.mktemp(f"{name}-sign-in"), **(sign_in_settings or {}))
    with running_hopin(
        loopback,
        tmp_path_factory.mktemp(f"{name}-tls"),
        participation=True,
        speaks=True,
        speech=SpeechService(speech_service.origin, VoiceId.THORSTEN, AUDIENCE_SCOPE),
        figure_sources=ParticipationSettings(figure_sources=[SOURCE_PREFIX]).figure_sources,
        figure_transport=figure_origin,
        **server_options,
    ) as server:
        yield server


@pytest.fixture(scope="module")
def figure_server(
    tmp_path_factory: pytest.TempPathFactory, figure_origin: FigureOrigin, speech_service: FakeSpeechService
) -> Iterator[RunningServer]:
    """The `figure_hopin` of the tests whose agents show a figure."""
    with figure_hopin(tmp_path_factory, "figure", figure_origin, speech_service) as server:
        yield server


@pytest.fixture(scope="module")
def face_service() -> Iterator[FakeVideo]:
    """The video service of the server whose agents show a video face, with the look `ESTABLISHED` ready."""
    service = FakeVideo({ESTABLISHED: True})
    service.says_started = True
    service.start()
    yield service
    service.stop()


@pytest.fixture(scope="module")
def video_server(
    tmp_path_factory: pytest.TempPathFactory,
    figure_origin: FigureOrigin,
    speech_service: FakeSpeechService,
    face_service: FakeVideo,
) -> Iterator[RunningServer]:
    """A `figure_hopin` with video on and hearing: its agents' video sessions open on `face_service`, with TURN switched
    on, and a person's voice holds them."""
    with figure_hopin(
        tmp_path_factory,
        "video",
        figure_origin,
        speech_service,
        sign_in_settings=turn_on(tmp_path_factory.mktemp("video-turn")),
        video=VideoService(face_service.origin, VIDEO_SCOPE),
        turn_transport=FakeTransport(),
        hears=True,
    ) as server:
        yield server


@pytest.fixture
def speaker(
    scene_of: Callable[[dict[str, Any]], Scene], speech_service: FakeSpeechService, form_factor: dict[str, Any]
) -> Speaker:
    return Speaker(scene_of(form_factor), speech_service)


@pytest.fixture
def scene_of(
    open_person: Callable[..., Page],
    member_of: Callable[[Page], Any],
    e2e_server: RunningServer,
    page_errors: list[str],
    grant_callers: Callable[[str], None],
    own_account_agent: OwnAccountAgent,
) -> Callable[..., Scene]:
    def build(
        form_factor: dict[str, Any],
        *,
        owner_adds: bool = False,
        before_owner_joins: Callable[[Page], None] | None = None,
    ) -> Scene:
        return Scene(
            open_person,
            member_of,
            e2e_server,
            page_errors,
            form_factor,
            grant_callers,
            own_account_agent,
            owner_adds=owner_adds,
            before_owner_joins=before_owner_joins,
        )

    return build
