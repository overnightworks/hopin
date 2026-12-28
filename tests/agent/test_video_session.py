"""The sentence part of an agent's video session (WIRE-5 to WIRE-7 of the video service's wire), against the fake
service on a real socket."""

import asyncio
import json
import math
from contextlib import suppress

import pytest
from logline.testing import captured
from video_client.session_wire import SessionUpdated
from video_client.wire import RefusalCode

from hopin.agent import video_session
from hopin.participation.video_looks import SentenceCleared, SentenceStarted, SentenceStopped
from hopin.participation.vocabulary import VideoFailure
from tests.participation.support.video_scene import ESTABLISHED
from tests.support.fake_video import WAIT_SECONDS
from tests.support.waiting import wait_for

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

RATE = 16000
# More than the kernel buffers of a loopback connection take, so its send waits for a reader.
UNREAD_SOUND = bytes(32 * 1024 * 1024)


class Owner:
    """What the owner of a session hears of it."""

    def __init__(self) -> None:
        self.ended = []
        self.closed = []
        self.tasks = set()

    async def open(self, fake_video):
        """A session opened on the fake, and the fake's side of it."""
        opened = await video_session.open_connection(fake_video.origin, ESTABLISHED, {}, [])
        assert not isinstance(opened, VideoFailure), opened
        session = video_session.OpenSession(
            opened, self.ended.append, lambda: self.closed.append(True), self.tasks, end_no_viewer
        )
        return session, await asyncio.to_thread(fake_video.sessions.wait_for, len(fake_video.sessions))


async def end_no_viewer(_session_id, _viewer_id):
    return True


@pytest.fixture
def owner():
    return Owner()


async def arrived(service_side, count):
    """The app's messages after its `session.update`, once `count` of them arrived."""
    messages = await asyncio.to_thread(service_side.wait_for_messages, count + 1)
    return messages[1:]


async def heard_of(observe, holds=bool):
    return await asyncio.to_thread(wait_for, observe, holds)


async def said(session, sentence, pcm, traceparent=None):
    await session.start_sentence(sentence, RATE, traceparent)
    await session.send_sound(pcm)
    await session.end_sentence(sentence)


def events(messages):
    return [message if isinstance(message, bytes) else json.loads(message) for message in messages]


def start_of(sentence, **members):
    return {"type": "sentence.start", "sentence": sentence, "format": {"type": "audio/pcm", "rate": RATE}, **members}


async def test_two_sentences_reach_the_service_in_order_with_their_sound_rate_and_trace(fake_video, owner):
    traceparent = f"00-{'1' * 32}-{'2' * 16}-01"
    first, second = b"first-pcm-" * 2, b"\x00\x01\x02\x03"
    session, service_side = await owner.open(fake_video)

    await said(session, "first", first, traceparent)
    await said(session, "second", second)

    assert events(await arrived(service_side, 6)) == [
        start_of("first", traceparent=traceparent),
        first,
        {"type": "sentence.end", "sentence": "first"},
        start_of("second"),
        second,
        {"type": "sentence.end", "sentence": "second"},
    ]


async def test_the_sound_of_a_sentence_reaches_no_log_line(fake_video, owner):
    with captured("hopin", level="debug") as lines:
        session, service_side = await owner.open(fake_video)

        await said(session, "first", b"marker-first-pcm" * 2)

        await arrived(service_side, 3)
    lines.assert_no_secret("marker-first-pcm")


async def test_a_session_keeps_the_sound_limit_the_service_named(fake_video, owner):
    fake_video.max_queued_audio_seconds = 7.5

    session, _ = await owner.open(fake_video)

    assert session.max_queued_audio_seconds == 7.5


async def test_the_listener_hears_each_playback_event_once_with_its_sentence_and_milliseconds(fake_video, owner):
    session, service_side = await owner.open(fake_video)
    heard = []
    session.listen(heard.append)
    await said(session, "first", bytes(RATE))
    await said(session, "second", bytes(2))
    await arrived(service_side, 6)

    service_side.say(SessionUpdated())
    service_side.play_started("first")
    service_side.play_stopped("first")
    # The clear is answered at once, so it follows only once both are heard.
    await heard_of(lambda: heard, lambda got: len(got) >= 2)
    await session.clear_sentences()

    await heard_of(lambda: heard, lambda got: len(got) >= 3)
    assert heard == [SentenceStarted("first"), SentenceStopped("first", 500), SentenceCleared("second", 0)]


async def test_a_clear_while_a_sentence_is_open_drops_it_with_the_queued_one(fake_video, owner):
    session, service_side = await owner.open(fake_video)
    heard = []
    session.listen(heard.append)
    await said(session, "first", bytes(2))
    await session.start_sentence("second", RATE)
    await session.send_sound(bytes(2))

    await session.clear_sentences()

    assert events(await arrived(service_side, 6))[-1] == {"type": "output_audio_buffer.clear"}
    await heard_of(lambda: heard, lambda got: len(got) >= 2)
    assert heard == [SentenceCleared("first", 0), SentenceCleared("second", 0)]
    assert owner.ended == []


async def test_without_a_listener_the_playback_events_are_dropped_and_the_session_stays_open(fake_video, owner):
    session, service_side = await owner.open(fake_video)
    await said(session, "first", bytes(2))
    await said(session, "second", bytes(2))
    await arrived(service_side, 6)

    service_side.play_started("first")
    service_side.play_stopped("first")
    await session.clear_sentences()
    await arrived(service_side, 7)
    service_side.fail(RefusalCode.UNAVAILABLE)

    await heard_of(lambda: owner.ended)
    assert owner.ended == [VideoFailure.ERROR]


