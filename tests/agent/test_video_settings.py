import secrets

import pytest
from pydantic import ValidationError

from hopin.agent.video_settings import VideoSettings
from tests.support.settings_refusal import assert_refused_without_echo

pytestmark = pytest.mark.integration

VIDEO_ENVIRONMENT = {
    "HOPIN_VIDEO__ORIGIN": "http://video.test:8100",
    "REALM_VIDEO_SCOPE": "scenario-video-audience",
}
SECRET_SHAPED = f"not-a-value-{secrets.token_hex(8)}"
MALFORMED_SETTINGS = [
    pytest.param("HOPIN_VIDEO__ORIGIN", f"http://video.test:8100/{SECRET_SHAPED}", id="an-origin-with-a-path"),
    pytest.param("HOPIN_VIDEO__ORIGIN", f"http://video.test:8100?{SECRET_SHAPED}", id="an-origin-with-a-query"),
    pytest.param("HOPIN_VIDEO__ORIGIN", "http://video.test:8100?", id="an-origin-with-an-empty-query"),
    pytest.param("HOPIN_VIDEO__ORIGIN", f"http://video.test:8100#{SECRET_SHAPED}", id="an-origin-with-a-fragment"),
    pytest.param("HOPIN_VIDEO__ORIGIN", f"https://{SECRET_SHAPED}.test", id="an-origin-over-https"),
    pytest.param("HOPIN_VIDEO__ORIGIN", f"http://video.test:{SECRET_SHAPED}", id="an-origin-with-a-bad-port"),
    pytest.param("HOPIN_VIDEO__ORIGIN", f"http://{SECRET_SHAPED}@video.test:8100", id="an-origin-with-userinfo"),
    pytest.param("HOPIN_VIDEO__ORIGIN", f"http://{SECRET_SHAPED}\n.video.test:8100", id="an-origin-with-a-line-break"),
    pytest.param("HOPIN_VIDEO__ORIGIN", f"http://{SECRET_SHAPED}\t.video.test:8100", id="an-origin-with-a-tab"),
    pytest.param("REALM_VIDEO_SCOPE", f"two {SECRET_SHAPED}", id="a-scope-with-a-space"),
    pytest.param("REALM_VIDEO_SCOPE", "", id="an-empty-scope"),
]


@pytest.fixture
def video_environment(monkeypatch):
    for name, value in VIDEO_ENVIRONMENT.items():
        monkeypatch.setenv(name, value)
    return monkeypatch


def test_the_origin_and_the_audience_scope_load_from_their_environment_into_the_configured_service(
    video_environment,
):
    video = VideoSettings()

    assert (video.service.origin, video.service.audience_scope) == (
        VIDEO_ENVIRONMENT["HOPIN_VIDEO__ORIGIN"],
        VIDEO_ENVIRONMENT["REALM_VIDEO_SCOPE"],
    )


def test_without_an_origin_the_video_is_off(video_environment):
    for name in VIDEO_ENVIRONMENT:
        video_environment.delenv(name)

    video = VideoSettings()

    assert (video.origin, video.audience_scope, video.service) == (None, None, None)


def test_an_origin_without_an_audience_scope_fails_when_the_settings_load_and_names_the_fleet_key(video_environment):
    video_environment.delenv("REALM_VIDEO_SCOPE")

    with pytest.raises(ValidationError, match="REALM_VIDEO_SCOPE"):
        VideoSettings()


def test_the_audience_scope_is_read_from_no_key_under_the_video_prefix(video_environment):
    video_environment.delenv("REALM_VIDEO_SCOPE")
    prefixed_key = f"{VideoSettings.model_config['env_prefix']}AUDIENCE_SCOPE"
    video_environment.setenv(prefixed_key, "scenario-video-audience")

    with pytest.raises(ValidationError, match="REALM_VIDEO_SCOPE"):
        VideoSettings()


@pytest.mark.parametrize(("name", "value"), MALFORMED_SETTINGS)
def test_a_malformed_video_setting_fails_when_the_settings_load_and_echoes_no_input(name, value, video_environment):
    video_environment.setenv(name, value)

    assert_refused_without_echo(VideoSettings, SECRET_SHAPED)
