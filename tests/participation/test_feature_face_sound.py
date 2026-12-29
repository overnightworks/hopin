"""What an agent with an open video session says is fed to the session in order and in time, and cleared at a stop and a
hold, at participation's port with the fake video service on a real socket and time through the test scheduler."""

import asyncio
import dataclasses
import json
from functools import partial

import pytest
import pytest_asyncio
from agents.member import ContinueSpeakingRefusal, SpeakRefusal
from logline import current_traceparent, unit_trace
from logline.testing import captured
from video_client.wire import RefusalCode
from websockets.frames import CloseCode

from hopin.agent import video_session
from hopin.config.constants import SignalType
from hopin.participation import face_sound
from hopin.participation.sentence_sound import SoundFormat
from hopin.participation.vocabulary import (
    AgentRefusal,
    NamedHold,
    ParticipationSignal,
    SpeakFallback,
    SpeakStarted,
    VideoFailure,
)
from hopin.rooms.reference import room_reference
from tests.participation.support.ends import (
    end_by_the_host,
    leave_by_the_agent,
    pause_with_the_sponsors_seat,
    remove_by_the_host,
    remove_by_the_sponsor,
    shut_down,
)
from tests.participation.support.people import person_named, room_of
from tests.participation.support.speaking import (
    CONTINUED,
    HELD,
    SOUND_FORMAT,
    STOP,
    VOICE,
    StreamedSentence,
    ends_a_turn_with_a_word,
    hears_the_host,
    rendering,
    renders_failing,
    seats_stop,
    speak,
    standing,
    still_rendering,
    talks_over,
    turn_ends,
    voicing,
    waiting_to_speak,
    word_marks,
)
from tests.participation.support.video_scene import (
    ENDED_EVENT,
    ViewingSeat,
    hidden_report,
    opened_on,
    shown_report,
    viewer_routes,
)
from tests.signaling.support.browsers import connect
from tests.support.call_state import fail_next_commit
from tests.support.log_fields import fields_of
from tests.support.settling import until_every_other_task_is_blocked
from tests.support.signaling_fakes import RoomGate

pytestmark = [pytest.mark.integration, pytest.mark.asyncio, pytest.mark.hears]

GUEST = person_named("guest")
HOST = person_named("host")
VIDEO = ParticipationSignal.AGENT_VIDEO
CLEAR = "clear"
HEADER = bytes(SOUND_FORMAT.header_bytes)
BYTES_PER_SECOND = SOUND_FORMAT.sample_rate * 2
# More than a sentence of the scene plays, so only a test about the limit meets it.
ROOMY_LIMIT_SECONDS = 30
UNKNOWN_RATE = 44100
# Marks of "Guten Tag": a hold in its first 0.4 s stops the sound at that word end.
WORD_END_MARKS = (word_marks((5, 400), (9, 1500)),)
# The bytes of the sound of "Guten Tag" every seat heard when it stopped at its first word end.
HEARD_BYTES = round(0.4 * BYTES_PER_SECOND)


def pcm(word, seconds=0.2):
    """`seconds` of sound that no other word of a test has."""
    size = 2 * round(seconds * SOUND_FORMAT.sample_rate)
    return (word.encode() * size)[:size]


def seconds_of(sound):
    return len(sound) / BYTES_PER_SECOND


def counted(seconds):
    """`seconds` of sound in which no two samples are alike."""
    return b"".join(number.to_bytes(2, "little") for number in range(round(seconds * SOUND_FORMAT.sample_rate)))


def voiced(sound, marks=()):
    """A sentence whose whole sound, after the header, is `sound`."""
    return rendering(wav=HEADER + sound, duration_ms=round(seconds_of(sound) * 1000), marks=marks)


def at_rate(rate, render):
    """What `render` renders, with its sound at `rate`."""

    async def rendered(text, voice):
        sentence = await render(text, voice)
        return dataclasses.replace(sentence, sound_format=SoundFormat(rate, len(HEADER)))

    return rendered


def whole(sound):
    """A sentence the service took with all of `sound` and its end."""
    return (sound, True)


def open_sentence(sound):
    """A sentence the service took `sound` of, and no end yet."""
    return (sound, False)


class Face:
    """The video session of one joined agent, its connection and the fake's side of it."""

    def __init__(self, looks, agent, session, connection, service):
        self.looks = looks
        self.agent = agent
        self.session = session
        self.connection = connection
        self.service = service

    async def settled(self):
        """Every message the call had to send is at the service, and every event the service said is at the call."""
        for _ in range(2):
            await until_every_other_task_is_blocked()
            # The second ping's answer comes once the service has handled everything read with the first.
            for _ in range(2):
                await (await self.connection.ping())
            await asyncio.to_thread(self.service.settle)
        await until_every_other_task_is_blocked()

    def events(self):
        """The service's messages after `session.update`, the events read."""
        return [
            message if isinstance(message, bytes) else json.loads(message)
            for message in self.service.client_messages[1:]
        ]

    def starts(self):
        return [event for event in self.events() if isinstance(event, dict) and event["type"] == "sentence.start"]

    async def fed(self):
        """What the service took: each sentence's sound in one piece and whether it ended, and each clear."""
        await self.settled()
        taken = []
        for event in self.events():
            if isinstance(event, bytes):
                taken[-1] = (taken[-1][0] + event, False)
            elif event["type"] == "sentence.start":
                taken.append((b"", False))
            elif event["type"] == "sentence.end":
                taken[-1] = whole(taken[-1][0])
            else:
                taken.append(CLEAR)
        assert self.service.refused_as is None
        return taken

    def seconds_fed(self):
        return sum(seconds_of(event) for event in self.events() if isinstance(event, bytes))

    async def play_started(self, number=0):
        """The service says that the first frame of the sentence it took as `number` left."""
        await self.settled()
        self.service.play_started(self.starts()[number]["sentence"])
        await self.settled()

    async def play_stopped(self, number=0):
        await self.settled()
        self.service.play_stopped(self.starts()[number]["sentence"])
        await self.settled()


@pytest.fixture
def room(call):
    return room_of(call[0])


@pytest.fixture
def agent(call):
    """The guest's agent, which hears the guest's seat."""
    return call[2]


@pytest.fixture
def seat_at(participation, fake_video, monkeypatch):
    """A browser's seat at an agent's face, at HopIn's real viewer routes."""
    routes = viewer_routes(participation, fake_video.origin, monkeypatch)
    return lambda browser, agent: ViewingSeat(routes, browser, agent.agent_id)


@pytest_asyncio.fixture
async def open_face(participation, fake_video, seat_at, call):
    """Opens a video session on the fake for a joined agent, as the connector hands it over, which the `watcher`'s seat,
    the guest's unless another is named, watches; none watches it with `watcher=None`."""
    guest = call[1]
    faces = []
    tasks = set()

    async def open_for(agent, limit_seconds=ROOMY_LIMIT_SECONDS, watcher=guest):
        fake_video.max_queued_audio_seconds = limit_seconds
        looks = participation.video_looks
        attempt = looks.attempt(agent)
        session, connection, service = await opened_on(
            fake_video, partial(looks.refused, agent, attempt), lambda: None, tasks
        )
        looks.opened(agent, session, attempt)
        face = Face(looks, agent, session, connection, service)
        faces.append(face)
        if watcher is not None:
            face.seat = seat_at(watcher, agent)
            await face.seat.watches()
        return face

    yield open_for
    for face in faces:
        face.looks.agent_ended(face.agent)
        face.session.close()
    await asyncio.gather(*tasks)


@pytest.fixture
def silent_service(fake_video):
    """The service says that a sentence's first frame left only when the test does."""
    fake_video.says_started = False


async def played(scheduler, face, seconds):
    """`seconds` pass: the service's frames of that long leave, and HopIn's clock moves on."""
    await face.settled()
    face.service.play(seconds)
    await scheduler.advance(seconds)
    await face.settled()


class TestWithoutAnOpenSession:
    @pytest.mark.parametrize("refused", [False, True], ids=["none_opened", "the_attempt_refused"])
    async def test_call_506_an_agent_without_an_open_session_speaks_as_ever_and_leaves_no_task(
        self, participation, fake_video, room, agent, refused
    ):
        """CALL-506."""
        if refused:
            looks = participation.video_looks
            looks.refused(agent, looks.attempt(agent), VideoFailure.UNREACHABLE)
        running = asyncio.all_tasks()

        answer = await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))

        await until_every_other_task_is_blocked()
        assert (answer, len(fake_video.sessions)) == (SpeakStarted.SPOKEN, 0)
        assert [task for task in asyncio.all_tasks() - running if not task.done()] == []

    @pytest.mark.parametrize("refused", [False, True], ids=["none_opened", "the_attempt_refused"])
    async def test_call_506_526_without_an_open_session_a_continue_goes_on_at_once(
        self, participation, hops, call, room, agent, refused
    ):
        """CALL-506, CALL-526."""
        if refused:
            looks = participation.video_looks
            looks.refused(agent, looks.attempt(agent), VideoFailure.UNREACHABLE)
        await speak(participation, "Guten Tag", room_id=room, render=voiced(counted(2.0), WORD_END_MARKS))
        await stops_after_the_first_word(participation, hops, call)

        with captured("hopin", level="info") as lines:
            answer = await participation.continue_speaking(GUEST, room, NamedHold("1"))

        assert (answer, lines.events(FACE_START_ENDED)) == (None, [])


