"""What the feature-level tests share about a joined agent's chat window."""

from hopin.config.constants import SignalType
from hopin.participation.vocabulary import ParticipationSignal
from tests.participation.support.people import person_named, room_of


def chat(text):
    return {"type": ParticipationSignal.LINE_FOR_AGENTS.value, "text": text}


async def dial(participation, browser, name="Claude"):
    return await participation.dial_in(person_named(browser.name), room_of(browser), name)


def window_of(participation, browser):
    return participation.read_window(person_named(browser.name), room_of(browser))


def said(speaker, listener, text):
    """The speaker's line for the agents, once the server has taken it: the frames a seat sends are taken in order, so
    the media state sent after it is heard by the other seat only then."""
    speaker.send(chat(text))
    speaker.send({"type": SignalType.MEDIA_STATE.value, "audio": True, "video": True})
    listener.frame_of_type(SignalType.MEDIA_STATE.value)
