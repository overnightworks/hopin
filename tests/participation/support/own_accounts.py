"""An agent with an account of its own, its owner and the owner's callers group, as the feature tests arrange them."""

import asyncio
from http import HTTPStatus

from agents.calling import ControlRowState
from agents.mcp_wire import PROTOCOL_VERSION_HEADER
from agents.member import (
    AcceptInvitationArguments,
    DeclineInvitationArguments,
    DeclineInvitationReason,
    PlaceRef,
)

from hopin.agent.tools import CALL_KIND
from hopin.participation.group_reads import GROUPS_READ_TASK_NAME
from hopin.participation.participants import OwnAccount
from hopin.participation.vocabulary import ParticipationSignal
from tests.participation.support.people import person_named
from tests.signaling.support.browsers import SETTLE_TIMEOUT_SECONDS
from tests.support.callers import callers_of

OWNER = "owner"
AGENT = person_named("agent-subject")
NAME = "Claude"
WALL_CLOCK_SECONDS = 1000.0
_OWNERS_CALLERS = callers_of(OWNER)

# What the agents' front refuses itself, past the bearer gate: each sends one request as the token's agent and names the
# status the front answers.
FRONT_REFUSALS = {
    "a_get": (lambda call, token: call.mcp("GET", token), HTTPStatus.METHOD_NOT_ALLOWED),
    "a_post_with_an_origin": (
        lambda call, token: call.request(token, "resources/list", origin="https://browser.example"),
        HTTPStatus.FORBIDDEN,
    ),
    "a_post_with_an_unsupported_revision": (
        lambda call, token: call.request(token, "resources/list", **{PROTOCOL_VERSION_HEADER: "2024-11-05"}),
        HTTPStatus.BAD_REQUEST,
    ),
}


class WallClock:
    """The call's wall clock: it starts at `WALL_CLOCK_SECONDS`, moves with the scheduler's clock and steps by itself
    when a test says so, as a clock that is set does."""

    def __init__(self, scheduler):
        self._scheduler = scheduler
        self._stepped_seconds = 0.0

    def __call__(self):
        return WALL_CLOCK_SECONDS + self._scheduler.now() + self._stepped_seconds

    def step(self, seconds):
        self._stepped_seconds += seconds


async def agent_calls(participation, *, owner=OWNER, name=NAME, agent=AGENT):
    await participation.agent_called(agent, OwnAccount(owner, name))


async def agent_calls_and_listens(participation, listeners, *, agent=AGENT, **options):
    """An agent that calls and opens its stream on its standing, as an agent that is up does."""
    await agent_calls(participation, agent=agent, **options)
    await agent_listens(participation, listeners, agent=agent)


async def agent_listens(participation, listeners, *, agent=AGENT):
    """The agent opens a stream on its standing; the connector tells the participation, which offers its seats."""
    listeners.add(agent)
    await participation.listening_changed()


async def agent_stops_listening(participation, listeners):
    """The agent's last stream ends and its allowance lapses, which the connector tells the participation."""
    listeners.discard(AGENT)
    await participation.listening_changed()


class HeldRead(asyncio.Event):
    """A read of a seat's groups that waits until it is set and then finds `groups`: the owner's callers group unless
    others are named, or nothing for a read that fails."""

    def __init__(self, groups=_OWNERS_CALLERS):
        super().__init__()
        self.groups = groups


def _running_reads(apart_from):
    left_running = f"{GROUPS_READ_TASK_NAME}:{apart_from.peer_id}" if apart_from else None
    return [
        task
        for task in asyncio.all_tasks()
        if task.get_name().startswith(GROUPS_READ_TASK_NAME)
        and (left_running is None or not task.get_name().startswith(left_running))
    ]


async def let_reads_finish(*, apart_from=None):
    """Wait until every read of a seat's groups that is running has ended, with its announcement, except the reads of
    the seat of the browser a test holds back."""
    async with asyncio.timeout(SETTLE_TIMEOUT_SECONDS):
        while reads := _running_reads(apart_from):
            await asyncio.gather(*reads)


class GroupReadLog(list):
    """The names of the seats whose groups were read, in order; `asked` is set at each new entry."""

    def __init__(self):
        super().__init__()
        self.asked = asyncio.Event()

    def append(self, name):
        super().append(name)
        self.asked.set()