class TestFeeding:
    async def test_call_506_a_sentence_is_fed_and_the_seats_are_told_as_without_a_face(
        self, participation, scheduler, call, room, agent, open_face
    ):
        """CALL-506."""
        face = await open_face(agent)
        with unit_trace(None):
            traceparent = current_traceparent()
            answer = await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))

        assert await face.fed() == [whole(pcm("a"))]
        [start] = face.starts()
        assert (start["format"], start["traceparent"]) == ({"type": "audio/pcm", "rate": 24000}, traceparent)
        # The line is written once the sentence has played.
        await played(scheduler, face, 0.2)
        assert (answer, len(call[1].frames(VOICE)), len(participation.read_window(GUEST, room).lines)) == (
            SpeakStarted.SPOKEN,
            1,
            1,
        )

    async def test_call_506_a_sentence_started_before_the_session_opened_is_not_fed_and_the_next_one_is_whole(
        self, participation, scheduler, room, agent, open_face
    ):
        """CALL-506."""
        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
        face = await open_face(agent)
        third = await waiting_to_speak(participation, "Drei", voiced(pcm("c")), room_id=room)
        assert await face.fed() == []

        await played(scheduler, face, 0.25)

        assert await second is SpeakStarted.SPOKEN
        assert await face.fed() == [whole(pcm("b")), whole(pcm("c"))]
        third.cancel()

    async def test_call_507_three_sentences_are_fed_in_order_while_the_first_plays(
        self, participation, room, agent, open_face
    ):
        """CALL-507."""
        face = await open_face(agent)

        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
        third = await waiting_to_speak(participation, "Drei", voiced(pcm("c")), room_id=room)

        assert await face.fed() == [whole(pcm("a")), whole(pcm("b")), whole(pcm("c"))]
        assert len({start["sentence"] for start in face.starts()}) == 3
        second.cancel()
        third.cancel()

    async def test_call_507_the_sentence_behind_a_written_one_is_fed(self, participation, room, agent, open_face):
        """CALL-507."""
        face = await open_face(agent)

        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))
        written = await waiting_to_speak(participation, "Zwei", renders_failing, room_id=room)
        third = await waiting_to_speak(participation, "Drei", voiced(pcm("c")), room_id=room)

        assert await face.fed() == [whole(pcm("a")), whole(pcm("c"))]
        written.cancel()
        third.cancel()

    @pytest.mark.parametrize(
        ("limit_seconds", "sound_seconds"),
        [(0.4, 1.0), (0.05, 0.2)],
        ids=["a_sentence_longer_than_half_the_limit", "a_limit_smaller_than_the_chunk"],
    )
    async def test_call_508_the_sound_goes_in_pieces_as_it_plays_never_more_than_half_the_limit_ahead(
        self, participation, scheduler, room, agent, open_face, limit_seconds, sound_seconds
    ):
        """CALL-508."""
        face = await open_face(agent, limit_seconds)
        half = limit_seconds / 2
        sound = pcm("a", sound_seconds)
        await speak(participation, "Eins", room_id=room, render=voiced(sound))
        await face.settled()
        assert face.seconds_fed() == pytest.approx(half)

        await face.play_started()
        heard = 0.0
        while heard < sound_seconds:
            await played(scheduler, face, half / 2)
            heard += half / 2
            assert face.seconds_fed() <= heard + half + 0.001

        assert await face.fed() == [whole(sound)]

    async def test_call_508_nothing_more_than_half_the_limit_goes_before_the_first_frame_left(
        self, participation, scheduler, room, agent, open_face, fake_video
    ):
        """CALL-508."""
        fake_video.says_started = False
        face = await open_face(agent, 0.4)
        answer = await waiting_to_speak(participation, "Eins", voiced(pcm("a", 1.0)), room_id=room)
        await face.settled()

        await scheduler.advance(0.6)

        await face.settled()
        assert face.seconds_fed() == pytest.approx(0.2)
        answer.cancel()

    async def test_call_508_the_word_that_a_later_sentences_first_frame_left_does_not_start_the_playout_anew(
        self, participation, scheduler, room, agent, open_face
    ):
        """CALL-508."""
        face = await open_face(agent, 0.4)
        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a", 0.05)))
        await face.play_started()
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b", 1.0)), room_id=room)
        await played(scheduler, face, 0.05)

        await face.play_started(1)

        assert face.seconds_fed() == pytest.approx(0.05 + 0.15)
        second.cancel()

    async def test_call_508_a_voice_slower_than_it_plays_that_catches_up_stays_within_the_limit(
        self, participation, scheduler, room, agent, open_face
    ):
        """CALL-508."""
        face = await open_face(agent, 0.4)
        stream = StreamedSentence(HEADER)
        first = await waiting_to_speak(participation, "Eins", stream.render, room_id=room)
        await stream.chunk(pcm("a", 0.1))
        await face.play_started()
        assert await first is SpeakStarted.SPOKEN
        await played(scheduler, face, 1.0)

        await stream.chunk(pcm("b", 0.6))

        await face.settled()
        assert face.seconds_fed() == pytest.approx(0.1 + 0.2)
        for _ in range(8):
            await played(scheduler, face, 0.1)
        assert await face.fed() == [open_sentence(pcm("a", 0.1) + pcm("b", 0.6))]

    async def test_call_506_a_voice_that_starts_with_its_header_and_cuts_a_sample_is_whole_byte_for_byte(
        self, participation, room, agent, open_face
    ):
        """CALL-506."""
        face = await open_face(agent)
        sound = pcm("a")
        stream = StreamedSentence(HEADER[:20])
        answer = await waiting_to_speak(participation, "Eins", stream.render, room_id=room)

        await stream.chunk(HEADER[20:])
        assert await face.fed() == []
        await stream.chunk(sound[:3])
        await stream.chunk(sound[3:])
        await stream.ends_after(200)

        assert await answer is SpeakStarted.SPOKEN
        assert await face.fed() == [whole(sound)]

    async def test_call_506_a_voice_with_no_sample_opens_no_sentence_and_the_one_behind_it_is_fed(
        self, participation, scheduler, room, agent, open_face
    ):
        """CALL-506."""
        face = await open_face(agent)
        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))
        stream = StreamedSentence(HEADER)
        silent = await waiting_to_speak(participation, "Zwei", stream.render, room_id=room)
        third = await waiting_to_speak(participation, "Drei", voiced(pcm("c")), room_id=room)

        await stream.breaks_off()

        assert await face.fed() == [whole(pcm("a")), whole(pcm("c"))]
        await played(scheduler, face, 0.25)
        assert await face.fed() == [whole(pcm("a")), whole(pcm("c"))]
        assert await silent is SpeakStarted.SPOKEN
        third.cancel()

    async def test_call_506_a_rate_the_service_has_not_is_not_fed_and_logged_once_for_the_session(
        self, participation, room, agent, open_face
    ):
        """CALL-506."""
        face = await open_face(agent)
        with captured("hopin", level="debug") as lines:
            await speak(participation, "Eins", room_id=room, render=at_rate(UNKNOWN_RATE, voiced(pcm("a"))))
            second = await waiting_to_speak(
                participation, "Zwei", at_rate(UNKNOWN_RATE, voiced(pcm("b"))), room_id=room
            )
            third = await waiting_to_speak(participation, "Drei", voiced(pcm("c")), room_id=room)

            assert await face.fed() == [whole(pcm("c"))]

        [line] = lines.events("video_sentence.skipped")
        assert (line["reason"], line["agent_id"]) == ("rate_not_taken", agent.agent_id)
        second.cancel()
        third.cancel()

    async def test_call_506_each_session_gets_only_its_own_places_sentences(
        self, link, participation, room, agent, open_face
    ):
        """CALL-506."""
        other = await link.join("guest")
        elsewhere = await participation.dial_in(GUEST, room_of(other), "Mozart")
        face, other_face = await open_face(agent), await open_face(elsewhere, watcher=other)

        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))
        await speak(participation, "Zwei", room_id=room_of(other), render=voiced(pcm("b")))

        assert (await face.fed(), await other_face.fed()) == ([whole(pcm("a"))], [whole(pcm("b"))])
        await participation.leave(GUEST, room)
        rejoined = await participation.dial_in(GUEST, room, "Mozart")
        new_face = await open_face(rejoined)
        await speak(participation, "Drei", room_id=room, render=voiced(pcm("c")))
        assert (await new_face.fed(), await other_face.fed()) == ([whole(pcm("c"))], [whole(pcm("b"))])


async def nothing_more(scheduler, face):
    """The hold's clear is out already."""


async def its_word_end_passes(scheduler, face):
    await played(scheduler, face, 0.45)


async def the_service_stops_it(scheduler, face):
    await face.play_stopped()


async def stop(participation, room, call):
    await participation.stop_speaking(GUEST, room)


async def park(participation, room, call):
    host, guest, agent, _ = call
    await pause_with_the_sponsors_seat(participation, host, guest, agent)


class TestClears:
    @pytest.mark.parametrize("held", [False, True], ids=["while_it_plays", "before_a_holds_word_end"])
    @pytest.mark.parametrize("end", [stop, park], ids=["a_stop", "the_sponsors_park"])
    async def test_call_509_a_stop_and_the_sponsors_park_clear_once_and_nothing_of_the_sentences_follows(
        self, participation, scheduler, hops, call, room, agent, open_face, end, held
    ):
        """CALL-509."""
        face = await open_face(agent)
        sound = pcm("a", 2.0)
        await speak(participation, "Guten Tag", room_id=room, render=voiced(sound, WORD_END_MARKS))
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
        third = await waiting_to_speak(participation, "Drei", voiced(pcm("c")), room_id=room)
        await face.settled()
        fed = [whole(sound), whole(pcm("b")), whole(pcm("c"))]
        if held:
            await talks_over(participation, hops, room, call[1].peer_id)
            assert await face.fed() == fed

        await end(participation, room, call)

        assert await face.fed() == [*fed, CLEAR]
        await played(scheduler, face, 1.0)
        assert await face.fed() == [*fed, CLEAR]
        await asyncio.wait([second, third])

    async def test_call_510_a_hold_clears_at_the_word_end_the_seats_stop_at_and_sends_nothing_while_it_stands(
        self, participation, scheduler, hops, call, room, agent, open_face
    ):
        """CALL-510."""
        face = await open_face(agent, 0.4)
        sound = pcm("a", 2.0)
        await speak(participation, "Guten Tag", room_id=room, render=voiced(sound, WORD_END_MARKS))
        await face.play_started()
        await played(scheduler, face, 0.1)

        await talks_over(participation, hops, room, call[1].peer_id)

        # The seats stop 0.3 s on.
        await played(scheduler, face, 0.2)
        assert CLEAR not in await face.fed()
        await played(scheduler, face, 0.15)
        fed_at_the_clear = await face.fed()
        assert fed_at_the_clear[-1] == CLEAR
        await played(scheduler, face, 0.5)
        assert await face.fed() == fed_at_the_clear

    async def test_call_510_a_hold_that_goes_on_before_the_word_end_clears_once_before_anything_else(
        self, participation, scheduler, hops, call, room, agent, open_face
    ):
        """CALL-510."""
        host, guest, *_ = call
        face = await open_face(agent)
        sound = pcm("a", 2.0)
        marks = (word_marks((5, 1500), (9, 1900)),)
        await speak(participation, "Guten Tag", room_id=room, render=voiced(sound, marks))
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
        await face.settled()
        await talks_over(participation, hops, room, guest.peer_id)

        await turn_ends(participation, hops, guest.peer_id)
        await seats_stop(host, guest, played_seconds=0.0)

        fed = [whole(sound), whole(pcm("b")), CLEAR, whole(sound), whole(pcm("b"))]
        assert await face.fed() == fed
        await played(scheduler, face, 2.1)
        assert await face.fed() == fed
        await second

    async def test_call_510_a_hold_over_an_agent_that_plays_nothing_clears_at_once(
        self, participation, scheduler, hops, call, room, agent, open_face
    ):
        """CALL-510."""
        face = await open_face(agent)
        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))
        await played(scheduler, face, 0.25)
        rendered = asyncio.Event()
        second = asyncio.create_task(
            speak(participation, "Zwei", room_id=room, render=still_rendering(rendered, made_by=voiced(pcm("b"))))
        )
        await face.settled()

        await talks_over(participation, hops, room, call[1].peer_id)

        assert await face.fed() == [whole(pcm("a")), CLEAR]
        rendered.set()
        assert await face.fed() == [whole(pcm("a")), CLEAR]
        second.cancel()

    async def test_call_506_a_hold_over_a_sentence_started_before_the_session_opened_sends_nothing(
        self, participation, hops, call, room, agent, open_face
    ):
        """CALL-506."""
        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))
        face = await open_face(agent)

        await talks_over(participation, hops, room, call[1].peer_id)

        assert await face.fed() == []

    @pytest.mark.parametrize(
        ("first_seconds", "marks", "until_the_clear", "stopped_at", "fed_as_the_hold_ends"),
        [
            (2.0, (), nothing_more, 0.0, [whole(pcm("a", 2.0)), whole(pcm("b"))]),
            (2.0, WORD_END_MARKS, its_word_end_passes, 0.4, [whole(pcm("a", 2.0)[HEARD_BYTES:]), whole(pcm("b"))]),
            (0.3, (), the_service_stops_it, 0.3, [whole(pcm("b"))]),
        ],
        ids=["cleared_at_once", "cleared_at_the_word_end", "cleared_at_its_stopped"],
    )
    async def test_call_510_a_sentence_rendered_into_a_hold_is_fed_only_once_the_hold_ends(
        self,
        participation,
        scheduler,
        hops,
        call,
        room,
        agent,
        open_face,
        first_seconds,
        marks,
        until_the_clear,
        stopped_at,
        fed_as_the_hold_ends,
    ):
        """CALL-510."""
        host, guest, *_ = call
        face = await open_face(agent)
        sound = pcm("a", first_seconds)
        await speak(participation, "Guten Tag", room_id=room, render=voiced(sound, marks))
        rendered = asyncio.Event()
        second = asyncio.create_task(
            speak(participation, "Zwei", room_id=room, render=still_rendering(rendered, made_by=voiced(pcm("b"))))
        )
        await face.settled()
        await talks_over(participation, hops, room, guest.peer_id)

        rendered.set()
        assert [taken for taken in await face.fed() if taken != CLEAR] == [whole(sound)]
        await until_the_clear(scheduler, face)
        assert await face.fed() == [whole(sound), CLEAR]
        await turn_ends(participation, hops, guest.peer_id)
        await played(scheduler, face, 0.3)
        await seats_stop(host, guest, played_seconds=stopped_at)

        assert await face.fed() == [whole(sound), CLEAR, *fed_as_the_hold_ends]
        await played(scheduler, face, 2.1)
        assert await face.fed() == [whole(sound), CLEAR, *fed_as_the_hold_ends]
        await second

    @pytest.mark.parametrize(
        ("stopped", "fed_in_the_hold"),
        [("in_the_hold", True), ("before_the_hold", True), ("never", False)],
        ids=["clears_at_its_stopped", "clears_at_once_when_it_stopped_before", "clears_at_the_next_start"],
    )
    async def test_call_510_a_hold_that_lets_the_sentence_play_out_clears_and_the_next_is_fed_again(
        self, participation, scheduler, hops, call, room, agent, open_face, stopped, fed_in_the_hold
    ):
        """CALL-510."""
        host, guest, *_ = call
        face = await open_face(agent)
        first, second_sound = pcm("a", 0.3), pcm("b")
        await speak(participation, "Guten Tag", room_id=room, render=voiced(first))
        second = await waiting_to_speak(participation, "Zwei", voiced(second_sound), room_id=room)
        await face.settled()
        if stopped == "before_the_hold":
            await face.play_stopped()

        await talks_over(participation, hops, room, guest.peer_id)
        if stopped == "in_the_hold":
            assert CLEAR not in await face.fed()
            await face.play_stopped()

        cleared = [whole(first), whole(second_sound), CLEAR]
        assert (await face.fed() == cleared) is fed_in_the_hold
        await turn_ends(participation, hops, guest.peer_id)
        await played(scheduler, face, 0.3)
        await seats_stop(host, guest, played_seconds=0.3)
        assert await second is SpeakStarted.SPOKEN
        assert await face.fed() == [*cleared, whole(second_sound)]

    async def test_call_507_a_reply_that_keeps_the_queue_is_fed_before_the_queue(
        self, participation, hops, call, room, agent, open_face
    ):
        """CALL-507."""
        host, guest, *_ = call
        face = await open_face(agent)
        sound = pcm("a", 4.0)
        await speak(participation, "Eins", room_id=room, render=voiced(sound))
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
        await face.settled()
        await talks_over(participation, hops, room, guest.peer_id, seats=(host, guest))
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)

        await speak(participation, "Ja", room_id=room, render=voiced(pcm("r")), interrupted="1", keeps_queue=True)

        cleared = [whole(sound), whole(pcm("b")), CLEAR]
        assert await face.fed() == [*cleared, whole(pcm("r")), whole(pcm("b"))]
        second.cancel()

    async def test_call_507_a_reply_that_waited_for_the_talk_over_is_fed_before_the_queue(
        self, participation, hops, call, room, agent, open_face
    ):
        """CALL-507."""
        host, guest, *_ = call
        face = await open_face(agent)
        sound = pcm("a", 4.0)
        await speak(participation, "Eins", room_id=room, render=voiced(sound))
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
        await face.settled()
        await talks_over(participation, hops, room, guest.peer_id, seats=(host, guest))
        cleared = [whole(sound), whole(pcm("b")), CLEAR]

        reply = asyncio.create_task(
            participation.speak(
                GUEST,
                room,
                "Ja",
                voicing(voiced(pcm("r"))),
                None,
                interrupted=NamedHold("1"),
                keeps_queue=True,
            )
        )
        assert await face.fed() == cleared
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)

        assert await reply is SpeakStarted.SPOKEN
        assert await face.fed() == [*cleared, whole(pcm("r")), whole(pcm("b"))]
        second.cancel()

    async def test_call_509_a_started_sentence_whose_voice_breaks_off_is_cleared_once_cut_and_the_next_is_fed(
        self, participation, room, agent, open_face
    ):
        """CALL-509."""
        face = await open_face(agent)
        stream = StreamedSentence(HEADER)
        first = await waiting_to_speak(participation, "Eins", stream.render, room_id=room)
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
        await stream.chunk(pcm("a"))
        assert await first is SpeakStarted.SPOKEN
        await face.settled()

        await stream.breaks_off()

        assert await second is SpeakStarted.SPOKEN
        # The one behind may have gone out ahead of the cut, whose clear drops it too: it is fed again from its start.
        fed = await face.fed()
        assert (fed[0], fed[-2:]) == (whole(pcm("a")), [CLEAR, whole(pcm("b"))])

    async def test_call_509_a_later_sentences_broken_voice_leaves_the_earlier_one_playing(
        self, participation, room, agent, open_face
    ):
        """CALL-509."""
        face = await open_face(agent)
        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))
        stream = StreamedSentence(HEADER)
        second = await waiting_to_speak(participation, "Zwei", stream.render, room_id=room)

        await stream.chunk(pcm("b"))
        await stream.breaks_off()

        assert await face.fed() == [whole(pcm("a")), whole(pcm("b"))]
        second.cancel()


