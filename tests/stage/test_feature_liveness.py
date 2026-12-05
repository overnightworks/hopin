import pytest
from fastapi.testclient import TestClient

from hopin.app import create_app
from hopin.config.constants import HEALTH_LIVE_PATH
from hopin.stage.feature import StageFeature
from hopin.stage.settings import StageApp
from tests.support.in_thread_stores import in_thread_stores
from tests.support.page_build import fixture_page_build
from tests.support.sign_in_settings import TEST_PUBLIC_ORIGIN, TEST_REALM
from tests.support.stores import single_process_stores

pytestmark = pytest.mark.integration

SKAT = StageApp(name="skat", title="Skat", origin="https://skat.example:8443", frame_path="/t/{context}")


def test_a_call_with_the_stage_answers_live(sign_in_settings):
    app = create_app(
        sign_in_settings().settings,
        TEST_REALM,
        page_build=fixture_page_build(),
        shared_stores=in_thread_stores(),
        call_features=(StageFeature((SKAT,)),),
        identity=single_process_stores(),
    )

    assert TestClient(app, base_url=TEST_PUBLIC_ORIGIN).get(HEALTH_LIVE_PATH).status_code == 200
