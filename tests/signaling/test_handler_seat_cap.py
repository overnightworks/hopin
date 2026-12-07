import pytest

from hopin.config.constants import ErrorReason, SignalType
from tests.signaling.support.browsers import connect
from tests.support.signaling_fakes import ROOM_LIMIT, text_frame

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

EXTRA_GUESTS = 3


class TestSeatCap:
    async def test_concurrent_joins_seat_exactly_the_room_limit_and_refuse_the_rest_as_full(self, link, call_store):
        host = await link.join("host1")
        room_id = host.socket.sent[0]["room_id"]
        guests = [await connect(link, f"guest{index}") for index in range(ROOM_LIMIT + EXTRA_GUESTS)]

        for guest in guests:
            guest.socket.push(text_frame({"type": SignalType.JOIN.value, "room_id": room_id}))
        for guest in guests:
            await link.settle(guest.socket)

        assert len((await call_store.get_room(room_id)).participants) == ROOM_LIMIT
        refusals = [frame for guest in guests for frame in guest.frames(SignalType.ERROR)]
        assert [frame["reason"] for frame in refusals] == [ErrorReason.FULL.value] * (EXTRA_GUESTS + 1)