async def service_fails(face):
    face.service.fail(RefusalCode.UNAVAILABLE)


async def service_hangs_up(face):
    face.service.hang_up()


async def token_lapses(face):
    face.session.end(VideoFailure.TOKEN_LAPSED)


async def left_running(running):
    """The tasks started since `running` that have not ended once the event loop is at rest."""
    await until_every_other_task_is_blocked()
    return [task for task in asyncio.all_tasks() - running if not task.done()]


class TestTheSessionsEnd:
    @pytest.mark.parametrize(
        "end", [service_fails, service_hangs_up, token_lapses], ids=["an_error", "a_close", "a_token_lapse"]
    )
    async def test_call_511_a_session_that_ends_inside_a_sentence_leaves_the_call_as_it_was(
        self, participation, scheduler, room, agent, open_face, end
    ):
        """CALL-511."""
        running = asyncio.all_tasks()
        face = await open_face(agent, 0.4)
        stream = StreamedSentence(HEADER)
        first = await waiting_to_speak(participation, "Eins", stream.render, room_id=room)
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
        # More than half the limit: the feeding waits for room on a deadline when the session ends.
        await stream.chunk(pcm("a", 1.0))
        await face.play_started()
        assert await first is SpeakStarted.SPOKEN

        await end(face)
        await asyncio.to_thread(face.service.wait_until_closed)

        await stream.chunk(pcm("a"))
        await stream.ends_after(200)
        await scheduler.advance(0.25)
        assert await second is SpeakStarted.SPOKEN
        await scheduler.advance(0.25)
        assert await left_running(running) == []

    @pytest.mark.parametrize(
        "end", [leave_by_the_agent, end_by_the_host, shut_down], ids=["leave", "call_end", "shutdown"]
    )
    async def test_call_511_the_end_of_the_agents_place_leaves_no_task_and_logs_no_error(
        self, participation, scheduler, call, room, agent, open_face, end
    ):
        """CALL-511."""
        host, guest, *_ = call
        running = asyncio.all_tasks()
        face = await open_face(agent, 0.4)
        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a", 2.0)))
        # The feeding waits for room on a deadline once the first frame left.
        await face.play_started()

        with captured("hopin", level="error") as errors:
            await end(participation, host, guest, agent)
            await asyncio.to_thread(face.service.wait_until_closed)
            await scheduler.advance(0.25)

            assert await left_running(running) == []
        assert errors.all() == []

    async def test_call_511_a_service_that_stops_reading_holds_one_start_to_its_bound_and_never_the_end(
        self, participation, scheduler, room, agent, open_face, monkeypatch
    ):
        """CALL-511, CALL-520."""
        monkeypatch.setattr(video_session, "VIDEO_SESSION_CLOSE_SECONDS", 0.2)
        running = asyncio.all_tasks()
        face = await open_face(agent, 10_000)
        face.service.stop_reading()
        # More than the kernel buffers of a loopback connection take, so the send of it waits for a reader.
        unread = bytes(32 * 1024 * 1024)

        first = await waiting_to_speak(participation, "Eins", voiced(unread), room_id=room)
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
        await until_every_other_task_is_blocked()
        assert not first.done()
        await scheduler.advance(1.5)
        assert await first is SpeakStarted.SPOKEN
        await scheduler.advance(seconds_of(unread) + 0.1)

        assert await second is SpeakStarted.SPOKEN
        await participation.leave(GUEST, room)
        async with asyncio.timeout(5):
            await asyncio.gather(*await left_running(running), return_exceptions=True)
        face.service.read_again()


FACE_START_ENDED = "face_start.ended"


def start_lines(lines):
    """The lines of the waits for a face's first frame: how each ended, why, and whether the service was still playing
    the sentence before."""
    return [(line["outcome"], line.get("reason"), line["previous_stopped"]) for line in lines.events(FACE_START_ENDED)]


async def the_service_is_gone(face):
    face.session.end(VideoFailure.GONE)


async def its_viewer_cannot_be_ended(face):
    face.session.end(VideoFailure.VIEWER_UNDELIVERED)


async def the_service_drains(face):
    face.service.hang_up(CloseCode.SERVICE_RESTART)


async def stops_reading_inside_the_playing_sentence(participation, face, room):
    """The agent's sentence has started and the service stopped reading inside it, so the feeding stands there; the
    sentence plays out on HopIn's clock within a quarter of a second."""
    stream = StreamedSentence(HEADER)
    first = await waiting_to_speak(participation, "Eins", stream.render, room_id=room)
    await stream.chunk(pcm("a"))
    await face.play_started()
    assert await first is SpeakStarted.SPOKEN
    face.service.stop_reading()
    # More than the kernel buffers of a loopback connection take, so the send of it waits for a reader.
    await stream.chunk(bytes(32 * 1024 * 1024))
    await stream.ends_after(200)


async def hidden_without_a_viewer(call, agent, link, participation, open_face):
    host = call[0]
    await host.say(hidden_report(agent.agent_id))
    return host


async def hidden_for_an_agent_of_another_room(call, agent, link, participation, open_face):
    guest = call[1]
    other = await link.join("guest")
    elsewhere = await participation.dial_in(GUEST, room_of(other), "Haydn")
    await open_face(elsewhere, watcher=None)
    await guest.say(hidden_report(elsewhere.agent_id))
    return guest


async def hidden_from_no_call(call, agent, link, participation, open_face):
    stranger = await connect(link, "stranger")
    await stranger.say(hidden_report(agent.agent_id))
    return stranger


async def attempt_refused(participation, open_face, agent):
    looks = participation.video_looks
    looks.refused(agent, looks.attempt(agent), VideoFailure.BUSY)


async def no_session(participation, open_face, agent):
    """None opens, as with the video origin unset."""


async def a_session(participation, open_face, agent):
    await open_face(agent)


def continued_lines(participation, room):
    return [(line.text, line.continues) for line in participation.read_window(GUEST, room).lines]


async def sent_of_the_last_sentence(face):
    """The seconds the service took of the last sentence sent to it."""
    sound, _ended = (await face.fed())[-1]
    return seconds_of(sound)


async def ends_with_no_sample(stream):
    await stream.ends_after(0)


async def breaks_with_no_sample(stream):
    await stream.breaks_off()


async def the_host_begins_to_talk(participation, hops, member_hearing, call):
    """A record of the talk-over will outlive it, so the window says whether the sentence plays."""
    hears_the_host(member_hearing, call)
    participation.person_started(await hops.of(call[0].peer_id))


async def stops_after_the_first_word(participation, hops, call, *, host_talks=False):
    """The guest talks over the agent, every seat stops after its first word, and the guest's turn ends with a word, so
    the hold goes on only by a decision. A host who `host_talks` joins the record and holds nothing."""
    host, guest, *_ = call
    await talks_over(participation, hops, room_of(host), guest.peer_id)
    await seats_stop(host, guest, played_seconds=seconds_of(bytes(HEARD_BYTES)))
    if host_talks:
        await participation.voice_lasted(room_of(host), host.peer_id)
    await ends_a_turn_with_a_word(participation, hops, guest.peer_id)


async def playing_watched(participation, face, room, render, *, behind=()):
    """`Guten Tag`, made by `render`, whose first frame left, with a sentence waiting behind it for each of `behind`, a
    word and its sound."""
    first = await waiting_to_speak(participation, "Guten Tag", render, room_id=room)
    waiting = [await waiting_to_speak(participation, text, voiced(pcm(sound)), room_id=room) for text, sound in behind]
    await face.play_started()
    assert await first is SpeakStarted.SPOKEN
    return waiting


TWO_BEHIND = (("Zwei", "b"), ("Drei", "c"))


async def continues(participation, face, room, hold="1", *, finish=False):
    """The agent's `continue_speaking` of the hold, as a task, once what it sent is at the service."""
    answer = asyncio.create_task(participation.continue_speaking(GUEST, room, NamedHold(hold), finish=finish))
    await face.settled()
    return answer


def went_on(participation, room, seat, answer):
    """Whether the continue is answered, how often the seats were told `agent_continued`, and whether the window says
    `playing`."""
    return (answer.done(), len(seat.frames(CONTINUED)), standing(participation, room)[1])


STILL_WAITS = (False, 0, False)
WENT_ON = (True, 1, True)


def stops_and_voices(seat):
    """How often the seat was told to stop the agent's sound, and how often its voice."""
    return len(seat.frames(STOP)), len(seat.frames(VOICE))


def wait_lines(lines):
    """The lines of the waits for a face's first frame: how each ended, why, and whether it waited for a rest."""
    return [(line["outcome"], line.get("reason"), line["resumed"]) for line in lines.events(FACE_START_ENDED)]


async def waiting_for_a_frame(participation, hops, call, face, room, *, resumed):
    """A watched `Guten Tag` whose `speak` waits for its first frame, or, where `resumed`, whose continue after a hold
    waits for its rest's."""
    render = voiced(counted(2.0), WORD_END_MARKS)
    if not resumed:
        speaking = await waiting_to_speak(participation, "Guten Tag", render, room_id=room)
        await face.settled()
        return speaking
    await playing_watched(participation, face, room, render)
    await stops_after_the_first_word(participation, hops, call)
    return await continues(participation, face, room)


