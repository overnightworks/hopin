import pytest

from hopin.utf8 import utf8_length


@pytest.mark.parametrize(
    ("text", "bytes_taken"),
    [
        pytest.param("hello", 5, id="an ascii text takes a byte per character"),
        pytest.param("grüße €", 11, id="a multi-byte text takes its encoded bytes"),
        pytest.param("", None, id="an empty text answers nothing"),
        pytest.param("a\ud800", None, id="a text with a lone surrogate answers nothing"),
    ],
)
def test_utf8_length_answers_the_encoded_bytes_or_nothing(text: str, bytes_taken: int | None) -> None:
    assert utf8_length(text) == bytes_taken
