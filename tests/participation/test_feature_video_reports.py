"""The video look the seats of a call are told while an agent's video session is open, and a seat's report of why its
face ended, at HopIn's real routes against a fake video service."""

import threading
from types import SimpleNamespace

import pytest
from video_client.wire import RefusalCode

from hopin.config.constants import ErrorReason, SignalType
from hopin.participation.vocabulary import VIDEO_VIEWER_PATH, ParticipationSignal, VideoEnd, VideoFailure
from hopin.rooms.reference import room_reference
from tests.participation.support.people import person_named, room_of
from tests.participation.support.scene_ends import leaves
from tests.participation.support.video_scene import (
    ENDED_EVENT,
    FIRST,
    LAPSING_SECONDS,
    AtThePeopleRoutesWithVideo,
    Watcher,
    accepted,
    accepts_in_a_second_call,
    held_back,
    posts_offer,
    resumes,
    watcher,
)
from tests.participation.support.windows import dial
from tests.signaling.support.browsers import host_and_guest
from tests.support.fake_video import Reply, refused_reply
from tests.support.settling import until_every_other_task_is_blocked
from tests.support.signaling_fakes import RoomGate

pytestmark = pytest.mark.integration

JOINED = ParticipationSignal.AGENT_JOINED.value
VIDEO = ParticipationSignal.AGENT_VIDEO.value
LEFT = ParticipationSignal.AGENT_LEFT.value
OFFERS = ParticipationSignal.AGENT_OFFERS.value
REPORT_EVENT = "video_viewer.ended"
GUEST = person_named("guest")


def path_of(agent_id):
    return f"{VIDEO_VIEWER_PATH}/{agent_id}"


def handled(seat):
    """Wait until the server has handled every frame the seat sent: it answers a frame of no known type, sent after
    them, with an error."""
    seat.send({"type": "no_such_type"})
    while seat.frame_of_type(SignalType.ERROR.value)["reason"] != ErrorReason.INVALID_MESSAGE.value:
        pass


def frames_until_handled(seat):
    """The types of the frames the seat is sent up to the answer to a frame it sends now."""
    start = len(seat.received)
    handled(seat)
    return [frame["type"] for frame in seat.received[start:-1]]


def videos(seat):
    """The video look of each `agent_video` frame the seat has been sent, in order."""
    return [frame["video"] for frame in seat.received if frame["type"] == VIDEO]


def told_no_video(seat):
    """Read until the seat is told the look is gone."""
    while seat.frame_of_type(VIDEO)["video"] is not None:
        pass


def opening_in_background(scene):
    """The agent accepts with the video look on a thread of its own, as the accept returns only once the session has
    opened or failed, which a test holds back; the thread."""
    opening = threading.Thread(target=accepted, args=(scene, [FIRST]))
    opening.start()
    return opening


def report(agent_id, code=VideoEnd.CLOSED.value):
    return {"type": ParticipationSignal.AGENT_VIDEO_ENDED.value, "agent_id": agent_id, "code": code}


def reports(seat, agent_id, code=VideoEnd.CLOSED.value):
    seat.send(report(agent_id, code))
    handled(seat)


def written(server_log):
    return [line["code"] for line in server_log.events(REPORT_EVENT)]


@pytest.fixture
def face(scene, fake_video):
    """The agent is joined, its video session is open and the owner's seat is told its look."""
    video_token = accepted(scene, [FIRST])
    session = fake_video.sessions.wait_for(1)
    session.wait_for_update()
    scene.owner.frame_of_type(VIDEO)
    return session, video_token


@pytest.fixture
def agent_id(scene, face):
    return scene.joined["agent_id"]


