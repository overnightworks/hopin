from typing import TYPE_CHECKING, Any

import pytest
from design.words import text as kit_text
from playwright.sync_api import Page, expect
from speech_client.wire import RefusalCode

from hopin.words import text
from tests.e2e.support.dialed_agent import (
    AGENT_HEARING_SWITCH,
    EAR_MARKS,
    OWN_TILE,
    PERSON_TILE,
    ear_mark,
    person_name_on,
    room_of_link,
)
from tests.e2e.support.hearing_hops import Hops, settle, until
from tests.e2e.support.people import FORM_FACTORS
from tests.support.fake_speech import a_sentence, refused_with

if TYPE_CHECKING:
    from collections.abc import Callable

    from tests.e2e.support.participation_scene import Scene
    from tests.e2e.support.server import RunningServer
    from tests.support.fake_speech import FakeSpeech, Session

pytestmark = [pytest.mark.e2e, pytest.mark.page_clock]

SWITCH = AGENT_HEARING_SWITCH
MUTE = "#muteBtn"
SENTENCE = "Guten Tag"
WAKE_SECONDS = 20
# The capture builds its audio context inside speech's package; the worklet node it streams through names it.
RECORD_CAPTURE_CONTEXTS = """
() => {
    window.captureContexts = [];
    const NativeWorkletNode = window.AudioWorkletNode;
    window.AudioWorkletNode = class extends NativeWorkletNode {
        constructor(context, ...rest) {
            super(context, ...rest);
            window.captureContexts.push(context);
        }
    };
}
"""
STOP_THE_CAPTURE_CONTEXT = "(index) => window.captureContexts[index].suspend()"


@pytest.fixture
def e2e_server(speaking_server: RunningServer) -> RunningServer:
    return speaking_server


class Sponsor:
    """The owner of the agent a member added, whose switch starts off, and the hops the pages of the call open: the
    sponsor's, and each of the two other people's."""

    def __init__(self, scene: Scene, member_of: Callable[[Page], Any], speech: FakeSpeech) -> None:
        self.scene = scene
        self.page = scene.owner
        self.agent = scene.agent
        self.hops = Hops()
        self.hops.watch(self.page)
        self.others_hops = [Hops(), Hops()]
        for other, hops in zip((scene.host, scene.member), self.others_hops, strict=True):
            hops.watch(other)
        self.name = member_of(self.page).account.username
        self.room = room_of_link(scene.link)
        self.speech = speech
        self.sessions_before = len(speech.sessions)
        scene.member_adds_and_the_agent_accepts()
        self.agent.listen()

    def press_the_switch(self) -> None:
        self.page.locator(SWITCH).click()

    def session(self, number: int) -> Session:
        return self.speech.sessions.wait_for(self.sessions_before + number)

    def heard(self) -> list[tuple[str, str, str, bool]]:
        return [(line.kind, line.name, line.text, line.spoken) for line in self.agent.window(self.room).entries]


