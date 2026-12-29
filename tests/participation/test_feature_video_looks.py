"""An agent's video session at HopIn's real `/mcp` and `/ws`, opened on a fake video service on a
loopback port under a fake issuer and a fake TURN provider, and the fall to its figure when the session ends."""

import asyncio
import json
import secrets
import socket
import threading
import time
from http import HTTPStatus
from types import SimpleNamespace

import pytest
from agents.member import LEASE_SECONDS
from logline import unit_trace
from logline.testing import captured, configured
from speech_client.wire import TRACEPARENT_HEADER
from video_client.session_wire import SessionCreated, SessionInfo, SessionUpdate, SessionUpdated, error_event
from video_client.wire import AUTHORIZATION_HEADER, WORKLOAD_TOKEN_HEADER, RefusalCode, caller_headers
from websockets.frames import CloseCode

from hopin.agent import video_session
from hopin.agent.hearing_token import HearingTokens
from hopin.agent.mcp import ParticipationFeature
from hopin.agent.tools import LEAVE_CALL, AcceptedVideoLooks
from hopin.agent.video_settings import VideoService
from hopin.participation.figures import FIGURE_FILES
from hopin.participation.person import Person
from hopin.participation.places import Places
from hopin.participation.video_looks import VideoLooks
from hopin.participation.vocabulary import ParticipationSignal, VideoFailure
from hopin.rooms.reference import room_reference
from hopin.signaling.scheduler import DeadlineKind, InMemoryDeadlines
from tests.participation.support.figure_scene import FILE, accept_with, figure_look, read_figure
from tests.participation.support.figures import SOURCE_PREFIX, digest_of, figure_url, ok
from tests.participation.support.scene_ends import lease_ends, leaves, shuts_down
from tests.participation.support.speaking_scene import CLIENT_CREDENTIALS_GRANT, grants
from tests.participation.support.video_scene import (
    ENDED_EVENT,
    ESTABLISHED,
    FIRST,
    OTHER,
    VIDEO_SCOPE,
    accepted,
    accepts_in_a_second_call,
    exchanges_for,
    held_back,
    two_openings_on_one_exchange,
)
from tests.support.agent_speak import SENTENCE_SECONDS, speak
from tests.support.fake_turn import (
    PROVIDER_CREDENTIAL,
    PROVIDER_USERNAME,
    RELAY_URLS,
    FakeTransport,
    provider_answer,
)
from tests.support.fake_video import PICTURE, WAIT_SECONDS, Refusal, refused_with
from tests.support.held_port import held_port
from tests.support.issuer import TOKEN_EXCHANGE_GRANT, hold_grants, next_token
from tests.support.log_fields import is_logged
from tests.support.loopback_origin import LOCALHOST
from tests.support.manual_scheduler import ManualScheduler
from tests.support.sign_in_settings import TEST_REALM

pytestmark = [pytest.mark.integration, pytest.mark.speaks_through_fake_speech]

SECOND = {"kind": "video", "name": OTHER}


@pytest.fixture
def sources():
    return [SOURCE_PREFIX]


@pytest.fixture
def video_service(fake_video):
    return VideoService(fake_video.origin, VIDEO_SCOPE)


class TurnGate:
    """The body of the TURN provider's answer: a clear `issuing` holds it back, and `asked` says a request came."""

    def __init__(self, answer: bytes) -> None:
        self._answer = answer
        self.issuing = threading.Event()
        self.issuing.set()
        self.asked = threading.Event()

    def __call__(self) -> bytes:
        self.asked.set()
        assert self.issuing.wait(WAIT_SECONDS), "a credential request was held for good"
        return self._answer


@pytest.fixture
def turn_gate():
    return TurnGate(json.dumps(provider_answer()).encode())


@pytest.fixture
def turn_provider(turn_gate):
    return FakeTransport(body=turn_gate)


@pytest.fixture
def lines():
    with captured("hopin", level="debug") as stream:
        yield stream


@pytest.fixture
def open_deadline_seconds(monkeypatch):
    """The open deadline a test that lets it run out shortens, so the test does not wait the service's 10 s."""
    monkeypatch.setattr(video_session, "VIDEO_SESSION_OPEN_SECONDS", 0.3)


@pytest.fixture
def scene(person_token, scene):
    return scene


def figure_is_still_shown(scene):
    """Whether the figure the agent joined with is still served: the seat shows it until the agent leaves."""
    return read_figure(scene, scene.joined["figure"]).status_code == 200


@pytest.fixture
def figure_served(figure_origin):
    figure_origin.serve(figure_url(), ok(FILE))


@pytest.fixture
def with_a_figure_after(scene, figure_served):
    """The looks of an accept that name a video look and then a figure."""
    return [FIRST, figure_look(figure_url())]


