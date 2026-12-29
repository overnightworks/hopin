"""When an agent's sentence starts and resumes after a hold. The agent's speaking keeps each sentence's clock itself;
this port only decides the moment it starts and the moment a held one goes on, and hears of the sentences that enter,
of the holds and of the sentences given up."""

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    import asyncio

    from hopin.participation.participants import DialedAgent
    from hopin.participation.speaking_queue import QueuedSentence


class SentenceClock(Protocol):
    """`start` and `resume` answer none for now, within the call, else a future that resolves once, later, within the
    clock's own bound. `waiting` holds the spoken sentences that wait for their turn, in the order they play. No method
    raises."""

    def start(self, agent: DialedAgent, waiting: tuple[QueuedSentence, ...]) -> asyncio.Future[None] | None:
        """The turn of the first of `waiting` came: when it may be heard."""

    def entered(self, agent: DialedAgent, waiting: tuple[QueuedSentence, ...], sentence: QueuedSentence) -> None:
        """The spoken sentence entered the agent's line or queue, after which `waiting`, the sentence among them,
        wait."""

    def resume(
        self, agent: DialedAgent, sentence: QueuedSentence, from_seconds: float, waiting: tuple[QueuedSentence, ...]
    ) -> asyncio.Future[None] | None:
        """A hold ended over the started sentence, of which `from_seconds` have played, 0 where it plays again from its
        start, with `waiting` behind it: when it may go on."""

    def hold(self, agent: DialedAgent, seconds_until_stop: float | None) -> None:
        """A hold arose over the agent, whose sound stops at its word end in `seconds_until_stop`: 0 when nothing plays,
        none when the sentence plays to its end."""

    def drop(self, agent: DialedAgent, sentence: QueuedSentence) -> None:
        """The sentence was given up or cut before it played out."""
