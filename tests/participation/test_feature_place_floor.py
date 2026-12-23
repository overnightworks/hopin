"""What an agent's window says of the floor, at participation's real feature: `place_floor` as `agents.floor` decides
it, the signal of the window whose value turns free however the floor was given up, and the line that tells how long an
agent stays silent before its next sentence. `GUEST`'s agent speaks, `HOST`'s agent is the one that was refused."""

import asyncio

import pytest
from agents.member import LEASE_SECONDS, PlaceFloor, SpeakRefusal
from logline.testing import captured
from redis.exceptions import RedisError

from hopin.participation.participants import DialedAgent
from hopin.participation.vocabulary import (
    HOLD_STOP_BOUND_SECONDS,
    AgentRefusal,
    HoldOutcome,
    SpeakFallback,
    SpeakStarted,
)
from tests.participation.support.ends import (
    lease_runs_out,
    leave_by_the_agent,
    leave_by_the_sponsor,
    pause_with_the_sponsors_seat,
    remove_by_the_host,
    remove_by_the_sponsor,
)
from tests.participation.support.own_accounts import (
    OWNER,
    acceptance_of_standing,
    add_the_offered_agent,
    agent_calls,
    let_reads_finish,
)
from tests.participation.support.people import person_named, room_of
from tests.participation.support.speaking import (
    GUEST,
    HELD,
    HOST,
    LONG,
    SENTENCE_MS,
    ends_a_turn_with_a_word,
    hold_of_a_playing_sentence,
    renders_broken,
    renders_cancelled,
    renders_failing,
    renders_nothing,
    seat_reports,
    seats_stop,
    settled,
    speak,
    speaking_while_it_renders,
    talks_over,
    waiting_to_speak,
)
from tests.participation.support.speaking_scene import LINE
from tests.signaling.support.browsers import host_and_guest
from tests.support.call_state import call_store_over, carrying, fail_next_commit

pytestmark = [pytest.mark.integration, pytest.mark.asyncio, pytest.mark.hears]

PLACES = 6
SENTENCE_SECONDS = SENTENCE_MS / 1000
SILENCE_EVENT = "agent_silence.ended"
TEXT = "Ein geheimer Satz"


@pytest.fixture
def call_store(redis_server):
    return call_store_over(redis_server, place_limit=PLACES)


def floor_of(participation, person, room_id):
    return participation.read_window(person, room_id).place_floor


def lines_of(participation, person, room_id):
    return [line.text for line in participation.read_window(person, room_id).lines]


def refused_one(participation, window_changes, room_id):
    """The signals the refused agent's window has had, the value it reads now and the lines it holds."""
    return (
        window_changes.count((HOST, room_id)),
        floor_of(participation, HOST, room_id),
        lines_of(participation, HOST, room_id),
    )


async def refused_while_the_speaker_renders(participation, window_changes, room_id, render=renders_nothing):
    """`GUEST`'s agent renders a sentence, `HOST`'s is refused `taken`, and what the windows were told until now is
    forgotten."""
    rendering_one = await speaking_while_it_renders(participation, room_id, render)
    assert await speak(participation, room_id=room_id, who=HOST) is SpeakRefusal.TAKEN
    assert floor_of(participation, HOST, room_id) is PlaceFloor.TAKEN
    window_changes.clear()
    return rendering_one


async def is_held_with_nobody_having_heard_a_word(participation, hops, call):
    """The speaker's playing sentence is held by the guest's voice, each seat having overtaken the hold."""
    host, guest, *_ = call
    await talks_over(participation, hops, room_of(host), guest.peer_id)
    await settled()
    for seat in (host, guest):
        await seat_reports(seat, HoldOutcome.OVERTAKEN)


async def ends_its_render(rendering_one):
    """The held render returns and everything the speaker's call started has run."""
    rendering_one.release.set()
    await asyncio.wait([rendering_one.answer])
    await settled()