class TestAVideoSessionOpens:
    def test_call_81_a_ready_first_video_look_opens_one_session_on_the_looks_name(
        self, scene, fake_video, with_a_figure_after
    ):
        """CALL-81."""
        accepted(scene, with_a_figure_after)

        session = fake_video.sessions.wait_for(1)

        assert (session.look, len(fake_video.sessions)) == (ESTABLISHED, 1)

    def test_call_81_the_session_is_opened_under_the_accepts_token_exchanged_for_the_video_audience_alone(
        self, scene, fake_video, with_a_figure_after
    ):
        """CALL-81."""
        video_token = accepted(scene, with_a_figure_after)

        session = fake_video.sessions.wait_for(1)

        [request] = exchanges_for(scene.call, VIDEO_SCOPE)
        assert (request.form["subject_token"], session.header(AUTHORIZATION_HEADER)) == (
            scene.token,
            f"Bearer {video_token}",
        )

    def test_call_81_the_session_is_opened_under_hopins_own_workload_token(
        self, scene, fake_video, with_a_figure_after
    ):
        """CALL-81."""
        workload = next_token(scene.call.issuer.workload_answer_members)
        accepted(scene, with_a_figure_after)

        session = fake_video.sessions.wait_for(1)

        assert session.header(WORKLOAD_TOKEN_HEADER) == workload

    def test_call_83_the_session_update_names_the_relay_servers_alone_under_the_relay_policy(
        self, scene, fake_video, with_a_figure_after
    ):
        """CALL-83."""
        accepted(scene, with_a_figure_after)

        update = SessionUpdate.model_validate(fake_video.sessions.wait_for(1).wait_for_update())

        assert update.session.ice_transport_policy == "relay"
        [server] = update.session.ice_servers
        assert (server.urls, server.username, server.credential) == (RELAY_URLS, PROVIDER_USERNAME, PROVIDER_CREDENTIAL)

    def test_call_81_the_accept_leads_to_one_exchange_for_the_video_audience_and_each_exchange_asks_one_scope(
        self, scene, fake_video, with_a_figure_after
    ):
        """CALL-81."""
        accepted(scene, with_a_figure_after)
        fake_video.sessions.wait_for(1)

        exchanged = [
            request.form["scope"]
            for request in scene.call.issuer.requests
            if request.form["grant_type"] == TOKEN_EXCHANGE_GRANT
        ]
        assert (exchanged.count(VIDEO_SCOPE), all(" " not in scope for scope in exchanged)) == (1, True)

    def test_the_upgrade_carries_the_trace_the_open_runs_in(self, scene, fake_video, with_a_figure_after):
        trace_id = secrets.token_hex(16)

        with configured("hopin"), unit_trace(f"00-{trace_id}-{secrets.token_hex(8)}-01"):
            accepted(scene, with_a_figure_after)
            session = fake_video.sessions.wait_for(1)

        assert session.header(TRACEPARENT_HEADER).split("-")[1] == trace_id

    def test_call_82_the_first_look_that_the_health_offers_ready_opens_when_an_earlier_one_is_not(
        self, scene, fake_video, with_a_figure_after, lines
    ):
        """CALL-82."""
        fake_video.looks[ESTABLISHED] = False
        accepted(scene, [FIRST, SECOND, figure_look(figure_url())])

        session = fake_video.sessions.wait_for(1)

        assert (session.look, lines.events(ENDED_EVENT)) == (OTHER, [])

    @pytest.mark.parametrize(
        ("fail", "reason"),
        [
            pytest.param(lambda session: session.fail(RefusalCode.UNAVAILABLE), VideoFailure.ERROR, id="an-error"),
            pytest.param(lambda session: session.hang_up(), VideoFailure.CLOSED, id="a-close"),
            pytest.param(
                lambda session: session.say(SessionUpdated().model_dump_json().encode()),
                VideoFailure.MALFORMED,
                id="an-event-in-a-binary-frame",
            ),
            pytest.param(lambda session: session.say("no event"), VideoFailure.MALFORMED, id="a-text-that-is-no-event"),
        ],
    )
    def test_call_82_a_failed_session_mid_call_ends_it_for_good_with_one_line_and_leaves_the_figure(
        self, scene, fake_video, with_a_figure_after, lines, fail, reason
    ):
        """CALL-82."""
        accepted(scene, with_a_figure_after)
        session = fake_video.sessions.wait_for(1)
        session.wait_for_update()

        fail(session)

        assert lines.wait_for(ENDED_EVENT, timeout=10)
        scene.call.pass_time(1)
        [line] = lines.events(ENDED_EVENT)
        assert (line["outcome"], line["reason"], len(fake_video.sessions), figure_is_still_shown(scene)) == (
            "refused",
            reason.value,
            1,
            True,
        )


class TestNoSessionOpens:
    @pytest.mark.parametrize(
        ("looks", "video_look_is_ready"),
        [
            pytest.param([figure_look(figure_url()), FIRST], True, id="a-figure-look-before-a-ready-video-look"),
            pytest.param([FIRST], False, id="a-video-look-the-health-does-not-offer-ready"),
        ],
    )
    def test_call_81_with_no_ready_video_look_ahead_of_its_figure_no_session_opens_and_no_line_is_written(
        self, scene, fake_video, figure_served, lines, looks, video_look_is_ready
    ):
        """CALL-81."""
        fake_video.looks[ESTABLISHED] = video_look_is_ready
        accepted(scene, looks)

        assert (fake_video.upgrades, lines.events(ENDED_EVENT), exchanges_for(scene.call, VIDEO_SCOPE)) == (0, [], [])

    def test_call_81_a_look_after_a_not_ready_one_and_a_figure_is_not_shown(
        self, scene, fake_video, figure_served, lines
    ):
        """CALL-81."""
        fake_video.looks[ESTABLISHED] = False
        accepted(scene, [FIRST, figure_look(figure_url()), SECOND])

        assert (fake_video.upgrades, lines.events(ENDED_EVENT)) == (0, [])


