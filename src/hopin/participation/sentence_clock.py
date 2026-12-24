"""When an agent's sentence starts and resumes after a hold. The agent's speaking keeps each sentence's clock itself;
this port only decides the moment it starts, and hears of the holds and of the sentences given up."""

from typing import TYPE_CHECKING, Final, Protocol

if TYPE_CHECKING:
    import asyncio

    from hopin.participation.participants import DialedAgent
    from hopin.participation.speaking_queue import QueuedSentence


class SentenceClock(Protocol):
    """`start` and `resume` answer none for now, within the call, else a future that resolves once, later, within the
    clock's own bound. No method raises."""

    def start(self, agent: DialedAgent, sentence: QueuedSentence) -> asyncio.Future[None] | None:
        """The sentence's turn came: when it may be heard."""

    def resume(self, agent: DialedAgent, sentence: QueuedSentence) -> asyncio.Future[None] | None:
        """A hold ended over the started sentence: when it may go on."""

    def hold(self, agent: DialedAgent, seconds_until_stop: float | None) -> None:
        """A hold arose over the agent, whose sound stops at its word end in `seconds_until_stop`: 0 when nothing plays,
        none when the sentence plays to its end."""

    def drop(self, agent: DialedAgent, sentence: QueuedSentence) -> None:
        """The sentence was given up before it played out."""


class AtOnceClock:
    """The clock under which every sentence starts and resumes now."""

    def start(self, agent: DialedAgent, sentence: QueuedSentence) -> None:
        del agent, sentence

    def resume(self, agent: DialedAgent, sentence: QueuedSentence) -> None:
        del agent, sentence

    def hold(self, agent: DialedAgent, seconds_until_stop: float | None) -> None:
        del agent, seconds_until_stop

    def drop(self, agent: DialedAgent, sentence: QueuedSentence) -> None:
        del agent, sentence


AT_ONCE: Final = AtOnceClock()
