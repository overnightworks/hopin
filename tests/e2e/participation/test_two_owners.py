import json
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

import pytest
from design.words import text as kit_text
from playwright.sync_api import Page, expect

from tests.e2e.support.calls import join, open_host, open_more, wait_until_in_the_call
from tests.e2e.support.dialed_agent import (
    AGENT_TILE,
    OFFER,
    OWNER_USERNAME,
    SECOND_OWNER_USERNAME,
    send_away_button,
)
from tests.e2e.support.participation_scene import INVITATION_WAKE_SECONDS
from tests.e2e.support.people import DESKTOP
from tests.e2e.support.signaling import RECORD_SOCKET_FRAMES, SOCKET_FRAMES, FrameInjector

if TYPE_CHECKING:
    from collections.abc import Callable

    from tests.e2e.support.dialed_agent import OwnAccountAgent
    from tests.e2e.support.server import RunningServer

pytestmark = pytest.mark.e2e


def _agent_key_offered_to(person: Page, agent_name: str) -> str:
    """The key of the agent's row in the offers the person's page was sent."""
    frames = (json.loads(frame) for frame in person.evaluate(SOCKET_FRAMES).splitlines())
    [key] = {
        row["agent_key"]
        for frame in frames
        if frame.get("type") == "agent_offers"
        for row in frame["offers"]
        if row["name"] == agent_name
    }
    return key


def _agent_id_of_tile(person: Page, agent_name: str) -> str:
    tile = person.locator(AGENT_TILE).filter(has_text=agent_name)
    element_id = tile.get_attribute("id")
    assert element_id is not None
    return element_id.removeprefix("container-agent-")


def _add(person: Page, agent: OwnAccountAgent) -> None:
    open_more(person)
    person.locator(OFFER).filter(has_text=agent.name).get_by_role("button").click()
    agent.accept(agent.invitation_within(INVITATION_WAKE_SECONDS))


@dataclass(frozen=True)
class TwoOwnersCall:
    """One call a third person hosts, with both owners and a holder of the first owner's callers group. The first owner
    and that holder have a socket that sends what their page does not offer."""

    host: Page
    first_owner: Page
    second_owner: Page
    caller: Page
    first: OwnAccountAgent
    second: OwnAccountAgent
    first_owner_socket: FrameInjector
    caller_socket: FrameInjector

    @property
    def everyone(self) -> tuple[Page, ...]:
        return (self.host, self.first_owner, self.second_owner, self.caller)

    @property
    def crafters(self) -> tuple[tuple[Page, FrameInjector], ...]:
        """Who holds no right over the second owner's agent and sends for it anyway."""
        return ((self.first_owner, self.first_owner_socket), (self.caller, self.caller_socket))


@pytest.fixture
def two_owners_call(
    open_person: Callable[..., Page],
    member_of: Callable[[Page], Any],
    e2e_server: RunningServer,
    page_errors: list[str],
    grant_callers: Callable[[str], None],
    own_account_agent: OwnAccountAgent,
    second_owners_agent: OwnAccountAgent,
) -> TwoOwnersCall:
    """Everyone in the call and both agents listening, none of them called yet."""
    host, link = open_host(open_person, e2e_server.base_url, page_errors, DESKTOP)
    sockets: dict[str, FrameInjector] = {}

    def person(before_join: Callable[[Page], None], **account: str) -> Page:
        page = join(partial(open_person, **account), link, page_errors=page_errors, before_join=before_join)
        wait_until_in_the_call(page)
        return page

    def relay(name: str, page: Page) -> None:
        sockets[name] = FrameInjector(page)

    def grant_and_relay(page: Page) -> None:
        grant_callers(member_of(page).account.id)
        relay("caller", page)

    first_owner = person(partial(relay, "first owner"), username=OWNER_USERNAME)
    second_owner = person(lambda page: page.add_init_script(RECORD_SOCKET_FRAMES), username=SECOND_OWNER_USERNAME)
    caller = person(grant_and_relay)
    for agent in (own_account_agent, second_owners_agent):
        agent.listen()
        assert agent.standings() == ()
    return TwoOwnersCall(
        host,
        first_owner,
        second_owner,
        caller,
        own_account_agent,
        second_owners_agent,
        sockets["first owner"],
        sockets["caller"],
    )


def _expect_each_offered_only_what_they_may_call(call: TwoOwnersCall) -> None:
    for seat, listed in ((call.first_owner, call.first), (call.second_owner, call.second), (call.caller, call.first)):
        open_more(seat)
        expect(seat.locator(OFFER)).to_have_count(1)
        expect(seat.locator(OFFER)).to_contain_text(listed.name)
    open_more(call.host)
    expect(call.host.locator(OFFER)).to_have_count(0)


def _expect_not_allowed(seat: Page) -> None:
    expect(seat.get_by_role("alert")).to_contain_text(kit_text("de", "agent.notAllowed"))


def _expect_a_crafted_add_of_the_second_agent_refused(call: TwoOwnersCall) -> None:
    second_key = _agent_key_offered_to(call.second_owner, call.second.name)
    for seat, socket in call.crafters:
        socket.send({"type": "agent_add", "agent_key": second_key})
        _expect_not_allowed(seat)
        expect(seat.locator(OFFER)).to_have_count(1)
    assert call.second.standings() == ()


def _expect_send_away_only_for_who_holds_the_owners_right(call: TwoOwnersCall) -> None:
    for seat, may_send, may_not in (
        (call.host, (call.first, call.second), ()),
        (call.first_owner, (call.first,), (call.second,)),
        (call.second_owner, (call.second,), (call.first,)),
        (call.caller, (call.first,), (call.second,)),
    ):
        open_more(seat)
        for agent in may_send:
            expect(send_away_button(seat, agent.name)).to_have_count(1)
        for agent in may_not:
            expect(send_away_button(seat, agent.name)).to_have_count(0)


def _expect_a_crafted_removal_of_the_second_agent_refused(call: TwoOwnersCall) -> None:
    second_id = _agent_id_of_tile(call.host, call.second.name)
    for seat, socket in call.crafters:
        open_more(seat)
        socket.send({"type": "agent_remove", "agent_id": second_id})
        _expect_not_allowed(seat)
    _expect_tiles(call, 2)
    assert call.second.standings() != ()


def _expect_tiles(call: TwoOwnersCall, count: int) -> None:
    for seat in call.everyone:
        expect(seat.locator(AGENT_TILE)).to_have_count(count)


def _send_away(seat: Page, agent: OwnAccountAgent) -> None:
    open_more(seat)
    send_away_button(seat, agent.name).click()


def test_two_owners_agents_are_called_and_sent_away_only_by_who_holds_their_owners_right(
    two_owners_call: TwoOwnersCall,
) -> None:
    """CALL-451: With two owners in one call, each owner is offered and sends away their own agent alone, a holder of
    the first owner's callers group the first owner's alone, and a request crafted past the page for the other agent is
    refused."""
    call = two_owners_call
    _expect_each_offered_only_what_they_may_call(call)
    _expect_a_crafted_add_of_the_second_agent_refused(call)

    _add(call.caller, call.first)
    _add(call.second_owner, call.second)
    _expect_tiles(call, 2)
    _expect_send_away_only_for_who_holds_the_owners_right(call)
    _expect_a_crafted_removal_of_the_second_agent_refused(call)

    _send_away(call.caller, call.first)
    _expect_tiles(call, 1)
    _send_away(call.second_owner, call.second)
    _expect_tiles(call, 0)
    assert (call.first.standings(), call.second.standings()) == ((), ())
