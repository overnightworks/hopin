"""The token HopIn holds for an agent with an account of its own, exchanged inside the agent's admitted calls at the
real `/mcp` against a fake issuer."""

import logging
import threading

import pytest
from agents.member import LEASE_SECONDS
from logline import Outcome
from speech_client.wire import AUTHORIZATION_HEADER, VoiceId

from hopin.agent.speech_settings import SpeechService
from tests.participation.support.own_accounts import FRONT_REFUSALS, OWNER
from tests.support.agent_speak import SENTENCE_SECONDS, speak
from tests.support.issuer import TOKEN_EXCHANGE_GRANT, TOKEN_LIFETIME_SECONDS, hold_grants, next_token
from tests.support.log_lines import captured_lines
from tests.support.people_export import erase, people_token
from tests.support.sign_in_settings import TEST_PEOPLE_REALM
from tests.support.speech_origin import header_of, speech_requests

pytestmark = pytest.mark.integration


def timers_pending(call):
    """The delays of the timers the app's scheduler still holds: the lease and the expiry of a held token among them."""
    return sorted(timer.delay for timer in call.scheduler.pending_timers())


class Agent:
    """An agent with an account of its own, as the call and the issuer see it."""

    def __init__(self, call, subject):
        self._call = call
        self.subject = subject

    def token(self, username="agent-one"):
        """Tokens of one agent that differ by the username they carry, as two tokens of one account do."""
        return self._call.agent_token(owner=OWNER, subject=self.subject, preferred_username=username)

    def calls(self, token):
        return self._call.request(token, "resources/list")

    def calls_and_renews(self, token):
        """A call, then the renewal it started after itself, which the app's scheduler runs."""
        response = self.calls(token)
        self._call.pass_time(0)
        return response


AUDIENCE_SCOPE = "speech-audience"


@pytest.fixture
def hearing_service():
    return SpeechService("http://speech.invalid:8090", VoiceId.THORSTEN, AUDIENCE_SCOPE)


@pytest.fixture
def agent_named(adding_call):
    return lambda subject: Agent(adding_call, subject)


@pytest.fixture
def agent(agent_named):
    return agent_named("agent-subject")


@pytest.fixture
def margin_seconds():
    """The exchange expires at a whole second counted from the clock before its post, so a test stays this far from an
    edge."""
    return 5


def exchanges(call):
    """The exchange grants the issuer received."""
    return [request for request in call.issuer.requests if request.form["grant_type"] == TOKEN_EXCHANGE_GRANT]