async def let_reads_start(group_reads, count):
    """Wait until `count` reads have asked for a seat's groups, for a read the test holds back."""
    async with asyncio.timeout(SETTLE_TIMEOUT_SECONDS):
        while len(group_reads) < count:
            group_reads.asked.clear()
            await group_reads.asked.wait()


def offers_sent_to(browser):
    """The offers of the last `agent_offers` frame the browser was sent, or nothing when it got none."""
    frames = browser.frames(ParticipationSignal.AGENT_OFFERS)
    return frames[-1]["offers"] if frames else None


def rows_told_to(browser):
    """The (state, outcome, calls_again) of each offer of the last `agent_offers` frame the browser was sent, which are
    the rows its control draws for the agents it may call, or nothing when it got none."""
    offers = offers_sent_to(browser)
    return None if offers is None else [(each["state"], each["outcome"], each["calls_again"]) for each in offers]


def ended_rows_told_to(browser):
    """Every ended row of every `agent_offers` frame the browser was sent."""
    return [
        row
        for frame in browser.frames(ParticipationSignal.AGENT_OFFERS)
        for row in frame["offers"]
        if row["state"] == ControlRowState.ENDED.value
    ]


def here_rows_told_to(browser):
    """The here rows of the last `agent_offers` frame the browser was sent, which name the joined agents it may send
    away, or nothing when it got none."""
    frames = browser.frames(ParticipationSignal.AGENT_OFFERS)
    return frames[-1]["here"] if frames else None


def here_told_to(browser):
    """The ids of the agents the last `agent_offers` frame the browser was sent lists here, or nothing when it got
    none."""
    rows = here_rows_told_to(browser)
    return None if rows is None else [row["agent_id"] for row in rows]


def full_told_to(browser):
    """Whether the last `agent_offers` frame the browser was sent says that no place is free for an agent, or nothing
    when it got none."""
    frames = browser.frames(ParticipationSignal.AGENT_OFFERS)
    return frames[-1]["full"] if frames else None


def control_shown_to(browser):
    """Whether the last `agent_offers` frame the browser was sent shows the control, or nothing when it got none."""
    frames = browser.frames(ParticipationSignal.AGENT_OFFERS)
    return frames[-1]["shown"] if frames else None


def acceptance_of(room_id, invitation_id, epoch):
    """The arguments of an accept of that invitation in the room, as the agents contract parses them."""
    return AcceptInvitationArguments(place=PlaceRef(kind=CALL_KIND, id=room_id), invitation=invitation_id, epoch=epoch)


def busy_decline_of(room_id, invitation_id, epoch):
    """The arguments of a decline of that invitation in the room with the reason busy."""
    return DeclineInvitationArguments(
        place=PlaceRef(kind=CALL_KIND, id=room_id),
        invitation=invitation_id,
        epoch=epoch,
        reason=DeclineInvitationReason.BUSY,
    )


async def owner_and_member_offered_the_agent(link, participation, listeners):
    """The owner hosts a call with a member, and the owner's agent, which listens, is offered to both: the owner and the
    member."""
    owner = await link.join(OWNER)
    member = await link.join("guest", owner.room_id)
    await agent_calls_and_listens(participation, listeners)
    await let_reads_finish()
    return owner, member


async def add_the_offered_agent(participation, adder, *, name=NAME, agent=AGENT):
    """The adder adds the agent of that name it was offered: the agent's standing, which holds the invitation then."""
    [offer] = [offer for offer in offers_sent_to(adder) if offer["name"] == name]
    await adder.say({"type": ParticipationSignal.AGENT_ADD.value, "agent_key": offer["agent_key"]})
    await let_reads_finish()
    [standing] = await participation.standings_of(agent)
    return standing


async def join_as_offered(participation, listeners, adder, *, name=NAME, agent=AGENT):
    """The agent of that name calls and listens, the adder adds it and it accepts: the accept's answer."""
    await agent_calls_and_listens(participation, listeners, name=name, agent=agent)
    await let_reads_finish()
    standing = await add_the_offered_agent(participation, adder, name=name, agent=agent)
    return await participation.accept(agent, acceptance_of_standing(adder.room_id, standing), None)


def acceptance_of_standing(room_id, standing):
    """The arguments of an accept of the invitation the standing holds."""
    return acceptance_of(room_id, standing.invitation.invitation_id, standing.invitation.epoch)
