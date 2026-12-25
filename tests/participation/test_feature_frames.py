"""How participation's real feature and handler take the frames of an agent's switches
and of a look's answer when they come from the wrong seat, name no agent, or are no frame of their form."""

import pytest
from agents.calling import ControlRefusal
from agents.member import PlaceRef, Sense

from hopin.agent.tools import CALL_KIND
from hopin.config.constants import ErrorReason, SignalType
from hopin.participation.vocabulary import ParticipationSignal
from tests.participation.support.people import person_named, room_of
from tests.signaling.support.browsers import Browser
from tests.support.signaling_fakes import account_named

pytestmark = [pytest.mark.integration, pytest.mark.asyncio, pytest.mark.hears]

GUEST = person_named("guest")
HOST = person_named("host")
HEARING = ParticipationSignal.AGENT_HEARING
SEEING = ParticipationSignal.AGENT_SEEING
HEARING_CAPTURE = ParticipationSignal.HEARING_CAPTURE

# Each sense with the frame that switches it.
SENSES = [pytest.param(HEARING, Sense.HEARING, id="hearing"), pytest.param(SEEING, Sense.SEEING, id="seeing")]


def switch(signal, agent_id, *, on):
    return {"type": signal.value, "agent_id": agent_id, "on": on}


def refusals(browser):
    return [frame["reason"] for frame in browser.frames(ParticipationSignal.AGENT_REFUSED)]


def errors(browser):
    return [frame["reason"] for frame in browser.frames(SignalType.ERROR)]


def subjects_with(member_hearing, host, seat, sense):
    """The agents the record says have the sense of the seat's browser."""
    place = PlaceRef(kind=CALL_KIND, id=room_of(host))
    return {principal.sub for principal in member_hearing.sensing(place, seat.peer_id, sense)}


class TestASwitchOfASense:
    async def test_call_302_a_seat_that_does_not_sponsor_the_agent_is_refused_its_seeing_switch(
        self, member_hearing, call
    ):
        """CALL-62 and CALL-302: Only the agent's sponsor has its seeing switch; any other seat, the host included, is
        refused."""
        host, guest, agent, _host_agent = call

        await host.say(switch(SEEING, agent.agent_id, on=True))

        assert (refusals(host), subjects_with(member_hearing, host, guest, Sense.SEEING)) == (
            [ControlRefusal.NOT_ALLOWED.value],
            set(),
        )

    async def test_call_386_a_hearing_frame_from_a_seat_that_does_not_sponsor_the_agent_sets_that_seats_switch_alone(
        self, member_hearing, call
    ):
        """CALL-57 and CALL-386: A seat's hearing frame sets its own switch for the agent, the host's included, and no
        other seat's."""
        host, guest, agent, _host_agent = call

        await host.say(switch(HEARING, agent.agent_id, on=True))

        assert (
            refusals(host),
            subjects_with(member_hearing, host, host, Sense.HEARING),
            subjects_with(member_hearing, host, guest, Sense.HEARING),
        ) == ([], {GUEST.subject, HOST.subject}, {GUEST.subject})

    @pytest.mark.parametrize("signal", [HEARING, SEEING], ids=["hearing", "seeing"])
    async def test_call_57_62_a_switch_of_an_agent_that_is_not_joined_there_is_refused_as_gone(self, call, signal):
        """CALL-57 and CALL-302: A switch frame for an agent that holds no joined place in the seat's room is refused as
        gone."""
        host, _guest, _agent, _host_agent = call

        await host.say(switch(signal, "another-agent", on=True))

        assert refusals(host) == [ControlRefusal.AGENT_UNAVAILABLE.value]

    @pytest.mark.parametrize(("signal", "sense"), SENSES)
    async def test_call_57_62_a_switch_after_the_agent_left_is_refused_and_records_nothing(
        self, participation, member_hearing, call, signal, sense
    ):
        """CALL-57 and CALL-302: A switch frame for an agent that has left is refused and records nothing."""
        host, guest, agent, _host_agent = call
        await participation.leave(GUEST, room_of(host))

        await guest.say(switch(signal, agent.agent_id, on=True))

        assert (refusals(guest), subjects_with(member_hearing, host, guest, sense)) == (
            [ControlRefusal.AGENT_UNAVAILABLE.value],
            set(),
        )