@pytest.fixture
def sponsor(
    scene_of: Callable[[dict[str, Any]], Scene],
    member_of: Callable[[Page], Any],
    fake_speech: FakeSpeech,
    form_factor: dict[str, Any],
) -> Sponsor:
    return Sponsor(scene_of(form_factor), member_of, fake_speech)


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_the_sponsors_sentence_reaches_the_agent_and_no_one_else_opens_a_hop(sponsor: Sponsor) -> None:
    """CALL-59: While the switch is off the sponsor's browser opens no hop; with the switch and the microphone on it
    sends the microphone's sound and the agent reads the sentence the speech service finds in it as a spoken line of
    kind person under the sponsor's name; no other person, whose microphone is on too, opens a hop."""
    settle(sponsor.page)
    assert sponsor.hops.opened == []

    sponsor.press_the_switch()
    session = sponsor.session(1)
    session.wait_for_audio(1)
    for event in a_sentence(SENTENCE):
        session.say(event)

    assert sponsor.agent.woken_by_window_within(sponsor.room, WAKE_SECONDS)
    assert sponsor.heard() == [("person", sponsor.name, SENTENCE, True)]
    until(sponsor.page, lambda: len(sponsor.hops.opened) == 1, "the sponsor's hop")
    settle(sponsor.page)
    assert [hops.opened for hops in sponsor.others_hops] == [[], []]
    assert len(sponsor.hops.opened) == 1


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_the_switch_and_the_microphone_each_end_the_sending_at_once_and_only_both_on_start_it(sponsor: Sponsor) -> None:
    """CALL-59: Turning the switch or the microphone off closes the hop, so the speech service gets no frame after
    it, and the microphone on again opens a new hop only while the switch is on."""
    page = sponsor.page
    sponsor.press_the_switch()
    first = sponsor.session(1)
    first.wait_for_audio(1)

    sponsor.press_the_switch()
    until(page, lambda: sponsor.hops.opened[0].closed, "the hop's close after the switch went off")
    first.wait_until_closed()
    after_the_close = first.audio_appends()
    page.click(MUTE)
    page.click(MUTE)
    settle(page)
    assert (first.audio_appends(), len(sponsor.hops.opened)) == (after_the_close, 1)

    sponsor.press_the_switch()
    until(page, lambda: len(sponsor.hops.opened) == 2, "a new hop after the switch went on")
    second = sponsor.session(2)
    second.wait_for_audio(1)

    page.click(MUTE)
    until(page, lambda: sponsor.hops.opened[1].closed, "the hop's close after the microphone went off")
    second.wait_until_closed()
    after_the_microphone = second.audio_appends()
    settle(page)
    assert (second.audio_appends(), len(sponsor.hops.opened)) == (after_the_microphone, 2)

    page.click(MUTE)
    until(page, lambda: len(sponsor.hops.opened) == 3, "a new hop after the microphone went on")
    sponsor.session(3).wait_for_audio(1)
    expect(page.locator(SWITCH)).to_have_attribute("aria-checked", "true")


def test_a_hop_whose_audio_context_stops_is_opened_once_more_and_a_second_stop_leaves_it_closed(
    sponsor: Sponsor,
) -> None:
    """CALL-59: A capture whose audio context stops after it streamed, as a failed sound device stops it, closes its
    hop and opens a new one that streams; when that one's context stops too, no third hop opens."""
    page = sponsor.page
    page.evaluate(RECORD_CAPTURE_CONTEXTS)
    sponsor.press_the_switch()
    sponsor.session(1).wait_for_audio(1)

    page.evaluate(STOP_THE_CAPTURE_CONTEXT, 0)
    until(page, lambda: sponsor.hops.opened[0].closed, "the hop's close after its audio context stopped")
    until(page, lambda: len(sponsor.hops.opened) == 2, "a new hop after the audio context stopped")
    sponsor.session(2).wait_for_audio(1)

    page.evaluate(STOP_THE_CAPTURE_CONTEXT, 1)
    until(page, lambda: sponsor.hops.opened[1].closed, "the new hop's close after its audio context stopped")
    settle(page)
    assert len(sponsor.hops.opened) == 2


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_a_busy_service_shows_not_hearing_in_every_seat_and_the_hop_opens_once_more_after_its_retry_after(
    sponsor: Sponsor, fake_speech: FakeSpeech
) -> None:
    """CALL-59, CALL-368, CALL-372: A busy speech service puts the sponsor's marks and switch, and the marks every other
    seat sees, in the not-hearing look with the busy reason; at its Retry-After the look goes and the sponsor's page
    opens the hop once more, which then streams."""
    reason = text("de", "tile.notHearingBusy")
    name = sponsor.agent.name
    fake_speech.refusal = refused_with(RefusalCode.BUSY, headers=(("Retry-After", "1"),))
    try:
        sponsor.press_the_switch()

        own = ear_mark(sponsor.page.locator(OWN_TILE), name, reason=reason)
        expect(own).to_be_visible()
        for other in (sponsor.scene.host, sponsor.scene.member):
            tile = other.locator(f"{PERSON_TILE}:has({EAR_MARKS})")
            expect(ear_mark(tile, name, person_name_on(tile), reason=reason)).to_be_visible()
        expect(sponsor.page.locator(SWITCH)).to_have_accessible_description(
            kit_text("de", "hearing.switchNotHearing", reason=reason)
        )
    finally:
        fake_speech.refusal = None

    expect(own).to_have_count(0)
    sponsor.session(1).wait_for_audio(1)
