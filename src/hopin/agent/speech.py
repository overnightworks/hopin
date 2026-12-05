import asyncio
import logging
from typing import TYPE_CHECKING, Final

from logline import StepTimer

from hopin.agent.backend import StarterRefusedError
from hopin.agent.speaking import SPEECH_STREAM, LanguageUnavailableError, SpeechRenderer, spoken_language_of
from hopin.participation.vocabulary import VoiceFailure

if TYPE_CHECKING:
    from starlette.requests import HTTPConnection
    from webauth.oidc import OidcRelyingParty

    from hopin.agent.backend import StarterPerson
    from hopin.agent.speech_settings import SpeechService

_STEPS: Final = logging.getLogger(__name__)
STARTER_TOKEN_REFUSED_REASON: Final = "starter_token_refused"  # noqa: S105 - name of a refusal and no credential


class SpeechVoice:
    """Speaks a line through the speech service in the starter's language, on the starter's access token and HopIn's
    own workload token."""

    def __init__(
        self,
        service: SpeechService,
        deadline_seconds: float,
        cap_bytes: int,
        relying_party: OidcRelyingParty,
        starter_person: StarterPerson,
    ) -> None:
        self._renderer = SpeechRenderer(service, deadline_seconds, cap_bytes, relying_party, SPEECH_STREAM)
        self._starter_person = starter_person

    async def speak(self, starter: HTTPConnection, text: str, cut: asyncio.Event) -> bytes | None:
        async with StepTimer("game_voice.ended", _STEPS) as step:
            speaking = asyncio.create_task(self._wav(starter, text, step))
            cutting = asyncio.create_task(cut.wait())
            try:
                await asyncio.wait({speaking, cutting}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                cutting.cancel()
                speaking.cancel()
                # A cancelled call has closed its connection when this one ends.
                await asyncio.wait({speaking})
            if speaking.cancelled():
                step.refuse(VoiceFailure.PAST_DEADLINE.value)
                return None
            return speaking.result()

    async def _wav(self, starter: HTTPConnection, text: str, step: StepTimer) -> bytes | None:
        tag = await self._starter_person.language_of(starter)
        try:
            language = spoken_language_of(tag, (self._renderer.service.voice,))
        except LanguageUnavailableError as unavailable:
            step.refuse(unavailable.reason)
            return None
        try:
            person_token = await self._starter_person.access_token_of(starter)
        except StarterRefusedError:
            step.refuse(STARTER_TOKEN_REFUSED_REASON)
            return None
        wav = await self._renderer.wav(text, person_token, language)
        if isinstance(wav, VoiceFailure):
            step.refuse(wav.value)
            return None
        return wav
