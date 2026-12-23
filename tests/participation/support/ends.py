"""The ways a dialed-in agent's presence ends, each a step on `participation` with the host's and the guest's browsers
and the agent, where the guest is the agent's sponsor."""

import pytest
from agents.member import LEASE_SECONDS

from hopin.config.constants import SignalType
from hopin.participation.participants import OwnAccount
from hopin.participation.vocabulary import ParticipationSignal
from tests.participation.support.people import person_named, room_of

GUEST = person_named("guest")


async def leave_by_the_agent(participation, host, guest, agent):
    await participation.leave(GUEST, room_of(host))


async def remove_by_the_host(participation, host, guest, agent):
    await host.say({"type": ParticipationSignal.AGENT_REMOVE.value, "agent_id": agent.agent_id})


async def leave_by_the_sponsor(participation, host, guest, agent):
    await guest.drop(1000)


async def end_by_the_host(participation, host, guest, agent):
    await host.say({"type": SignalType.END_ROOM.value})


async def shut_down(participation, host, guest, agent):
    await host.link.handler.shut_down()


async def remove_by_the_sponsor(participation, host, guest, agent):
    await guest.say({"type": ParticipationSignal.AGENT_REMOVE.value, "agent_id": agent.agent_id})


async def pause_with_the_sponsors_seat(participation, host, guest, agent):
    await guest.drop()


async def lease_runs_out(participation, host, guest, agent):
    """Registers the agent's lease; it runs out once the scheduler's clock has moved on by the lease's length."""
    await participation.agent_called(GUEST, OwnAccount("owner", "Claude"))


# Every end of the agent itself that leaves the call standing, each with the seconds that pass until it happened.
EVERY_END_OF_THE_AGENT = (
    pytest.param(leave_by_the_agent, 0, id="leave"),
    pytest.param(remove_by_the_host, 0, id="removal"),
    pytest.param(remove_by_the_sponsor, 0, id="sponsor_removal"),
    pytest.param(leave_by_the_sponsor, 0, id="sponsor_leaves"),
    pytest.param(pause_with_the_sponsors_seat, 0, id="pause"),
    pytest.param(lease_runs_out, LEASE_SECONDS, id="lease_end"),
)
