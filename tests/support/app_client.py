from fastapi.testclient import TestClient

from hopin.app import create_app
from tests.support.issuer import issuer_calls_at
from tests.support.page_build import fixture_page_build
from tests.support.sign_in_settings import TEST_PUBLIC_ORIGIN, TEST_REALM
from tests.support.stores import single_process_stores


def app_client(sign_in_settings, *, shared_stores, call_features=(), raise_server_exceptions=True):
    settings = sign_in_settings().settings
    app = create_app(
        settings,
        TEST_REALM,
        page_build=fixture_page_build(),
        shared_stores=shared_stores,
        call_features=call_features,
        identity=single_process_stores(),
        issuer_calls=issuer_calls_at(settings),
    )
    return TestClient(app, base_url=TEST_PUBLIC_ORIGIN, raise_server_exceptions=raise_server_exceptions)