@pytest.mark.usefixtures("silent_service")
class TestTheStartWaitsForTheFace:
    async def test_call_519_a_watched_sentence_starts_at_the_word_that_its_first_frame_left_and_not_before(
        self, participation, call, room, agent, open_face
    ):
        """CALL-519, CALL-524."""
        face = await open_face(agent)
        with captured("hopin", level="info") as lines:
            answer = await waiting_to_speak(participation, "Eins", voiced(pcm("a")), room_id=room)
            await face.settled()
            assert (answer.done(), call[1].frames(VOICE)) == (False, [])

            await face.play_started()

            assert (answer.done(), len(call[1].frames(VOICE))) == (True, 1)
        assert (await answer, start_lines(lines)) == (SpeakStarted.SPOKEN, [("ok", None, True)])

    async def test_call_520_without_the_word_in_time_the_session_ends_once_and_the_sentence_starts(
        self, participation, scheduler, call, room, agent, open_face
    ):
        """CALL-520, CALL-524."""
        face = await open_face(agent)
        with captured("hopin", level="info") as lines:
            answer = await waiting_to_speak(participation, "Eins", voiced(pcm("a")), room_id=room)
            await face.settled()
            await scheduler.advance(1.49)
            await until_every_other_task_is_blocked()
            assert not answer.done()

            await scheduler.advance(0.02)

            assert await answer is SpeakStarted.SPOKEN
            await asyncio.to_thread(face.service.wait_until_closed)
            await until_every_other_task_is_blocked()
        [ended] = lines.events(ENDED_EVENT)
        assert (ended["outcome"], ended["reason"]) == ("refused", "start_late")
        assert start_lines(lines) == [("refused", "start_late", True)]
        step_fields = ("duration_ms", "outcome", "reason", "span_id", "parent_span_id")
        assert fields_of(lines.events(FACE_START_ENDED), *step_fields) == [
            {
                "event": FACE_START_ENDED,
                "level": "info",
                "room_ref": room_reference(room),
                "agent_id": agent.agent_id,
                "previous_stopped": True,
                "resumed": False,
            }
        ]
        assert (face.looks.video_of(agent), call[1].frames(VIDEO)[-1]["video"]) == (None, None)

    @pytest.mark.parametrize("ends", [ends_with_no_sample, breaks_with_no_sample], ids=["ends", "breaks_off"])
    async def test_call_519_a_head_with_no_sample_behind_a_feeding_that_stands_is_answered_at_once(
        self, participation, scheduler, room, agent, open_face, monkeypatch, ends
    ):
        """CALL-519, CALL-520, CALL-523, CALL-524."""
        monkeypatch.setattr(video_session, "VIDEO_SESSION_CLOSE_SECONDS", 0.2)
        face = await open_face(agent, 10_000)
        with captured("hopin", level="info") as lines:
            await stops_reading_inside_the_playing_sentence(participation, face, room)
            stream = StreamedSentence(HEADER)
            second = await waiting_to_speak(participation, "Zwei", stream.render, room_id=room)
            await scheduler.advance(0.25)
            await until_every_other_task_is_blocked()
            assert not second.done()

            await ends(stream)
            await until_every_other_task_is_blocked()

            assert await second is SpeakStarted.SPOKEN
            assert face.looks.video_of(agent) is not None
            third = await waiting_to_speak(participation, "Drei", voiced(pcm("c")), room_id=room)
            await scheduler.advance(0.25)
            await until_every_other_task_is_blocked()
            assert not third.done()
            await scheduler.advance(1.5)
            assert await third is SpeakStarted.SPOKEN
        assert face.looks.video_of(agent) is None
        assert [reason for _, reason, _ in start_lines(lines)] == [None, "no_sound", "start_late"]
        face.service.read_again()

    async def test_call_520_a_feeding_that_stands_in_the_sentence_before_does_not_hold_the_start_past_its_bound(
        self, participation, scheduler, room, agent, open_face, monkeypatch
    ):
        """CALL-520."""
        monkeypatch.setattr(video_session, "VIDEO_SESSION_CLOSE_SECONDS", 0.2)
        face = await open_face(agent, 10_000)
        with captured("hopin", level="info") as lines:
            await stops_reading_inside_the_playing_sentence(participation, face, room)
            second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
            await scheduler.advance(0.25)
            await until_every_other_task_is_blocked()
            assert not second.done()

            await scheduler.advance(1.5)

            assert await second is SpeakStarted.SPOKEN
        assert face.looks.video_of(agent) is None
        assert start_lines(lines)[-1] == ("refused", "start_late", False)
        face.service.read_again()

    @pytest.mark.parametrize(
        "end",
        [
            service_fails,
            service_hangs_up,
            the_service_is_gone,
            its_viewer_cannot_be_ended,
            token_lapses,
            the_service_drains,
        ],
        ids=["an_error", "a_close", "gone", "viewer_undelivered", "a_token_lapse", "a_drain"],
    )
    @pytest.mark.parametrize(
        ("resumed", "gone_on"), [(False, SpeakStarted.SPOKEN), (True, None)], ids=["a_start", "a_rest"]
    )
    async def test_call_519_526_a_session_that_ends_in_the_wait_lets_it_start_or_go_on_at_once(
        self, participation, scheduler, hops, call, room, agent, open_face, end, resumed, gone_on
    ):
        """CALL-519, CALL-526, CALL-511, CALL-524."""
        face = await open_face(agent)
        with captured("hopin", level="info") as lines:
            answer = await waiting_for_a_frame(participation, hops, call, face, room, resumed=resumed)
            assert not answer.done()

            await end(face)
            await asyncio.to_thread(face.service.wait_until_closed)
            await until_every_other_task_is_blocked()

            assert await answer is gone_on
            await scheduler.advance(1.5)
        assert wait_lines(lines)[resumed:] == [("refused", "session_ended", resumed)]
        assert len(lines.events(ENDED_EVENT)) == 1

    @pytest.mark.parametrize(
        ("resumed", "refusal", "clears"),
        [(False, SpeakRefusal.STOPPED, 1), (True, ContinueSpeakingRefusal.NOT_INTERRUPTED, 2)],
        ids=["a_start", "a_rest"],
    )
    async def test_call_520_526_a_stop_in_the_wait_answers_it_and_no_bound_ends_the_session_later(
        self, participation, scheduler, hops, call, room, agent, open_face, resumed, refusal, clears
    ):
        """CALL-520, CALL-526, CALL-509, CALL-523, CALL-524."""
        face = await open_face(agent)
        with captured("hopin", level="info") as lines:
            answer = await waiting_for_a_frame(participation, hops, call, face, room, resumed=resumed)

            await participation.stop_speaking(GUEST, room)

            assert await answer is refusal
            await scheduler.advance(1.5)
            await face.settled()
        assert (await face.fed()).count(CLEAR) == clears
        assert wait_lines(lines)[resumed:] == [("cancelled", None, resumed)]
        assert (face.looks.video_of(agent) is not None, lines.events(ENDED_EVENT)) == (True, [])

    async def test_call_519_one_the_service_started_before_its_turn_starts_when_the_one_before_ends(
        self, participation, scheduler, room, agent, open_face
    ):
        """CALL-519, CALL-126."""
        face = await open_face(agent)
        with captured("hopin", level="info") as lines:
            first = await waiting_to_speak(participation, "Eins", voiced(pcm("a")), room_id=room)
            await face.play_started()
            assert await first is SpeakStarted.SPOKEN
            second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
            await face.play_started(1)

            await scheduler.advance(0.25)

            assert await second is SpeakStarted.SPOKEN
        assert (continued_lines(participation, room), len(start_lines(lines))) == ([("Eins", True)], 1)

    @pytest.mark.parametrize("stopped", [False, True], ids=["still_playing_there", "stopped_there"])
    async def test_call_519_one_whose_first_frame_leaves_after_the_one_before_ended_starts_at_that_word(
        self, participation, scheduler, call, room, agent, open_face, stopped
    ):
        """CALL-519."""
        face = await open_face(agent)
        first = await waiting_to_speak(participation, "Eins", voiced(pcm("a")), room_id=room)
        await face.play_started()
        assert await first is SpeakStarted.SPOKEN
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
        if stopped:
            await face.play_stopped()
        with captured("hopin", level="info") as lines:
            await scheduler.advance(0.25)
            await face.settled()
            assert (second.done(), len(call[1].frames(VOICE))) == (False, 1)

            await face.play_started(1)

        assert (await second, len(call[1].frames(VOICE))) == (SpeakStarted.SPOKEN, 2)
        assert start_lines(lines) == [("ok", None, stopped)]

    @pytest.mark.parametrize(
        ("heard_of_the_face", "session_stays", "told"),
        [(True, True, ("ok", None, True)), (False, False, ("refused", "start_late", True))],
        ids=["started_in_time", "never_started"],
    )
    async def test_call_520_the_bound_counts_from_the_first_sample_and_a_slow_voice_ends_no_face(
        self, participation, scheduler, room, agent, open_face, heard_of_the_face, session_stays, told
    ):
        """CALL-520."""
        face = await open_face(agent)
        stream = StreamedSentence(HEADER)
        with captured("hopin", level="info") as lines:
            answer = await waiting_to_speak(participation, "Eins", stream.render, room_id=room)
            await face.settled()
            await scheduler.advance(10)
            await until_every_other_task_is_blocked()
            assert (answer.done(), face.looks.video_of(agent) is not None) == (False, True)
            await stream.chunk(pcm("a"))
            await face.settled()
            await scheduler.advance(1.49)
            await until_every_other_task_is_blocked()
            assert not answer.done()

            if heard_of_the_face:
                await face.play_started()
            else:
                await scheduler.advance(0.02)

            assert await answer is SpeakStarted.SPOKEN
        assert (face.looks.video_of(agent) is not None, start_lines(lines)) == (session_stays, [told])

    @pytest.mark.parametrize("ends", [ends_with_no_sample, breaks_with_no_sample], ids=["ends", "breaks_off"])
    @pytest.mark.parametrize("in_the_wait", [False, True], ids=["before_its_turn", "in_the_wait"])
    async def test_call_519_a_head_whose_voice_has_no_sample_is_answered_at_once_and_the_one_behind_is_fed(
        self, participation, scheduler, room, agent, open_face, ends, in_the_wait
    ):
        """CALL-519, CALL-523."""
        face = await open_face(agent)
        with captured("hopin", level="info") as lines:
            first = await waiting_to_speak(participation, "Eins", voiced(pcm("a")), room_id=room)
            await face.play_started()
            assert await first is SpeakStarted.SPOKEN
            stream = StreamedSentence(HEADER)
            second = await waiting_to_speak(participation, "Zwei", stream.render, room_id=room)
            third = await waiting_to_speak(participation, "Drei", voiced(pcm("c")), room_id=room)
            if not in_the_wait:
                await ends(stream)
            await scheduler.advance(0.25)
            await face.settled()
            if in_the_wait:
                assert not second.done()
                await ends(stream)

            await face.settled()

            assert await second is SpeakStarted.SPOKEN
            assert face.looks.video_of(agent) is not None
        assert await face.fed() == [whole(pcm("a")), whole(pcm("c"))]
        # One that ended before its turn is passed over at the ask, so nothing waits for it.
        assert (("refused", "no_sound") in [told[:2] for told in start_lines(lines)]) is in_the_wait
        third.cancel()

    async def test_call_519_a_voice_that_breaks_off_in_the_wait_starts_at_the_word_and_is_cut_with_one_clear(
        self, participation, room, agent, open_face
    ):
        """CALL-519, CALL-509."""
        face = await open_face(agent)
        stream = StreamedSentence(HEADER)
        answer = await waiting_to_speak(participation, "Eins", stream.render, room_id=room)
        await stream.chunk(pcm("a"))
        await face.settled()
        await stream.breaks_off()
        await face.settled()
        assert not answer.done()

        await face.play_started()

        assert await answer is SpeakStarted.SPOKEN
        assert await face.fed() == [whole(pcm("a")), CLEAR]
        assert [line.cut for line in participation.read_window(GUEST, room).lines] == [True]

    async def test_call_510_a_hold_in_the_wait_clears_and_going_on_waits_anew_for_the_new_first_frame(
        self, participation, scheduler, hops, call, room, agent, open_face
    ):
        """CALL-510, CALL-520, CALL-523, CALL-524."""
        face = await open_face(agent)
        with captured("hopin", level="info") as lines:
            answer = await waiting_to_speak(participation, "Eins", voiced(pcm("a")), room_id=room)
            await face.settled()
            await scheduler.advance(1.0)

            await talks_over(participation, hops, room, call[1].peer_id)

            assert await face.fed() == [whole(pcm("a")), CLEAR]
            await scheduler.advance(1.0)
            assert not answer.done()
            await turn_ends(participation, hops, call[1].peer_id)
            assert await face.fed() == [whole(pcm("a")), CLEAR, whole(pcm("a"))]
            await face.play_started()
            assert not answer.done()
            await scheduler.advance(1.49)
            await until_every_other_task_is_blocked()
            assert not answer.done()
            await face.play_started(1)
            assert await answer is SpeakStarted.SPOKEN
        assert start_lines(lines) == [("cancelled", None, True), ("ok", None, True)]

    async def test_call_519_a_hold_in_the_wait_gives_way_to_another_agent_and_the_late_word_changes_nothing(
        self, participation, scheduler, hops, call, room, agent, open_face
    ):
        """CALL-519, CALL-433, CALL-523, CALL-524."""
        guest = call[1]
        face = await open_face(agent)
        with captured("hopin", level="info") as lines:
            answer = await waiting_to_speak(participation, "Eins", voiced(pcm("a")), room_id=room)
            await face.settled()
            await talks_over(participation, hops, room, guest.peer_id)
            await ends_a_turn_with_a_word(participation, hops, guest.peer_id)

            other = await speak(participation, "Ich", who=HOST, room_id=room)
            await face.play_started()
            await scheduler.advance(1.5)

        assert (await answer, other) == (SpeakRefusal.STOPPED, SpeakStarted.SPOKEN)
        assert start_lines(lines) == [("cancelled", None, True)]
        assert face.looks.video_of(agent) is not None

    @pytest.mark.parametrize(
        "end",
        [
            leave_by_the_agent,
            remove_by_the_host,
            remove_by_the_sponsor,
            pause_with_the_sponsors_seat,
            end_by_the_host,
            shut_down,
        ],
        ids=["leave", "removal", "sponsor_removal", "park", "call_end", "shutdown"],
    )
    @pytest.mark.parametrize("resumed", [False, True], ids=["a_start", "a_rest"])
    async def test_call_511_the_end_of_the_agents_place_in_the_wait_leaves_no_bound_task_or_error(
        self, participation, scheduler, hops, call, room, agent, open_face, end, resumed
    ):
        """CALL-511, CALL-520, CALL-523, CALL-524, CALL-526."""
        host, guest, *_ = call
        running = asyncio.all_tasks()
        face = await open_face(agent)
        with captured("hopin", level="info") as lines:
            answer = await waiting_for_a_frame(participation, hops, call, face, room, resumed=resumed)

            await end(participation, host, guest, agent)

            assert await answer is AgentRefusal.GONE
            await scheduler.advance(1.5)
            await until_every_other_task_is_blocked()
            if end is pause_with_the_sponsors_seat:
                assert face.looks.video_of(agent) is not None
                # One clear for the park, after the hold's where a rest waited.
                assert (await face.fed()).count(CLEAR) == 1 + resumed
            else:
                await asyncio.to_thread(face.service.wait_until_closed)
                assert await left_running(running) == []
        assert wait_lines(lines)[resumed:] == [("cancelled", None, resumed)]
        # The line of the park's own cut socket is the seat's, not the wait's.
        errors = [line["event"] for line in lines.all() if line["level"] == "error"]
        assert [event for event in errors if event != "websocket.failed"] == []

    async def test_call_519_a_start_while_no_seat_watches_does_not_wait_though_it_was_handed_over(
        self, participation, scheduler, room, agent, open_face
    ):
        """CALL-519, CALL-523."""
        face = await open_face(agent)
        with captured("hopin", level="info") as lines:
            first = await waiting_to_speak(participation, "Eins", voiced(pcm("a")), room_id=room)
            await face.play_started()
            assert await first is SpeakStarted.SPOKEN
            second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
            await face.seat.reports_the_end()

            await scheduler.advance(0.25)

            assert await second is SpeakStarted.SPOKEN
        assert (len(start_lines(lines)), face.looks.video_of(agent) is not None) == (1, True)

    @pytest.mark.parametrize(
        ("started_in_time", "told"),
        [(True, ("ok", None, True)), (False, ("refused", "start_late", True))],
        ids=["at_the_word", "at_the_bound"],
    )
    async def test_call_520_the_last_watching_seat_that_leaves_in_the_wait_leaves_the_wait_as_it_is(
        self, participation, scheduler, room, agent, open_face, started_in_time, told
    ):
        """CALL-519, CALL-520."""
        face = await open_face(agent)
        with captured("hopin", level="info") as lines:
            answer = await waiting_to_speak(participation, "Eins", voiced(pcm("a")), room_id=room)
            await face.settled()

            await face.seat.reports_the_end()

            await face.settled()
            assert not answer.done()
            if started_in_time:
                await face.play_started()
            else:
                await scheduler.advance(1.5)
            assert await answer is SpeakStarted.SPOKEN
        assert start_lines(lines) == [told]

    async def test_call_519_a_seat_that_watches_inside_a_sentence_has_the_one_behind_wait_for_its_first_frame(
        self, participation, scheduler, room, call, agent, open_face, seat_at
    ):
        """CALL-519, CALL-507."""
        face = await open_face(agent, watcher=None)
        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
        await seat_at(call[1], agent).watches()

        await scheduler.advance(0.25)

        await face.settled()
        assert not second.done()
        await face.play_started()
        assert await second is SpeakStarted.SPOKEN

    async def test_call_519_after_a_written_sentence_the_next_spoken_one_waits_for_its_first_frame(
        self, participation, scheduler, room, agent, open_face
    ):
        """CALL-519, CALL-507."""
        face = await open_face(agent)
        first = await waiting_to_speak(participation, "Eins", voiced(pcm("a")), room_id=room)
        await face.play_started()
        assert await first is SpeakStarted.SPOKEN
        written = await waiting_to_speak(participation, "Zwei", renders_failing, room_id=room)
        third = await waiting_to_speak(participation, "Drei", voiced(pcm("c")), room_id=room)

        await scheduler.advance(0.25)

        await face.settled()
        assert (await written, third.done()) == (SpeakFallback.WRITTEN, False)
        await face.play_started(1)
        assert await third is SpeakStarted.SPOKEN

    @pytest.mark.parametrize("waited", [False, True], ids=["after_the_talk_over", "waiting_for_the_talk_over"])
    async def test_call_519_a_reply_that_keeps_the_queue_and_then_the_queue_each_start_at_their_first_frame(
        self, participation, scheduler, hops, call, room, agent, open_face, waited
    ):
        """CALL-519, CALL-261."""
        host, guest, *_ = call
        face = await open_face(agent)
        first = await waiting_to_speak(participation, "Eins", voiced(pcm("a", 4.0)), room_id=room)
        await face.play_started()
        assert await first is SpeakStarted.SPOKEN
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
        await face.settled()
        await talks_over(participation, hops, room, guest.peer_id, seats=(host, guest))
        if not waited:
            await ends_a_turn_with_a_word(participation, hops, guest.peer_id)

        reply = asyncio.create_task(
            participation.speak(
                GUEST, room, "Ja", voicing(voiced(pcm("r"))), None, interrupted=NamedHold("1"), keeps_queue=True
            )
        )
        if waited:
            await face.settled()
            await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        await face.settled()

        assert not reply.done()
        await face.play_started(2)
        assert await reply is SpeakStarted.SPOKEN
        await scheduler.advance(0.25)
        await face.settled()
        assert not second.done()
        await face.play_started(3)
        assert await second is SpeakStarted.SPOKEN

    async def test_call_519_only_the_watched_agent_waits_and_keeps_the_other_refused_meanwhile(
        self, participation, scheduler, room, call, agent, open_face
    ):
        """CALL-519, CALL-167."""
        face = await open_face(agent)
        await open_face(call[3], watcher=None)
        first = await waiting_to_speak(participation, "Eins", voiced(pcm("a")), room_id=room)

        while_it_waits = await speak(participation, "Zwei", who=HOST, room_id=room)
        await face.play_started()
        assert await first is SpeakStarted.SPOKEN
        while_it_speaks = await speak(participation, "Zwei", who=HOST, room_id=room)
        await scheduler.advance(0.25)
        unwatched = await speak(participation, "Zwei", who=HOST, room_id=room)

        assert (while_it_waits, while_it_speaks, unwatched) == (
            SpeakRefusal.TAKEN,
            SpeakRefusal.TAKEN,
            SpeakStarted.SPOKEN,
        )

    @pytest.mark.parametrize(
        ("arrange", "rate"),
        [
            (no_session, SOUND_FORMAT.sample_rate),
            (attempt_refused, SOUND_FORMAT.sample_rate),
            (a_session, UNKNOWN_RATE),
        ],
        ids=["no_session", "no_place_at_the_service", "a_rate_not_taken"],
    )
    async def test_call_519_without_a_face_that_takes_it_a_sentence_starts_at_once_with_no_wait(
        self, participation, room, agent, open_face, arrange, rate
    ):
        """CALL-519, CALL-506, CALL-523."""
        await arrange(participation, open_face, agent)
        with captured("hopin", level="info") as lines:
            answer = await speak(participation, "Eins", room_id=room, render=at_rate(rate, voiced(pcm("a"))))

        assert (answer, start_lines(lines)) == (SpeakStarted.SPOKEN, [])
        assert [task for task in asyncio.all_tasks() if task.get_name() == face_sound.BOUNDING_TASK] == []

    async def test_call_521_a_hidden_seat_does_not_watch_and_watches_again_once_its_page_shows_the_face(
        self, participation, scheduler, room, agent, open_face
    ):
        """CALL-521."""
        face = await open_face(agent)
        first = await waiting_to_speak(participation, "Eins", voiced(pcm("a")), room_id=room)
        await face.settled()

        with captured("hopin", level="debug") as lines:
            await face.seat.reports_hidden()
            await face.settled()
        assert lines.all() == []

        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
        await face.settled()
        assert not first.done()
        await face.play_started()
        assert await first is SpeakStarted.SPOKEN
        await scheduler.advance(0.25)
        await face.settled()
        assert second.done()
        assert (await second, await face.fed()) == (SpeakStarted.SPOKEN, [whole(pcm("a")), CLEAR])
        await face.seat.reports_shown()
        third = await waiting_to_speak(participation, "Drei", voiced(pcm("c")), room_id=room)
        await scheduler.advance(0.25)
        await face.settled()
        assert not third.done()
        assert await face.fed() == [whole(pcm("a")), CLEAR, whole(pcm("c"))]
        third.cancel()

    async def test_call_521_one_of_two_watching_seats_hidden_changes_nothing(
        self, participation, room, call, agent, open_face, seat_at
    ):
        """CALL-521."""
        face = await open_face(agent)
        await seat_at(call[0], agent).watches()

        await face.seat.reports_hidden()

        answer = await waiting_to_speak(participation, "Eins", voiced(pcm("a")), room_id=room)
        await face.settled()
        assert (answer.done(), await face.fed()) == (False, [whole(pcm("a"))])
        answer.cancel()

    @pytest.mark.parametrize(
        "reported", [hidden_without_a_viewer, hidden_for_an_agent_of_another_room, hidden_from_no_call]
    )
    async def test_call_521_a_hidden_report_that_is_of_no_watcher_is_dropped_without_an_error(
        self, link, participation, room, call, agent, open_face, reported
    ):
        """CALL-521."""
        face = await open_face(agent)

        reporter = await reported(call, agent, link, participation, open_face)

        answer = await waiting_to_speak(participation, "Eins", voiced(pcm("a")), room_id=room)
        await face.settled()
        assert (answer.done(), reporter.frames(SignalType.ERROR)) == (False, [])
        answer.cancel()

    async def test_call_521_a_seat_that_was_hidden_and_resumed_watches_only_from_its_new_viewers_report(
        self, participation, scheduler, room, call, agent, open_face
    ):
        """CALL-521, CALL-517."""
        host = call[0]
        face = await open_face(agent, watcher=host)
        await face.seat.reports_hidden()
        await host.drop()
        await host.resume()
        await host.accept_resumption()
        await face.seat.reports_shown()

        first = await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))

        assert (first, await face.fed()) == (SpeakStarted.SPOKEN, [])
        await face.seat.watches()
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
        await scheduler.advance(0.25)
        await face.settled()
        assert not second.done()
        second.cancel()

    async def test_call_508_after_the_playout_ran_dry_no_more_than_half_the_limit_goes_before_the_first_frame_left(
        self, participation, scheduler, room, agent, open_face
    ):
        """CALL-508, CALL-522."""
        face = await open_face(agent, 2.0)
        first = await waiting_to_speak(participation, "Eins", voiced(pcm("a")), room_id=room)
        await face.play_started()
        assert await first is SpeakStarted.SPOKEN
        await played(scheduler, face, 1.0)

        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b", 3.0)), room_id=room)
        await face.settled()
        await scheduler.advance(1.2)

        assert await sent_of_the_last_sentence(face) == pytest.approx(1.0)
        await face.play_started(1)
        assert await second is SpeakStarted.SPOKEN
        await played(scheduler, face, 0.5)
        assert await sent_of_the_last_sentence(face) == pytest.approx(1.5)

    async def test_call_508_what_a_queued_sentence_sent_while_the_one_before_played_waits_for_its_own_first_frame(
        self, participation, scheduler, room, agent, open_face
    ):
        """CALL-508, CALL-522."""
        face = await open_face(agent, 2.0)
        first = await waiting_to_speak(participation, "Eins", voiced(pcm("a", 1.5)), room_id=room)
        await face.play_started()
        assert await first is SpeakStarted.SPOKEN
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b", 3.0)), room_id=room)
        # The first sentence plays to its end, and the second one's first frame is late.
        for _ in range(6):
            await played(scheduler, face, 0.25)
        await face.play_stopped()

        for _ in range(4):
            await scheduler.advance(0.25)
            await face.settled()

        assert await sent_of_the_last_sentence(face) == pytest.approx(1.0)
        await face.play_started(1)
        assert await second is SpeakStarted.SPOKEN
        await played(scheduler, face, 0.5)
        assert await sent_of_the_last_sentence(face) == pytest.approx(1.5)

    async def test_call_508_what_a_sentence_sent_before_the_pause_does_not_count_as_played_until_it_started(
        self, participation, scheduler, room, agent, open_face
    ):
        """CALL-508, CALL-522."""
        face = await open_face(agent, 2.0)
        first = await waiting_to_speak(participation, "Eins", voiced(pcm("a")), room_id=room)
        await face.play_started()
        assert await first is SpeakStarted.SPOKEN
        stream = StreamedSentence(HEADER)
        second = await waiting_to_speak(participation, "Zwei", stream.render, room_id=room)
        await stream.chunk(pcm("b", 0.05))
        await played(scheduler, face, 1.0)

        await stream.chunk(pcm("c", 3.0))
        await face.settled()
        await scheduler.advance(1.2)

        assert await sent_of_the_last_sentence(face) == pytest.approx(1.0)
        second.cancel()

    async def test_call_508_the_first_frame_of_an_earlier_sentence_does_not_count_for_a_later_one(
        self, participation, scheduler, room, agent, open_face
    ):
        """CALL-508, CALL-522."""
        face = await open_face(agent, 2.0)
        first = await waiting_to_speak(participation, "Eins", voiced(pcm("a")), room_id=room)
        await face.play_started()
        assert await first is SpeakStarted.SPOKEN
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b", 0.9)), room_id=room)
        stream = StreamedSentence(HEADER)
        third = await waiting_to_speak(participation, "Drei", stream.render, room_id=room)
        await played(scheduler, face, 0.2)
        # The face is behind: the second has not started, and by the count all that was sent has played.
        await scheduler.advance(1.0)
        await stream.chunk(pcm("c", 3.0))

        # The second one's unplayed sound leaves the third no room, so the second is still the last the service took.
        assert await sent_of_the_last_sentence(face) == pytest.approx(0.9)
        await face.play_started(1)
        assert await second is SpeakStarted.SPOKEN
        # The second sentence plays to its end by the count.
        await scheduler.advance(2.0)
        await face.settled()
        # What has gone out of the third by now would count as played here, had the second one's word released it.
        await scheduler.advance(0.6)

        assert await sent_of_the_last_sentence(face) == pytest.approx(1.0)
        third.cancel()


