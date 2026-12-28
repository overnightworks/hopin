import socket
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
import uvicorn
from webauth.config import installed_web_auth_config

from hopin.agent import hearing_route
from hopin.agent.mcp import ParticipationFeature
from hopin.app import create_app
from hopin.main import BUILD_DIRECTORY, uvicorn_config, uvicorn_options
from hopin.participation.figure_transport import get_figure_over_https
from hopin.participation.voice import VoiceStore
from hopin.signaling import handler as signaling_handler
from hopin.web.turn_relay import TURN_OVER_HTTPS
from tests.support.in_thread_stores import in_thread_stores
from tests.support.issuer import build_issuer, issuer_calls
from tests.support.served_certificate import ServedCertificate
from tests.support.sign_in_settings import TEST_ISSUER, TEST_REALM, build_sign_in_settings
from tests.support.speech_origin import UNREACHABLE_HEARING
from tests.support.stores import InThreadIdentity, single_process_stores

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from fastapi import FastAPI
    from webauth.config import WebAuthConfig
    from webauth.testing import FakeIssuer

    from hopin.agent.speech_settings import SpeechService
    from hopin.agent.video_settings import VideoService
    from hopin.app import CallFeatureBuilder
    from hopin.config.settings import ServerSettings
    from hopin.participation.figures import FigureSource, FigureTransport
    from hopin.stores.shared import SharedStores
    from hopin.web.turn_relay import TurnCredentialsPost
    from tests.support.sign_in_settings import SignInSettings

LOOPBACK_HOST = "127.0.0.1"

READINESS_POLL_INTERVAL_SECONDS = 0.1
READINESS_DEADLINE_SECONDS = 20
SERVER_STOP_TIMEOUT_SECONDS = 10
# A browser test cannot wait a whole recheck interval for the tick that ends an ended session.
RECHECK_INTERVAL_IN_TESTS_SECONDS = 1


@contextmanager
def quick_session_rechecks() -> Iterator[None]:
    """Make the signaling handler's and the hearing route's session recheck due after one second while the block runs.
    Each reads `SESSION_RECHECK_SECONDS` from its own module, so no other 60-second timer changes."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(signaling_handler, "SESSION_RECHECK_SECONDS", RECHECK_INTERVAL_IN_TESTS_SECONDS)
        patch.setattr(hearing_route, "SESSION_RECHECK_SECONDS", RECHECK_INTERVAL_IN_TESTS_SECONDS)
        yield


def bound_loopback_socket() -> socket.socket:
    """A socket bound to a free loopback port, for `serving` to hand to its server: the port stays taken from its
    choice to the server's stop, so no other process can bind it in between."""
    listener = socket.socket()
    listener.bind((LOOPBACK_HOST, 0))
    return listener


def port_of(listener: socket.socket) -> int:
    return int(listener.getsockname()[1])


@contextmanager
def serving(server: uvicorn.Server, listener: socket.socket) -> Iterator[None]:
    """Run `server` on `listener` until the block ends; the listener is closed afterwards."""
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + READINESS_DEADLINE_SECONDS
    try:
        while not server.started:
            if not thread.is_alive():
                pytest.fail("HopIn exited before it started")
            if time.monotonic() > deadline:
                pytest.fail(f"HopIn did not start within {READINESS_DEADLINE_SECONDS} seconds")
            time.sleep(READINESS_POLL_INTERVAL_SECONDS)
        yield
    finally:
        server.should_exit = True
        thread.join(timeout=SERVER_STOP_TIMEOUT_SECONDS)
        listener.close()
        assert not thread.is_alive(), f"HopIn did not stop within {SERVER_STOP_TIMEOUT_SECONDS} seconds"


@dataclass(frozen=True)
class RunningServer:
    base_url: str
    config: WebAuthConfig
    stores: InThreadIdentity
    issuer: FakeIssuer


@dataclass(frozen=True)
class LoopbackSignIn:
    """The sign-in of a HopIn on a free loopback port, held by `listener`, its issuer a fake."""

    listener: socket.socket
    host: str
    sign_in: SignInSettings
    stores: InThreadIdentity
    issuer: FakeIssuer
    shared_stores: SharedStores

    @property
    def port(self) -> int:
        return port_of(self.listener)


