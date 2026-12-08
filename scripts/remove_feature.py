"""Remove one optional feature from a throwaway copy of this checkout.

CI runs it on a copy and then proves the call still works: the `Removal drill` job, a mandatory job of the quality
gate, is green only when both legs of `Removal drill leg` are, and each leg runs one deletion (the game's, the
stage's) on a copy, builds the frontend there and proves the call's unit tests and a call end to end still pass.
Removing the AI game is this deletion, plus the doc paragraphs. Participation and its MCP connector (`agent/mcp.py`,
`agent/tools.py`) stay, and with them the agent runtime's client without its `backend` extra, and the speech settings
(`agent/speech_settings.py`) with the speech client they name. Removing the stage is its server package, its browser
module, its tests and the lines marked `# stage`.
It refuses to touch the checkout it lives in, and fails when anything it expects to delete is
missing, so the drill cannot pass by deleting nothing.
"""

import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Removal:
    """What deleting one feature takes out of a copy: its paths, and its lines in files that stay, which end in the
    marker."""

    directories: tuple[str, ...]
    files: tuple[str, ...]
    marker: str
    marked_files: tuple[str, ...]


GAME = Removal(
    directories=(
        "src/hopin/game",
        "src/hopin/agents",
        "frontend/src/lib/features/game",
        "tests/game",
        "tests/e2e/game",
    ),
    files=(
        "src/hopin/agent/backend.py",
        "src/hopin/agent/feature.py",
        "src/hopin/agent/settings.py",
        "src/hopin/agent/speech.py",
        "src/hopin/agent/verdict_check.py",
        "tests/agent/test_backend.py",
        "tests/agent/test_backend_flow.py",
        "tests/agent/test_backend_gateway.py",
        "tests/agent/test_backend_runs.py",
        "tests/agent/test_feature.py",
        "tests/agent/test_settings.py",
        "tests/agent/test_settings_refusal.py",
    ),
    marker="# game",
    marked_files=(
        "src/hopin/main.py",
        "tests/conftest.py",
        "scripts/generate_wire.py",
        "tests/e2e/support/drive_hopin.py",
        "tests/stores/support/assert_rewriting.py",
    ),
)
STAGE = Removal(
    directories=("src/hopin/stage", "frontend/src/lib/features/stage", "tests/stage", "tests/e2e/stage"),
    files=("tests/e2e/support/drive_hopin.py", "scripts/skat_joint_stack.sh"),
    marker="# stage",
    marked_files=("src/hopin/main.py", "scripts/generate_wire.py"),
)
REMOVALS = {"game": GAME, "stage": STAGE}
# The client stays for the MCP connector; only the extra that carries its HTTP library to the gateway goes.
CLIENT_EXTRAS = ("[backend,mcp-client,mcp-server,redis]", "[mcp-client,mcp-server,redis]")
REPOSITORY = Path(__file__).resolve().parent.parent


def remove_paths(removal: Removal, copy: Path) -> None:
    for relative in removal.directories:
        target = copy / relative
        if not target.is_dir():
            raise SystemExit(f"remove_feature: {relative} is missing in {copy}")
        shutil.rmtree(target)
    for relative in removal.files:
        target = copy / relative
        if not target.is_file():
            raise SystemExit(f"remove_feature: {relative} is missing in {copy}")
        target.unlink()


def remove_marked_lines(removal: Removal, copy: Path) -> None:
    for relative in removal.marked_files:
        path = copy / relative
        lines = path.read_text().splitlines(keepends=True)
        kept = [line for line in lines if not line.rstrip().endswith(removal.marker)]
        if len(kept) == len(lines):
            raise SystemExit(f"remove_feature: {relative} has no line marked {removal.marker!r}")
        path.write_text("".join(kept))


def drop_client_extra(copy: Path) -> None:
    path = copy / "pyproject.toml"
    text = path.read_text()
    before, after = CLIENT_EXTRAS
    if before not in text:
        raise SystemExit(f"remove_feature: pyproject.toml has no dependency on {before}")
    path.write_text(text.replace(before, after))


def relock(copy: Path) -> None:
    uv = shutil.which("uv")
    if uv is None:
        raise SystemExit("remove_feature: uv is not on PATH")
    # The lock must follow the dropped extra; installing is left to the caller.
    subprocess.run([uv, "lock"], cwd=copy, check=True)  # noqa: S603 - argv is the uv binary plus a constant of this file


def main(arguments: list[str]) -> None:
    if len(arguments) != 2 or arguments[0] not in REMOVALS:
        raise SystemExit(f"usage: remove_feature.py {'|'.join(REMOVALS)} <copy of the checkout>")
    feature, copy = arguments[0], Path(arguments[1]).resolve()
    if copy == REPOSITORY:
        raise SystemExit("remove_feature: refusing to edit the repository this script lives in; pass a copy")
    removal = REMOVALS[feature]
    remove_paths(removal, copy)
    remove_marked_lines(removal, copy)
    if feature == "game":
        drop_client_extra(copy)
        relock(copy)


if __name__ == "__main__":
    main(sys.argv[1:])
