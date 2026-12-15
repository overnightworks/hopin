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
    from collections.abc import Callable, Iterator

    from tests.e2e.support.participation_scene import Scene
    from tests.support.fake_speech import FakeSpeech, Session

pytestmark = [pytest.mark.e2e, pytest.mark.page_clock, pytest.mark.speaking]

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


class Owner:
    """The owner of the agent a member added, whose switch starts off, and the hops the pages of the call open: the
    owner's, the host's and the member's, whose switch starts on and whose page opens its hop at once; a busy service
    refuses that hop, which the page has then opened and not kept."""

    def __init__(
        self, scene: Scene, member_of: Callable[[Page], Any], speech: FakeSpeech, *, member_is_heard: bool = True
    ) -> None:
        self.scene = scene
        self.page = scene.owner
        self.agent = scene.agent
        self.hops = Hops()
        self.hops.watch(self.page)
        self.host_hops = Hops()
        self.host_hops.watch(scene.host)
        self.member_hops = Hops()
        self.member_hops.watch(scene.member)
        self.name = member_of(self.page).account.username
        self.room = room_of_link(scene.link)
        self.speech = speech
        self.sessions_before = len(speech.sessions)
        scene.member_adds_and_the_agent_accepts()
        self.agent.listen()
        if member_is_heard:
            until(scene.member, lambda: len(self.member_hops.open_ones()) == 1, "the member's hop")
        else:
            until(scene.member, lambda: len(self.member_hops.opened) >= 1, "the member's refused hop")

    def press_the_switch(self) -> None:
        self.page.locator(SWITCH).click()

    def member_is_heard_no_more(self) -> None:
        """The member switches its own switch off, so the owner is the one seat a mark or a hop is left for."""
        self.scene.member.keyboard.press("Escape")  # the adder's more menu is still open over the tile
        self.scene.member.locator(SWITCH).click()
        until(self.scene.member, lambda: self.member_hops.opened[0].closed, "the member's hop to close")
        self.speech.sessions.wait_for(self.sessions_before + 1).wait_until_closed()

    def session(self, number: int) -> Session:
        """The owner's `number`th session: the member's, which opened first, is the one before them."""
        return self.speech.sessions.wait_for(self.sessions_before + 1 + number)

    def heard(self) -> list[tuple[str, str, str, bool]]:
        return [(line.kind, line.name, line.text, line.spoken) for line in self.agent.window(self.room).entries]


@pytest.fixture
def owner(
    scene_of: Callable[[dict[str, Any]], Scene],
    member_of: Callable[[Page], Any],
    fake_speech: FakeSpeech,
    form_factor: dict[str, Any],
) -> Owner:
    return Owner(scene_of(form_factor), member_of, fake_speech)


@pytest.fixture
def owner_of_a_busy_service(
    scene_of: Callable[[dict[str, Any]], Scene],
    member_of: Callable[[Page], Any],
    fake_speech: FakeSpeech,
    form_factor: dict[str, Any],
) -> Iterator[Owner]:
    """The owner of an agent a member adds while the service is busy, which refuses the member's hop; the refusal
    stands until the test clears it."""
    fake_speech.refusal = refused_with(RefusalCode.BUSY, headers=(("Retry-After", "1"),))
    try:
        yield Owner(scene_of(form_factor), member_of, fake_speech, member_is_heard=False)
    finally:
        fake_speech.refusal = None


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_a_person_who_turns_the_switch_on_is_heard_and_a_person_whose_switch_is_off_opens_no_hop(owner: Owner) -> None:
    """CALL-59, CALL-284, CALL-418: While the switch is off a person's browser opens no hop; with the switch and the
    microphone on it sends the microphone's sound and the agent reads the sentence the speech service finds in it as a
    spoken line of kind person under that person's name; the member who added the agent has its switch on from the
    start and opens its one hop, the host, whose switch stays off, opens none."""
    settle(owner.page)
    assert owner.hops.opened == []

    owner.press_the_switch()
    session = owner.session(1)
    session.wait_for_audio(1)
    for event in a_sentence(SENTENCE):
        session.say(event)

    assert owner.agent.woken_by_window_within(owner.room, WAKE_SECONDS)
    assert owner.heard() == [("person", owner.name, SENTENCE, True)]
    until(owner.page, lambda: len(owner.hops.opened) == 1, "the owner's hop")
    settle(owner.page)
    assert (owner.host_hops.opened, len(owner.member_hops.opened), len(owner.hops.opened)) == ([], 1, 1)


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_the_switch_and_the_microphone_each_end_the_sending_at_once_and_only_both_on_start_it(owner: Owner) -> None:
    """CALL-59, CALL-419, CALL-421: Turning the switch or the microphone off closes the hop, so the speech
    service gets no frame after it, and the microphone on again opens a new hop only while the switch is on."""
    page = owner.page
    owner.press_the_switch()
    first = owner.session(1)
    first.wait_for_audio(1)

    owner.press_the_switch()
    until(page, lambda: owner.hops.opened[0].closed, "the hop's close after the switch went off")
    first.wait_until_closed()
    after_the_close = first.audio_appends()
    page.click(MUTE)
    page.click(MUTE)
    settle(page)
    assert (first.audio_appends(), len(owner.hops.opened)) == (after_the_close, 1)

    owner.press_the_switch()
    until(page, lambda: len(owner.hops.opened) == 2, "a new hop after the switch went on")
    second = owner.session(2)
    second.wait_for_audio(1)

    page.click(MUTE)
    until(page, lambda: owner.hops.opened[1].closed, "the hop's close after the microphone went off")
    second.wait_until_closed()
    after_the_microphone = second.audio_appends()
    settle(page)
    assert (second.audio_appends(), len(owner.hops.opened)) == (after_the_microphone, 2)

    page.click(MUTE)
    until(page, lambda: len(owner.hops.opened) == 3, "a new hop after the microphone went on")
    owner.session(3).wait_for_audio(1)
    expect(page.locator(SWITCH)).to_have_attribute("aria-checked", "true")


