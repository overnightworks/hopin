import pytest

from hopin.config.constants import HEALTH_LIVE_PATH
from hopin.stage.feature import StageFeature
from tests.stage.support.tables import SKAT
from tests.support.app_client import app_client
from tests.support.in_thread_stores import in_thread_stores

pytestmark = pytest.mark.integration


def test_a_call_with_the_stage_answers_live(sign_in_settings):
    client = app_client(sign_in_settings, shared_stores=in_thread_stores(), call_features=(StageFeature((SKAT,)),))

    assert client.get(HEALTH_LIVE_PATH).status_code == 200