class TestTheWindowStatesTheFloor:
    async def test_call_458_the_speaker_reads_free_and_every_other_agent_of_the_call_taken(self, participation, call):
        """CALL-458; rows 20 and 29 of the scenario matrix."""
        host, *_ = call
        room_id = room_of(host)
        before = [floor_of(participation, person, room_id) for person in (GUEST, HOST)]

        await speak(participation, room_id=room_id, render=LONG)

        assert (before, [floor_of(participation, person, room_id) for person in (GUEST, HOST)]) == (
            [PlaceFloor.FREE] * 2,
            [PlaceFloor.FREE, PlaceFloor.TAKEN],
        )


class TestTheFloorFallsFree:
    @pytest.mark.parametrize(
        "render",
        [
            pytest.param(renders_nothing, id="it makes no sound"),
            pytest.param(renders_broken, id="it breaks"),
            pytest.param(renders_cancelled, id="it is cancelled"),
        ],
    )
    async def test_call_459_is_signalled_when_the_speakers_render_ends_with_no_sentence(
        self, participation, call, window_changes, render
    ):
        """CALL-459; row 23 of the scenario matrix."""
        host, *_ = call
        room_id = room_of(host)
        rendering_one = await refused_while_the_speaker_renders(participation, window_changes, room_id, render)

        await ends_its_render(rendering_one)

        assert refused_one(participation, window_changes, room_id) == (1, PlaceFloor.FREE, [])

    async def test_call_460_reads_free_beside_the_line_when_neither_its_voice_nor_its_chat_write_works(
        self, participation, call, window_changes, call_store, monkeypatch
    ):
        """CALL-459, CALL-460; row 24 of the scenario matrix."""
        host, *_ = call
        room_id = room_of(host)
        rendering_one = await refused_while_the_speaker_renders(participation, window_changes, room_id, renders_failing)
        fail_next_commit(call_store, monkeypatch, when=carrying(LINE))

        await ends_its_render(rendering_one)

        with pytest.raises(RedisError):
            await rendering_one.answer
        assert refused_one(participation, window_changes, room_id) == (2, PlaceFloor.FREE, ["Guten Tag"])

    @pytest.mark.parametrize(
        ("end", "passes"),
        [
            pytest.param(leave_by_the_agent, 0, id="leave"),
            pytest.param(remove_by_the_host, 0, id="removal"),
            pytest.param(remove_by_the_sponsor, 0, id="sponsor_removal"),
            pytest.param(leave_by_the_sponsor, 0, id="sponsor_leaves"),
            pytest.param(pause_with_the_sponsors_seat, 0, id="pause"),
            pytest.param(lease_runs_out, LEASE_SECONDS, id="lease_end"),
        ],
    )
    async def test_call_459_is_signalled_once_when_the_speaker_ends_before_its_sentence_started(
        self, participation, call, window_changes, scheduler, end, passes
    ):
        """CALL-459; row 25 of the scenario matrix. The render that returns after the end signals nobody again."""
        host, guest, mozart, _ = call
        room_id = room_of(host)
        rendering_one = await refused_while_the_speaker_renders(participation, window_changes, room_id)

        await end(participation, host, guest, mozart)
        await scheduler.advance(passes)
        await settled()
        at_the_end = refused_one(participation, window_changes, room_id)
        await ends_its_render(rendering_one)

        assert [at_the_end, refused_one(participation, window_changes, room_id)] == [(1, PlaceFloor.FREE, [])] * 2

    async def test_call_459_is_signalled_when_a_continued_sentence_yields_no_next_one(
        self, participation, hops, call, window_changes, scheduler
    ):
        """CALL-459; row 26 of the scenario matrix: the person still speaks when the speaker stops, and no seat heard a
        word of the next sentence, each having overtaken the hold."""
        host, *_ = call
        room_id = room_of(host)
        await speak(participation, "Eins", room_id=room_id)
        await waiting_to_speak(participation, "Zwei", render=LONG, room_id=room_id)
        await scheduler.advance(SENTENCE_SECONDS)
        await is_held_with_nobody_having_heard_a_word(participation, hops, call)
        assert floor_of(participation, HOST, room_id) is PlaceFloor.TAKEN
        window_changes.clear()

        await participation.stop_speaking(GUEST, room_id)
        await settled()

        assert refused_one(participation, window_changes, room_id) == (1, PlaceFloor.FREE, ["Eins"])

    async def test_call_459_is_signalled_when_the_talk_over_of_the_speakers_hold_ends_with_a_word(
        self, participation, hops, call, window_changes
    ):
        """CALL-459; row 27 of the scenario matrix."""
        _, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        assert floor_of(participation, HOST, room_id) is PlaceFloor.TAKEN
        window_changes.clear()

        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        await settled()

        assert refused_one(participation, window_changes, room_id) == (1, PlaceFloor.FREE, [])

    async def test_call_459_is_signalled_when_the_sentence_naming_the_speakers_hold_renders_nothing(
        self, participation, hops, call, window_changes
    ):
        """CALL-459; row 27 of the scenario matrix."""
        _, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call)
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        await settled()
        rendering_one = await speaking_while_it_renders(participation, room_id, renders_nothing, interrupted="1")
        assert floor_of(participation, HOST, room_id) is PlaceFloor.TAKEN
        window_changes.clear()

        await ends_its_render(rendering_one)

        assert refused_one(participation, window_changes, room_id) == (1, PlaceFloor.FREE, [])

    async def test_call_459_is_signalled_when_the_speakers_hold_is_placed_after_the_person_fell_silent(
        self, participation, hops, call, window_changes
    ):
        """CALL-459; row 27 of the scenario matrix."""
        host, guest, *_ = call
        room_id = await hold_of_a_playing_sentence(participation, hops, call, seats=())
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        await settled()
        assert floor_of(participation, HOST, room_id) is PlaceFloor.TAKEN
        window_changes.clear()

        await seats_stop(host, guest)
        await settled()

        assert refused_one(participation, window_changes, room_id) == (1, PlaceFloor.FREE, [])

    @pytest.mark.parametrize(
        ("render", "behind_a_playing_one", "answered", "signals"),
        [
            pytest.param(renders_failing, False, SpeakFallback.WRITTEN, 2, id="its voice failed"),
            pytest.param(
                renders_failing, True, SpeakFallback.WRITTEN, 3, id="its voice failed behind a playing sentence"
            ),
            pytest.param(None, False, SpeakStarted.SPOKEN, 2, id="it played to its end"),
        ],
    )
    async def test_call_460_no_read_says_free_without_the_line_of_the_sentence_that_ends(
        self, participation, call, window_changes, scheduler, render, behind_a_playing_one, answered, signals
    ):
        """CALL-459, CALL-460; row 28 of the scenario matrix for a voice that failed."""
        host, *_ = call
        room_id = room_of(host)
        if behind_a_playing_one:
            await speak(participation, "Eins", room_id=room_id)
        rendering_one = await speaking_while_it_renders(participation, room_id, render, text="Zwei")
        assert await speak(participation, room_id=room_id, who=HOST) is SpeakRefusal.TAKEN
        window_changes.clear()
        reads = []

        async def reads_on_every_pass():
            while True:
                reads.append((floor_of(participation, HOST, room_id), "Zwei" in lines_of(participation, HOST, room_id)))
                await asyncio.sleep(0)

        reader = asyncio.create_task(reads_on_every_pass())
        await settled()
        rendering_one.release.set()
        await settled()
        await scheduler.advance(SENTENCE_SECONDS)
        answer = await rendering_one.answer
        await settled()
        reader.cancel()

        assert (answer, (PlaceFloor.FREE, False) in reads, reads[-1], window_changes.count((HOST, room_id))) == (
            answered,
            False,
            (PlaceFloor.FREE, True),
            signals,
        )