async def nobody_ever_watched(face):
    pass


async def the_last_seat_leaves(face):
    await face.seat.reports_the_end()


async def the_last_seat_hides_its_page(face):
    await face.seat.reports_hidden()


@pytest.mark.usefixtures("silent_service")
class TestTheContinueWaitsForTheFace:
    @pytest.mark.parametrize("word_end_passed", [True, False], ids=["after_the_word_end", "before_the_word_end"])
    async def test_call_525_a_watched_continue_clears_once_then_sends_the_rest_and_the_waiting_and_goes_on_at_its_frame(
        self, participation, scheduler, hops, call, room, agent, open_face, member_hearing, word_end_passed
    ):
        """CALL-525, CALL-526, CALL-510."""
        face = await open_face(agent)
        sound = counted(2.0)
        await the_host_begins_to_talk(participation, hops, member_hearing, call)
        behind = await playing_watched(participation, face, room, voiced(sound, WORD_END_MARKS), behind=TWO_BEHIND)
        fed = [whole(sound), whole(pcm("b")), whole(pcm("c"))]
        await stops_after_the_first_word(participation, hops, call, host_talks=True)
        if word_end_passed:
            await played(scheduler, face, 0.3)

        with captured("hopin", level="info") as lines:
            answer = await continues(participation, face, room)

            rest = whole(sound[HEARD_BYTES:])
            assert await face.fed() == [*fed, CLEAR, rest, whole(pcm("b")), whole(pcm("c"))]
            await scheduler.advance(1.0)
            assert went_on(participation, room, call[1], answer) == STILL_WAITS

            await face.play_started(3)

            assert went_on(participation, room, call[1], answer) == WENT_ON
        assert (await answer, wait_lines(lines)) == (None, [("ok", None, True)])
        await scheduler.advance(seconds_of(sound[HEARD_BYTES:]) - 0.01)
        assert continued_lines(participation, room) == []
        await scheduler.advance(0.02)
        assert continued_lines(participation, room) == [("Guten Tag", True)]
        second, third = behind
        assert not second.done()
        await face.play_started(4)
        assert await second is SpeakStarted.SPOKEN
        third.cancel()

    async def test_call_525_the_rest_is_the_sound_from_the_held_sample_on_also_where_chunks_split_it(
        self, participation, hops, call, room, agent, open_face
    ):
        """CALL-525."""
        face = await open_face(agent)
        sound = counted(2.0)
        stream = StreamedSentence(HEADER[:17])
        first = await waiting_to_speak(participation, "Guten Tag", stream.render, room_id=room)
        await stream.marked(WORD_END_MARKS[0])
        await stream.chunk(HEADER[17:] + sound[: HEARD_BYTES - 1])
        await stream.chunk(sound[HEARD_BYTES - 1 : HEARD_BYTES + 1])
        await stream.chunk(sound[HEARD_BYTES + 1 :])
        await stream.ends_after(2000)
        await face.play_started()
        assert await first is SpeakStarted.SPOKEN
        await stops_after_the_first_word(participation, hops, call)

        answer = await continues(participation, face, room)

        assert await face.fed() == [whole(sound), CLEAR, whole(sound[HEARD_BYTES:])]
        await face.play_started(1)
        assert await answer is None

    async def test_call_526_without_the_word_in_time_the_session_ends_once_and_the_rest_goes_on(
        self, participation, scheduler, hops, call, room, agent, open_face, member_hearing
    ):
        """CALL-526, CALL-520, CALL-524."""
        face = await open_face(agent)
        await the_host_begins_to_talk(participation, hops, member_hearing, call)
        render = voiced(counted(2.0), WORD_END_MARKS)
        behind = await playing_watched(participation, face, room, render, behind=TWO_BEHIND)
        await stops_after_the_first_word(participation, hops, call, host_talks=True)

        with captured("hopin", level="info") as lines:
            answer = await continues(participation, face, room)
            await scheduler.advance(1.49)
            await until_every_other_task_is_blocked()
            assert went_on(participation, room, call[1], answer) == STILL_WAITS

            await scheduler.advance(0.02)

            assert await answer is None
            await asyncio.to_thread(face.service.wait_until_closed)
            await until_every_other_task_is_blocked()
            assert went_on(participation, room, call[1], answer) == WENT_ON
        [ended] = lines.events(ENDED_EVENT)
        assert (ended["reason"], wait_lines(lines)) == ("start_late", [("refused", "start_late", True)])
        await scheduler.advance(1.61)
        assert continued_lines(participation, room)[0] == ("Guten Tag", True)
        for waiting in behind:
            waiting.cancel()

    @pytest.mark.parametrize(
        ("heard_of_the_face", "told"),
        [(True, ("ok", None, True)), (False, ("refused", "start_late", True))],
        ids=["started_in_time", "never_started"],
    )
    async def test_call_526_the_bound_of_a_rest_counts_from_its_first_sample(
        self, participation, scheduler, hops, call, room, agent, open_face, heard_of_the_face, told
    ):
        """CALL-526, CALL-520."""
        face = await open_face(agent)
        sound = counted(2.0)
        stream = StreamedSentence(HEADER)
        first = await waiting_to_speak(participation, "Guten Tag", stream.render, room_id=room)
        await stream.marked(WORD_END_MARKS[0])
        await stream.chunk(sound[:HEARD_BYTES])
        await face.play_started()
        assert await first is SpeakStarted.SPOKEN
        await stops_after_the_first_word(participation, hops, call)

        with captured("hopin", level="info") as lines:
            answer = await continues(participation, face, room)
            await scheduler.advance(5)
            await until_every_other_task_is_blocked()
            assert (answer.done(), face.looks.video_of(agent) is not None) == (False, True)
            await stream.chunk(sound[HEARD_BYTES:])
            await face.settled()
            await scheduler.advance(1.49)
            await until_every_other_task_is_blocked()
            assert not answer.done()

            if heard_of_the_face:
                await face.play_started(1)
            else:
                await scheduler.advance(0.02)

            assert await answer is None
        assert wait_lines(lines) == [told]

    @pytest.mark.parametrize(
        ("ends", "line"),
        [
            (StreamedSentence.ends_after, ("Guten Tag", False, True)),
            (StreamedSentence.breaks_off, ("Guten", True, False)),
        ],
        ids=["the_sound_ends_there", "it_breaks_off"],
    )
    async def test_call_526_a_rest_without_a_sample_is_answered_at_once_and_the_next_waits_for_its_own_frame(
        self, participation, scheduler, hops, call, room, agent, open_face, ends, line
    ):
        """CALL-526, CALL-501, CALL-239."""
        face = await open_face(agent)
        heard = counted(0.4)
        stream = StreamedSentence(HEADER)
        first = await waiting_to_speak(participation, "Guten Tag", stream.render, room_id=room)
        await stream.marked(WORD_END_MARKS[0])
        await stream.chunk(heard)
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
        await face.play_started()
        assert await first is SpeakStarted.SPOKEN
        await stops_after_the_first_word(participation, hops, call)

        with captured("hopin", level="info") as lines:
            answer = await continues(participation, face, room)
            assert not answer.done()

            await (ends(stream, 400) if ends is StreamedSentence.ends_after else ends(stream))
            await face.settled()

            assert await answer is None
            await scheduler.advance(0.01)
            await face.settled()
            assert not second.done()
            await face.play_started(1)
            assert await second is SpeakStarted.SPOKEN
        [said] = participation.read_window(GUEST, room).lines
        shown = (said.text, said.cut, said.continues)
        assert shown == line
        assert await face.fed() == [open_sentence(heard), CLEAR, whole(pcm("b"))]
        assert wait_lines(lines) == [("refused", "no_sound", True), ("ok", None, False)]

    async def test_call_526_a_hold_in_the_wait_holds_at_the_same_place_and_the_next_continue_waits_anew(
        self, participation, scheduler, hops, call, room, agent, open_face
    ):
        """CALL-526, CALL-510, CALL-524."""
        face = await open_face(agent)
        sound = counted(2.0)
        behind = await playing_watched(participation, face, room, voiced(sound, WORD_END_MARKS), behind=TWO_BEHIND)
        fed = [whole(sound), whole(pcm("b")), whole(pcm("c"))]
        again = [CLEAR, whole(sound[HEARD_BYTES:]), whole(pcm("b")), whole(pcm("c"))]
        await stops_after_the_first_word(participation, hops, call)

        with captured("hopin", level="info") as lines:
            answer = await continues(participation, face, room)
            await scheduler.advance(1.0)

            await talks_over(participation, hops, room, call[1].peer_id)

            assert await answer is ContinueSpeakingRefusal.NOT_INTERRUPTED
            assert await face.fed() == [*fed, *again, CLEAR]
            await ends_a_turn_with_a_word(participation, hops, call[1].peer_id)
            anew = await continues(participation, face, room, "2")
            assert await face.fed() == [*fed, *again, *again]
            await face.play_started(3)
            await scheduler.advance(1.49)
            await until_every_other_task_is_blocked()
            assert not anew.done()
            await face.play_started(6)
            assert await anew is None
        assert wait_lines(lines) == [("cancelled", None, True), ("ok", None, True)]
        for waiting in behind:
            waiting.cancel()

    async def test_call_525_a_continue_with_finish_sends_the_rest_alone(
        self, participation, hops, call, room, agent, open_face
    ):
        """CALL-525, CALL-262."""
        face = await open_face(agent)
        sound = counted(2.0)
        behind = await playing_watched(participation, face, room, voiced(sound, WORD_END_MARKS), behind=TWO_BEHIND)
        await stops_after_the_first_word(participation, hops, call)

        answer = await continues(participation, face, room, finish=True)

        fed = [whole(sound), whole(pcm("b")), whole(pcm("c")), CLEAR, whole(sound[HEARD_BYTES:])]
        assert await face.fed() == fed
        assert [await waiting for waiting in behind] == [SpeakRefusal.STOPPED] * 2
        await face.play_started(3)
        assert await answer is None

    async def test_call_525_526_a_sentence_nobody_heard_is_sent_whole_and_told_the_seats_at_its_first_frame(
        self, participation, hops, call, room, agent, open_face
    ):
        """CALL-525, CALL-526, CALL-238."""
        host, guest, *_ = call
        face = await open_face(agent)
        sound = counted(2.0)
        await playing_watched(participation, face, room, voiced(sound, WORD_END_MARKS))
        await talks_over(participation, hops, room, guest.peer_id, seats=(host, guest))
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        told = stops_and_voices(guest)

        answer = await continues(participation, face, room)

        assert await face.fed() == [whole(sound), CLEAR, whole(sound)]
        assert stops_and_voices(guest) == told
        await face.play_started(1)
        assert await answer is None
        assert stops_and_voices(guest) == (told[0] + 1, told[1] + 1)

    @pytest.mark.parametrize(
        "unwatched",
        [nobody_ever_watched, the_last_seat_leaves, the_last_seat_hides_its_page],
        ids=lambda of: of.__name__,
    )
    async def test_call_525_a_continue_nobody_watches_goes_on_at_once_and_sends_only_the_clear_it_owes(
        self, participation, hops, call, room, agent, open_face, unwatched
    ):
        """CALL-525, CALL-510, CALL-523."""
        watched = unwatched is not nobody_ever_watched
        face = await open_face(agent, watcher=call[1] if watched else None)
        first = await waiting_to_speak(participation, "Guten Tag", voiced(counted(2.0), WORD_END_MARKS), room_id=room)
        if watched:
            await face.play_started()
        assert await first is SpeakStarted.SPOKEN
        await stops_after_the_first_word(participation, hops, call)
        await unwatched(face)
        sent = await face.fed()

        with captured("hopin", level="info") as lines:
            await participation.continue_speaking(GUEST, room, NamedHold("1"))

        assert await face.fed() == [*sent, *([CLEAR] if sent else [])]
        assert lines.events(FACE_START_ENDED) == []

    @pytest.mark.parametrize(
        "opened_after", ["the_sentence_started", "the_hold", "the_hold_with_nobody_watching_before"]
    )
    async def test_call_525_the_rest_is_sent_to_a_face_that_got_nothing_of_the_sentence(
        self, participation, hops, call, room, agent, open_face, seat_at, opened_after
    ):
        """CALL-525, CALL-506."""
        sound = counted(2.0)
        if opened_after == "the_hold_with_nobody_watching_before":
            face = await open_face(agent, watcher=None)
        await speak(participation, "Guten Tag", room_id=room, render=voiced(sound, WORD_END_MARKS))
        if opened_after == "the_sentence_started":
            face = await open_face(agent)
        await stops_after_the_first_word(participation, hops, call)
        if opened_after == "the_hold":
            face = await open_face(agent)
        if opened_after == "the_hold_with_nobody_watching_before":
            await seat_at(call[1], agent).watches()

        answer = await continues(participation, face, room)

        assert await face.fed() == [whole(sound[HEARD_BYTES:])]
        assert not answer.done()
        await face.play_started()
        assert await answer is None

    @pytest.mark.parametrize(
        ("heard_seconds", "said"),
        [(0.4, [("Guten", True)]), (0.0, [])],
        ids=["cut_at_the_heard_word", "no_line_where_no_word_was_heard"],
    )
    async def test_call_526_a_rest_that_breaks_off_in_the_wait_is_given_up_with_one_clear(
        self, participation, hops, call, room, agent, open_face, heard_seconds, said
    ):
        """CALL-526, CALL-501, CALL-239, CALL-509."""
        host, guest, *_ = call
        face = await open_face(agent)
        sound = counted(2.0)
        stream = StreamedSentence(HEADER)
        first = await waiting_to_speak(participation, "Guten Tag", stream.render, room_id=room)
        await stream.marked(WORD_END_MARKS[0])
        await stream.chunk(sound)
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
        await face.play_started()
        assert await first is SpeakStarted.SPOKEN
        await talks_over(participation, hops, room, guest.peer_id)
        await seats_stop(host, guest, played_seconds=heard_seconds)
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)

        with captured("hopin", level="info") as lines:
            answer = await continues(participation, face, room)
            sent = await face.fed()

            await stream.breaks_off()
            await face.settled()

            assert await answer is None
            after = await face.fed()
            assert (after[len(sent) :].count(CLEAR), after[-1]) == (1, whole(pcm("b")))
            assert not second.done()
            await face.play_started(len(face.starts()) - 1)
            assert await second is SpeakStarted.SPOKEN
        assert [(line.text, line.cut) for line in participation.read_window(GUEST, room).lines] == said
        assert wait_lines(lines) == [("cancelled", None, True), ("ok", None, False)]

    @pytest.mark.parametrize(
        "end", [service_fails, service_hangs_up, token_lapses], ids=["an_error", "a_close", "a_token_lapse"]
    )
    async def test_call_526_a_session_that_ended_during_the_hold_lets_it_go_on_at_once(
        self, participation, scheduler, hops, call, room, agent, open_face, end
    ):
        """CALL-526, CALL-511."""
        face = await open_face(agent)
        await playing_watched(participation, face, room, voiced(counted(2.0), WORD_END_MARKS))
        await stops_after_the_first_word(participation, hops, call)
        await end(face)
        await asyncio.to_thread(face.service.wait_until_closed)
        await until_every_other_task_is_blocked()
        running = asyncio.all_tasks()

        with captured("hopin", level="info") as lines:
            await participation.continue_speaking(GUEST, room, NamedHold("1"))
            await scheduler.advance(1.5)

        assert lines.events(FACE_START_ENDED) == []
        assert [task for task in await left_running(running) if task.get_name() == face_sound.BOUNDING_TASK] == []

    @pytest.mark.parametrize(
        "unwatched", [the_last_seat_leaves, the_last_seat_hides_its_page], ids=lambda of: of.__name__
    )
    async def test_call_526_520_the_last_watcher_that_goes_in_the_wait_leaves_the_wait_as_it_is(
        self, participation, scheduler, hops, call, room, agent, open_face, unwatched
    ):
        """CALL-526, CALL-520, CALL-521."""
        face = await open_face(agent)
        answer = await waiting_for_a_frame(participation, hops, call, face, room, resumed=True)

        await unwatched(face)

        await scheduler.advance(1.0)
        assert not answer.done()
        await face.play_started(1)
        assert await answer is None

    @pytest.mark.parametrize("how", ["waiting_out_a_talk_over", "by_itself"])
    async def test_call_525_526_263_a_continue_that_waited_and_a_hold_that_goes_on_by_itself_wait_alike(
        self, participation, scheduler, hops, call, room, agent, open_face, how
    ):
        """CALL-525, CALL-526, CALL-263, CALL-247."""
        host, guest, *_ = call
        face = await open_face(agent)
        sound = counted(2.0)
        await playing_watched(participation, face, room, voiced(sound, WORD_END_MARKS))
        await talks_over(participation, hops, room, guest.peer_id)
        await seats_stop(host, guest, played_seconds=0.4)
        if how == "by_itself":
            await turn_ends(participation, hops, guest.peer_id)
        else:
            answer = await continues(participation, face, room)
            await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        await face.settled()

        assert await face.fed() == [whole(sound), CLEAR, whole(sound[HEARD_BYTES:])]
        assert len(guest.frames(CONTINUED)) == 0
        await face.play_started(1)
        assert len(guest.frames(CONTINUED)) == 1
        if how != "by_itself":
            assert await answer is None

    async def test_call_525_510_a_hold_while_the_rest_plays_clears_at_its_word_end_and_the_next_continue_sends_less(
        self, participation, scheduler, hops, call, room, agent, open_face
    ):
        """CALL-525, CALL-510, CALL-526."""
        host, guest, *_ = call
        face = await open_face(agent)
        sound = counted(2.0)
        marks = (word_marks((5, 400), (7, 800), (9, 1900)),)
        await playing_watched(participation, face, room, voiced(sound, marks))
        await stops_after_the_first_word(participation, hops, call)
        answer = await continues(participation, face, room)
        await face.play_started(1)
        assert await answer is None

        await scheduler.advance(0.1)
        await talks_over(participation, hops, room, guest.peer_id)

        told = [frame["type"] for frame in guest.frames(HELD, CONTINUED)]
        assert told == [HELD.value, CONTINUED.value, HELD.value]
        await played(scheduler, face, 0.3)
        await seats_stop(host, guest, played_seconds=0.8)
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        again = await continues(participation, face, room, hold="2")
        rest = whole(sound[HEARD_BYTES:])
        later = whole(sound[2 * HEARD_BYTES :])
        assert await face.fed() == [whole(sound), CLEAR, rest, CLEAR, later]
        await face.play_started(2)
        assert await again is None

    async def test_call_525_510_a_rest_the_hold_lets_play_out_is_cleared_at_its_stopped_and_nothing_is_left(
        self, participation, scheduler, hops, call, room, agent, open_face
    ):
        """CALL-525, CALL-510."""
        host, guest, *_ = call
        face = await open_face(agent)
        sound = counted(2.0)
        render = voiced(sound, WORD_END_MARKS)
        # The next word end after the held one is the last, so a hold over the rest lets it play out.
        behind = await playing_watched(participation, face, room, render, behind=(("Zwei", "b"),))
        await stops_after_the_first_word(participation, hops, call)
        answer = await continues(participation, face, room)
        await face.play_started(2)
        assert await answer is None

        await talks_over(participation, hops, room, guest.peer_id)

        rest = [whole(sound[HEARD_BYTES:]), whole(pcm("b"))]
        assert await face.fed() == [whole(sound), whole(pcm("b")), CLEAR, *rest]
        await face.play_stopped(2)
        assert await face.fed() == [whole(sound), whole(pcm("b")), CLEAR, *rest, CLEAR]
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        await played(scheduler, face, 1.7)
        await seats_stop(host, guest, played_seconds=2.0)
        again = await participation.continue_speaking(GUEST, room, NamedHold("2"))
        await face.settled()
        assert (again, await face.fed()) == (
            None,
            [whole(sound), whole(pcm("b")), CLEAR, *rest, CLEAR, whole(pcm("b"))],
        )
        await face.play_started(4)
        assert await behind[0] is SpeakStarted.SPOKEN

    @pytest.mark.parametrize("rest", ["in_the_wait", "while_it_plays", "passed_over_for_its_rate"])
    async def test_call_525_507_a_sentence_entering_behind_the_rest_is_sent_behind_it(
        self, participation, hops, call, room, agent, open_face, rest
    ):
        """CALL-525, CALL-507, CALL-523."""
        face = await open_face(agent)
        sound = counted(2.0)
        render = voiced(sound, WORD_END_MARKS)
        taken = rest != "passed_over_for_its_rate"
        first = await waiting_to_speak(
            participation, "Guten Tag", render if taken else at_rate(UNKNOWN_RATE, render), room_id=room
        )
        if taken:
            await face.play_started()
        assert await first is SpeakStarted.SPOKEN
        await stops_after_the_first_word(participation, hops, call)

        answer = await continues(participation, face, room)

        if rest == "while_it_plays":
            await face.play_started(1)
            assert await answer is None
        assert answer.done() is (rest != "in_the_wait")
        third = await waiting_to_speak(participation, "Drei", voiced(pcm("c")), room_id=room)
        fed_of_the_first = [whole(sound), CLEAR, whole(sound[HEARD_BYTES:])] if taken else [CLEAR]
        assert await face.fed() == [*fed_of_the_first, whole(pcm("c"))]
        third.cancel()
        answer.cancel()

    async def test_call_525_508_at_most_half_the_limit_of_the_rest_goes_out_before_its_first_frame(
        self, participation, hops, call, room, agent, open_face
    ):
        """CALL-525, CALL-508."""
        face = await open_face(agent, 0.8)
        await playing_watched(participation, face, room, voiced(counted(2.0), WORD_END_MARKS))
        await stops_after_the_first_word(participation, hops, call)
        sent_before = face.seconds_fed()

        answer = await continues(participation, face, room)

        await face.settled()
        assert face.seconds_fed() - sent_before == pytest.approx(0.4)
        assert not answer.done()
        answer.cancel()