@pytest.mark.parametrize(("rate", "taken"), [(24000, True), (44100, False), (8000, False)])
async def test_the_session_says_which_rates_it_takes(fake_video, owner, rate, taken):
    session, service_side = await owner.open(fake_video)

    assert session.takes_rate(rate) is taken
    assert len(service_side.client_messages) == 1


async def test_a_verb_after_the_close_sends_nothing_and_raises_nothing(fake_video, owner):
    session, service_side = await owner.open(fake_video)
    session.close()

    await said(session, "first", bytes(2))
    await session.clear_sentences()

    await asyncio.to_thread(service_side.wait_until_closed)
    assert (len(service_side.client_messages), owner.ended) == (1, [])


async def test_a_connection_that_drops_under_a_verb_ends_it_quietly_and_reports_one_closed(fake_video, owner):
    session, service_side = await owner.open(fake_video)
    service_side.stop_reading()
    writer = asyncio.create_task(session.send_sound(UNREAD_SOUND))
    await asyncio.sleep(0)

    service_side.drop()
    service_side.read_again()

    await asyncio.wait_for(writer, WAIT_SECONDS)
    await session.end_sentence("first")
    await heard_of(lambda: owner.closed)
    assert (owner.ended, owner.closed) == ([VideoFailure.CLOSED], [True])


async def test_a_verb_on_a_closing_connection_raises_nothing(fake_video, owner):
    session, service_side = await owner.open(fake_video)
    fake_video.closing.clear()
    service_side.hang_up()
    # The app has answered the service's close and waits for the end of the TCP connection, which the fake holds.
    assert await asyncio.to_thread(fake_video.close_received.wait, WAIT_SECONDS)
    writer = asyncio.create_task(session.clear_sentences())
    await asyncio.sleep(0)

    fake_video.closing.set()

    await asyncio.wait_for(writer, WAIT_SECONDS)
    await heard_of(lambda: owner.closed)
    assert (owner.ended, owner.closed) == ([VideoFailure.CLOSED], [True])


@pytest.mark.parametrize("limit", [0, -1.0, math.inf, math.nan], ids=str)
async def test_a_session_whose_sound_limit_is_no_positive_number_does_not_open(fake_video, limit):
    fake_video.max_queued_audio_seconds = limit

    failure = await video_session.open_connection(fake_video.origin, ESTABLISHED, {}, [])

    assert failure is VideoFailure.MALFORMED


@pytest.mark.parametrize(
    ("end", "told"),
    [
        pytest.param(lambda session, _: session.close(), [], id="the-owners-close"),
        pytest.param(
            lambda session, _: session.end(VideoFailure.TOKEN_LAPSED), [VideoFailure.TOKEN_LAPSED], id="the-owners-end"
        ),
        pytest.param(
            lambda _, service_side: service_side.fail(RefusalCode.UNAVAILABLE),
            [VideoFailure.ERROR],
            id="the-services-error",
        ),
    ],
)
async def test_a_close_ends_within_its_bound_while_the_service_reads_nothing(fake_video, owner, monkeypatch, end, told):
    monkeypatch.setattr(video_session, "VIDEO_SESSION_CLOSE_SECONDS", 0.2)
    session, service_side = await owner.open(fake_video)
    service_side.stop_reading()
    writer = asyncio.create_task(session.send_sound(UNREAD_SOUND))
    await asyncio.sleep(0)
    try:
        end(session, service_side)

        await heard_of(lambda: owner.closed)
        assert owner.ended == told
        _, unfinished = await asyncio.wait({writer, *owner.tasks}, timeout=5)
        assert not unfinished
    finally:
        service_side.read_again()
        writer.cancel()
        with suppress(asyncio.CancelledError):
            await writer


@pytest.mark.parametrize(
    ("steps", "code"),
    [
        pytest.param([("start", "a"), ("end", "a")], RefusalCode.INVALID_REQUEST, id="an-empty-sentence"),
        pytest.param([("start", "a"), ("sound", 3)], RefusalCode.INVALID_REQUEST, id="an-odd-length"),
        pytest.param([("sound", 2)], RefusalCode.INVALID_REQUEST, id="sound-outside-a-sentence"),
        pytest.param([("end", "a")], RefusalCode.INVALID_REQUEST, id="an-end-outside-a-sentence"),
        pytest.param([("start", "a"), ("start", "b")], RefusalCode.INVALID_REQUEST, id="a-start-while-one-is-open"),
        pytest.param(
            [("start", "a"), ("sound", 2), ("end", "a"), ("start", "a")],
            RefusalCode.INVALID_REQUEST,
            id="an-id-still-queued",
        ),
        pytest.param([("start", "a"), ("sound", 4 * RATE + 2)], RefusalCode.TOO_LARGE, id="more-sound-than-the-limit"),
    ],
)
async def test_the_fake_ends_a_session_that_breaks_the_services_sentence_rules(fake_video, owner, steps, code):
    session, service_side = await owner.open(fake_video)
    verbs = {
        "start": lambda sentence: session.start_sentence(sentence, RATE),
        "sound": lambda length: session.send_sound(bytes(length)),
        "end": session.end_sentence,
    }

    for verb, argument in steps:
        await verbs[verb](argument)

    await heard_of(lambda: owner.ended)
    assert (owner.ended, service_side.refused_as) == ([VideoFailure.ERROR], code)