class TestWhoIsSignalled:
    async def test_call_459_an_agent_that_joined_while_the_speaker_rendered_is_signalled(
        self, link, participation, call, window_changes
    ):
        """CALL-459."""
        host, *_ = call
        room_id = room_of(host)
        rendering_one = await speaking_while_it_renders(participation, room_id, renders_nothing)
        await link.join("third", room_id)
        third = person_named("third")
        assert isinstance(await participation.dial_in(third, room_id, "Haydn"), DialedAgent)
        window_changes.clear()

        await ends_its_render(rendering_one)

        assert (window_changes.count((third, room_id)), floor_of(participation, third, room_id)) == (1, PlaceFloor.FREE)

    async def test_call_459_each_of_five_agents_but_the_speaker_is_signalled_once(
        self, link, participation, listeners, window_changes
    ):
        """CALL-459; the five agents and the one seat that adds them fill the call."""
        owner = await link.join(OWNER)
        room_id = room_of(owner)
        agents = {name: person_named(name) for name in ("Anton", "Berta", "Clara", "Dora", "Emil")}
        for name, agent in agents.items():
            listeners.add(agent)
            await agent_calls(participation, name=name, agent=agent)
            await let_reads_finish()
            standing = await add_the_offered_agent(participation, owner, name=name, agent=agent)
            joined = await participation.accept(agent, acceptance_of_standing(room_id, standing), None)
            assert isinstance(joined, DialedAgent)
        speaker = agents["Anton"]
        rendering_one = await speaking_while_it_renders(participation, room_id, renders_nothing, who=speaker)
        window_changes.clear()

        await ends_its_render(rendering_one)

        assert [window_changes.count((agent, room_id)) for agent in agents.values()] == [0, 1, 1, 1, 1]

    async def test_call_459_an_agent_of_another_call_is_not_signalled(self, link, participation, call, window_changes):
        """CALL-459."""
        host, *_ = call
        other, _ = await host_and_guest(link)
        assert isinstance(await participation.dial_in(HOST, room_of(other), "Haydn"), DialedAgent)
        rendering_one = await refused_while_the_speaker_renders(participation, window_changes, room_of(host))

        await ends_its_render(rendering_one)

        assert [room_id for _, room_id in window_changes] == [room_of(host)]

    async def test_call_459_a_turn_to_taken_signals_nobody(self, participation, call, window_changes):
        """CALL-459."""
        host, *_ = call
        room_id = room_of(host)

        await speak(participation, room_id=room_id, render=LONG)
        await settled()

        assert window_changes == []

    async def test_call_459_a_speak_that_ends_a_given_way_hold_signals_nobody(
        self, participation, hops, call, window_changes
    ):
        """CALL-459, CALL-433: the floor the new speaker takes was free to it, and turns taken for the held one."""
        host, guest, *_ = call
        room_id = room_of(host)
        await speak(participation, room_id=room_id, render=LONG)
        await is_held_with_nobody_having_heard_a_word(participation, hops, call)
        await ends_a_turn_with_a_word(participation, hops, guest.peer_id)
        await settled()
        window_changes.clear()

        assert await speak(participation, room_id=room_id, who=HOST, render=LONG) is SpeakStarted.SPOKEN
        await settled()

        assert refused_one(participation, window_changes, room_id) == (0, PlaceFloor.FREE, [])

    async def test_call_459_a_sentence_that_leaves_the_next_one_waiting_frees_nothing(
        self, participation, call, window_changes, scheduler
    ):
        """CALL-459: between two sentences of one answer only the line of the first is told."""
        host, *_ = call
        room_id = room_of(host)
        await speak(participation, "Eins", room_id=room_id)
        await waiting_to_speak(participation, "Zwei", render=LONG, room_id=room_id)
        window_changes.clear()

        await scheduler.advance(SENTENCE_SECONDS)
        await settled()

        assert refused_one(participation, window_changes, room_id) == (1, PlaceFloor.TAKEN, ["Eins"])


