"""How far every seat heard a sentence, read from the word marks of its sound and the smallest played time."""

import pytest

from hopin.participation.sentence_sound import SoundMarks, WordEnd, WordMarks

TEXT = "Hallo liebe Welt."
# "Hallo" ends at 5 code points and 400 ms, "liebe" at 11 and 800 ms, "Welt" at 16 and 1200 ms; a full stop follows.
WORDS = ((5, 400), (11, 800), (16, 1200))
NO_PUNCTUATION = "Hallo liebe Welt"


def marked(*voice_sentences):
    """The marks of a sound whose voice sentences carried these words, as (end_char, end_ms) pairs, none for a voice
    sentence whose words were not proven."""
    marks = SoundMarks()
    for words in voice_sentences:
        marks.add(WordMarks(None if words is None else tuple(WordEnd(*word) for word in words)))
    return marks


@pytest.mark.parametrize(
    ("text", "voice_sentences", "played_ms", "finished", "expected"),
    [
        pytest.param(TEXT, [WORDS], 800, False, 11, id="at-a-words-end"),
        pytest.param(TEXT, [WORDS], 799, False, 5, id="a-millisecond-before-a-words-end"),
        pytest.param(TEXT, [WORDS], 1000, False, 11, id="between-words"),
        pytest.param(TEXT, [WORDS], 399, False, 0, id="before-the-first-words-end"),
        pytest.param(TEXT, [WORDS], 0, False, 0, id="nothing-played"),
        pytest.param(TEXT, [WORDS], 5000, True, 16, id="past-the-last-word-before-the-full-stop"),
        pytest.param(
            NO_PUNCTUATION, [WORDS], 1200, False, 11, id="a-last-word-that-ends-the-text-gives-the-word-before"
        ),
        pytest.param(NO_PUNCTUATION, [WORDS], 5000, True, 11, id="past-a-last-word-that-ends-the-text"),
        pytest.param("Hallo", [((5, 400),)], 400, False, None, id="a-one-word-sentence-at-its-words-end-is-absent"),
        pytest.param("Hallo", [((5, 400),)], 5000, True, None, id="a-one-word-sentence-past-its-word-is-absent"),
        pytest.param("Hallo", [((5, 400),)], 399, False, 0, id="a-one-word-sentence-before-its-word-is-0"),
        pytest.param(TEXT, [WORDS[:2]], 801, False, None, id="marks-that-stop-short-are-absent"),
        pytest.param(
            TEXT, [WORDS[:2]], 801, True, 11, id="a-finished-stream-with-every-sentence-marked-reaches-any-time"
        ),
        pytest.param(TEXT, [WORDS[:2], None], 1000, False, None, id="a-sentence-without-proven-words-stops-short"),
        pytest.param(
            TEXT, [WORDS[:2], None], 1000, True, None, id="a-finished-stream-with-an-unmarked-sentence-is-absent"
        ),
        pytest.param(
            TEXT, [WORDS[:2], None], 500, False, 5, id="proven-words-before-an-unmarked-sentence-reach-their-time"
        ),
        pytest.param(TEXT, [None], 0, False, None, id="no-marks-at-all"),
        pytest.param(TEXT, [], 0, False, None, id="marks-not-arrived"),
        pytest.param(TEXT, [], 0, True, None, id="a-finished-stream-that-sent-no-marks-is-absent"),
        pytest.param(TEXT, [()], 0, True, 0, id="a-finished-stream-whose-voice-sentence-holds-no-word-is-0"),
        pytest.param(
            TEXT, [WORDS[:1], WORDS[1:]], 1000, False, 11, id="words-of-two-voice-sentences-read-as-one-sound"
        ),
        pytest.param(TEXT, [((0, 400),)], 1000, True, None, id="an-end-char-of-0-is-no-marks"),
        pytest.param(TEXT, [((len(TEXT) + 1, 400),)], 1000, True, None, id="an-end-char-past-the-text-is-no-marks"),
        pytest.param(
            TEXT, [((5, 400), (11, 800), (8, 1200))], 1500, True, None, id="ends-that-fall-in-code-points-are-no-marks"
        ),
        pytest.param(
            TEXT,
            [((5, 400), (11, 800), (11, 1200))],
            1500,
            True,
            None,
            id="ends-that-repeat-in-code-points-are-no-marks",
        ),
        pytest.param(
            TEXT, [((5, 400), (11, 800), (16, 700))], 1500, True, None, id="ends-that-fall-in-time-are-no-marks"
        ),
    ],
)
def test_call_234_call_236_call_237_heard_to_reads_the_marks_at_the_played_time(
    text, voice_sentences, played_ms, finished, expected
):
    """CALL-234, CALL-236, CALL-237."""
    assert marked(*voice_sentences).heard_to(text, played_ms, finished=finished) == expected