class TestTurnOff:
    @pytest.fixture
    def turn_provider(self):
        return None

    def test_call_81_with_turn_off_no_session_opens_and_nothing_is_asked_of_the_service(
        self, scene, fake_video, with_a_figure_after, lines
    ):
        """CALL-81."""
        accepted(scene, with_a_figure_after)

        assert (fake_video.upgrades, lines.events(ENDED_EVENT), exchanges_for(scene.call, VIDEO_SCOPE)) == (0, [], [])


class TestSpeakingOff:
    @pytest.fixture
    def speaking_service(self):
        return None

    def test_call_81_with_speaking_off_no_session_opens_and_nothing_is_asked_of_the_service(
        self, scene, fake_video, with_a_figure_after, lines
    ):
        """CALL-81."""
        accepted(scene, with_a_figure_after)

        assert (fake_video.upgrades, lines.events(ENDED_EVENT), exchanges_for(scene.call, VIDEO_SCOPE)) == (0, [], [])


class TestVideoOff:
    @pytest.fixture
    def video_service(self):
        return None

    def test_call_81_with_the_origin_unset_the_service_is_asked_nothing_and_no_video_token_is_exchanged(
        self, scene, fake_video, with_a_figure_after, lines
    ):
        """CALL-81."""
        accepted(scene, with_a_figure_after)

        assert (
            fake_video.health_requests,
            fake_video.upgrades,
            lines.events(ENDED_EVENT),
            exchanges_for(scene.call, VIDEO_SCOPE),
            grants(scene, CLIENT_CREDENTIALS_GRANT),
        ) == (0, 0, [], [], [])


FAILURES = [
    pytest.param(
        lambda fake_video, issuer, turn: setattr(fake_video, "health_status", HTTPStatus.SERVICE_UNAVAILABLE),
        VideoFailure.HEALTH_UNREAD,
        id="the-health-cannot-be-read",
    ),
    pytest.param(
        lambda fake_video, issuer, turn: setattr(issuer, "standard_token_exchange_enabled", False),
        VideoFailure.TOKEN_EXCHANGE_REFUSED,
        id="the-token-exchange-is-refused",
    ),
    pytest.param(
        lambda fake_video, issuer, turn: setattr(issuer, "service_accounts_enabled", False),
        VideoFailure.WORKLOAD_TOKEN_REFUSED,
        id="the-workload-grant-is-refused",
    ),
    pytest.param(
        lambda fake_video, issuer, turn: setattr(turn, "status", HTTPStatus.INTERNAL_SERVER_ERROR),
        VideoFailure.TURN_CREDENTIAL_UNAVAILABLE,
        id="no-turn-credential-comes",
    ),
    pytest.param(
        lambda fake_video, issuer, turn: setattr(
            fake_video, "refusal", Refusal(HTTPStatus.BAD_GATEWAY, "a refusal that is no wire body")
        ),
        VideoFailure.REFUSED,
        id="the-upgrade-is-refused-without-a-wire-body",
    ),
    *(
        pytest.param(
            lambda fake_video, issuer, turn, code=code: setattr(fake_video, "refusal", refused_with(code)),
            VideoFailure(code.value),
            id=f"the-upgrade-is-refused-{code.value}",
        )
        for code in (
            RefusalCode.UNAUTHORIZED,
            RefusalCode.FORBIDDEN,
            RefusalCode.INVALID_REQUEST,
            RefusalCode.UNAVAILABLE,
            RefusalCode.BUSY,
        )
    ),
]