async def is_silent_after_a_sentence(participation, scheduler, room_id):
    """The speaker's last sentence played to its end."""
    await speak(participation, TEXT, room_id=room_id)
    await scheduler.advance(SENTENCE_SECONDS)


async def is_silent_after_a_written_sentence(participation, scheduler, room_id):
    """The speaker's sentence was written, its voice having failed."""
    await speak(participation, TEXT, room_id=room_id, render=renders_failing)


def silences(logs):
    return [(line["outcome"], line.get("reason")) for line in logs.events(SILENCE_EVENT)]


async def speaks_again_after_a_stop(participation, hops, call, scheduler):
    room_id = room_of(call[0])
    await speak(participation, room_id=room_id, render=LONG)
    await participation.stop_speaking(GUEST, room_id)
    await speak(participation, room_id=room_id)


async def speaks_again_while_the_next_sentence_waits(participation, hops, call, scheduler):
    room_id = room_of(call[0])
    await speak(participation, "Eins", room_id=room_id)
    await waiting_to_speak(participation, "Zwei", render=LONG, room_id=room_id)
    await scheduler.advance(SENTENCE_SECONDS)
    await waiting_to_speak(participation, "Drei", room_id=room_id)


async def speaks_again_while_the_next_sentence_renders(participation, hops, call, scheduler):
    room_id = room_of(call[0])
    await speak(participation, "Eins", room_id=room_id)
    await speaking_while_it_renders(participation, room_id, text="Zwei")
    await scheduler.advance(SENTENCE_SECONDS)
    await speak(participation, "Drei", room_id=room_id)