async def reports_the_end(seat):
    await seat.reports_the_end()


async def ends_its_viewer(seat):
    await seat.ends_its_viewer()


async def starts_another_viewer(seat):
    await seat.takes_a_viewer()


async def leaves(seat):
    await seat.browser.drop(code=1000)


async def parks_itself(seat):
    await seat.browser.drop()


async def is_removed(seat):
    await seat.browser.link.handler.erase(seat.browser.name)


async def without_a_viewer(seat_at, browser, agent, link, participation, open_face, fake_video):
    await open_face(agent, watcher=None)
    await seat_at(browser, agent).reports_shown()
    return browser


async def before_its_viewer_was_granted(seat_at, browser, agent, link, participation, open_face, fake_video):
    await open_face(agent, watcher=None)
    seat = seat_at(browser, agent)
    fake_video.adding.clear()
    taking = asyncio.create_task(seat.takes_a_viewer())
    await asyncio.to_thread(fake_video.offers.wait_for, 1)
    await seat.reports_shown()
    fake_video.adding.set()
    await taking
    return browser


async def for_an_agent_of_another_room(seat_at, browser, agent, link, participation, open_face, fake_video):
    other = await link.join("guest")
    elsewhere = await participation.dial_in(GUEST, room_of(other), "Haydn")
    await open_face(agent, watcher=None)
    await open_face(elsewhere, watcher=None)
    await browser.say(shown_report(elsewhere.agent_id))
    return browser


