"""What a stage test does through a browser of the call: attach, detach, and read the frames it was sent."""

from hopin.stage.vocabulary import StageSignal
from tests.stage.support.tables import TABLE_LINK


def frames_of(browser, signal):
    """The frames of one signal the browser was sent, without their sequence numbers, which are the seat's own."""
    return [{key: value for key, value in frame.items() if key != "seq"} for frame in browser.frames(signal)]


def tables(browser):
    return frames_of(browser, StageSignal.STAGE_TABLE)


def keys_of(browser):
    return frames_of(browser, StageSignal.STAGE_KEYS)


async def attach(browser, link=TABLE_LINK):
    await browser.say({"type": StageSignal.STAGE_ATTACH.value, "link": link})


async def detach(browser, attachment):
    await browser.say({"type": StageSignal.STAGE_DETACH.value, "attachment": attachment})


async def host_opener_and_guest(link):
    host = await link.join("host")
    opener = await link.join("opener", host.room_id)
    guest = await link.join("guest", host.room_id)
    return host, opener, guest


def states(browser):
    return frames_of(browser, StageSignal.STAGE_STATE)


async def post_state(browser, attachment, state="the state", age_ms=0):
    await browser.say(
        {"type": StageSignal.STAGE_STATE.value, "attachment": attachment, "state": state, "age_ms": age_ms}
    )
