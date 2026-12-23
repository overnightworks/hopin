import json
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


def test_two_owners_agents_are_called_and_sent_away_only_by_who_holds_their_owners_right(
    open_person: Callable[..., Page],
    member_of: Callable[[Page], Any],
    e2e_server: RunningServer,
    page_errors: list[str],
    grant_callers: Callable[[str], None],
    own_account_agent: OwnAccountAgent,
    second_owners_agent: OwnAccountAgent,
) -> None:
    """CALL-444: With two owners in one call, each owner is offered and sends away their own agent alone, a holder of
    the first owner's callers group the first owner's alone, and a request crafted past the page for the other agent is
    refused."""
    first, second = own_account_agent, second_owners_agent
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
    everyone = (host, first_owner, second_owner, caller)
    for agent in (first, second):
        agent.listen()
        assert agent.standings() == ()

    for seat, listed in ((first_owner, first), (second_owner, second), (caller, first)):
        open_more(seat)
        expect(seat.locator(OFFER)).to_have_count(1)
        expect(seat.locator(OFFER)).to_contain_text(listed.name)
    open_more(host)
    expect(host.locator(OFFER)).to_have_count(0)

    not_allowed = kit_text("de", "agent.notAllowed")
    second_key = _agent_key_offered_to(second_owner, second.name)
    for name, seat in (("first owner", first_owner), ("caller", caller)):
        sockets[name].send({"type": "agent_add", "agent_key": second_key})
        expect(seat.get_by_role("alert")).to_contain_text(not_allowed)
        expect(seat.locator(OFFER)).to_have_count(1)
    assert second.standings() == ()

    _add(caller, first)
    _add(second_owner, second)
    for seat in everyone:
        expect(seat.locator(AGENT_TILE)).to_have_count(2)

    for seat, may_send, may_not in (
        (host, (first, second), ()),
        (first_owner, (first,), (second,)),
        (second_owner, (second,), (first,)),
        (caller, (first,), (second,)),
    ):
        open_more(seat)
        for agent in may_send:
            expect(send_away_button(seat, agent.name)).to_have_count(1)
        for agent in may_not:
            expect(send_away_button(seat, agent.name)).to_have_count(0)

    second_id = _agent_id_of_tile(host, second.name)
    for name, seat in (("first owner", first_owner), ("caller", caller)):
        open_more(seat)
        sockets[name].send({"type": "agent_remove", "agent_id": second_id})
        expect(seat.get_by_role("alert")).to_contain_text(not_allowed)
    for seat in everyone:
        expect(seat.locator(AGENT_TILE)).to_have_count(2)
    assert second.standings() != ()

    open_more(caller)
    send_away_button(caller, first.name).click()
    for seat in everyone:
        expect(seat.locator(AGENT_TILE)).to_have_count(1)
    open_more(second_owner)
    send_away_button(second_owner, second.name).click()
    for seat in everyone:
        expect(seat.locator(AGENT_TILE)).to_have_count(0)
    assert (first.standings(), second.standings()) == ((), ())
