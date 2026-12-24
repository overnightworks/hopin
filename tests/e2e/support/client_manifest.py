import json
from pathlib import Path
from typing import Any

CLIENT_MANIFEST = (
    Path(__file__).parents[3] / "frontend" / ".svelte-kit" / "output" / "client" / ".vite" / "manifest.json"
)


def _manifest() -> dict[str, dict[str, Any]]:
    return json.loads(CLIENT_MANIFEST.read_text())


def entry_of(feature: str) -> dict[str, Any]:
    """The page build's manifest entry of a feature's own chunk; the build names its files by a content hash."""
    return _manifest()[f"src/lib/features/{feature}/index.ts"]


# The manifest key of the build's stand-in for an optional package that is not installed: it holds no code.
ABSENT_OPTIONAL_PACKAGE = "__vite-optional-peer-dep:"


def urls_of_the_chunks_of(feature: str) -> set[str]:
    """Where the page build serves a feature's own chunk and every chunk with code that chunk imports on demand."""
    manifest = _manifest()
    entry = entry_of(feature)
    on_demand = (key for key in entry.get("dynamicImports", []) if not key.startswith(ABSENT_OPTIONAL_PACKAGE))
    return {f"/{entry['file']}", *(f"/{manifest[key]['file']}" for key in on_demand)}


def urls_of_the_chunks_shared_within(feature: str) -> set[str]:
    """Where the page build serves every chunk that a feature's own chunk and one it imports on demand both import."""
    manifest = _manifest()
    entry = entry_of(feature)
    on_demand = entry.get("dynamicImports", [])
    imported_on_demand = {key for chunk in on_demand for key in manifest[chunk].get("imports", [])}
    return {f"/{manifest[key]['file']}" for key in imported_on_demand.intersection(entry.get("imports", []))}
