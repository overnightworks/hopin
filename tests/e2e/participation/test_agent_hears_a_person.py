from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from design.words import text as kit_text
from playwright.sync_api import Page, expect
from speech_client.testing import RefusalAnswer, Say, SessionAnswer
from speech_client.wire import RefusalCode, refusal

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
from tests.e2e.support.mesh_pair import CLOCK_PAUSE_LEAD, SignalingTap, cut_signaling, resume_signaling
from tests.e2e.support.people import DESKTOP, FORM_FACTORS
from tests.support.hearing_socket import a_sentence, audio_appends, session_number, wait_for_audio
from tests.support.waiting import wait_for

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from playwright.sync_api import Locator, WebSocketRoute
    from speech_client.testing import FakeSpeechService, ServedSession

    from tests.e2e.support.participation_scene import Scene


pytestmark = [pytest.mark.e2e, pytest.mark.page_clock, pytest.mark.speaking]

SWITCH = AGENT_HEARING_SWITCH
MUTE = "#muteBtn"
BUSY = "tile.notHearingBusy"
FAILED = "tile.notHearingFailed"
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
# A browser that cannot make an audio context: the capture's own refusal, before it opens any socket.
REFUSE_THE_CAPTURE_CONTEXT = """
() => {
    window.AudioContext = class {
        constructor() {
            throw new Error("no sound device");
        }
    };
}
"""
SOCKET_CLOSED_BY_THE_SERVER_ERROR = 1011


