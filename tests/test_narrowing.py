import pytest

from hopin.narrowing import BrokenInvariantError, held


@pytest.mark.parametrize("value", [object(), 0], ids=["a-value", "a-falsy-value"])
def test_a_value_that_is_there_is_returned_as_it_is(value):
    assert held(value, "the value") is value


def test_a_missing_value_is_a_broken_invariant_naming_what_was_missing():
    with pytest.raises(BrokenInvariantError, match="the handshake's request"):
        held(None, "the handshake's request")
