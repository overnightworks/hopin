"""The values built on webauth's types, so that `constants` imports no webauth.

`SIGN_IN_PATHS` is webauth's own default paths for the sign-in routes (the session probe included) and the one source
of them here: webauth derives from it the sign-in budget's paths (logout included), the back-channel body bound
(32 KiB) and the `no-store` rule, and `auth/sign_in.py` passes it to the installer. The limits webauth then enforces:

- Sign-in requests have their own budget and every other path another (webauth's default: 600 requests per 60
  seconds per address); `/health`, `/health/live` and the back-channel logout are exempt.
- Request bodies are capped at webauth's default of 4 KiB.
- A state-changing request is checked by its origin alone. webauth passes one marked `Sec-Fetch-Site: same-origin`, or
  one whose fetch site is absent or `same-site` and whose `Origin` names HopIn's host over https, on any port when
  `HOPIN_PUBLIC_ORIGIN` names none and on exactly that port when it names one. It refuses `cross-site`, any other
  fetch-site value, and a request with neither header, whatever its content type. Only Keycloak's back-channel logout
  is exempt, and there is no CSRF token or cookie.
"""

from typing import cast

from webauth.languages import AppLanguages
from webauth.people import PEOPLE_PATH_PREFIX
from webauth.policies import PathRules
from webauth.sign_in_routes import SignInPaths

from hopin.config.constants import CALL_FEATURES_PATH, CALL_PATH, HEALTH_LIVE_PATH, HEALTH_PATH, HOME_PATH
from hopin.words import LANGUAGES, SOURCE_LANGUAGE

APP_LANGUAGES = AppLanguages(offered=LANGUAGES, default=SOURCE_LANGUAGE)

SIGN_IN_PATHS = SignInPaths()
AUTH_START_PATH = SIGN_IN_PATHS.start
AUTH_CALLBACK_PATH = SIGN_IN_PATHS.callback
# The defaults serve both, so the two `None` answers of `SignInPaths` never occur here.
LOGOUT_PATH = cast("str", SIGN_IN_PATHS.logout)
BACKCHANNEL_LOGOUT_PATH = cast("str", SIGN_IN_PATHS.backchannel_logout)
RETURN_TO_QUERY_PARAMETER = SIGN_IN_PATHS.login_redirect.redirect_query_param
# The health check is the edge's readiness probe and `/health/live` its liveness probe.
RATE_LIMIT_EXEMPT_PATH_RULES = PathRules(exact=frozenset({HEALTH_PATH, HEALTH_LIVE_PATH}))

PEOPLE_PATH_RULES = PathRules(prefixes=(PEOPLE_PATH_PREFIX,))

# The page shell sets the cache rule of every page and build file it answers; these paths are the answers that are no
# page: the gate's redirect and a start link's 303 and 404 under `/` and `/c/`, and the call features.
NO_CACHE_PATH_RULES = PathRules(
    exact=frozenset({HOME_PATH, CALL_FEATURES_PATH}),
    prefixes=(f"{CALL_PATH}/",),
)