def loopback_sign_in(
    directory: Path,
    public_host: str = LOOPBACK_HOST,
    oidc_issuer: str = TEST_ISSUER,
    **settings: str | int | Path | None,
) -> LoopbackSignIn:
    """The sign-in of a HopIn that listens on a free loopback port and is reached as `public_host`, which must
    resolve to the loopback address; its realm is the issuer at `oidc_issuer`, and `settings` are further server
    settings."""
    listener = bound_loopback_socket()
    port = port_of(listener)
    sign_in = build_sign_in_settings(
        directory,
        host=LOOPBACK_HOST,
        port=port,
        public_origin=f"https://{public_host}:{port}",
        trusted_proxies=LOOPBACK_HOST,
        oidc_issuer=oidc_issuer,
        **settings,
    )
    return LoopbackSignIn(
        listener, public_host, sign_in, single_process_stores(), build_issuer(sign_in), in_thread_stores()
    )


def participation_feature(
    loopback: LoopbackSignIn,
    figure_sources: tuple[FigureSource, ...],
    figure_transport: FigureTransport,
    speech: SpeechService,
    hears: bool,
    speaks: bool,
    voices: VoiceStore | None,
    video: VideoService | None,
) -> ParticipationFeature:
    """The participation feature of a HopIn on `loopback`, hearing through `speech` only when `hears` and speaking
    through it only when `speaks`."""
    return ParticipationFeature(
        loopback.sign_in.settings.public_origin,
        figure_sources,
        figure_transport,
        hearing=speech if hears else None,
        speaking=speech if speaks else None,
        video=video,
        voices=voices or VoiceStore(),
        redis=loopback.shared_stores.async_redis,
        realm=TEST_REALM,
    )


def tls_server(app: FastAPI, settings: ServerSettings, certificate: ServedCertificate) -> uvicorn.Server:
    return uvicorn.Server(
        uvicorn_config(
            app,
            uvicorn_options(settings),
            ssl_keyfile=str(certificate.key_file),
            ssl_certfile=str(certificate.certificate_file),
        )
    )


@contextmanager
def served_hopin(app: FastAPI, loopback: LoopbackSignIn, certificate: ServedCertificate) -> Iterator[RunningServer]:
    """Serve the app built on `loopback` over https, under `certificate`, until the block ends."""
    with (
        quick_session_rechecks(),
        serving(tls_server(app, loopback.sign_in.settings, certificate), loopback.listener),
    ):
        yield RunningServer(
            f"https://{loopback.host}:{loopback.port}", installed_web_auth_config(app), loopback.stores, loopback.issuer
        )


@contextmanager
def running_hopin(
    loopback: LoopbackSignIn,
    tls_directory: Path,
    call_feature: CallFeatureBuilder | None = None,
    page_build_directory: Path = BUILD_DIRECTORY,
    *,
    participation: bool = False,
    hears: bool = False,
    speaks: bool = False,
    speech: SpeechService = UNREACHABLE_HEARING,
    certificate: ServedCertificate | None = None,
    more_call_features: Sequence[CallFeatureBuilder] = (),
    figure_sources: tuple[FigureSource, ...] = (),
    figure_transport: FigureTransport = get_figure_over_https,
    voices: VoiceStore | None = None,
    video: VideoService | None = None,
    turn_transport: TurnCredentialsPost = TURN_OVER_HTTPS,
) -> Iterator[RunningServer]:
    """Serve HopIn over https on `loopback`, with the call's feature and participation only when asked for, and with
    the setting that lets agents hear on when `hears` and the one that lets them speak when `speaks`, through `speech`;
    `figure_sources` are where participation may fetch an agent's figure from, through `figure_transport`, and
    `more_call_features` wires further features beside `call_feature`, and `voices` is the store the game's voices
    and participation's route share; `video` is the service agents' video sessions open on, and `turn_transport` the
    TURN provider's side where the settings switch TURN on.

    The page comes from `page_build_directory`, so a test can serve a copy it changes, and over
    `certificate` when one is given.
    """
    app = create_app(
        loopback.sign_in.settings,
        TEST_REALM,
        page_build=page_build_directory,
        shared_stores=loopback.shared_stores,
        identity=loopback.stores,
        issuer_calls=issuer_calls(loopback.issuer),
        turn_transport=turn_transport,
        call_features=(
            *(() if call_feature is None else (call_feature,)),
            *more_call_features,
            *(
                (
                    participation_feature(
                        loopback, figure_sources, figure_transport, speech, hears, speaks, voices, video
                    ),
                )
                if participation
                else ()
            ),
        ),
    )
    with served_hopin(app, loopback, certificate or ServedCertificate.write(tls_directory, (LOOPBACK_HOST,))) as server:
        yield server