class TestASessionThatDoesNotOpen:
    @pytest.mark.parametrize(("break_it", "reason"), FAILURES)
    def test_call_82_each_refusal_ends_the_attempt_for_good_with_one_refused_line_and_leaves_the_figure(
        self, scene, fake_video, turn_provider, with_a_figure_after, lines, break_it, reason
    ):
        """CALL-82."""
        break_it(fake_video, scene.call.issuer, turn_provider)
        accepted(scene, with_a_figure_after)
        scene.call.pass_time(1)

        [line] = lines.events(ENDED_EVENT)
        assert (
            line["outcome"],
            line["reason"],
            line["room_ref"],
            fake_video.upgrades <= 1,
            figure_is_still_shown(scene),
        ) == ("refused", reason.value, room_reference(scene.owner.room_id), True, True)
        assert len(fake_video.sessions) == 0

    @pytest.mark.parametrize(
        ("answer", "reason"),
        [
            pytest.param(error_event(RefusalCode.UNAVAILABLE), VideoFailure.ERROR, id="an-error-event"),
            pytest.param(
                SessionCreated(
                    session=SessionInfo(id="again", look=ESTABLISHED, video=PICTURE, max_queued_audio_seconds=2.0)
                ),
                VideoFailure.MALFORMED,
                id="another-event-than-the-update",
            ),
        ],
    )
    def test_call_82_a_service_that_answers_the_update_with_anything_else_ends_the_attempt_and_closes_the_session(
        self, scene, fake_video, with_a_figure_after, lines, answer, reason
    ):
        """CALL-82."""
        fake_video.update_reply = answer
        accepted(scene, with_a_figure_after)
        scene.call.pass_time(1)

        [line] = lines.events(ENDED_EVENT)
        assert (line["outcome"], line["reason"], figure_is_still_shown(scene)) == ("refused", reason.value, True)
        fake_video.sessions.wait_for(1).wait_until_closed()

    def test_call_82_a_session_whose_id_is_no_path_id_ends_the_attempt_as_malformed(
        self, scene, fake_video, with_a_figure_after, lines
    ):
        """CALL-82."""
        fake_video.session_id = "an id/of no path"
        accepted(scene, with_a_figure_after)

        [line] = lines.events(ENDED_EVENT)
        assert (line["outcome"], line["reason"], figure_is_still_shown(scene)) == (
            "refused",
            VideoFailure.MALFORMED.value,
            True,
        )
        fake_video.sessions.wait_for(1).wait_until_closed()

    def test_call_82_a_service_that_nothing_listens_on_ends_the_open_as_unreachable(self):
        """CALL-82."""
        with held_port() as port:
            origin = f"http://{LOCALHOST}:{port}"
            opened = asyncio.run(video_session.open_connection(origin, ESTABLISHED, {}, []))

        assert opened is VideoFailure.UNREACHABLE

    def test_call_82_the_open_that_runs_past_its_deadline_ends_the_attempt_with_one_refused_line(
        self, scene, fake_video, with_a_figure_after, lines, open_deadline_seconds
    ):
        """CALL-82."""
        fake_video.updates = False
        accepted(scene, with_a_figure_after)

        [line] = lines.events(ENDED_EVENT)
        assert (line["outcome"], line["reason"], figure_is_still_shown(scene)) == (
            "refused",
            VideoFailure.PAST_DEADLINE.value,
            True,
        )
        fake_video.sessions.wait_for(1).wait_until_closed()

    def test_call_82_the_line_carries_the_room_and_the_agent_beyond_the_standard_step_fields(
        self, scene, fake_video, with_a_figure_after, lines
    ):
        """CALL-82."""
        fake_video.health_status = HTTPStatus.SERVICE_UNAVAILABLE
        accepted(scene, with_a_figure_after)

        [line] = lines.events(ENDED_EVENT)
        assert (line["agent_id"], line["room_ref"]) == (scene.joined["agent_id"], room_reference(scene.owner.room_id))

    @pytest.mark.parametrize(
        "looks",
        [
            pytest.param(lambda figure: [FIRST, figure, SECOND], id="a-figure-between-the-video-looks"),
            pytest.param(lambda figure: [FIRST, SECOND, figure], id="the-video-looks-before-the-figure"),
        ],
    )
    def test_call_82_a_failed_first_look_opens_no_second_session_and_leaves_the_figure(
        self, scene, fake_video, figure_served, lines, looks
    ):
        """CALL-82."""
        fake_video.refusal = refused_with(RefusalCode.UNAVAILABLE)
        accepted(scene, looks(figure_look(figure_url())))
        scene.call.pass_time(1)

        assert (
            fake_video.upgrades,
            fake_video.health_requests,
            len(lines.events(ENDED_EVENT)),
            figure_is_still_shown(scene),
        ) == (
            1,
            1,
            1,
            True,
        )


def is_removed(scene):
    scene.owner.send({"type": ParticipationSignal.AGENT_REMOVE.value, "agent_id": scene.joined["agent_id"]})


def call_ends(scene):
    scene.call.end_room_after(scene.owner.room_id, lambda: None)


class TestThePlaceEnds:
    @pytest.mark.parametrize(
        "ends",
        [
            pytest.param(leaves, id="a-leave"),
            pytest.param(is_removed, id="a-removal"),
            pytest.param(lease_ends, id="a-lease-end"),
            pytest.param(call_ends, id="a-call-end"),
            pytest.param(shuts_down, id="a-shutdown"),
        ],
    )
    def test_call_81_the_session_closes_with_the_place_and_one_ok_line_is_written(
        self, scene, fake_video, with_a_figure_after, lines, ends
    ):
        """CALL-81."""
        accepted(scene, with_a_figure_after)
        session = fake_video.sessions.wait_for(1)
        session.wait_for_update()

        ends(scene)

        session.wait_until_closed()
        assert lines.wait_for(ENDED_EVENT, timeout=10)
        scene.call.pass_time(1)
        [line] = lines.events(ENDED_EVENT)
        assert (line["outcome"], len(fake_video.sessions)) == ("ok", 1)

    def test_call_81_a_parked_sponsor_keeps_the_session(self, scene, fake_video, with_a_figure_after, lines):
        """CALL-81, CALL-488: The session and the kept token stay."""
        grant_video_tokens_for(scene, KEPT_SECONDS)
        accepted(scene, with_a_figure_after)
        session = fake_video.sessions.wait_for(1)
        session.wait_for_update()

        scene.owner.drop()
        scene.call.pass_time(1)

        assert (session.is_closed(), lines.events(ENDED_EVENT), lapse_is_pending(scene.call, KEPT_SECONDS)) == (
            False,
            [],
            True,
        )

    @pytest.mark.parametrize("agent_joins_again", [False, True], ids=["the-agent-stays-away", "the-agent-joins-again"])
    def test_call_81_a_place_that_ends_while_its_session_opens_closes_the_session_once_it_is_handed_over(
        self, scene, fake_video, with_a_figure_after, lines, agent_joins_again
    ):
        """CALL-81."""
        fake_video.opening.clear()
        opening = threading.Thread(target=scene.call.pass_time, args=(0,))
        accepted_without_opening = accept_with(scene, looks=with_a_figure_after)
        assert not accepted_without_opening.is_error
        opening.start()
        assert fake_video.upgrade_asked.wait(10)

        leaves(scene)
        if agent_joins_again:
            assert not accept_with(scene).is_error
        fake_video.opening.set()
        opening.join(10)

        session = fake_video.sessions.wait_for(1)
        session.wait_until_closed()
        assert lines.wait_for(ENDED_EVENT, timeout=10)
        [line] = lines.events(ENDED_EVENT)
        assert line["outcome"] == "ok"


