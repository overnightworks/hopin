import pytest

from hopin.signaling.handler import SignalingHandler
from hopin.stage.feature import StageTransitions
from tests.stage.support.tables import ISSUER, SKAT
from tests.support.signaling_fakes import SocketAccountResolver


@pytest.fixture
def stage():
    return StageTransitions([SKAT], ISSUER)


@pytest.fixture
def handler(call_store, scheduler, deadlines, stage):
    return SignalingHandler(call_store, SocketAccountResolver(), scheduler, deadlines, [stage])
