"""The session gate in front of every route and `/ws`, and the bearer gate in front of a feature's protected resource
and the people routes.

Without a session only these pass: `PUBLIC_PATHS`; the sign-in pages and the `/_app/` files they and their stylesheets
name, which webauth's page shell lists in its public rule (`BuiltSignInPages.public_rule`: `GET` and `HEAD` only); and
the sign-in routes' own public rules, which webauth derives from `SIGN_IN_PATHS` (start, callback, and the POSTs of
logout and Keycloak's back-channel logout). webauth adds the protected resource's own public rule when a feature serves
one. A people token's paths are machine paths: the bearer gate, not the session, admits them.
"""

from webauth.middleware import BearerGate, MachinePaths, ProtectedResource, SessionGate
from webauth.policies import AuthorizedParties, PathRules, PublicRule

from hopin.config.constants import HEALTH_LIVE_PATH, HEALTH_PATH
from hopin.config.web_policy import PEOPLE_PATH_RULES, SIGN_IN_PATHS

PUBLIC_PATHS = frozenset({HEALTH_PATH, HEALTH_LIVE_PATH})


def session_gate(sign_in_pages_rule: PublicRule) -> SessionGate:
    return SessionGate(
        login_redirect=SIGN_IN_PATHS.login_redirect,
        public=(PublicRule(PathRules(exact=PUBLIC_PATHS)), sign_in_pages_rule),
    )


def bearer_gate(resource: ProtectedResource | None, people_client_id: str | None) -> BearerGate | None:
    """The doors a bearer token opens: the resource's entry point, for a person the issuer lets in, and the people
    routes, for the token of the people client; none when neither is served."""
    machine_paths = (
        None
        if people_client_id is None
        else MachinePaths(PEOPLE_PATH_RULES, AuthorizedParties(frozenset({people_client_id})))
    )
    if resource is None and machine_paths is None:
        return None
    return BearerGate(machine_paths=machine_paths, resource=resource)