class TestTheAppsShutdown:
    def test_call_81_a_session_still_waiting_for_its_update_closes_and_writes_its_line_when_the_app_shuts_down(
        self, scene, fake_video, with_a_figure_after, lines
    ):
        """CALL-81."""
        fake_video.updates = False
        opening = threading.Thread(target=accepted, args=(scene, with_a_figure_after))
        opening.start()
        session = fake_video.sessions.wait_for(1)
        session.wait_for_update()

        scene.call.stop()
        opening.join(10)

        session.wait_until_closed()
        [line] = lines.events(ENDED_EVENT)
        assert (line["outcome"], session.close_code) == ("ok", CloseCode.NORMAL_CLOSURE)

    def test_call_81_an_upgrade_still_waiting_for_the_service_ends_and_writes_its_line_when_the_app_shuts_down(
        self, scene, fake_video, with_a_figure_after, lines
    ):
        """CALL-81."""
        fake_video.opening.clear()
        opening = threading.Thread(target=accepted, args=(scene, with_a_figure_after))
        opening.start()
        assert fake_video.upgrade_asked.wait(10)

        scene.call.stop()
        opening.join(10)
        fake_video.opening.set()

        [line] = lines.events(ENDED_EVENT)
        assert line["outcome"] == "ok"


class TestAnAcceptWhoseAgentHoldsNoPlace:
    def test_call_81_no_open_starts_for_an_accept_after_which_the_agent_is_no_longer_joined(self):
        """CALL-81."""
        scheduler = ManualScheduler()
        participation = SimpleNamespace(video_looks=VideoLooks(Places(), None, None))
        tokens = HearingTokens(
            (VIDEO_SCOPE,),
            kind=DeadlineKind.VIDEO_LEASE,
            lease_seconds=LEASE_SECONDS,
            deadlines=InMemoryDeadlines(scheduler),
            scheduler=scheduler,
            wall_clock=time.time,
        )
        opening = video_session.VideoOpening(
            None,
            tokens=tokens,
            relying_party=None,
            turn_relay=None,
            participation=lambda: participation,
            scheduler=scheduler,
        )

        opening.after_accept(Person("issuer", "anna"), AcceptedVideoLooks("room", (ESTABLISHED,)), None)

        assert scheduler.pending_timers() == []


class TestTheOpenConnectionHoldsNoToken:
    def test_the_open_connection_holds_none_of_the_headers_it_upgraded_with(self, fake_video):
        """CALL-81."""
        sent = caller_headers(workload_token="scenario-workload-token", person_token="scenario-person-token")

        async def held_after_the_open():
            opened = await video_session.open_connection(fake_video.origin, ESTABLISHED, sent, [])
            try:
                return [value for _, value in opened.connection.request.headers.raw_items()]
            finally:
                await opened.connection.close()

        held = asyncio.run(held_after_the_open())

        assert [value for value in held if value in sent.values()] == []


class TestTheOpenGoesToTheServiceAlone:
    def test_a_proxy_named_in_the_environment_gets_no_connection_and_the_session_opens_at_the_service(
        self, fake_video, monkeypatch
    ):
        with socket.create_server(("127.0.0.1", 0)) as proxy:
            proxy.setblocking(False)
            for variable in ("ws_proxy", "http_proxy", "https_proxy"):
                monkeypatch.setenv(variable, f"http://127.0.0.1:{proxy.getsockname()[1]}")
            for variable in ("no_proxy", "NO_PROXY"):
                monkeypatch.delenv(variable, raising=False)

            async def open_and_close():
                opened = await video_session.open_connection(fake_video.origin, ESTABLISHED, {}, [])
                if isinstance(opened, video_session.OpenedConnection):
                    await opened.connection.close()
                return opened

            opened = asyncio.run(open_and_close())

            assert isinstance(opened, video_session.OpenedConnection)
            with pytest.raises(BlockingIOError):
                proxy.accept()


class TestTheVoiceAndTheAcceptNeverWaitOnVideo:
    @pytest.mark.parametrize("gate", ["health", "exchange", "grant", "turn", "upgrade"])
    def test_call_81_with_a_step_of_the_open_held_back_the_accept_answers_and_the_sentence_plays_at_once(
        self, scene, fake_video, turn_gate, with_a_figure_after, gate
    ):
        """CALL-81."""
        release, asked = held_back(gate, scene.call, fake_video, turn_gate)
        assert not accept_with(scene, looks=with_a_figure_after).is_error
        opening = threading.Thread(target=scene.call.pass_time, args=(0,))
        opening.start()
        try:
            assert asked.wait(10), f"the open never reached the {gate}"

            spoken = speak(scene, seconds=SENTENCE_SECONDS)
        finally:
            release()
            opening.join(10)

        assert not spoken.is_error
        assert fake_video.sessions.wait_for(1).look == ESTABLISHED


# The lifetime the issuer grants the video token: one no other token or timer of a scene has, and longer or shorter than
# the agent's lease as the case needs.
KEPT_SECONDS = 250
LAPSING_SECONDS = 100


def grant_video_tokens_for(scene, seconds):
    """The lifetime of every token exchanged from now on; the agent's hearing token is already held."""
    scene.call.issuer.exchange_answer_members["expires_in"] = seconds


def lapse_is_pending(call, seconds):
    """Whether a token granted for `seconds` still waits for its lapse."""
    return any(seconds - 10 < timer.delay <= seconds for timer in call.scheduler.pending_timers())


