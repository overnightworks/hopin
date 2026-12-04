"""HopIn of the joint drive on hopin.drive.localhost, with signed-in people seeded: it writes their cookies and its URL
to the scratch directory, then serves until it is stopped.

    HOPIN_STAGE_APPS=<registry> python -m tests.e2e.support.drive_hopin <scratch directory> <issuer URL>

Ada, Ben, Cleo and Dora are the drive issuer's member, second member, third member and outsider, under their
subjects and its issuer URL, so Skat and HopIn key them alike.
"""

import json
import signal
import sys
from pathlib import Path

from webauth.admission import AppRole
from webauth.ports import AccountKind

from hopin.agent.feature import GameFeature  # game
from hopin.participation.voice import VoiceStore
from hopin.stage.feature import StageFeature
from hopin.stage.settings import StageSettings
from tests.e2e.support.drive_issuer import ACCOUNTS
from tests.e2e.support.people import playwright_cookie
from tests.e2e.support.server import (
    LOOPBACK_HOST,
    LoopbackSignIn,
    bound_loopback_socket,
    port_of,
    running_hopin,
)
from tests.game.support.fake_agent_backend import FakeAgentBackend  # game
from tests.support.in_thread_stores import in_thread_stores
from tests.support.issuer import build_issuer
from tests.support.sign_in_settings import build_sign_in_settings
from tests.support.signed_in import seed_member
from tests.support.stores import single_process_stores

HOST = "hopin.drive.localhost"
PEOPLE = ("ada", "ben", "cleo", "dora", "emil", "fina")
ACCOUNT_OF = {"ada": "member", "ben": "second-member", "cleo": "third-member", "dora": "outsider"}
SUBJECTS = {name: ACCOUNTS[account][0] for name, account in ACCOUNT_OF.items()}


def drive_sign_in(directory: Path, issuer: str) -> LoopbackSignIn:
    """The sign-in of the joint drive's HopIn: reached as `HOST`, its realm the drive issuer at `issuer`."""
    listener = bound_loopback_socket()
    port = port_of(listener)
    sign_in = build_sign_in_settings(
        directory,
        host=LOOPBACK_HOST,
        port=port,
        public_origin=f"https://{HOST}:{port}",
        trusted_proxies=LOOPBACK_HOST,
        oidc_issuer=issuer,
    )
    return LoopbackSignIn(listener, HOST, sign_in, single_process_stores(), build_issuer(sign_in), in_thread_stores())


def serve(directory: Path, issuer: str) -> None:
    sign_in_directory = directory / "hopin-sign-in"
    sign_in_directory.mkdir(exist_ok=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    voices = VoiceStore()
    with running_hopin(
        drive_sign_in(sign_in_directory, issuer),
        directory,
        GameFeature(FakeAgentBackend(), voices),  # game
        participation=True,
        voices=voices,
        certificate=(directory / "drive-key.pem", directory / "drive-ca.pem"),
        more_call_features=(StageFeature(StageSettings().apps),),
    ) as server:
        cookies = {}
        for name in PEOPLE:
            account = server.stores.accounts.create_for_subject(
                SUBJECTS.get(name, f"subject-{name}"), name, role=AppRole.USER, kind=AccountKind.PERSON
            )
            member = seed_member(server.stores, server.config, account=account)
            cookies[name] = [playwright_cookie(header, server.config, HOST) for header in member.set_cookie_headers]
        (directory / "hopin-people.json").write_text(json.dumps({"baseUrl": server.base_url, "people": cookies}))
        signal.pause()


if __name__ == "__main__":
    serve(Path(sys.argv[1]), sys.argv[2])
