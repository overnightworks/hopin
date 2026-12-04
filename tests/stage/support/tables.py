from hopin.stage.settings import StageApp

ORIGIN = "https://skat.example"
ISSUER = "https://issuer.example/realms/hallucinai"
SKAT = StageApp(name="skat", title="Skat", origin=ORIGIN, frame_path="/t/{context}")
CHESS = StageApp(name="chess", title="Chess", origin="https://chess.example", frame_path="/t/{context}")
TABLE_ID = "0123456789abcdef0123456789abcdef"
TABLE_LINK = f"{ORIGIN}/t/{TABLE_ID}"
OTHER_TABLE_ID = TABLE_ID[::-1]
OTHER_TABLE_LINK = f"{ORIGIN}/t/{OTHER_TABLE_ID}"


def entry(**changes):
    """An entry of `HOPIN_STAGE_APPS` as the environment writes it, with the given fields changed."""
    return {"name": SKAT.name, "title": SKAT.title, "origin": SKAT.origin, "frame_path": SKAT.frame_path} | changes
