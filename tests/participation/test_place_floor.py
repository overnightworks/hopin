"""Who is told that the floor turned free when the changes of the floors fall into one pass of the event loop: the owner
of `place_floor` over the library's floors, each change in a task of its own, as the calls that make them are."""

import asyncio

import pytest
from agents.floor import begin_sentence
from agents.member import PlaceFloor, SpeakRefusal

from hopin.participation.participants import DialedAgent
from hopin.participation.place_floor import PlaceFloors
from hopin.signaling.frames import PeerId
from tests.participation.support.people import person_named

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

ROOM = "room"


def dialed(name):
    return DialedAgent(name, name, person_named(name), PeerId("seat"), ROOM)


async def passes_of_the_loop(count):
    for _ in range(count):
        await asyncio.sleep(0)


@pytest.mark.parametrize("passes_before_the_end", [0, 5], ids=["in the same pass", "passes later"])
async def test_call_459_an_agent_refused_while_the_speaker_began_is_told_when_the_speaker_ends(passes_before_the_end):
    """CALL-459: the speaker begins, the other agent is refused and the speaker's floor stops."""
    speaker, refused = dialed("speaker"), dialed("refused")
    told = []
    place_floors = PlaceFloors(lambda _room: floors, lambda _room: [speaker, refused], told.append)
    floors = {agent.agent_id: place_floors.new_floor(ROOM) for agent in (speaker, refused)}

    async def begins(agent):
        return begin_sentence(agent.agent_id, floors)

    async def stops():
        floor = floors[speaker.agent_id]
        floor.stop(None, floor.place)

    speaking = asyncio.create_task(begins(speaker))
    answer = asyncio.create_task(begins(refused))
    await passes_of_the_loop(passes_before_the_end)
    stopping = asyncio.create_task(stops())
    await asyncio.wait([speaking, answer, stopping])
    await passes_of_the_loop(1)

    assert (answer.result(), place_floors.stated_to(refused), told) == (SpeakRefusal.TAKEN, PlaceFloor.FREE, [refused])