def open_sessions(scene, fake_video, looks):
    """The agent accepted in the owner's call and in a second one, a session open in each: the second call's seat and
    the two sessions."""
    accepted(scene, looks)
    first = fake_video.sessions.wait_for(1)
    second_seat = accepts_in_a_second_call(scene, looks)
    scene.call.pass_time(0)
    second = fake_video.sessions.wait_for(2)
    for session in (first, second):
        session.wait_for_update()
    return second_seat, first, second


class TestAnAgentsSessionsShareOneToken:
    def test_call_488_a_second_session_opens_under_the_held_token_with_no_second_exchange(
        self, scene, fake_video, with_a_figure_after
    ):
        """CALL-488."""
        video_token = accepted(scene, with_a_figure_after)
        fake_video.sessions.wait_for(1)
        next_token(scene.call.issuer.exchange_answer_members)

        accepts_in_a_second_call(scene, with_a_figure_after)
        scene.call.pass_time(0)

        second_presented_it = fake_video.sessions.wait_for(2).header(AUTHORIZATION_HEADER) == f"Bearer {video_token}"
        assert (second_presented_it, len(exchanges_for(scene.call, VIDEO_SCOPE))) == (True, 1)

    @pytest.mark.parametrize(
        ("exchange_is_granted", "sessions", "reasons"),
        [
            pytest.param(True, 2, [], id="both-sessions-open"),
            pytest.param(False, 0, [VideoFailure.TOKEN_EXCHANGE_REFUSED.value] * 2, id="a-refusal-ends-both-openings"),
        ],
    )
    def test_call_488_a_second_opening_waits_for_the_exchange_in_flight_and_exchanges_nothing_of_its_own(
        self, scene, fake_video, with_a_figure_after, lines, openings_started, exchange_is_granted, sessions, reasons
    ):
        """CALL-488."""
        scene.call.issuer.standard_token_exchange_enabled = exchange_is_granted
        go_on = two_openings_on_one_exchange(scene, with_a_figure_after, openings_started)

        go_on()

        assert (
            len(exchanges_for(scene.call, VIDEO_SCOPE)),
            len(fake_video.sessions),
            [line["reason"] for line in lines.events(ENDED_EVENT)],
        ) == (1, sessions, reasons)

    def test_call_488_one_session_ends_and_the_other_keeps_the_token(self, scene, fake_video, with_a_figure_after):
        """CALL-488."""
        grant_video_tokens_for(scene, KEPT_SECONDS)
        second_seat, first, second = open_sessions(scene, fake_video, with_a_figure_after)

        scene.call.call(scene.token, LEAVE_CALL, {"room": second_seat.room_id})
        second.wait_until_closed()

        assert (first.is_closed(), lapse_is_pending(scene.call, KEPT_SECONDS)) == (False, True)

    def test_call_488_the_last_of_two_sessions_drops_the_token(self, scene, fake_video, with_a_figure_after):
        """CALL-488."""
        grant_video_tokens_for(scene, KEPT_SECONDS)
        second_seat, first, second = open_sessions(scene, fake_video, with_a_figure_after)

        scene.call.call(scene.token, LEAVE_CALL, {"room": second_seat.room_id})
        leaves(scene)
        second.wait_until_closed()
        first.wait_until_closed()

        assert lapse_is_pending(scene.call, KEPT_SECONDS) is False


