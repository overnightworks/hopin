import pytest

from hopin.config.constants import HEALTH_LIVE_PATH
from hopin.stage.feature import StageFeature
from tests.stage.support.stage_client import stage_client
from tests.stage.support.tables import SKAT

pytestmark = pytest.mark.integration


def test_a_call_with_the_stage_answers_live(sign_in_settings):
    client = stage_client(sign_in_settings, (StageFeature((SKAT,)),))

    assert client.get(HEALTH_LIVE_PATH).status_code == 200