class TestExchangingForAnAgent:
    def test_the_first_call_exchanges_once_for_the_configured_scopes_and_the_issuer_issues_one_token(
        self, adding_call, agent
    ):
        token = agent.token()
        exchanged = next_token(adding_call.issuer.exchange_answer_members)

        response = agent.calls(token)

        [request] = exchanges(adding_call)
        assert (response.status_code, request.form["scope"], request.form["subject_token"]) == (
            200,
            AUDIENCE_SCOPE,
            token,
        )
        assert adding_call.issuer.issued_access_tokens.count(exchanged) == 1

    @pytest.mark.parametrize(("refuse", "status"), FRONT_REFUSALS.values(), ids=FRONT_REFUSALS.keys())
    def test_a_request_the_front_refuses_exchanges_no_token(self, adding_call, agent, refuse, status):
        response = refuse(adding_call, agent.token())

        issued = adding_call.issuer.issued_access_tokens
        assert (response.status_code, exchanges(adding_call), issued) == (status, [], [])

    def test_a_later_call_within_the_token_life_exchanges_nothing_more(self, adding_call, agent, margin_seconds):
        token = agent.token()
        agent.calls(token)

        adding_call.pass_time(TOKEN_LIFETIME_SECONDS - LEASE_SECONDS - margin_seconds)
        agent.calls(token)

        assert len(exchanges(adding_call)) == 1

    def test_a_call_within_a_lease_of_the_expiry_exchanges_the_token_of_that_call_and_the_renewal_serves_on(
        self, adding_call, agent, margin_seconds
    ):
        agent.calls(agent.token())
        newest = agent.token(username="agent-two")
        renewed = next_token(adding_call.issuer.exchange_answer_members)

        adding_call.pass_time(TOKEN_LIFETIME_SECONDS - LEASE_SECONDS + margin_seconds)
        agent.calls_and_renews(newest)

        [_, request] = exchanges(adding_call)
        agent.calls_and_renews(newest)
        assert request.form["subject_token"] == newest
        assert (adding_call.issuer.issued_access_tokens.count(renewed), len(exchanges(adding_call))) == (1, 2)

    def test_the_replaced_holding_outlives_the_expiry_of_the_token_it_replaced(
        self, adding_call, agent, margin_seconds
    ):
        agent.calls(agent.token())
        adding_call.pass_time(TOKEN_LIFETIME_SECONDS - LEASE_SECONDS + margin_seconds)
        agent.calls(agent.token(username="agent-two"))

        adding_call.pass_time(LEASE_SECONDS)
        agent.calls_and_renews(agent.token(username="agent-three"))

        assert len(exchanges(adding_call)) == 2

    def test_a_release_that_started_before_its_holding_was_replaced_leaves_the_replacement_serving_calls(
        self, adding_call, agent, margin_seconds
    ):
        agent.calls(agent.token())
        adding_call.pass_time(TOKEN_LIFETIME_SECONDS - LEASE_SECONDS + margin_seconds)
        agent.calls_and_renews(agent.token(username="agent-two"))

        adding_call.client.portal.call(adding_call.scheduler.run_cancelled)
        agent.calls_and_renews(agent.token(username="agent-three"))

        assert len(exchanges(adding_call)) == 2

    def test_a_person_without_an_account_of_their_own_leads_to_no_exchange(self, adding_call):
        account, _ = adding_call.member()

        response = adding_call.request(adding_call.token(account), "resources/list")

        assert (response.status_code, exchanges(adding_call)) == (200, [])

    def test_an_idle_holding_is_released_at_its_expiry_without_another_call(self, adding_call, agent, margin_seconds):
        idle = timers_pending(adding_call)
        agent.calls(agent.token())

        adding_call.pass_time(TOKEN_LIFETIME_SECONDS - margin_seconds)
        before_expiry = timers_pending(adding_call)
        adding_call.pass_time(margin_seconds)

        assert (before_expiry != idle, timers_pending(adding_call)) == (True, idle)

    def test_a_call_after_the_expiry_exchanges_again_while_the_release_is_still_pending(
        self, adding_call, agent, margin_seconds
    ):
        token = agent.token()
        agent.calls(token)

        adding_call.scheduler.skip(TOKEN_LIFETIME_SECONDS + margin_seconds)
        agent.calls(token)

        assert len(exchanges(adding_call)) == 2

    def test_each_agent_exchanges_its_own_token_once_and_not_again_on_a_second_call(self, adding_call, agent_named):
        first, second = agent_named("agent-first"), agent_named("agent-second")
        first_token, second_token = first.token(), second.token()

        first_exchanged = next_token(adding_call.issuer.exchange_answer_members)
        first.calls(first_token)
        second_exchanged = next_token(adding_call.issuer.exchange_answer_members)
        second.calls(second_token)

        first.calls(first_token)
        second.calls(second_token)

        presented = [request.form["subject_token"] for request in exchanges(adding_call)]
        assert (presented, adding_call.issuer.issued_access_tokens) == (
            [first_token, second_token],
            [first_exchanged, second_exchanged],
        )

    def test_a_second_call_while_an_exchange_is_in_flight_is_served_and_exchanges_nothing(self, adding_call, agent):
        token = agent.token()
        hold = hold_grants(adding_call.issuer, TOKEN_EXCHANGE_GRANT)
        first = threading.Thread(target=agent.calls, args=(token,))
        first.start()
        try:
            assert hold.parked.wait(timeout=10)
            second = agent.calls(token)
        finally:
            hold.release.set()
            first.join(timeout=10)

        assert (second.status_code, len(exchanges(adding_call))) == (200, 1)

    def test_no_exchange_touches_a_session(self, adding_call, agent):
        agent.calls(agent.token())

        assert {request.form["grant_type"] for request in adding_call.issuer.requests} == {TOKEN_EXCHANGE_GRANT}


