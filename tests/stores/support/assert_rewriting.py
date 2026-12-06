"""A pytest plugin that asks for the assertions of the suite's support modules to be rewritten.

It loads before any conftest, which imports those modules.

It lives here, not in `tests.support`: importing that package before the call would raise the already-imported warning."""

import pytest

pytest.register_assert_rewrite(
    "tests.support",
    "tests.signaling.support",
    "tests.e2e.support",
    "tests.game.support",  # game
)
