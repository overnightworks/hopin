"""Asking HopIn for a person's export or erasure the way platform's people command does: with the access token of the
people client from an admin, and reading what it answers."""

import io
import json
import time
import zipfile

from tests.support.issuer import agent_access_token
from tests.support.sign_in_settings import TEST_PEOPLE_REALM, TEST_REALM

ADMIN_GROUPS = (str(TEST_REALM.admin_group),)


def people_token(
    issuer,
    *,
    subject="olga",
    authorized_party=TEST_PEOPLE_REALM.people_client_id,
    groups=ADMIN_GROUPS,
    audience=TEST_REALM.client_id,
):
    """An access token of `authorized_party` for the person `subject`, minted by the app's issuer; by default the
    people client's, from a member of the admin group."""
    return agent_access_token(
        issuer,
        subject,
        audience=audience,
        authorized_party=authorized_party,
        scope="openid",
        groups=groups,
        issued_at=int(time.time()),
    )


def bearer(token):
    return {"authorization": f"Bearer {token}"}


def export_path(subject):
    return f"/api/admin/people/{subject}/export"


def person_path(subject):
    return f"/api/admin/people/{subject}"


def withheld_counts(export):
    return {entry["kind"]: entry["count"] for entry in export["withheld"]}


def read_archive(content):
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return archive.namelist(), json.loads(archive.read("export.json"))


def counted(holdings):
    """What an erasure counted of the features: their kinds and what the others keep, as words and numbers."""
    features = holdings.features
    return (
        {kind.kind: kind.count for kind in features.kinds},
        {(other.kind, other.action.value): other.count for other in features.affects_others},
    )


def ask(client, subject, token=None, *, method="GET", headers=None):
    return client.request(
        method, export_path(subject), headers={**({} if token is None else bearer(token)), **(headers or {})}
    )


def exported(client, subject, token):
    """The export part of the archive HopIn answers for `subject`, which the answer must be a success for."""
    answer = ask(client, subject, token)
    assert answer.status_code == 200
    return read_archive(answer.content)[1]


def erase(client, subject, token=None, *, dry_run=False, headers=None):
    return client.delete(
        person_path(subject),
        params={"dry_run": "true"} if dry_run else None,
        headers={**({} if token is None else bearer(token)), **(headers or {})},
    )
