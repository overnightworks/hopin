import re
from enum import StrEnum

from hopin.signaling.features import members_by_name

FEATURE_NAME = "stage"
APP_NAME_PATTERN = re.compile(r"[a-z][a-z0-9-]{0,31}")
# The key of a table in an app: opaque to HopIn, which keeps one bound for every app; the app answers an unknown one.
CONTEXT_KEY_PATTERN = r"[A-Za-z0-9_-]{1,64}"
CONTEXT_PLACEHOLDER = "{context}"
CALL_MODE_QUERY = "mode=call"
# What a table's frame may relay to the other seats: its state is opaque to HopIn, which asks a byte bound of it alone,
# and no page has held a state for a day.
STATE_MAX_BYTES = 1024
# How often a page lets a state go on: at most one in this many milliseconds, the newest first.
STATE_PACE_MS = 100
AGE_MAX_MS = 86_400_000


class StageSignal(StrEnum):
    STAGE_APPS = "stage_apps"
    STAGE_ATTACH = "stage_attach"
    STAGE_DETACH = "stage_detach"
    STAGE_TABLE = "stage_table"
    STAGE_KEYS = "stage_keys"
    STAGE_REFUSED = "stage_refused"
    STAGE_STATE = "stage_state"


class StageRefusal(StrEnum):
    """Why an attach or a detach is refused; the seat that asked is told it."""

    BAD_LINK = "bad_link"
    BUSY = "busy"
    NOT_OPENER_OR_HOST = "not_opener_or_host"


SIGNAL_TYPES = members_by_name(StageSignal)
# The enums the generator renders into the feature's own browser wire, by their exported name.
BROWSER_ENUMS = {"STAGE_SIGNAL": StageSignal, "STAGE_REFUSAL": StageRefusal}
