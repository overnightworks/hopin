import pytest
import structlog.testing

from hopin.config.constants import SignalType
from hopin.stage.vocabulary import AGE_MAX_MS, STATE_MAX_BYTES, StageSignal
from tests.signaling.support.browsers import clear_sent
from tests.stage.support.attaching import attach, detach, host_opener_and_guest, post_state, states, tables
from tests.stage.support.tables import OTHER_TABLE_LINK
from tests.support.signaling_fakes import account_named, text_frame

pytestmark = pytest.mark.integration


async def broken_write(_text):
    raise RuntimeError("a write that broke")


async def opened_table(link):
    """A call of a host, an opener whose table is shown and a guest, with what the attach told forgotten."""
    host, opener, guest = await host_opener_and_guest(link)
    await attach(opener)
    attachment = tables(host)[-1]["attachment"]
    clear_sent(host, opener, guest)
    return host, opener, guest, attachment


def errors_of(browser):
    return [frame["reason"] for frame in browser.frames(SignalType.ERROR)]


@pytest.mark.asyncio
class TestRelay:
    async def test_the_opener_s_state_reaches_every_other_seat_unchanged_and_not_its_own(self, link):
        """ST-32."""
        host, opener, guest, attachment = await opened_table(link)

        await post_state(opener, attachment, "ä{}\n", 1234)

        expected = [{"type": StageSignal.STAGE_STATE.value, "attachment": attachment, "state": "ä{}\n", "age_ms": 1234}]
        assert (states(host), states(guest), states(opener)) == (expected, expected, [])

    @pytest.mark.parametrize(
        ("state", "age_ms"),
        [("x", 0), ("x", AGE_MAX_MS), ("é" * (STATE_MAX_BYTES // 2), 5), ("x" * STATE_MAX_BYTES, 5)],
        ids=["youngest", "oldest", "the bound in two-byte letters", "the bound in one-byte letters"],
    )
    async def test_a_state_and_an_age_on_the_bounds_are_relayed(self, link, state, age_ms):
        """ST-32."""
        host, opener, _guest, attachment = await opened_table(link)

        await post_state(opener, attachment, state, age_ms)

        assert [(frame["state"], frame["age_ms"]) for frame in states(host)] == [(state, age_ms)]

    @pytest.mark.parametrize(
        "fields",
        [
            {"attachment": "1"},
            {"attachment": True},
            {"attachment": 1.5},
            {"attachment": None},
            {"state": None},
            {"state": 7},
            {"age_ms": -1},
            {"age_ms": AGE_MAX_MS + 1},
            {"age_ms": 1.5},
            {"age_ms": "5"},
            {"age_ms": True},
        ],
        ids=lambda fields: "-".join(f"{name}={value!r}" for name, value in fields.items()),
    )
    async def test_a_state_of_the_wrong_shape_is_an_invalid_message_and_reaches_no_seat(self, link, fields):
        """ST-32."""
        host, opener, guest, attachment = await opened_table(link)

        await opener.say(
            {"type": StageSignal.STAGE_STATE.value, "attachment": attachment, "state": "x", "age_ms": 0} | fields
        )

        assert (errors_of(opener), states(host), states(guest)) == (["invalid_message"], [], [])

    @pytest.mark.parametrize("missing", ["attachment", "state", "age_ms"])
    async def test_a_state_that_lacks_a_field_is_an_invalid_message(self, link, missing):
        """ST-32."""
        host, opener, _guest, attachment = await opened_table(link)
        frame = {"type": StageSignal.STAGE_STATE.value, "attachment": attachment, "state": "x", "age_ms": 0}

        await opener.say({name: value for name, value in frame.items() if name != missing})

        assert (errors_of(opener), states(host)) == (["invalid_message"], [])

    @pytest.mark.parametrize(
        "state",
        ["", "x" * (STATE_MAX_BYTES + 1), "é" * (STATE_MAX_BYTES // 2 + 1), "\ud800"],
        ids=["empty", "one byte too many", "two-byte letters over the bound", "a lone surrogate"],
    )
    async def test_a_state_that_is_no_one_to_one_thousand_and_twenty_four_utf8_bytes_is_dropped_unanswered(
        self, link, state
    ):
        """ST-32."""
        host, opener, guest, attachment = await opened_table(link)

        await post_state(opener, attachment, state)

        assert (opener.sockets[-1].sent, states(host), states(guest)) == ([], [], [])

    async def test_a_state_of_a_seat_that_did_not_bring_the_table_is_dropped_unanswered(self, link):
        """ST-32."""
        host, opener, guest, attachment = await opened_table(link)

        await post_state(guest, attachment)
        await post_state(host, attachment)

        assert (states(host), states(opener), states(guest), guest.sockets[-1].sent, host.sockets[-1].sent) == (
            [],
            [],
            [],
            [],
            [],
        )

    async def test_a_state_for_another_attachment_is_dropped_unanswered(self, link):
        """ST-32."""
        host, opener, _guest, attachment = await opened_table(link)

        await post_state(opener, attachment + 1)

        assert (states(host), opener.sockets[-1].sent) == ([], [])

    async def test_a_state_while_no_table_is_shown_is_dropped_unanswered(self, link):
        """ST-32."""
        host, opener, _guest = await host_opener_and_guest(link)
        clear_sent(host, opener)

        await post_state(opener, 1)

        assert (states(host), opener.sockets[-1].sent) == ([], [])

    async def test_a_state_from_a_seat_in_no_call_gets_no_answer(self, link):
        """ST-32."""
        socket = await link.open(account_named("stranger"))

        socket.push(text_frame({"type": StageSignal.STAGE_STATE.value, "attachment": 1, "state": 1, "seq": 1}))
        await link.settle(socket)

        assert socket.sent == []

    async def test_a_follower_whose_write_breaks_does_not_stop_the_state_for_the_rest_and_is_logged_by_error_type(
        self, link
    ):
        """ST-32."""
        host, opener, guest, attachment = await opened_table(link)
        guest.socket.send_text = broken_write

        with structlog.testing.capture_logs() as logs:
            await post_state(opener, attachment, "secret state")

        failures = [log for log in logs if log["event"] == "stage_state.failed"]
        assert (len(states(host)), opener.socket.closed_with, [log["error_type"] for log in failures]) == (
            1,
            None,
            ["RuntimeError"],
        )
        assert "secret state" not in repr(logs)


@pytest.mark.asyncio
class TestTheLogKeepsTheNewest:
    async def test_a_seat_that_resumes_is_replayed_the_newest_state_alone(self, link):
        """ST-32."""
        _host, opener, guest, attachment = await opened_table(link)
        await guest.drop()

        await post_state(opener, attachment, "first")
        await post_state(opener, attachment, "second")
        await guest.resume()
        await guest.accept_resumption()

        assert [frame["state"] for frame in states(guest)] == ["second"]

    async def test_a_seat_that_joins_later_is_replayed_no_state_so_the_opener_s_page_sends_it_again(self, link):
        """ST-34."""
        host, opener, _guest, attachment = await opened_table(link)
        await post_state(opener, attachment)

        late = await link.join("late", host.room_id)

        assert states(late) == []


@pytest.mark.asyncio
class TestTheRelayEnds:
    async def test_a_detach_drops_the_state_from_every_log_and_a_later_state_for_it_is_dropped(self, link):
        """ST-36."""
        host, opener, guest, attachment = await opened_table(link)
        await guest.drop()
        await post_state(opener, attachment)

        await detach(opener, attachment)
        await post_state(opener, attachment, "after")
        await guest.resume()
        await guest.accept_resumption()

        assert (states(guest), [frame["state"] for frame in states(host)]) == ([], ["the state"])

    async def test_a_table_attached_again_starts_without_the_state_of_the_old(self, link):
        """ST-36."""
        _host, opener, guest, attachment = await opened_table(link)
        await post_state(opener, attachment)
        await detach(opener, attachment)
        clear_sent(guest)

        await attach(opener, OTHER_TABLE_LINK)

        assert states(guest) == []

    async def test_the_opener_leaving_for_good_drops_its_state_from_every_log_and_no_seat_relays_afterwards(self, link):
        """ST-36."""
        host, opener, guest, attachment = await opened_table(link)
        await guest.drop()
        await post_state(opener, attachment)

        await opener.drop(1000)
        await post_state(host, attachment, "from the host")
        await guest.resume()
        await guest.accept_resumption()

        assert (states(guest), [frame["state"] for frame in states(host)]) == ([], ["the state"])
