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
from tests.e2e.support.people import playwright_cookies
from tests.e2e.support.server import loopback_sign_in, running_hopin
from tests.game.support.fake_agent_backend import FakeAgentBackend  # game
from tests.support.served_certificate import ServedCertificate
from tests.support.signed_in import signed_in_member

HOST = "hopin.drive.localhost"
PEOPLE = ("ada", "ben", "cleo", "dora", "emil", "fina")
ACCOUNT_OF = {"ada": "member", "ben": "second-member", "cleo": "third-member", "dora": "outsider"}
SUBJECTS = {name: ACCOUNTS[account][0] for name, account in ACCOUNT_OF.items()}


def serve(directory: Path, issuer: str) -> None:
    sign_in_directory = directory / "hopin-sign-in"
    sign_in_directory.mkdir(exist_ok=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    voices = VoiceStore()
    with running_hopin(
        loopback_sign_in(sign_in_directory, HOST, issuer),
        directory,
        GameFeature(FakeAgentBackend(), voices),  # game
        participation=True,
        voices=voices,
        certificate=ServedCertificate.in_directory(directory),
        more_call_features=(StageFeature(StageSettings().apps),),
    ) as server:
        cookies = {}
        for name in PEOPLE:
            account = server.stores.accounts.create_for_subject(
                SUBJECTS.get(name, f"subject-{name}"), name, role=AppRole.USER, kind=AccountKind.PERSON
            )
            member = signed_in_member(server.stores, server.config, account=account)
            cookies[name] = playwright_cookies(member.session.session_id, server.config, HOST)
        (directory / "hopin-people.json").write_text(json.dumps({"baseUrl": server.base_url, "people": cookies}))
        signal.pause()


if __name__ == "__main__":
    serve(Path(sys.argv[1]), sys.argv[2])