class TestTheTokenGoesWithTheLastSession:
    @pytest.mark.parametrize(
        "ends",
        [
            pytest.param(lambda scene, session: leaves(scene), id="a-leave"),
            pytest.param(lambda scene, session: is_removed(scene), id="a-removal"),
            pytest.param(lambda scene, session: lease_ends(scene), id="a-lease-end"),
            pytest.param(lambda scene, session: call_ends(scene), id="a-call-end"),
            pytest.param(lambda scene, session: session.fail(RefusalCode.UNAVAILABLE), id="an-error"),
            pytest.param(lambda scene, session: session.hang_up(), id="a-close-by-the-service"),
        ],
    )
    def test_call_488_the_end_of_the_only_session_drops_the_token_at_once(
        self, scene, fake_video, with_a_figure_after, lines, ends
    ):
        """CALL-488."""
        grant_video_tokens_for(scene, KEPT_SECONDS)
        accepted(scene, with_a_figure_after)
        session = fake_video.sessions.wait_for(1)
        session.wait_for_update()
        held_while_open = lapse_is_pending(scene.call, KEPT_SECONDS)

        ends(scene, session)
        assert lines.wait_for(ENDED_EVENT, timeout=10)

        assert (held_while_open, lapse_is_pending(scene.call, KEPT_SECONDS)) == (True, False)

    def test_call_488_a_failed_sessions_token_is_dropped_while_its_close_is_still_unanswered(
        self, scene, fake_video, with_a_figure_after, lines
    ):
        """CALL-488."""
        grant_video_tokens_for(scene, KEPT_SECONDS)
        accepted(scene, with_a_figure_after)
        session = fake_video.sessions.wait_for(1)
        session.wait_for_update()
        held_while_open = lapse_is_pending(scene.call, KEPT_SECONDS)
        fake_video.closing.clear()

        session.fail(RefusalCode.UNAVAILABLE)
        # Well inside the 10 s the connection waits for the answer to its close.
        assert lines.wait_for(ENDED_EVENT, timeout=5)

        [line] = lines.events(ENDED_EVENT)
        assert (
            held_while_open,
            line["outcome"],
            line["reason"],
            lapse_is_pending(scene.call, KEPT_SECONDS),
            session.is_closed(),
        ) == (True, "refused", VideoFailure.ERROR.value, False, False)
        fake_video.closing.set()
        session.wait_until_closed()

    @pytest.mark.parametrize(
        "break_it",
        [
            pytest.param(
                lambda fake_video, issuer, turn: setattr(issuer, "service_accounts_enabled", False),
                id="the-workload-grant-is-refused",
            ),
            pytest.param(
                lambda fake_video, issuer, turn: setattr(turn, "status", HTTPStatus.INTERNAL_SERVER_ERROR),
                id="no-turn-credential-comes",
            ),
            pytest.param(
                lambda fake_video, issuer, turn: setattr(fake_video, "refusal", refused_with(RefusalCode.UNAVAILABLE)),
                id="the-upgrade-is-refused",
            ),
            pytest.param(
                lambda fake_video, issuer, turn: setattr(fake_video, "updates", False),
                id="the-open-runs-past-its-deadline",
            ),
        ],
    )
    def test_call_488_an_opening_that_fails_after_its_exchange_keeps_no_token(
        self, scene, fake_video, turn_provider, with_a_figure_after, open_deadline_seconds, break_it
    ):
        """CALL-488."""
        grant_video_tokens_for(scene, KEPT_SECONDS)
        break_it(fake_video, scene.call.issuer, turn_provider)

        accepted(scene, with_a_figure_after)

        assert (len(exchanges_for(scene.call, VIDEO_SCOPE)), lapse_is_pending(scene.call, KEPT_SECONDS)) == (1, False)

    def test_call_488_a_second_opening_that_fails_leaves_the_open_sessions_token(
        self, scene, fake_video, with_a_figure_after
    ):
        """CALL-488."""
        grant_video_tokens_for(scene, KEPT_SECONDS)
        accepted(scene, with_a_figure_after)
        fake_video.sessions.wait_for(1).wait_for_update()
        fake_video.refusal = refused_with(RefusalCode.UNAVAILABLE)

        accepts_in_a_second_call(scene, with_a_figure_after)
        scene.call.pass_time(0)

        assert (fake_video.upgrades, lapse_is_pending(scene.call, KEPT_SECONDS)) == (2, True)

    def test_call_488_an_accept_after_a_refused_exchange_exchanges_anew(self, scene, fake_video, with_a_figure_after):
        """CALL-488."""
        scene.call.issuer.standard_token_exchange_enabled = False
        accepted(scene, with_a_figure_after)
        leaves(scene)
        scene.call.issuer.standard_token_exchange_enabled = True

        accepts_in_a_second_call(scene, with_a_figure_after)
        scene.call.pass_time(0)

        fake_video.sessions.wait_for(1)
        assert len(exchanges_for(scene.call, VIDEO_SCOPE)) == 2

    def test_call_488_a_renewal_in_flight_when_the_last_session_ends_keeps_nothing(
        self, scene, fake_video, with_a_figure_after
    ):
        """CALL-488."""
        grant_video_tokens_for(scene, LAPSING_SECONDS)
        accepted(scene, with_a_figure_after)
        fake_video.sessions.wait_for(1).wait_for_update()
        grant_video_tokens_for(scene, KEPT_SECONDS)
        hold = hold_grants(scene.call.issuer, TOKEN_EXCHANGE_GRANT, scope=VIDEO_SCOPE)
        scene.call.pass_time(LAPSING_SECONDS / 2)
        scene.call.standing(scene.token)
        renewal = threading.Thread(target=scene.call.pass_time, args=(0,))
        renewal.start()
        assert hold.parked.wait(10)

        leaves(scene)
        hold.release.set()
        renewal.join(10)

        assert lapse_is_pending(scene.call, KEPT_SECONDS) is False


class TestTheAgentsCallsRenewTheKeptToken:
    def test_call_488_a_call_in_the_renewal_window_is_served_at_once_and_its_exchange_follows(
        self, scene, fake_video, with_a_figure_after
    ):
        """CALL-488."""
        grant_video_tokens_for(scene, LAPSING_SECONDS)
        accepted(scene, with_a_figure_after)
        fake_video.sessions.wait_for(1).wait_for_update()
        renewed = next_token(scene.call.issuer.exchange_answer_members)
        scene.call.pass_time(LAPSING_SECONDS / 2)

        scene.call.standing(scene.token)
        before = len(exchanges_for(scene.call, VIDEO_SCOPE))
        scene.call.pass_time(0)
        accepts_in_a_second_call(scene, with_a_figure_after)
        scene.call.pass_time(0)

        renewal = exchanges_for(scene.call, VIDEO_SCOPE)[-1]
        second = fake_video.sessions.wait_for(2)
        of_that_call = renewal.form["subject_token"] == scene.token
        presented_the_new_one = second.header(AUTHORIZATION_HEADER) == f"Bearer {renewed}"
        assert (before, len(exchanges_for(scene.call, VIDEO_SCOPE)), of_that_call, presented_the_new_one) == (
            1,
            2,
            True,
            True,
        )

    def test_call_488_a_refused_renewal_is_not_retried_for_a_lease_and_the_session_stays_until_the_lapse(
        self, scene, fake_video, with_a_figure_after, lines
    ):
        """CALL-488."""
        grant_video_tokens_for(scene, KEPT_SECONDS)
        accepted(scene, with_a_figure_after)
        session = fake_video.sessions.wait_for(1)
        session.wait_for_update()
        scene.call.issuer.standard_token_exchange_enabled = False
        for seconds in (LEASE_SECONDS - 5, KEPT_SECONDS - 2 * LEASE_SECONDS + 10):
            scene.call.pass_time(seconds)
            scene.call.standing(scene.token)
        scene.call.pass_time(0)

        scene.call.standing(scene.token)
        scene.call.pass_time(0)
        before_the_lapse = (len(exchanges_for(scene.call, VIDEO_SCOPE)), session.is_closed())

        scene.call.pass_time(LEASE_SECONDS - 5)

        session.wait_until_closed()
        assert (before_the_lapse, [line["reason"] for line in lines.events(ENDED_EVENT)]) == (
            (2, False),
            ["token_lapsed"],
        )

    @pytest.mark.parametrize("opening", [False, True], ids=["no-session", "an-opening-still-under-way"])
    def test_call_488_a_call_while_no_token_is_held_exchanges_nothing_for_the_video_audience(
        self, scene, fake_video, with_a_figure_after, opening
    ):
        """CALL-488."""
        hold = hold_grants(scene.call.issuer, TOKEN_EXCHANGE_GRANT, scope=VIDEO_SCOPE)
        first = threading.Thread(target=scene.call.pass_time, args=(0,))
        if opening:
            assert not accept_with(scene, looks=with_a_figure_after).is_error
            first.start()
            assert hold.parked.wait(10)

        answer = scene.call.request(scene.token, "resources/list")
        scene.call.pass_time(0)

        hold.release.set()
        if opening:
            first.join(10)
        assert (answer.status_code, len(exchanges_for(scene.call, VIDEO_SCOPE))) == (200, int(opening))