class TestTheLookIsTold(AtThePeopleRoutesWithVideo):
    def test_call_498_every_seat_is_told_the_path_once_the_session_opens(self, scene, face):
        """CALL-498."""
        agent_id = scene.joined["agent_id"]
        assert "video" not in scene.joined
        member = scene.member.frame_of_type(VIDEO)

        assert [videos(scene.owner)[-1], member["video"], member["agent_id"]] == [
            path_of(agent_id),
            path_of(agent_id),
            agent_id,
        ]

    def test_call_498_a_seat_that_joins_while_the_session_is_open_is_told_the_path_with_the_tile(self, scene, agent_id):
        """CALL-498."""
        late = watcher(scene)

        assert late.seat.frame_of_type(JOINED)["video"] == path_of(agent_id)

    def test_call_498_a_seat_that_joins_while_the_session_opens_is_told_the_path_after_the_tile(
        self, scene, fake_video
    ):
        """CALL-498."""
        go_on, asked = held_back("health", scene.call, fake_video)
        opening = opening_in_background(scene)
        assert asked.wait(10)
        late = watcher(scene)
        joined = late.seat.frame_of_type(JOINED)

        go_on()
        opening.join(10)

        assert ("video" in joined, late.seat.frame_of_type(VIDEO)["video"]) == (False, path_of(joined["agent_id"]))

    def test_call_498_each_call_of_an_agent_is_told_its_own_sessions_look_alone(self, scene, fake_video, face):
        """CALL-498."""
        first_id = scene.joined["agent_id"]
        fake_video.session_id = None
        second = accepts_in_a_second_call(scene, [FIRST])
        second_id = second.frame_of_type(JOINED)["agent_id"]
        scene.call.pass_time(0)

        told = second.frame_of_type(VIDEO)

        assert (told["video"], frames_until_handled(scene.owner).count(VIDEO)) == (path_of(second_id), 0)
        assert first_id != second_id

    def test_call_498_a_session_that_never_opens_tells_no_video(self, scene, fake_video, server_log):
        """CALL-498."""
        fake_video.health_status = 500
        accepted(scene, [FIRST])
        assert server_log.wait_for(ENDED_EVENT, timeout=10)

        assert VIDEO not in frames_until_handled(scene.owner)
        assert videos(scene.owner) == []


def fails(scene, session, fake_video):
    session.fail(RefusalCode.UNAVAILABLE)


def closes(scene, session, fake_video):
    session.hang_up()


def lapses(scene, session, fake_video):
    scene.call.pass_time(LAPSING_SECONDS)


def is_gone(scene, session, fake_video):
    fake_video.add_reply = refused_reply(RefusalCode.NOT_FOUND)
    assert posts_offer(scene, watcher(scene)).status_code == 404


def is_undelivered(scene, session, fake_video):
    fake_video.add_reply = Reply(500)
    assert posts_offer(scene, watcher(scene)).status_code == 503


SESSION_ENDS = [
    pytest.param(fails, id="with-an-error"),
    pytest.param(closes, id="with-a-close"),
    pytest.param(lapses, id="with-the-tokens-lapse"),
    pytest.param(is_gone, id="with-gone"),
    pytest.param(is_undelivered, id="with-viewer-undelivered"),
]


class TestTheLookIsTakenBack(AtThePeopleRoutesWithVideo):
    @pytest.mark.usefixtures("lapsing_video_token")
    @pytest.mark.parametrize("ends", SESSION_ENDS)
    def test_call_498_every_seat_is_told_null_and_a_later_joiner_no_video(self, scene, face, fake_video, ends):
        """CALL-498."""
        session, _ = face

        ends(scene, session, fake_video)

        told_no_video(scene.owner)
        told_no_video(scene.member)
        assert "video" not in watcher(scene).seat.frame_of_type(JOINED)

    def test_call_498_an_open_followed_at_once_by_an_end_leaves_null_as_the_last_word(
        self, scene, fake_video, server_log
    ):
        """CALL-498."""
        fake_video.updates = False
        opening = opening_in_background(scene)
        session = fake_video.sessions.wait_for(1)
        session.wait_for_update()

        session.say(fake_video.update_reply)
        session.fail(RefusalCode.UNAVAILABLE)
        opening.join(10)

        assert server_log.wait_for(ENDED_EVENT, timeout=10)
        told_no_video(scene.owner)
        frames_until_handled(scene.owner)
        assert videos(scene.owner)[-1] is None
        assert "video" not in watcher(scene).seat.frame_of_type(JOINED)

    @pytest.mark.parametrize(
        "goes",
        [
            pytest.param(leaves, id="it-leaves"),
            pytest.param(
                lambda scene: scene.owner.send(
                    {"type": ParticipationSignal.AGENT_REMOVE.value, "agent_id": scene.joined["agent_id"]}
                ),
                id="it-is-sent-away",
            ),
        ],
    )
    def test_call_498_an_agent_that_goes_tells_its_leave_alone(self, scene, face, goes):
        """CALL-498."""
        session, _ = face
        scene.member.frame_of_type(VIDEO)

        goes(scene)

        scene.member.frame_of_type(LEFT)
        session.wait_until_closed()
        assert VIDEO not in frames_until_handled(scene.member)
        assert videos(scene.member) == [path_of(scene.joined["agent_id"])]