async def for_an_agent_that_left(seat_at, browser, agent, link, participation, open_face, fake_video):
    await open_face(agent)
    await participation.leave(GUEST, browser.room_id)
    await seat_at(browser, agent).reports_shown()
    return browser


async def for_an_agent_without_an_open_session(seat_at, browser, agent, link, participation, open_face, fake_video):
    await seat_at(browser, agent).reports_shown()
    await open_face(agent, watcher=None)
    return browser


async def from_a_seat_in_no_call(seat_at, browser, agent, link, participation, open_face, fake_video):
    await open_face(agent, watcher=None)
    stranger = await connect(link, "stranger")
    await stranger.say(shown_report(agent.agent_id))
    return stranger


async def a_stop(participation, hops, room, call):
    await participation.stop_speaking(GUEST, room)


async def the_sponsors_park(participation, hops, room, call):
    await park(participation, room, call)


async def a_hold(participation, hops, room, call):
    await talks_over(participation, hops, room, call[1].peer_id)


class TestWhoWatches:
    async def test_call_517_a_seat_with_a_viewer_that_has_not_reported_is_not_watching(
        self, participation, room, call, agent, open_face, seat_at
    ):
        """CALL-517."""
        face = await open_face(agent, watcher=None)
        await seat_at(call[1], agent).takes_a_viewer()

        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))
        await participation.stop_speaking(GUEST, room)

        assert await face.fed() == []

    async def test_call_517_feeding_goes_on_while_one_of_two_seats_still_watches(
        self, participation, room, call, agent, open_face, seat_at
    ):
        """CALL-517."""
        face = await open_face(agent)
        other = seat_at(call[0], agent)
        await other.watches()

        await face.seat.reports_the_end()
        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))

        assert await face.fed() == [whole(pcm("a"))]

    @pytest.mark.parametrize(
        "stops_watching",
        [reports_the_end, ends_its_viewer, starts_another_viewer, leaves, is_removed, parks_itself],
    )
    async def test_call_517_the_only_watching_seat_goes_and_only_the_handed_sentences_are_fed(
        self, link, participation, scheduler, room, agent, open_face, stops_watching
    ):
        """CALL-506, CALL-517, CALL-518."""
        face = await open_face(agent, watcher=await link.join("watcher", room))
        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
        await face.settled()

        await stops_watching(face.seat)
        third = await waiting_to_speak(participation, "Drei", voiced(pcm("c")), room_id=room)

        assert await face.fed() == [whole(pcm("a")), whole(pcm("b"))]
        await played(scheduler, face, 0.25)
        assert await face.fed() == [whole(pcm("a")), whole(pcm("b"))]
        await played(scheduler, face, 0.25)
        assert (await second, await third) == (SpeakStarted.SPOKEN, SpeakStarted.SPOKEN)
        assert await face.fed() == [whole(pcm("a")), whole(pcm("b")), CLEAR]

    async def test_call_517_the_seats_new_viewer_reports_and_the_next_sentence_whose_turn_comes_is_fed(
        self, participation, scheduler, room, agent, open_face
    ):
        """CALL-517."""
        face = await open_face(agent)
        await face.seat.takes_a_viewer()
        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))

        await face.seat.reports_shown()
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)

        assert await face.fed() == []
        await played(scheduler, face, 0.25)
        assert await second is SpeakStarted.SPOKEN
        assert await face.fed() == [whole(pcm("b"))]

    async def test_call_517_a_second_end_report_for_one_start_stops_the_watch_too(
        self, participation, room, agent, open_face
    ):
        """CALL-517."""
        face = await open_face(agent)
        await face.seat.reports_the_end()
        await face.seat.reports_shown()

        await face.seat.reports_the_end()
        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))

        assert await face.fed() == []

    @pytest.mark.parametrize(
        "reported",
        [
            without_a_viewer,
            before_its_viewer_was_granted,
            for_an_agent_of_another_room,
            for_an_agent_that_left,
            for_an_agent_without_an_open_session,
            from_a_seat_in_no_call,
        ],
    )
    async def test_call_517_a_report_that_makes_no_watcher_is_dropped_without_an_error(
        self, link, participation, room, call, agent, open_face, seat_at, fake_video, reported
    ):
        """CALL-517."""
        reporter = await reported(seat_at, call[1], agent, link, participation, open_face, fake_video)

        if reported is not for_an_agent_that_left:
            await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))

        await until_every_other_task_is_blocked()
        assert reporter.frames(SignalType.ERROR) == []
        for session in fake_video.sessions:
            assert list(session.client_messages[1:]) == []

    async def test_call_517_after_a_failed_report_the_seat_watches_once_its_new_viewer_reports(
        self, participation, scheduler, room, call, call_store, monkeypatch, agent, open_face, seat_at
    ):
        """CALL-517."""
        guest = call[1]
        face = await open_face(agent, watcher=None)
        seat = seat_at(guest, agent)
        await seat.takes_a_viewer()
        fail_next_commit(call_store, monkeypatch, when=lambda commit: commit.acting == guest.peer_id)

        await seat.reports_shown()
        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))
        assert await face.fed() == []

        await guest.resume()
        await guest.accept_resumption()
        await seat.watches()
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
        await played(scheduler, face, 0.25)
        assert await second is SpeakStarted.SPOKEN
        assert await face.fed() == [whole(pcm("b"))]

    async def test_call_517_a_seat_whose_viewer_ends_while_its_report_commits_does_not_watch(
        self, participation, room, call, call_store, monkeypatch, agent, open_face, seat_at
    ):
        """CALL-517."""
        face = await open_face(agent, watcher=None)
        seat = seat_at(call[1], agent)
        await seat.takes_a_viewer()
        gate = RoomGate(call_store, monkeypatch, room, parks=1)
        reporting = asyncio.create_task(seat.reports_shown())
        await gate.until_held(1)

        await seat.ends_its_viewer()
        gate.open()
        await reporting
        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))

        assert await face.fed() == []

    async def test_call_518_a_sentence_going_out_in_pieces_when_the_last_watcher_goes_is_still_sent_whole(
        self, participation, scheduler, room, agent, open_face
    ):
        """CALL-518."""
        face = await open_face(agent, 0.4)
        sound = pcm("a", 1.0)
        await speak(participation, "Eins", room_id=room, render=voiced(sound))
        await face.play_started()
        assert await face.fed() == [open_sentence(pcm("a", 0.2))]

        await face.seat.reports_the_end()
        for _ in range(10):
            await played(scheduler, face, 0.1)

        assert await face.fed() == [whole(sound)]

    async def test_call_507_a_seat_that_watches_inside_a_sentence_gets_the_waiting_ones_whole_at_the_next_start(
        self, participation, scheduler, room, call, agent, open_face, seat_at
    ):
        """CALL-506, CALL-507."""
        face = await open_face(agent, watcher=None)
        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
        third = await waiting_to_speak(participation, "Drei", voiced(pcm("c")), room_id=room)

        await seat_at(call[1], agent).watches()
        assert await face.fed() == []

        await played(scheduler, face, 0.25)
        assert await second is SpeakStarted.SPOKEN
        assert await face.fed() == [whole(pcm("b")), whole(pcm("c"))]
        third.cancel()

    async def test_call_507_a_sentence_entering_behind_one_nobody_watched_enter_waits_for_that_ones_start(
        self, participation, scheduler, room, agent, open_face
    ):
        """CALL-507."""
        face = await open_face(agent)
        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))
        await face.seat.reports_the_end()
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)
        await face.seat.watches()

        third = await waiting_to_speak(participation, "Drei", voiced(pcm("c")), room_id=room)

        assert await face.fed() == [whole(pcm("a"))]
        await played(scheduler, face, 0.25)
        assert await second is SpeakStarted.SPOKEN
        assert await face.fed() == [whole(pcm("a")), whole(pcm("b")), whole(pcm("c"))]
        third.cancel()

    async def test_call_518_a_start_with_nobody_watching_clears_once_and_a_later_watched_start_feeds_again(
        self, participation, scheduler, room, agent, open_face
    ):
        """CALL-518."""
        face = await open_face(agent)
        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))
        await face.seat.reports_the_end()
        second = await waiting_to_speak(participation, "Zwei", voiced(pcm("b")), room_id=room)

        await played(scheduler, face, 0.25)
        assert await second is SpeakStarted.SPOKEN
        assert await face.fed() == [whole(pcm("a")), CLEAR]

        await face.seat.watches()
        third = await waiting_to_speak(participation, "Drei", voiced(pcm("c")), room_id=room)
        fourth = await waiting_to_speak(participation, "Vier", voiced(pcm("d")), room_id=room)
        assert await face.fed() == [whole(pcm("a")), CLEAR]
        await played(scheduler, face, 0.25)
        assert await third is SpeakStarted.SPOKEN
        assert await face.fed() == [whole(pcm("a")), CLEAR, whole(pcm("c")), whole(pcm("d"))]
        fourth.cancel()

    async def test_call_510_the_last_watcher_going_during_a_hold_leaves_the_clear_and_the_continue_sends_nothing(
        self, participation, scheduler, hops, call, room, agent, open_face
    ):
        """CALL-510, CALL-517."""
        host, guest, *_ = call
        face = await open_face(agent)
        sound = pcm("a", 2.0)
        await speak(participation, "Guten Tag", room_id=room, render=voiced(sound, WORD_END_MARKS))
        await face.settled()
        await talks_over(participation, hops, room, guest.peer_id)

        await face.seat.reports_the_end()
        await played(scheduler, face, 0.45)
        assert await face.fed() == [whole(sound), CLEAR]
        await turn_ends(participation, hops, guest.peer_id)
        await seats_stop(host, guest, played_seconds=0.4)
        await played(scheduler, face, 2.0)

        assert await face.fed() == [whole(sound), CLEAR]

    @pytest.mark.parametrize("end", [a_stop, the_sponsors_park, a_hold])
    async def test_call_509_nothing_handed_over_means_nothing_is_sent(
        self, participation, hops, call, room, agent, open_face, end
    ):
        """CALL-506, CALL-509."""
        face = await open_face(agent, watcher=None)
        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))

        await end(participation, hops, room, call)

        assert await face.fed() == []

    async def test_call_517_only_the_watched_agents_sentences_are_fed(
        self, participation, scheduler, room, call, agent, open_face
    ):
        """CALL-517."""
        other = call[3]
        face, other_face = await open_face(agent), await open_face(other, watcher=None)

        await speak(participation, "Eins", room_id=room, render=voiced(pcm("a")))
        await played(scheduler, face, 0.25)
        await speak(participation, "Zwei", who=HOST, room_id=room, render=voiced(pcm("b")))

        assert (await face.fed(), await other_face.fed()) == ([whole(pcm("a"))], [])


class TestWhatIsLogged:
    async def test_call_506_no_sound_and_no_text_of_a_fed_sentence_reaches_a_log_line(
        self, participation, scheduler, room, agent, open_face
    ):
        """CALL-506."""
        with captured("hopin", level="debug") as lines:
            face = await open_face(agent)
            await speak(participation, "Geheimtext", room_id=room, render=voiced(pcm("klangmarke")))
            await face.play_started()
            await face.play_stopped()
            await participation.stop_speaking(GUEST, room)
            face.service.fail(RefusalCode.UNAVAILABLE)
            await asyncio.to_thread(face.service.wait_until_closed)
            await until_every_other_task_is_blocked()

        lines.assert_no_secret("klangmarke")
        lines.assert_no_secret("Geheimtext")