class TestRenewingOffTheRequestPath:
    def test_a_due_renewal_serves_the_call_before_it_exchanges(self, adding_call, agent, margin_seconds):
        agent.calls(agent.token())
        adding_call.pass_time(TOKEN_LIFETIME_SECONDS - LEASE_SECONDS + margin_seconds)

        response = agent.calls(agent.token(username="agent-two"))
        served_before_exchanging = len(exchanges(adding_call))
        renewed = next_token(adding_call.issuer.exchange_answer_members)
        adding_call.pass_time(0)

        assert (response.status_code, served_before_exchanging) == (200, 1)
        assert (len(exchanges(adding_call)), adding_call.issuer.issued_access_tokens.count(renewed)) == (2, 1)


class TestAShortLivedToken:
    """A token the issuer grants for less than a lease, as Keycloak may when it caps the exchanged token at the
    remaining life of the token presented."""

    @pytest.fixture
    def lifetime_seconds(self, adding_call):
        lifetime = LEASE_SECONDS // 2
        adding_call.issuer.exchange_answer_members["expires_in"] = lifetime
        return lifetime

    def test_calls_early_in_its_life_exchange_only_once(self, adding_call, agent, lifetime_seconds):
        token = agent.token()

        for _ in range(3):
            agent.calls(token)
            adding_call.pass_time(1)

        assert len(exchanges(adding_call)) == 1

    def test_calls_late_in_its_life_renew_it_once(self, adding_call, agent, lifetime_seconds, margin_seconds):
        token = agent.token()
        agent.calls(token)
        adding_call.pass_time(lifetime_seconds - margin_seconds)

        agent.calls(token)
        agent.calls_and_renews(token)

        assert len(exchanges(adding_call)) == 2

    def test_the_exchange_logs_the_lifetime_the_issuer_granted(self, adding_call, agent, lifetime_seconds):
        with captured_lines() as logs:
            agent.calls(agent.token())

        [ended] = [entry for entry in logs if entry["event"] == "token_exchange.ended"]
        # The issuer's whole second may turn between the holder's read of the wall clock and the exchange's own.
        assert ended["expires_in"] in {lifetime_seconds, lifetime_seconds + 1}


class TestAnErasureOfTheAgentAccount:
    @pytest.fixture
    def realm(self):
        return TEST_PEOPLE_REALM

    def test_call_252_the_held_token_goes_with_the_erasure_and_the_next_call_exchanges_a_new_one(
        self, adding_call, agent
    ):
        """CALL-252: The token outlives neither the account nor the erasure; the re-created account discovers and
        listens, and holds a token of its next call."""
        idle = timers_pending(adding_call)
        token = agent.token()
        agent.calls(token)
        erased = erase(adding_call.client, agent.subject, people_token(adding_call.issuer))
        after_the_erasure = timers_pending(adding_call)
        renewed = next_token(adding_call.issuer.exchange_answer_members)

        response = agent.calls(token)

        assert (erased.status_code, after_the_erasure, response.status_code, len(exchanges(adding_call))) == (
            200,
            idle,
            200,
            2,
        )
        assert adding_call.issuer.issued_access_tokens.count(renewed) == 1

    def test_call_252_the_erasure_counts_the_held_token(self, adding_call, agent):
        """CALL-252: A dry run counts the token the account holds as `hearing_token`."""
        agent.calls(agent.token())

        dry = erase(adding_call.client, agent.subject, people_token(adding_call.issuer), dry_run=True)

        assert {kind["kind"]: kind["count"] for kind in dry.json()["kinds"]}["hearing_token"] == 1

    def test_call_252_an_exchange_in_flight_at_the_erasure_holds_no_token_once_it_returns(self, adding_call, agent):
        """CALL-252: A token exchanged for the account after its erasure began is dropped."""
        token = agent.token()
        hold = hold_grants(adding_call.issuer, TOKEN_EXCHANGE_GRANT)
        calling = threading.Thread(target=agent.calls, args=(token,))
        calling.start()
        try:
            assert hold.parked.wait(timeout=10)
            erased = erase(adding_call.client, agent.subject, people_token(adding_call.issuer))
        finally:
            hold.release.set()
            calling.join(timeout=10)

        agent.calls(token)
        assert (erased.status_code, len(exchanges(adding_call))) == (200, 2)

    def test_call_252_a_renewal_waiting_on_the_scheduler_at_the_erasure_exchanges_nothing(
        self, adding_call, agent, margin_seconds
    ):
        """CALL-252: A renewal that was due when the erasure began is not run for the erased account."""
        token = agent.token()
        agent.calls(token)
        adding_call.pass_time(TOKEN_LIFETIME_SECONDS - LEASE_SECONDS + margin_seconds)
        agent.calls(token)
        erased = erase(adding_call.client, agent.subject, people_token(adding_call.issuer))

        adding_call.pass_time(0)

        assert (erased.status_code, len(exchanges(adding_call))) == (200, 1)


