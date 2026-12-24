"""Ways the presence of a joined agent ends, each a step on a scene (`call`, `owner`, `token`) of an agent that joined
over the call's `/mcp`."""

import asyncio

from agents.member import LEASE_SECONDS

from hopin.agent.tools import LEAVE_CALL
from hopin.participation.vocabulary import ParticipationSignal


def seat_changes_by(scene, seat_changes, change):
    """Make the change of a seat and return once the call has told it."""
    seat_changes.clear()
    change()
    assert seat_changes.wait(10)
    scene.call.client.portal.call(asyncio.sleep, 0)


def leaves(scene):
    scene.call.call(scene.token, LEAVE_CALL, {"room": scene.owner.room_id})


def sent_away(scene):
    scene.owner.send({"type": ParticipationSignal.AGENT_REMOVE.value, "agent_id": scene.agent_id})


def lease_ends(scene):
    scene.call.pass_time(LEASE_SECONDS)


def shuts_down(scene):
    scene.call.shut_down()
