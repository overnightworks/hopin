from dataclasses import dataclass, field
from random import SystemRandom
from typing import TYPE_CHECKING

from fastapi import APIRouter

from hopin.agent.backend import QuizGameMaster, StarterPerson, gateway_backend
from hopin.agent.settings import AgentSettings
from hopin.agent.speech import SpeechVoice
from hopin.agent.speech_settings import SpeechSettings
from hopin.game.quiz import QUIZ_ROUNDS, QUIZ_TOPICS
from hopin.game.table import Game
from hopin.game.vocabulary import VOICE_DEADLINE_SECONDS, VOICE_MAX_BYTES
from hopin.web.routes import always_alive

if TYPE_CHECKING:
    from collections.abc import Callable

    from agents.backend import HeldAgentBackend
    from starlette.requests import HTTPConnection
    from webauth.config import WebAuthConfig
    from webauth.middleware import ProtectedResource
    from webauth.oidc import OidcRelyingParty
    from webauth.page_shell import PageShell
    from webauth.policies import BodySizeRule
    from webauth.ports import SessionTransaction

    from hopin.game.voice import VoiceShelf
    from hopin.signaling.features import TransitionFeature
    from hopin.signaling.scheduler import Deadlines, Scheduler
    from hopin.web.ice_servers import TurnRelay


def draw_quiz_topics() -> tuple[str, ...]:
    """The topics of one quiz, one per round, drawn at random without repetition."""
    return tuple(SystemRandom().sample(QUIZ_TOPICS, QUIZ_ROUNDS))


@dataclass(frozen=True)
class BuiltGameFeature:
    """What the game adds to the app: its call feature."""

    feature: TransitionFeature
    router: APIRouter
    bearer_resource: ProtectedResource | None = None
    alive: Callable[[], bool] = always_alive


@dataclass(frozen=True)
class GameFeature:
    """The game, built inside `create_app` on the app's own sign-in and deadlines."""

    backend: HeldAgentBackend
    voices: VoiceShelf
    speech: SpeechSettings = field(default_factory=SpeechSettings)

    @property
    def sign_in_scopes(self) -> tuple[str, ...]:
        """The audience scope the speech service's token carries, asked for only when the voice is on."""
        service = self.speech.service
        return () if service is None else (service.audience_scope,)

    @property
    def frame_sources(self) -> tuple[str, ...]:
        """None: the game frames nothing."""
        return ()

    @property
    def body_size_rules(self) -> tuple[BodySizeRule, ...]:
        """None: the game takes no body above the default."""
        return ()

    def __call__(
        self,
        *,
        relying_party: OidcRelyingParty,
        session_transaction: SessionTransaction,
        auth_config: WebAuthConfig,
        scheduler: Scheduler,
        deadlines: Deadlines,
        request_language: Callable[[HTTPConnection], str],
        page_shell: PageShell,
        turn_relay: TurnRelay | None,
    ) -> BuiltGameFeature:
        del scheduler, page_shell, turn_relay
        starter_person = StarterPerson(relying_party, session_transaction, auth_config, request_language)
        game = Game(
            deadlines=deadlines,
            game_master=QuizGameMaster(self.backend, starter_person),
            topic_drawer=draw_quiz_topics,
            voice=self._voice(relying_party, starter_person),
            voices=self.voices,
        )
        return BuiltGameFeature(game, APIRouter())

    def _voice(self, relying_party: OidcRelyingParty, starter_person: StarterPerson) -> SpeechVoice | None:
        service = self.speech.service
        if service is None:
            return None
        return SpeechVoice(service, VOICE_DEADLINE_SECONDS, VOICE_MAX_BYTES, relying_party, starter_person)


def configured_game_feature(voices: VoiceShelf) -> GameFeature:
    """The game as the environment configures it, on the gateway, keeping its voices on `voices`."""
    return GameFeature(gateway_backend(AgentSettings()), voices, SpeechSettings())