class TestNoHearing:
    @pytest.fixture
    def hearing_service(self):
        return None

    def test_the_call_is_served_and_no_exchange_is_posted(self, adding_call, agent):
        response = agent.calls(agent.token())

        assert (response.status_code, adding_call.issuer.requests) == (200, [])


def speak_until_it_ends(scene):
    """A sentence spoken to its end, so that the next one does not wait behind it."""
    spoken = speak(scene)
    scene.call.pass_time(SENTENCE_SECONDS)
    return spoken


def refusals(logs):
    return [entry for entry in logs if entry["event"] == "token_exchange.ended" and entry["outcome"] == Outcome.REFUSED]


class TestRefusedExchange:
    @pytest.mark.parametrize(
        ("setup", "reason"),
        [
            pytest.param("refusal", "invalid_request", id="a-refusal-logs-one-closed-code"),
            pytest.param("outage", "token-endpoint-failed", id="an-outage-logs-the-endpoint-failure"),
        ],
    )
    def test_a_failed_exchange_serves_the_call_and_logs_its_reason(self, adding_call, agent, setup, reason):
        adding_call.issuer.standard_token_exchange_enabled = setup != "refusal"
        adding_call.issuer.token_endpoint_down = setup == "outage"

        with captured_lines() as logs:
            response = agent.calls(agent.token())

        [refusal] = refusals(logs)
        assert (response.status_code, refusal["reason"]) == (200, reason)

    def test_a_refusal_is_not_retried_within_a_lease_and_is_after_it(self, adding_call, agent):
        adding_call.issuer.standard_token_exchange_enabled = False
        token = agent.token()
        agent.calls(token)
        agent.calls(token)
        within_the_lease = len(exchanges(adding_call))

        adding_call.pass_time(LEASE_SECONDS)
        agent.calls(token)

        assert (within_the_lease, len(exchanges(adding_call))) == (1, 2)


class TestARenewalRefusedWhileSpeaking:
    @pytest.fixture
    def hearing_service(self):
        return None

    @pytest.fixture
    def speaking_service(self, speech_origin):
        return SpeechService(speech_origin.base_url, VoiceId.THORSTEN, AUDIENCE_SCOPE)

    @pytest.fixture
    def held_token(self, adding_call):
        """The access token the agent's exchange is answered with while the scene is built."""
        return next_token(adding_call.issuer.exchange_answer_members)

    @pytest.fixture
    def joined_agent(self, held_token, joined_agent):
        return joined_agent

    def test_a_refusal_of_a_renewal_keeps_the_holding_until_it_expires(
        self, adding_call, joined_agent, speech_origin, held_token
    ):
        speak_until_it_ends(joined_agent)
        adding_call.issuer.standard_token_exchange_enabled = False
        # a call within each lease keeps the agent joined while the token ages to the edge of its renewal
        adding_call.pass_time(LEASE_SECONDS - SENTENCE_SECONDS - 1)
        speak_until_it_ends(joined_agent)
        adding_call.pass_time(TOKEN_LIFETIME_SECONDS - 2 * LEASE_SECONDS + 1)
        speak_until_it_ends(joined_agent)
        speak_until_it_ends(joined_agent)

        assert (
            [header_of(request, AUTHORIZATION_HEADER) for request in speech_requests(speech_origin)],
            len(exchanges(adding_call)),
        ) == ([f"Bearer {held_token}"] * 4, 2)


class TestNoTokenInALog:
    @pytest.mark.parametrize("refused", [False, True], ids=["exchanged", "refused"])
    def test_a_debug_log_of_an_exchange_carries_no_token(self, adding_call, agent, caplog, refused):
        adding_call.issuer.standard_token_exchange_enabled = not refused
        presented = agent.token()

        with caplog.at_level(logging.DEBUG), captured_lines() as logs:
            agent.calls(presented)

        tokens = [presented, *adding_call.issuer.issued_access_tokens]
        assert [token for token in tokens if token in caplog.text or token in repr(logs)] == []
        assert len(exchanges(adding_call)) == 1