class TestTheKeptTokenLapses:
    def test_call_489_a_lapse_ends_every_open_session_of_the_agent_and_its_figure_and_voice_go_on(
        self, scene, fake_video, with_a_figure_after, lines
    ):
        """CALL-489."""
        grant_video_tokens_for(scene, LAPSING_SECONDS)
        _, first, second = open_sessions(scene, fake_video, with_a_figure_after)

        scene.call.pass_time(LAPSING_SECONDS)
        first.wait_until_closed()
        second.wait_until_closed()
        spoken = speak(scene)

        assert (
            [(line["outcome"], line["reason"]) for line in lines.events(ENDED_EVENT)],
            figure_is_still_shown(scene),
            spoken.is_error,
        ) == ([("refused", "token_lapsed")] * 2, True, False)

    def test_call_489_a_session_whose_token_lapsed_while_it_opened_closes_once_it_has_opened(
        self, scene, fake_video, with_a_figure_after, lines
    ):
        """CALL-489."""
        grant_video_tokens_for(scene, LAPSING_SECONDS)
        fake_video.opening.clear()
        assert not accept_with(scene, looks=with_a_figure_after).is_error
        opening = threading.Thread(target=scene.call.pass_time, args=(0,))
        opening.start()
        assert fake_video.upgrade_asked.wait(10)

        scene.call.pass_time(LAPSING_SECONDS)
        fake_video.opening.set()
        opening.join(10)

        fake_video.sessions.wait_for(1).wait_until_closed()
        assert [(line["outcome"], line["reason"]) for line in lines.events(ENDED_EVENT)] == [
            ("refused", "token_lapsed")
        ]


class TestNoCredentialLeaksToALog:
    def test_the_captured_lines_hold_no_token_credential_or_frame_with_the_sockets_logger_at_debug(
        self, scene, fake_video, with_a_figure_after, lines
    ):
        """CALL-81, CALL-497."""
        workload = next_token(scene.call.issuer.workload_answer_members)
        video_token = accepted(scene, with_a_figure_after)
        session = fake_video.sessions.wait_for(1)
        session.wait_for_update()
        leaves(scene)
        session.wait_until_closed()
        assert lines.wait_for(ENDED_EVENT, timeout=10)

        assert [
            secret
            for secret in (scene.token, video_token, workload, PROVIDER_CREDENTIAL, PROVIDER_USERNAME)
            if is_logged(lines, secret)
        ] == []


class TestEachAudienceHasItsOwnToken:
    def test_a_speech_token_never_reaches_the_video_service_and_a_video_token_never_reaches_the_speech_service(
        self, scene, fake_video, fake_speech, with_a_figure_after, person_token
    ):
        """CALL-81."""
        video_token = accepted(scene, with_a_figure_after)
        session = fake_video.sessions.wait_for(1)
        speak(scene)

        spoken_with = [request.headers[AUTHORIZATION_HEADER.lower()] for request in fake_speech.speech_requests]
        assert (session.header(AUTHORIZATION_HEADER), spoken_with) == (
            f"Bearer {video_token}",
            [f"Bearer {person_token}"],
        )

    def test_an_accept_without_a_video_look_exchanges_nothing_for_the_video_audience(
        self, scene, fake_video, figure_served
    ):
        """CALL-81."""
        accepted(scene, [figure_look(figure_url())])

        assert (exchanges_for(scene.call, VIDEO_SCOPE), digest_of(FILE) in scene.joined["figure"]) == ([], True)
        assert scene.joined["figure"].startswith(FIGURE_FILES.path)

    def test_the_video_scope_enters_no_persons_sign_in(self, video_service, shared_stores):
        """CALL-81."""
        feature = ParticipationFeature(
            "https://hopin.test.invalid", redis=shared_stores.async_redis, realm=TEST_REALM, video=video_service
        )

        assert feature.sign_in_scopes == ()
