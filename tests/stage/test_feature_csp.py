import pytest

from hopin.stage.feature import StageFeature
from hopin.stage.settings import StageApp
from tests.stage.support.stage_client import stage_client

pytestmark = pytest.mark.integration

SKAT = StageApp(name="skat", title="Skat", origin="https://skat.example:8443", frame_path="/t/{context}")
CHESS = StageApp(name="chess", title="Schach", origin="https://chess.example", frame_path="/g/{context}")


def content_security_policy(sign_in_settings, call_features):
    return stage_client(sign_in_settings, call_features).get("/health").headers["content-security-policy"]


def test_the_page_may_frame_exactly_the_origin_of_every_registered_app(sign_in_settings):
    """ST-07."""
    policy = content_security_policy(sign_in_settings, (StageFeature((SKAT, CHESS)),))

    assert f"frame-src {SKAT.origin} {CHESS.origin};" in policy


def test_without_apps_the_page_frames_nothing(sign_in_settings):
    """ST-07."""
    assert "frame-src 'none';" in content_security_policy(sign_in_settings, ())
