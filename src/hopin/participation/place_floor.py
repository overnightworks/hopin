"""Which agent of a call may begin to speak, and who is told when that changes: the floors of the agents' queues, and
the signal of each agent whose `place_floor` turns free, however another one gave up the floor.

A floor stops keeping the place at many exits, so no exit tells anything. Every method of a floor first notes which
agents of the room read `taken`, at the first change of each task that changes one before the loop's next pass; in that
pass those of them that read `free` are told. A floor changes only inside its own methods, so no fall goes unseen, and
nothing noted outlives that pass."""

import asyncio
from functools import partial, wraps
from inspect import isfunction
from typing import TYPE_CHECKING, Concatenate

from agents.floor import Floor, place_floor
from agents.member import PlaceFloor

from hopin.participation.speaking_queue import WaitingSentence

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from hopin.participation.participants import DialedAgent


class _WatchedFloor(Floor[WaitingSentence]):
    """A floor each of whose methods says that it is about to change before it runs."""

    def __init__(self, about_to_change: Callable[[], None]) -> None:
        super().__init__()
        self.about_to_change = about_to_change


def _watched[**Arguments, Answer](
    method: Callable[Concatenate[_WatchedFloor, Arguments], Answer],
) -> Callable[Concatenate[_WatchedFloor, Arguments], Answer]:
    @wraps(method)
    def watched(floor: _WatchedFloor, /, *args: Arguments.args, **kwargs: Arguments.kwargs) -> Answer:
        floor.about_to_change()
        return method(floor, *args, **kwargs)

    return watched


for _name, _method in vars(Floor).items():
    if not _name.startswith("_") and isfunction(_method):
        setattr(_WatchedFloor, _name, _watched(_method))


class PlaceFloors:
    """Makes the floors of the agents' queues and says what `place_floor` states to an agent. `floors_in` gives the
    floors of a room's queues, `joined_in` the agents joined in a room and `turned_free` tells one whose `place_floor`
    turned free."""

    def __init__(
        self,
        floors_in: Callable[[str], Mapping[str, Floor[WaitingSentence]]],
        joined_in: Callable[[str], list[DialedAgent]],
        turned_free: Callable[[DialedAgent], None],
    ) -> None:
        self._floors_in = floors_in
        self._joined_in = joined_in
        self._turned_free = turned_free
        self._noted: dict[str, tuple[asyncio.Task[object] | None, frozenset[str]]] = {}

    def new_floor(self, room_id: str) -> Floor[WaitingSentence]:
        """The floor of a queue in the room, whose changes are told."""
        return _WatchedFloor(partial(self._note_who_reads_taken, room_id))

    def stated_to(self, agent: DialedAgent) -> PlaceFloor:
        """Whether another agent of the agent's room has the floor, as `begin_sentence` would decide for it now."""
        return place_floor(agent.agent_id, self._floors_in(agent.room_id))

    def _note_who_reads_taken(self, room_id: str) -> None:
        """A floor of the room is about to change. A change by another task than the one noted last adds who reads
        `taken` by now, an agent refused in between among them. A later change of the same task adds nobody: between two
        of them a held floor that gave way still counts as playing."""
        task = asyncio.current_task()
        noted = self._noted.get(room_id)
        if noted is None:
            asyncio.get_running_loop().call_soon(self._tell_the_freed, room_id)
        elif noted[0] is task:
            return
        taken = frozenset(
            agent.agent_id for agent in self._joined_in(room_id) if self.stated_to(agent) is PlaceFloor.TAKEN
        )
        self._noted[room_id] = (task, taken if noted is None else noted[1] | taken)

    def _tell_the_freed(self, room_id: str) -> None:
        _, taken = self._noted.pop(room_id)
        for agent in self._joined_in(room_id):
            if agent.agent_id in taken and self.stated_to(agent) is PlaceFloor.FREE:
                self._turned_free(agent)
