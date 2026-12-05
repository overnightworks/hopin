import pytest

from hopin.stage.feature import StageTransitions
from hopin.stage.person_key import person_key
from hopin.stage.vocabulary import StageSignal
from tests.signaling.support.browsers import commit_places
from tests.stage.support.attaching import attach, detach, host_opener_and_guest, keys_of, tables
from tests.stage.support.tables import CHESS, ISSUER, SKAT, TABLE_ID

pytestmark = pytest.mark.integration


def seat_key(account):
    return person_key(SKAT.name, ISSUER, account, TABLE_ID)


def keyed_seats(*browsers):
    """The seats a keys frame lists for those browsers, in the order given; the test accounts are named by the seat."""
    return [{"participant_id": browser.peer_id, "key": seat_key(browser.name)} for browser in browsers]


@pytest.mark.asyncio
class TestKeysReachEveryMember:
    async def test_an_attach_sends_every_member_the_key_of_every_seat_in_join_order(self, link):
        """ST-18."""
        host, opener, guest = await host_opener_and_guest(link)

        await attach(opener)

        attachment = tables(host)[-1]["attachment"]
        for member in (host, opener, guest):
            assert keys_of(member)[-1] == {
                "type": StageSignal.STAGE_KEYS.value,
                "attachment": attachment,
                "seats": keyed_seats(host, opener, guest),
                "agents": [],
            }

    async def test_a_keys_frame_names_the_attachment_and_never_the_rooms_revision(self, link):
        """ST-18."""
        host, opener, _guest = await host_opener_and_guest(link)
        await attach(opener)

        await link.join("late", host.room_id)

        assert {frame["attachment"] for frame in keys_of(host)} == {tables(host)[-1]["attachment"]}
        assert "revision" not in keys_of(host)[-1]

    async def test_a_seat_that_joins_adds_its_key_for_everyone_and_gets_every_key(self, link):
        """ST-18."""
        host, opener, guest = await host_opener_and_guest(link)
        await attach(opener)

        late = await link.join("late", host.room_id)

        for member in (host, opener, guest, late):
            assert keys_of(member)[-1]["seats"] == keyed_seats(host, opener, guest, late)

    async def test_a_seat_that_leaves_for_good_removes_its_key_for_the_rest(self, link):
        """ST-18."""
        host, opener, guest = await host_opener_and_guest(link)
        await attach(opener)

        await guest.drop(1000)

        for member in (host, opener):
            assert keys_of(member)[-1]["seats"] == keyed_seats(host, opener)

    async def test_two_seats_of_one_account_have_one_key_each_listed_in_join_order(self, link):
        """ST-18."""
        host, opener, guest = await host_opener_and_guest(link)
        await attach(opener)

        second = await link.join("host", host.room_id)

        assert keys_of(opener)[-1]["seats"][-2:] == [
            {"participant_id": guest.peer_id, "key": seat_key("guest")},
            {"participant_id": second.peer_id, "key": seat_key("host")},
        ]
        assert keys_of(opener)[-1]["seats"][0]["key"] == keys_of(opener)[-1]["seats"][-1]["key"]

    async def test_a_room_with_no_table_is_sent_no_keys(self, link):
        """ST-18."""
        host, opener, _guest = await host_opener_and_guest(link)

        late = await link.join("late", host.room_id)

        assert [keys_of(member) for member in (host, opener, late)] == [[], [], []]

    async def test_a_detached_table_sends_no_keys_to_a_seat_that_joins_later(self, link):
        """ST-18."""
        host, opener, _guest = await host_opener_and_guest(link)
        await attach(opener)
        await detach(opener, tables(host)[-1]["attachment"])
        before = len(keys_of(host))

        late = await link.join("late", host.room_id)

        assert (len(keys_of(host)), keys_of(late)) == (before, [])


AGENT_ID = "own-account-agent"


def agent_listed():
    """The agents a keys frame lists while the one agent of an account of its own is in the room."""
    return [{"agent_id": AGENT_ID, "key": seat_key("agent-account")}]


@pytest.mark.asyncio
class TestAgentKeys:
    async def test_an_attach_lists_an_own_account_agents_key_and_a_persons_own_agent_has_none(self, link):
        """ST-29."""
        host, opener, guest = await host_opener_and_guest(link)
        await commit_places(link, host.room_id, take=[(AGENT_ID, "agent-account"), ("persons-agent", None)])

        await attach(opener)

        for member in (host, opener, guest):
            assert keys_of(member)[-1]["agents"] == agent_listed()

    async def test_a_place_taken_after_the_attach_sends_every_seat_the_agents_key(self, link):
        """ST-29."""
        host, opener, guest = await host_opener_and_guest(link)
        await attach(opener)

        await commit_places(link, host.room_id, take=[(AGENT_ID, "agent-account")])
        await guest.socket.wait_until(lambda: keys_of(guest)[-1]["agents"])

        for member in (host, opener, guest):
            assert keys_of(member)[-1]["agents"] == agent_listed()

    async def test_a_place_freed_sends_every_seat_the_keys_without_the_agent(self, link):
        """ST-29."""
        host, opener, guest = await host_opener_and_guest(link)
        await commit_places(link, host.room_id, take=[(AGENT_ID, "agent-account")])
        await attach(opener)

        await commit_places(link, host.room_id, release=[AGENT_ID])
        await guest.socket.wait_until(lambda: not keys_of(guest)[-1]["agents"])

        for member in (host, opener, guest):
            assert keys_of(member)[-1]["agents"] == []


@pytest.mark.asyncio
class TestKeysUnderTheAttachedAppsName:
    @pytest.fixture
    def stage(self):
        return StageTransitions([SKAT, CHESS], ISSUER)

    async def test_a_table_of_the_second_app_has_its_keys_under_that_apps_label(self, link):
        """ST-17."""
        host, opener, guest = await host_opener_and_guest(link)

        await attach(opener, f"{CHESS.origin}/t/{TABLE_ID}")

        assert keys_of(host)[-1]["seats"] == [
            {"participant_id": browser.peer_id, "key": person_key(CHESS.name, ISSUER, browser.name, TABLE_ID)}
            for browser in (host, opener, guest)
        ]