class Owner:
    """The owner of the agent a member added, whose switch starts off, and the hops the pages of the call open: the
    owner's, the host's and the member's, whose switch starts on and whose page opens its hop at once; a busy service
    refuses that hop, which the page has then opened and not kept."""

    def __init__(
        self, scene: Scene, member_of: Callable[[Page], Any], speech: FakeSpeechService, *, member_is_heard: bool = True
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
        member_session = session_number(self.speech, self.sessions_before + 1)
        wait_for(lambda: member_session.closed)

    def shows_not_hearing(self, unheard: Page, others: tuple[Page, ...], reason_key: str) -> Locator:
        """The unheard seat's mark and switch, and its tile's mark in each of the other seats, show the not-hearing look
        with the reason the catalog key names; the seat's own mark, which goes when the look does."""
        reason = text("de", reason_key)
        own = ear_mark(unheard.locator(OWN_TILE), self.agent.name, reason=reason)
        expect(own).to_be_visible()
        expect(unheard.locator(SWITCH)).to_have_accessible_description(
            kit_text("de", "hearing.switchNotHearing", reason=reason)
        )
        for other in others:
            tile = other.locator(f"{PERSON_TILE}:has({EAR_MARKS})")
            expect(ear_mark(tile, self.agent.name, person_name_on(tile), reason=reason)).to_be_visible()
        return own

    def session(self, number: int) -> ServedSession:
        """The owner's `number`th session: the member's, which opened first, is the one before them."""
        return session_number(self.speech, self.sessions_before + 1 + number)

    def heard(self) -> list[tuple[str, str, str, bool]]:
        return [(line.kind, line.name, line.text, line.spoken) for line in self.agent.window(self.room).entries]


@pytest.fixture
def owner(
    scene_of: Callable[[dict[str, Any]], Scene],
    member_of: Callable[[Page], Any],
    fake_speech: FakeSpeechService,
    form_factor: dict[str, Any],
) -> Owner:
    return Owner(scene_of(form_factor), member_of, fake_speech)


class BusyService:
    """The speech service's refusal of every new hop as busy, with a Retry-After of one second."""

    def __init__(self, speech: FakeSpeechService) -> None:
        self.speech = speech

    def refuse(self) -> None:
        self.speech.answer_upgrades(RefusalAnswer(refusal(RefusalCode.BUSY), retry_after_seconds=1))

    def clear(self) -> None:
        self.speech.answer_upgrades(SessionAnswer())


@pytest.fixture
def busy_service(fake_speech: FakeSpeechService) -> Iterator[BusyService]:
    """The service's refusal, which the shared fake does not outlive the test with."""
    service = BusyService(fake_speech)
    try:
        yield service
    finally:
        service.clear()


@pytest.fixture
def owner_of_a_busy_service(
    scene_of: Callable[[dict[str, Any]], Scene],
    member_of: Callable[[Page], Any],
    fake_speech: FakeSpeechService,
    busy_service: BusyService,
    form_factor: dict[str, Any],
) -> Owner:
    """The owner of an agent a member adds while the service is busy, which refuses the member's hop; the refusal
    stands until the test clears it."""
    busy_service.refuse()
    return Owner(scene_of(form_factor), member_of, fake_speech, member_is_heard=False)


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
    wait_for_audio(session, 1)
    session.play(Say(*a_sentence(SENTENCE)))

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
    wait_for_audio(first, 1)

    owner.press_the_switch()
    until(page, lambda: owner.hops.opened[0].closed, "the hop's close after the switch went off")
    wait_for(lambda: first.closed)
    after_the_close = audio_appends(first)
    page.click(MUTE)
    page.click(MUTE)
    settle(page)
    assert (audio_appends(first), len(owner.hops.opened)) == (after_the_close, 1)

    owner.press_the_switch()
    until(page, lambda: len(owner.hops.opened) == 2, "a new hop after the switch went on")
    second = owner.session(2)
    wait_for_audio(second, 1)

    page.click(MUTE)
    until(page, lambda: owner.hops.opened[1].closed, "the hop's close after the microphone went off")
    wait_for(lambda: second.closed)
    after_the_microphone = audio_appends(second)
    settle(page)
    assert (audio_appends(second), len(owner.hops.opened)) == (after_the_microphone, 2)

    page.click(MUTE)
    until(page, lambda: len(owner.hops.opened) == 3, "a new hop after the microphone went on")
    wait_for_audio(owner.session(3), 1)
    expect(page.locator(SWITCH)).to_have_attribute("aria-checked", "true")


@pytest.fixture
def signaling_tap() -> SignalingTap:
    return SignalingTap()


@pytest.fixture
def owner_on_a_tapped_socket(
    scene_of: Callable[..., Scene],
    member_of: Callable[[Page], Any],
    fake_speech: FakeSpeechService,
    signaling_tap: SignalingTap,
) -> Owner:
    """An owner whose signaling socket the test can cut, on a page whose clock stands until the test moves it."""

    def tap(page: Page) -> None:
        page.route_web_socket("**/ws", signaling_tap.relay)

    owner = Owner(scene_of(DESKTOP, before_owner_joins=tap), member_of, fake_speech)
    owner.page.clock.pause_at(datetime.now(tz=UTC) + CLOCK_PAUSE_LEAD)
    return owner


def test_a_person_whose_signaling_connection_drops_and_returns_is_heard_again_without_touching_anything(
    owner_on_a_tapped_socket: Owner, signaling_tap: SignalingTap
) -> None:
    """CALL-443, CALL-445, CALL-362, CALL-471: Cutting the signaling connection parks the seat, which ends its hop and
    refuses the one the page opens in its place, and takes the seat's marks away, on its own tile too; once the session
    is live again the page opens a hop by itself, the speech service hears the person, and every seat's mark shows the
    person heard."""
    owner = owner_on_a_tapped_socket
    page, others = owner.page, (owner.scene.host, owner.scene.member)
    owner.member_is_heard_no_more()
    owner.press_the_switch()
    until(page, lambda: len(owner.hops.opened) == 1, "the owner's hop")  # pumping the page relays its tapped socket
    wait_for_audio(owner.session(1), 1)

    cut_signaling(signaling_tap, page)
    until(page, lambda: len(owner.hops.opened) == 2 and not owner.hops.open_ones(), "the parked seat's refused hop")
    for other in others:
        expect(other.locator(f"{PERSON_TILE}:has({EAR_MARKS})")).to_have_count(0)
    expect(page.locator(OWN_TILE).locator(EAR_MARKS)).to_have_count(0)
    resume_signaling(page)

    until(page, lambda: len(owner.hops.open_ones()) == 1, "a hop after the session turned live")
    session = owner.session(2)
    wait_for_audio(session, 1)
    session.play(Say(*a_sentence(SENTENCE)))
    assert owner.agent.woken_by_window_within(owner.room, WAKE_SECONDS)
    assert owner.heard() == [("person", owner.name, SENTENCE, True)]
    expect(ear_mark(page.locator(OWN_TILE), owner.agent.name)).to_be_visible()
    for other in others:
        tile = other.locator(f"{PERSON_TILE}:has({EAR_MARKS})")
        expect(ear_mark(tile, owner.agent.name, person_name_on(tile))).to_be_visible()
    assert len(owner.hops.opened) == 3


def test_a_hop_whose_audio_context_stops_twice_leaves_the_seat_showing_not_hearing_until_its_microphone_runs_again(
    owner: Owner,
) -> None:
    """CALL-424, CALL-380, CALL-381: A capture whose audio context stops after it streamed, as a failed sound device
    stops it, closes its hop and opens a new one that streams; when that one's context stops too, no third hop opens
    and the owner's marks and switch, and its tile's mark in every other seat, show the not-hearing look; turning the
    microphone off and on opens a capture that streams, and the look goes."""
    page = owner.page
    owner.member_is_heard_no_more()
    page.evaluate(RECORD_CAPTURE_CONTEXTS)
    owner.press_the_switch()
    wait_for_audio(owner.session(1), 1)

    page.evaluate(STOP_THE_CAPTURE_CONTEXT, 0)
    until(page, lambda: owner.hops.opened[0].closed, "the hop's close after its audio context stopped")
    until(page, lambda: len(owner.hops.opened) == 2, "a new hop after the audio context stopped")
    wait_for_audio(owner.session(2), 1)

    page.evaluate(STOP_THE_CAPTURE_CONTEXT, 1)
    until(page, lambda: owner.hops.opened[1].closed, "the new hop's close after its audio context stopped")
    own = owner.shows_not_hearing(page, (owner.scene.host, owner.scene.member), FAILED)
    assert len(owner.hops.opened) == 2

    page.click(MUTE)
    page.click(MUTE)

    expect(own).to_have_count(0)
    until(page, lambda: len(owner.hops.opened) == 3, "a third hop after the microphone went off and on")
    wait_for_audio(owner.session(3), 1)


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_a_busy_service_shows_not_hearing_in_every_seat_and_the_hop_opens_once_more_after_its_retry_after(
    owner: Owner, busy_service: BusyService
) -> None:
    """CALL-59, CALL-368, CALL-372: A busy speech service puts the owner's marks and switch, and the marks every other
    seat sees, in the not-hearing look with the busy reason; at its Retry-After the look goes and the owner's page
    opens the hop once more, which then streams. The member, whose switch starts on, has turned it off first, so the
    owner is the one seat heard."""
    owner.member_is_heard_no_more()
    busy_service.refuse()
    owner.press_the_switch()

    own = owner.shows_not_hearing(owner.page, (owner.scene.host, owner.scene.member), BUSY)
    busy_service.clear()

    expect(own).to_have_count(0)
    wait_for_audio(owner.session(1), 1)


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_a_member_whose_hop_a_busy_service_refuses_shows_not_hearing_in_every_seat_and_is_heard_after_its_retry_after(
    owner_of_a_busy_service: Owner, busy_service: BusyService
) -> None:
    """CALL-59, CALL-284, CALL-368, CALL-372: The member who added the agent starts on, and its default-on hop is
    refused busy: its own switch and mark, and the mark on its tile in every other seat, show the not-hearing look
    with the busy reason, while the owner's and the host's switches stay off; when the refusal clears, the look goes
    and the member's page opens the hop once more, which then streams."""
    owner = owner_of_a_busy_service
    scene = owner.scene

    own = owner.shows_not_hearing(scene.member, (scene.host, scene.owner), BUSY)
    expect(scene.owner.locator(SWITCH)).to_have_attribute("aria-checked", "false")
    expect(scene.host.locator(SWITCH)).to_have_attribute("aria-checked", "false")

    busy_service.clear()

    expect(own).to_have_count(0)
    until(scene.member, lambda: len(owner.member_hops.open_ones()) == 1, "the member's hop after the refusal cleared")
    wait_for_audio(owner.session(0), 1)
    assert (owner.hops.opened, owner.host_hops.opened) == ([], [])


def the_sound_device_fails(owner: Owner) -> None:
    owner.page.evaluate(REFUSE_THE_CAPTURE_CONTEXT)
    owner.press_the_switch()


def the_hearing_socket_never_reaches_the_server(owner: Owner) -> None:
    sockets: list[WebSocketRoute] = []
    owner.page.route_web_socket("**/ws/hearing/**", lambda socket: sockets.append(socket))
    owner.press_the_switch()
    until(owner.page, lambda: len(sockets) == 1, "the page's hearing socket")
    sockets[0].close(code=SOCKET_CLOSED_BY_THE_SERVER_ERROR)


@pytest.mark.parametrize(
    "fail_the_capture",
    [
        pytest.param(the_sound_device_fails, id="the_sound_device_fails"),
        pytest.param(the_hearing_socket_never_reaches_the_server, id="the_hearing_socket_never_reaches_the_server"),
    ],
)
def test_a_capture_that_fails_in_the_browser_shows_not_hearing_in_every_seat(
    owner: Owner, fail_the_capture: Callable[[Owner], None]
) -> None:
    """CALL-380, CALL-381: A capture the browser cannot run, because it has no audio context or its hearing socket
    never reaches the server, reaches no hop of the speech service, and the owner's marks and switch, and its tile's
    mark in every other seat, show the not-hearing look."""
    page = owner.page
    owner.member_is_heard_no_more()
    sessions_before = len(owner.speech.sessions)

    fail_the_capture(owner)

    owner.shows_not_hearing(page, (owner.scene.host, owner.scene.member), FAILED)
    assert len(owner.speech.sessions) == sessions_before


def test_a_browser_that_refuses_audio_contexts_as_the_microphone_returns_shows_not_hearing_in_every_seat(
    owner: Owner,
) -> None:
    """CALL-472, CALL-380: A browser that refuses every audio context when the microphone goes off and on again raises
    no error on the page, opens no new hop, and the owner's marks and switch, and its tile's mark in every other seat,
    show the not-hearing look."""
    page = owner.page
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    owner.member_is_heard_no_more()
    owner.press_the_switch()
    wait_for_audio(owner.session(1), 1)
    page.click(MUTE)
    until(page, lambda: owner.hops.opened[0].closed, "the hop's close after the microphone went off")

    page.evaluate(REFUSE_THE_CAPTURE_CONTEXT)
    page.click(MUTE)

    owner.shows_not_hearing(page, (owner.scene.host, owner.scene.member), FAILED)
    assert (len(owner.hops.opened), errors) == (1, [])