async def speaks_again_after_a_sentence_played_out_under_a_hold(participation, hops, call, scheduler):
    """The guest talks over the sentence's last moment, so it plays to its end under the hold; a stop ends that."""
    host, guest, *_ = call
    room_id = room_of(host)
    left_at_the_hold = HOLD_STOP_BOUND_SECONDS / 2
    await speak(participation, room_id=room_id)
    await scheduler.advance(SENTENCE_SECONDS - left_at_the_hold)
    await talks_over(participation, hops, room_id, guest.peer_id, seats=(host, guest))
    await scheduler.advance(left_at_the_hold)
    assert [frame["plays_out"] for frame in host.frames(HELD)] == [True]
    await participation.stop_speaking(GUEST, room_id)
    await speak(participation, room_id=room_id)


class TestTheSilenceOfAnAgent:
    @pytest.mark.parametrize("falls_silent", [is_silent_after_a_sentence, is_silent_after_a_written_sentence])
    async def test_call_461_ends_at_the_agents_next_speak_without_its_words(
        self, participation, call, scheduler, falls_silent
    ):
        """CALL-461."""
        host, _, mozart, _ = call
        room_id = room_of(host)

        with captured("hopin") as logs:
            await falls_silent(participation, scheduler, room_id)
            before = silences(logs)
            await speak(participation, TEXT, room_id=room_id)

        [line] = logs.events(SILENCE_EVENT)
        assert (before, line["outcome"], line["agent_id"], line["duration_ms"] >= 0, TEXT in logs.text()) == (
            [],
            "ok",
            mozart.agent_id,
            True,
            False,
        )

    async def test_call_461_is_refused_taken_when_another_agent_took_the_floor(self, participation, call, scheduler):
        """CALL-461."""
        host, *_ = call
        room_id = room_of(host)

        with captured("hopin") as logs:
            await is_silent_after_a_sentence(participation, scheduler, room_id)
            await speak(participation, room_id=room_id, who=HOST, render=LONG)
            refused = await speak(participation, room_id=room_id)

        assert (refused, silences(logs)) == (SpeakRefusal.TAKEN, [("refused", "taken")])

    async def test_call_461_goes_on_over_a_speak_refused_before_it_asks_for_the_floor(
        self, participation, call, scheduler
    ):
        """CALL-461."""
        host, *_ = call
        room_id = room_of(host)

        with captured("hopin") as logs:
            await is_silent_after_a_sentence(participation, scheduler, room_id)
            refused = await participation.speak(GUEST, room_id, TEXT, None)
            before = silences(logs)
            await speak(participation, room_id=room_id)

        assert (refused, before, silences(logs)) == (AgentRefusal.UNAVAILABLE, [], [("ok", None)])

    @pytest.mark.parametrize(
        "speaks_again",
        [
            speaks_again_after_a_stop,
            speaks_again_while_the_next_sentence_waits,
            speaks_again_while_the_next_sentence_renders,
            speaks_again_after_a_sentence_played_out_under_a_hold,
        ],
    )
    async def test_call_461_none_starts_unless_the_agent_fell_silent_by_itself(
        self, participation, hops, call, scheduler, speaks_again
    ):
        """CALL-461."""
        with captured("hopin") as logs:
            await speaks_again(participation, hops, call, scheduler)

        assert silences(logs) == []