@pytest.mark.asyncio
@pytest.mark.hears
@pytest.mark.usefixtures("guest_may_call_the_owners_agents")
class TestATellingTheAgentsLeaveOvertakes:
    async def test_call_498_it_tells_nothing_after_the_leave(self, link, participation, call_store, monkeypatch):
        """CALL-498."""
        host, guest = await host_and_guest(link)
        await dial(participation, guest)
        looks = participation.video_looks
        agent = looks.joined(GUEST, room_of(host))
        attempt = looks.attempt(agent)
        looks.opened(agent, SimpleNamespace(close=lambda: None), attempt)
        await until_every_other_task_is_blocked()
        # The next action of the room is the telling of the end, which the leave then overtakes.
        gate = RoomGate(call_store, monkeypatch, room_of(host), parks=1)
        looks.refused(agent, attempt, VideoFailure.UNAVAILABLE)
        await gate.until_held(1)

        await participation.leave(GUEST, room_of(host))
        gate.open()
        await until_every_other_task_is_blocked()

        assert [frame["video"] for frame in host.frames(ParticipationSignal.AGENT_VIDEO)] == [path_of(agent.agent_id)]


class TestAParkedSeat(AtThePeopleRoutesWithVideo):
    def test_call_498_a_session_that_opens_while_a_seat_is_parked_is_replayed_on_resume(
        self, scene, fake_video, seat_changes
    ):
        """CALL-498."""
        viewer, _ = opens_while_a_seat_is_parked(scene, fake_video, seat_changes)

        resumes(scene, viewer)

        assert viewer.seat.frame_of_type(VIDEO)["video"] == path_of(scene.joined["agent_id"])

    def test_call_498_a_resuming_seat_is_told_no_look_of_an_agent_that_left_while_it_was_parked(
        self, scene, fake_video, seat_changes
    ):
        """CALL-498."""
        viewer, _ = opens_while_a_seat_is_parked(scene, fake_video, seat_changes)

        leaves(scene)
        scene.owner.frame_of_type(LEFT)
        resumes(scene, viewer)

        viewer.seat.frame_of_type(LEFT)
        assert videos(viewer.seat) == []

    def test_call_498_a_session_that_ends_while_a_seat_is_parked_is_replayed_on_resume(self, scene, face, seat_changes):
        """CALL-498."""
        session, _ = face
        viewer = watcher(scene)
        park(viewer, seat_changes)

        session.fail(RefusalCode.UNAVAILABLE)
        told_no_video(scene.owner)
        resumes(scene, viewer)

        told_no_video(viewer.seat)

    def test_call_498_a_resuming_seat_is_told_only_the_later_of_an_open_and_an_end_it_missed(
        self, scene, fake_video, seat_changes
    ):
        """CALL-498."""
        viewer, session = opens_while_a_seat_is_parked(scene, fake_video, seat_changes)

        session.fail(RefusalCode.UNAVAILABLE)
        told_no_video(scene.owner)
        resumes(scene, viewer)

        told_no_video(viewer.seat)
        assert videos(viewer.seat) == [None]

    def test_call_498_a_parked_sponsors_agent_keeps_its_look_and_a_joiner_is_told_it(
        self, scene, agent_id, seat_changes
    ):
        """CALL-498."""
        seat_changes.clear()
        scene.member.drop()
        assert seat_changes.wait(10)

        assert watcher(scene).seat.frame_of_type(JOINED)["video"] == path_of(agent_id)