class TestAFrameWithoutItsFields:
    @pytest.mark.parametrize(
        ("signal", "data"),
        [
            pytest.param(signal, data, id=f"{name}-{index}")
            for name, signal, forms in [
                ("hearing", HEARING, [{}, {"agent_id": 7, "on": True}, {"agent_id": "x", "on": "yes"}]),
                ("seeing", SEEING, [{}, {"agent_id": 7, "on": True}, {"agent_id": "x", "on": "yes"}]),
                (
                    "look_part",
                    ParticipationSignal.AGENT_LOOK_PART,
                    [
                        {},
                        {"request_id": 7},
                        {"request_id": "x", "index": "0", "count": 1, "data": "AAAA"},
                        {"request_id": "x", "index": 0, "count": 1},
                    ],
                ),
                ("look_none", ParticipationSignal.AGENT_LOOK_NONE, [{}]),
                (
                    "hearing_capture",
                    HEARING_CAPTURE,
                    [
                        {},
                        {"closed": "yes"},
                        {"closed": 1},
                        {"closed": True, "capture": "1"},
                        {"closed": True, "capture": 0},
                        {"closed": True, "capture": True},
                    ],
                ),
            ]
            for index, data in enumerate(forms)
        ],
    )
    async def test_call_57_62_63_302_383_a_frame_missing_its_agent_request_or_boolean_is_an_invalid_message(
        self, call, signal, data
    ):
        """CALL-57, CALL-302, CALL-63 and CALL-383: A switch names the agent by its id and says on or off as a boolean;
        a look's answer names its request, and a part its index, the count of parts and its data; a capture report says
        closed or open as a boolean and names its capture, if at all, as a positive integer."""
        _host, guest, _agent, _host_agent = call

        await guest.say({"type": signal.value, **data})

        assert errors(guest) == [ErrorReason.INVALID_MESSAGE.value]


REFUSED_AS_GONE = [(ParticipationSignal.AGENT_REFUSED.value, ControlRefusal.AGENT_UNAVAILABLE.value)]
INVALID = [(SignalType.ERROR.value, ErrorReason.INVALID_MESSAGE.value)]
NOTHING = []

# Each frame a seat in no call sends, whether the call lets agents hear, and what the seat is answered.
FROM_NO_CALL = [
    pytest.param(
        False,
        {"type": ParticipationSignal.AGENT_ADD.value, "agent_key": "any"},
        REFUSED_AS_GONE,
        id="an_add_is_refused_as_gone",
    ),
    pytest.param(
        False,
        {"type": SEEING.value, "agent_id": "any", "on": True},
        REFUSED_AS_GONE,
        id="call_302_303_a_seeing_switch_is_refused_as_gone",
    ),
    pytest.param(
        True,
        {"type": HEARING.value, "agent_id": "any", "on": True},
        REFUSED_AS_GONE,
        id="call_57_302_a_hearing_switch_is_refused_as_gone",
    ),
    pytest.param(
        False,
        {"type": HEARING.value, "agent_id": "any", "on": True},
        INVALID,
        id="call_294_a_hearing_switch_is_unknown_while_agents_cannot_hear",
    ),
    pytest.param(
        False,
        {"type": SEEING.value, "agent_id": "any"},
        INVALID,
        id="call_302_a_switch_without_its_boolean_is_an_invalid_message",
    ),
    pytest.param(
        True,
        {"type": HEARING_CAPTURE.value, "closed": True},
        NOTHING,
        id="call_383_a_capture_report_is_dropped",
    ),
    pytest.param(
        True,
        {"type": HEARING_CAPTURE.value, "closed": "yes"},
        INVALID,
        id="call_383_a_capture_report_without_its_boolean_is_an_invalid_message",
    ),
    pytest.param(
        False,
        {"type": HEARING_CAPTURE.value, "closed": True},
        INVALID,
        id="call_294_a_capture_report_is_unknown_while_agents_cannot_hear",
    ),
    pytest.param(
        False,
        {"type": ParticipationSignal.AGENT_HOLD_PLAYED.value, "agent_id": "any", "outcome": "held"},
        INVALID,
        id="call_206_a_hold_report_without_its_hold_is_an_invalid_message",
    ),
    pytest.param(
        False,
        {"type": ParticipationSignal.AGENT_FIGURE_ENDED.value, "agent_id": "any", "code": "unheard_of"},
        INVALID,
        id="call_56_a_figure_end_with_a_code_outside_the_five_is_an_invalid_message",
    ),
    pytest.param(
        False,
        {"type": ParticipationSignal.AGENT_VIDEO_ENDED.value, "agent_id": "any", "code": "closed"},
        NOTHING,
        id="call_499_a_video_end_is_dropped",
    ),
    pytest.param(
        False,
        {"type": ParticipationSignal.AGENT_VIDEO_ENDED.value, "agent_id": "any", "code": "lost"},
        INVALID,
        id="call_499_a_video_end_with_a_code_outside_the_two_is_an_invalid_message",
    ),
    pytest.param(
        False,
        {"type": ParticipationSignal.LINE_FOR_AGENTS.value, "text": "hello"},
        NOTHING,
        id="call_71_a_line_for_agents_is_dropped",
    ),
]


class TestAFrameFromASeatInNoCall:
    @pytest.mark.parametrize(("hears", "frame", "answered"), FROM_NO_CALL)
    async def test_it_is_answered_as_the_rules_of_its_type_say(self, link, participation, hears, frame, answered):
        browser = Browser(link, "nobody")
        browser.sockets.append(await link.open(account_named("nobody")))

        await browser.say(frame)

        assert [(sent["type"], sent.get("reason")) for sent in browser.socket.sent] == answered
