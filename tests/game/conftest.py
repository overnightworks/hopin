import pytest
import pytest_asyncio

from hopin.game.table import Game
from hopin.participation.voice import VoiceStore
from hopin.signaling.handler import SignalingHandler
from tests.game.support.fake_game_master import FakeGameMaster
from tests.game.support.table_world import fixed_topics, shut_down_within_cap
from tests.signaling.support.browsers import Link
from tests.support.signaling_fakes import SocketAccountResolver


@pytest.fixture
def game_master():
    return FakeGameMaster()


@pytest.fixture
def voice():
    """The game's voice; none unless a module overrides it."""


@pytest.fixture
def voices():
    return VoiceStore()


@pytest.fixture
def game(deadlines, game_master, voice, voices):
    """The game as `create_app` builds it, its game master a fake."""
    return Game(deadlines=deadlines, game_master=game_master, topic_drawer=fixed_topics, voice=voice, voices=voices)


@pytest.fixture
def handler(call_store, scheduler, deadlines, game, redis_clock):
    handler = SignalingHandler(call_store, SocketAccountResolver(), scheduler, deadlines, [game])
    redis_clock.take_part(handler)
    return handler


@pytest_asyncio.fixture
async def link(handler, game_master):
    link = Link(handler)
    yield link
    await link.close_all()
    game_master.release_every_hold()
    await shut_down_within_cap(handler)