def park(viewer, seat_changes):
    seat_changes.clear()
    viewer.seat.drop()
    assert seat_changes.wait(10)


def opens_while_a_seat_is_parked(scene, fake_video, seat_changes):
    """A watcher joins while the session opens and parks before it is open, which the owner's seat is then told; the
    watcher and the session."""
    fake_video.updates = False
    opening = opening_in_background(scene)
    session = fake_video.sessions.wait_for(1)
    session.wait_for_update()
    viewer = watcher(scene)
    park(viewer, seat_changes)

    session.say(fake_video.update_reply)
    opening.join(10)
    scene.owner.frame_of_type(VIDEO)
    return viewer, session


class ReportsToNoSession(AtThePeopleRoutesWithVideo):
    """The one test of a HopIn that opens no video session, whichever condition of opening it lacks."""

    def test_call_498_no_frame_carries_a_video_and_a_report_is_dropped(self, scene, server_log):
        """CALL-498, CALL-499."""
        accepted(scene, [FIRST])
        joined = scene.joined
        late = watcher(scene)
        assert "video" not in late.seat.frame_of_type(JOINED)

        reports(late.seat, joined["agent_id"])

        assert set(joined) == {"type", "agent_id", "name", "sponsor"}
        assert (videos(late.seat), written(server_log)) == ([], [])


class TestAHopInWithoutAVideoOrigin(ReportsToNoSession):
    @pytest.fixture
    def video_service(self):
        return None


class TestAHopInWithoutTurn(ReportsToNoSession):
    @pytest.fixture
    def turn_provider(self):
        return None


class TestAHopInWithoutSpeaking(ReportsToNoSession):
    @pytest.fixture
    def speaking_service(self):
        return None


