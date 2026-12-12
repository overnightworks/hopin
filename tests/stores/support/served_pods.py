import itertools
from contextlib import ExitStack
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient
from redis import Redis

from hopin.app import create_app
from hopin.auth.sign_in import build_sign_in_configs
from hopin.config.constants import HEALTH_PATH
from hopin.config.settings import ServerSettings
from hopin.main import main
from hopin.stores.redis import connect_shared_stores
from tests.stores.support.call_client import Browser
from tests.stores.support.pod_pair import serving_pod_pair, starting_pod
from tests.stores.support.service_gate import ServiceGate
from tests.support.in_thread_stores import in_thread_stores
from tests.support.issuer import build_issuer, issuer_calls, issuer_calls_at
from tests.support.page_build import fixture_page_build
from tests.support.people_export import ask, erase, people_token, read_archive
from tests.support.sign_in_settings import TEST_PEOPLE_REALM, TEST_PUBLIC_ORIGIN, TEST_REALM

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from webauth.config import WebAuthConfig
    from webauth_testing import FakeIssuer

    from tests.stores.support.pod_pair import Pod
    from tests.stores.support.postgres_identity import PostgresStores
    from tests.stores.support.scratch_database import ScratchDatabase
    from tests.support.sign_in_settings import SignInSettings
    from tests.support.signed_in import SignedInMember


@dataclass(frozen=True)
class PeopleApp:
    """The people routes in front of the stores the pods share: an app in this process over the same Redis and
    Postgres, which admits the people token the test's issuer signs, because the pods of `pods` trust an issuer at a
    `.invalid` address and verify no token of it; `people_pod` is the one that does.
    Every call carries an admin's token of the people client."""

    client: TestClient
    issuer: FakeIssuer

    def export(self, subject: str) -> dict:
        answer = ask(self.client, subject, people_token(self.issuer))
        assert answer.status_code == 200
        return read_archive(answer.content)[1]

    def erase(self, subject: str, *, dry_run: bool = False) -> dict:
        answer = erase(self.client, subject, people_token(self.issuer), dry_run=dry_run)
        assert answer.status_code == 200
        return answer.json()


@pytest.fixture
def people_app(
    sign_in_settings: Callable[..., SignInSettings],
    migrated_database: ScratchDatabase,
    redis_url: str,
    postgres_stores: PostgresStores,
) -> Iterator[PeopleApp]:
    sign_in = sign_in_settings(redis_url=redis_url, **migrated_database.settings)
    issuer = build_issuer(sign_in)
    app = create_app(
        sign_in.settings,
        TEST_PEOPLE_REALM,
        page_build=fixture_page_build(),
        shared_stores=connect_shared_stores(redis_url),
        issuer_calls=issuer_calls(issuer),
        identity=postgres_stores,
    )
    with TestClient(app, base_url=TEST_PUBLIC_ORIGIN, follow_redirects=False) as client:
        yield PeopleApp(client, issuer)


@pytest.fixture
def people_pod(
    people_app: PeopleApp, pod_environment: dict[str, str], redis_gate: ServiceGate, tmp_path: Path
) -> Iterator[Pod]:
    """One `hopin serve` of the realm with a people client, which verifies tokens against the key set of
    `people_app`'s issuer, so `people_app.issuer` signs tokens it admits."""
    key_set_file = tmp_path / "key-set.json"
    key_set_file.write_bytes(people_app.issuer.fetch_key_set(""))
    environment = {
        **pod_environment,
        "REALM_PEOPLE_CLIENT_ID": str(TEST_PEOPLE_REALM.people_client_id),
        "HOPIN_TEST_KEY_SET_FILE": str(key_set_file),
    }
    with starting_pod(environment, redis_gate.url, tmp_path, name="people") as started:
        started.wait_until_serving(HEALTH_PATH)
        yield started


@pytest.fixture
def redis_gate(redis_url: str) -> Iterator[ServiceGate]:
    gate = ServiceGate(redis_url)
    yield gate
    gate.close()


@pytest.fixture
def served_environment(
    sign_in_settings: Callable[..., SignInSettings],
    empty_database: ScratchDatabase,
    redis_url: str,
    monkeypatch: pytest.MonkeyPatch,
    game_environment: None,
    logging_restored: None,
) -> dict[str, str]:
    """The environment `hopin` reads, in this process, over the real Redis and the empty database."""
    environment = sign_in_settings(redis_url=redis_url, **empty_database.settings).environment
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    return environment


@pytest.fixture
def migrated_database(empty_database: ScratchDatabase, served_environment: dict[str, str]) -> ScratchDatabase:
    """The database after `hopin migrate`."""
    main(["migrate"])
    return empty_database


@pytest.fixture
def pod_environment(
    sign_in_settings: Callable[..., SignInSettings], migrated_database: ScratchDatabase
) -> dict[str, str]:
    """The environment every pod of a test is started with: the secrets are written once, so a pod started later
    accepts the sessions of the pods before it."""
    return sign_in_settings(**migrated_database.settings).environment


@pytest.fixture
def pods(pod_environment: dict[str, str], redis_gate: ServiceGate, tmp_path: Path) -> Iterator[tuple[Pod, Pod]]:
    with serving_pod_pair(pod_environment, redis_gate.url, tmp_path, HEALTH_PATH) as pair:
        yield pair


@pytest.fixture
def another_pod(
    pod_environment: dict[str, str], redis_gate: ServiceGate, tmp_path: Path
) -> Iterator[Callable[[], Pod]]:
    """Starts one more `hopin serve` beside whatever runs, reaching Redis through the gate, and returns it once it
    answers `/health`; every pod it started is stopped at the end."""
    with ExitStack() as started:

        def start() -> Pod:
            pod = started.enter_context(
                starting_pod(pod_environment, redis_gate.url, tmp_path, name=f"later-{next(count)}")
            )
            pod.wait_until_serving(HEALTH_PATH)
            return pod

        count = itertools.count(1)
        yield start


@pytest.fixture
def pod(another_pod: Callable[[], Pod]) -> Pod:
    """One `hopin serve` that answers `/health`."""
    return another_pod()


@pytest.fixture
def redis(redis_url: str) -> Iterator[Redis]:
    """A client of the Redis the pods share, which reaches it directly and not through the gate."""
    with Redis.from_url(redis_url) as client:
        yield client


@pytest.fixture
def pages() -> Iterator[list[Browser]]:
    opened: list[Browser] = []
    yield opened
    for page in opened:
        for socket in page.sockets:
            socket.close()


@pytest.fixture
def page_on(pages: list[Browser]) -> Callable[[Pod, SignedInMember], Browser]:
    """A member's page that reaches the pod; its sockets are closed at the end."""

    def open_page(pod: Pod, member: SignedInMember) -> Browser:
        page = Browser(pod, member)
        pages.append(page)
        return page

    return open_page


@pytest.fixture
def web_auth_config() -> WebAuthConfig:
    settings = ServerSettings()
    return build_sign_in_configs(
        settings, TEST_REALM, (), in_thread_stores().rate_limits, issuer_calls_at(settings)
    ).web_auth
