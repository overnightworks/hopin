from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from hopin.config.constants import ACCOUNT_PATH, HEALTH_PATH
from hopin.config.web_policy import LOGOUT_PATH
from tests.stores.support.pod_pair import starting_pod
from tests.support.people_export import bearer, export_path, people_token, read_archive
from tests.support.sign_in_settings import TEST_PUBLIC_ORIGIN
from tests.support.signed_in import signed_in_member

if TYPE_CHECKING:
    from pathlib import Path

    from webauth.config import WebAuthConfig

    from tests.stores.support.postgres_identity import PostgresStores
    from tests.support.signed_in import SignedInMember

pytestmark = [pytest.mark.shared_stores, pytest.mark.integration]

SAME_ORIGIN_POST = {"sec-fetch-site": "same-origin", "origin": TEST_PUBLIC_ORIGIN}


@pytest.fixture
def member(pods, postgres_stores: PostgresStores, web_auth_config: WebAuthConfig) -> SignedInMember:
    """A person whose session is written to the database, which no process has seen."""
    return signed_in_member(postgres_stores, web_auth_config)


@pytest.fixture
def signed_in_cookie(member: SignedInMember) -> dict[str, str]:
    return {"cookie": member.session.cookie_header}


class TestIdentityInTwoProcesses:
    def test_both_processes_admit_a_session_neither_wrote(self, pods, signed_in_cookie):
        statuses = [pod.status(ACCOUNT_PATH, headers=signed_in_cookie) for pod in pods]

        assert statuses == [HTTPStatus.OK, HTTPStatus.OK]

    def test_a_process_started_after_the_sign_in_admits_the_session(
        self, pods, signed_in_cookie, served_environment, redis_url, tmp_path: Path
    ):
        with starting_pod(served_environment, redis_url, tmp_path) as restarted:
            restarted.wait_until_serving(HEALTH_PATH)

            assert restarted.status(ACCOUNT_PATH, headers=signed_in_cookie) == HTTPStatus.OK

    def test_a_logout_through_one_process_is_refused_by_the_other_and_by_one_started_after_it(
        self, pods, signed_in_cookie, served_environment, redis_url, tmp_path: Path
    ):
        first, second = pods
        assert second.status(ACCOUNT_PATH, headers=signed_in_cookie) == HTTPStatus.OK

        assert (
            first.status(LOGOUT_PATH, method="POST", headers={**signed_in_cookie, **SAME_ORIGIN_POST}) == HTTPStatus.OK
        )

        with starting_pod(served_environment, redis_url, tmp_path) as restarted:
            restarted.wait_until_serving(HEALTH_PATH)
            assert [pod.status(ACCOUNT_PATH, headers=signed_in_cookie) for pod in (second, restarted)] == [
                HTTPStatus.UNAUTHORIZED
            ] * 2


class TestErasureInTwoProcesses:
    def test_an_erasure_through_the_people_routes_is_refused_by_both_pods_and_deletes_the_account(
        self, pods, member, signed_in_cookie, people_app, postgres_stores: PostgresStores
    ):
        first, second = pods
        assert second.status(ACCOUNT_PATH, headers=signed_in_cookie) == HTTPStatus.OK
        subject = member.account.id

        counted = people_app.erase(subject, dry_run=True)
        erased = people_app.erase(subject)

        assert [(kind["kind"], kind["count"]) for kind in erased["kinds"]] == [
            ("session", 1),
            ("account", 1),
            ("seat", 0),
        ]
        assert erased == {**counted, "dry_run": False}
        for pod in (first, second):
            assert pod.status(ACCOUNT_PATH, headers={**signed_in_cookie, "accept": "application/json"}) == (
                HTTPStatus.UNAUTHORIZED
            )
        assert postgres_stores.account_of(subject) is None
        assert people_app.export(subject)["data"] == {}
        assert [kind["count"] for kind in people_app.erase(subject, dry_run=True)["kinds"]] == [0, 0, 0]

    def test_an_unknown_subject_exports_nothing_counts_zeros_and_creates_no_account(
        self, people_app, postgres_stores: PostgresStores
    ):
        exported = people_app.export("ghost")
        counted = people_app.erase("ghost", dry_run=True)
        erased = people_app.erase("ghost")

        assert (exported["data"], exported["withheld"]) == ({}, [])
        assert [[kind["count"] for kind in answer["kinds"]] for answer in (counted, erased)] == [[0, 0, 0]] * 2
        assert postgres_stores.account_of("ghost") is None

    def test_a_served_process_exports_a_person_to_the_people_client_it_admits(self, people_pod, people_app):
        answer, content = people_pod.answer(export_path("ghost"), headers=bearer(people_token(people_app.issuer)))

        assert answer == HTTPStatus.OK
        assert read_archive(content)[1]["data"] == {}