class TestAReport(AtThePeopleRoutesWithVideo):
    @pytest.mark.parametrize("code", [code.value for code in VideoEnd])
    def test_call_499_a_report_after_the_viewers_start_is_written_once_and_answered_with_no_frame(
        self, scene, viewer, server_log, agent_id, code
    ):
        """CALL-499."""
        assert posts_offer(scene, viewer).status_code == 201
        frames_until_handled(viewer.seat)

        viewer.seat.send(report(agent_id, code))
        sent = frames_until_handled(viewer.seat)

        [line] = server_log.events(REPORT_EVENT)
        assert (set(sent) - {OFFERS}, line["code"], line["agent_id"], line["room_ref"]) == (
            set(),
            code,
            agent_id,
            room_reference(scene.owner.room_id),
        )

    def test_call_499_one_line_for_each_start(self, scene, viewer, server_log, agent_id):
        """CALL-499."""
        posts_offer(scene, viewer)
        reports(viewer.seat, agent_id)
        reports(viewer.seat, agent_id)
        posts_offer(scene, viewer)
        reports(viewer.seat, agent_id, VideoEnd.UNLOADED.value)

        assert written(server_log) == [VideoEnd.CLOSED.value, VideoEnd.UNLOADED.value]

    def test_call_499_a_report_before_any_start_is_written_once(self, viewer, server_log, agent_id):
        """CALL-499."""
        reports(viewer.seat, agent_id, VideoEnd.UNLOADED.value)
        reports(viewer.seat, agent_id, VideoEnd.UNLOADED.value)

        assert written(server_log) == [VideoEnd.UNLOADED.value]

    def test_call_499_a_report_after_a_refused_post_is_written(self, scene, viewer, fake_video, server_log, agent_id):
        """CALL-499."""
        reports(viewer.seat, agent_id, VideoEnd.UNLOADED.value)
        fake_video.add_reply = refused_reply(RefusalCode.UNAVAILABLE)
        assert posts_offer(scene, viewer).status_code == 503

        reports(viewer.seat, agent_id)

        assert written(server_log) == [VideoEnd.UNLOADED.value, VideoEnd.CLOSED.value]

    def test_call_499_a_report_repeated_after_the_seats_park_and_resume_is_dropped(
        self, scene, viewer, server_log, agent_id, seat_changes
    ):
        """CALL-499."""
        posts_offer(scene, viewer)
        reports(viewer.seat, agent_id)

        park(viewer, seat_changes)
        resumes(scene, viewer)
        reports(viewer.seat, agent_id)

        assert written(server_log) == [VideoEnd.CLOSED.value]

    def test_call_499_each_seat_has_its_own_line(self, scene, viewer, server_log, agent_id):
        """CALL-499."""
        reports(viewer.seat, agent_id)
        reports(watcher(scene).seat, agent_id)

        assert len(written(server_log)) == 2

    def test_call_499_a_report_after_the_session_ended_is_written_by_the_same_rule(
        self, scene, viewer, face, server_log, agent_id
    ):
        """CALL-499."""
        session, _ = face
        posts_offer(scene, viewer)
        session.fail(RefusalCode.UNAVAILABLE)
        told_no_video(scene.owner)

        reports(viewer.seat, agent_id)
        reports(viewer.seat, agent_id)

        assert written(server_log) == [VideoEnd.CLOSED.value]

    def test_call_499_a_seat_that_left_and_joins_again_is_admitted_anew(
        self, scene, viewer, server_log, agent_id, seat_changes
    ):
        """CALL-499."""
        reports(viewer.seat, agent_id)
        seat_changes.clear()
        viewer.seat.drop(code=1000)
        assert seat_changes.wait(10)
        again = Watcher(viewer.subject, viewer.login, scene.call.seat(viewer.login, scene.owner.room_id))

        reports(again.seat, agent_id)

        assert len(written(server_log)) == 2


def an_unknown_agent(scene, viewer):
    return viewer.seat, "0" * 32


def a_seat_of_another_room(scene, viewer):
    _, login = scene.call.member(groups=())
    return scene.call.seat(login), scene.joined["agent_id"]


def an_agent_that_left(scene, viewer):
    leaves(scene)
    viewer.seat.frame_of_type(LEFT)
    return viewer.seat, scene.joined["agent_id"]


class TestADroppedReport(AtThePeopleRoutesWithVideo):
    @pytest.mark.parametrize(
        "of",
        [
            pytest.param(an_unknown_agent, id="an-agent-id-nobody-holds"),
            pytest.param(a_seat_of_another_room, id="an-agent-of-another-room"),
            pytest.param(an_agent_that_left, id="an-agent-that-left"),
        ],
    )
    def test_call_499_it_is_dropped_without_an_error(self, scene, viewer, server_log, of):
        """CALL-499."""
        seat, agent_id = of(scene, viewer)

        seat.send(report(agent_id))

        assert SignalType.ERROR.value not in frames_until_handled(seat)
        assert written(server_log) == []

    @pytest.mark.parametrize(
        "broken",
        [
            pytest.param(lambda agent_id: report(agent_id, "lost"), id="a-code-of-a-figure"),
            pytest.param(lambda agent_id: report(agent_id, None), id="no-code"),
            pytest.param(
                lambda agent_id: {key: value for key, value in report(agent_id).items() if key != "agent_id"},
                id="no-agent-id",
            ),
        ],
    )
    def test_call_499_a_report_outside_its_form_is_an_invalid_message(self, viewer, server_log, agent_id, broken):
        """CALL-499."""
        viewer.seat.send(broken(agent_id))

        assert viewer.seat.frame_of_type(SignalType.ERROR.value)["reason"] == ErrorReason.INVALID_MESSAGE.value
        assert written(server_log) == []