def test_a_hop_whose_audio_context_stops_is_opened_once_more_and_a_second_stop_leaves_it_closed(
    owner: Owner,
) -> None:
    """CALL-59, CALL-424: A capture whose audio context stops after it streamed, as a failed sound device stops it,
    closes its hop and opens a new one that streams; when that one's context stops too, no third hop opens."""
    page = owner.page
    page.evaluate(RECORD_CAPTURE_CONTEXTS)
    owner.press_the_switch()
    owner.session(1).wait_for_audio(1)

    page.evaluate(STOP_THE_CAPTURE_CONTEXT, 0)
    until(page, lambda: owner.hops.opened[0].closed, "the hop's close after its audio context stopped")
    until(page, lambda: len(owner.hops.opened) == 2, "a new hop after the audio context stopped")
    owner.session(2).wait_for_audio(1)

    page.evaluate(STOP_THE_CAPTURE_CONTEXT, 1)
    until(page, lambda: owner.hops.opened[1].closed, "the new hop's close after its audio context stopped")
    settle(page)
    assert len(owner.hops.opened) == 2


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_a_busy_service_shows_not_hearing_in_every_seat_and_the_hop_opens_once_more_after_its_retry_after(
    owner: Owner, fake_speech: FakeSpeech
) -> None:
    """CALL-59, CALL-368, CALL-372: A busy speech service puts the owner's marks and switch, and the marks every other
    seat sees, in the not-hearing look with the busy reason; at its Retry-After the look goes and the owner's page
    opens the hop once more, which then streams. The member, whose switch starts on, has turned it off first, so the
    owner is the one seat heard."""
    reason = text("de", "tile.notHearingBusy")
    name = owner.agent.name
    owner.member_is_heard_no_more()
    fake_speech.refusal = refused_with(RefusalCode.BUSY, headers=(("Retry-After", "1"),))
    try:
        owner.press_the_switch()

        own = ear_mark(owner.page.locator(OWN_TILE), name, reason=reason)
        expect(own).to_be_visible()
        for other in (owner.scene.host, owner.scene.member):
            tile = other.locator(f"{PERSON_TILE}:has({EAR_MARKS})")
            expect(ear_mark(tile, name, person_name_on(tile), reason=reason)).to_be_visible()
        expect(owner.page.locator(SWITCH)).to_have_accessible_description(
            kit_text("de", "hearing.switchNotHearing", reason=reason)
        )
    finally:
        fake_speech.refusal = None

    expect(own).to_have_count(0)
    owner.session(1).wait_for_audio(1)


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_a_member_whose_hop_a_busy_service_refuses_shows_not_hearing_in_every_seat_and_is_heard_after_its_retry_after(
    owner_of_a_busy_service: Owner, fake_speech: FakeSpeech
) -> None:
    """CALL-59, CALL-284, CALL-368, CALL-372: The member who added the agent starts on, and its default-on hop is
    refused busy: its own switch and mark, and the mark on its tile in every other seat, show the not-hearing look
    with the busy reason, while the owner's and the host's switches stay off; when the refusal clears, the look goes
    and the member's page opens the hop once more, which then streams."""
    owner = owner_of_a_busy_service
    scene = owner.scene
    reason = text("de", "tile.notHearingBusy")
    name = owner.agent.name

    own = ear_mark(scene.member.locator(OWN_TILE), name, reason=reason)
    expect(own).to_be_visible()
    expect(scene.member.locator(SWITCH)).to_have_accessible_description(
        kit_text("de", "hearing.switchNotHearing", reason=reason)
    )
    for other in (scene.host, scene.owner):
        tile = other.locator(f"{PERSON_TILE}:has({EAR_MARKS})")
        expect(ear_mark(tile, name, person_name_on(tile), reason=reason)).to_be_visible()
    expect(scene.owner.locator(SWITCH)).to_have_attribute("aria-checked", "false")

    fake_speech.refusal = None

    expect(own).to_have_count(0)
    until(scene.member, lambda: len(owner.member_hops.open_ones()) == 1, "the member's hop after the refusal cleared")
    owner.speech.sessions.wait_for(owner.sessions_before + 1).wait_for_audio(1)
    assert owner.hops.opened == []
