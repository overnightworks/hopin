"""How far every seat heard a sentence, read from the word marks of its sound and the smallest played time, and
which of the sounds speech times are kept for the seats to read."""

import asyncio
import json
import math

import pytest

from hopin.participation.sentence_sound import (
    SoundLength,
    SoundMarks,
    SpokenSound,
    VoiceSentenceMarks,
    WordEnd,
    fill,
)
from hopin.participation.voice import VoiceStore

pytestmark = pytest.mark.integration

TEXT = "Hallo liebe Welt."
# "Hallo" ends at 5 code points and 400 ms, "liebe" at 11 and 800 ms, "Welt" at 16 and 1200 ms; a full stop follows.
WORDS = ((5, 400), (11, 800), (16, 1200))
NO_PUNCTUATION = "Hallo liebe Welt"


def marked(*voice_sentences):
    """The marks of a sound whose voice sentences carried these words, as (end_char, end_ms) pairs, none for a voice
    sentence whose words were not proven."""
    marks = SoundMarks()
    for words in voice_sentences:
        marks.add(VoiceSentenceMarks(None if words is None else tuple(WordEnd(*word) for word in words)))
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


FOUR_WORDS = (*WORDS, (22, 1600))
FOUR_WORDS_TEXT = "Hallo liebe Welt heute."


@pytest.mark.parametrize(
    ("voice_sentences", "played_ms", "expected"),
    [
        pytest.param([FOUR_WORDS], 0, 400, id="the-first-end-before-any-word-ended"),
        pytest.param([FOUR_WORDS], 399, 400, id="a-millisecond-before-an-end"),
        pytest.param([FOUR_WORDS], 400, 800, id="at-an-end-the-next-one-follows"),
        pytest.param([FOUR_WORDS], 1000, 1200, id="between-words"),
        pytest.param([FOUR_WORDS], 1600, None, id="at-the-last-known-end-none-follows"),
        pytest.param([WORDS[:2], None], 800, None, id="past-the-ends-known-before-an-unmarked-sentence"),
        pytest.param([WORDS[:1], WORDS[1:]], 500, 800, id="ends-of-two-voice-sentences-read-as-one-sound"),
        pytest.param([], 0, None, id="marks-not-arrived"),
        pytest.param([((99, 400),)], 0, None, id="marks-that-fail-the-check-name-no-end"),
    ],
)
def test_call_240_the_next_end_is_the_first_known_word_end_after_the_played_time(voice_sentences, played_ms, expected):
    """CALL-240."""
    assert marked(*voice_sentences).next_end_ms(FOUR_WORDS_TEXT, played_ms) == expected


@pytest.mark.parametrize(
    ("voice_sentences", "finished", "expected"),
    [
        pytest.param([FOUR_WORDS], True, 1600, id="a-finished-stream-with-every-sentence-marked"),
        pytest.param([FOUR_WORDS], False, None, id="an-unfinished-stream"),
        pytest.param([WORDS[:2], None], True, None, id="a-finished-stream-with-an-unmarked-sentence"),
        pytest.param([], True, None, id="a-finished-stream-that-sent-no-marks"),
        pytest.param([()], True, None, id="a-finished-stream-whose-voice-sentence-holds-no-word"),
        pytest.param([((99, 400),)], True, None, id="marks-that-fail-the-check"),
    ],
)
def test_call_226_the_last_end_is_known_only_once_the_stream_finished_with_every_sentence_marked(
    voice_sentences, finished, expected
):
    """CALL-226."""
    assert marked(*voice_sentences).last_end_ms(FOUR_WORDS_TEXT, finished=finished) == expected


@pytest.mark.parametrize(
    ("voice_sentences", "expected"),
    [
        pytest.param([FOUR_WORDS], (400, 800, 1200, 1600), id="every-end-in-order"),
        pytest.param([WORDS[:2], None], (400, 800), id="the-ends-before-an-unmarked-sentence"),
        pytest.param([], (), id="marks-not-arrived"),
        pytest.param([((99, 400),)], (), id="marks-that-fail-the-check"),
    ],
)
def test_call_241_the_known_ends_are_the_marked_word_ends_in_milliseconds(voice_sentences, expected):
    """CALL-241."""
    assert marked(*voice_sentences).known_ends_ms(FOUR_WORDS_TEXT) == expected


def sound(ipa="a", start=0.0, end=0.1):
    return SpokenSound(ipa, start, end)


def a_run_of(count, *, start=0.0):
    return tuple(sound(start=start, end=start) for _ in range(count))


@pytest.mark.parametrize(
    ("voice_sentences", "kept"),
    [
        pytest.param([(sound("a"),)], [0], id="an-ipa-of-1-code-point"),
        pytest.param([(sound("a" * 16),)], [0], id="an-ipa-of-16-code-points"),
        pytest.param([(sound(""),)], [], id="an-empty-ipa"),
        pytest.param([(sound("a" * 17),)], [], id="an-ipa-of-17-code-points"),
        pytest.param([(sound(start=0.0),)], [0], id="a-start-of-0"),
        pytest.param([(sound(start=-0.001),)], [], id="a-start-before-0"),
        pytest.param([(sound(start=0.1, end=0.1),)], [0], id="an-end-at-its-start"),
        pytest.param([(sound(start=0.1, end=0.099),)], [], id="an-end-before-its-start"),
        pytest.param([(sound(start=math.nan),)], [], id="a-start-that-is-no-number"),
        pytest.param([(sound(end=math.nan),)], [], id="an-end-that-is-no-number"),
        pytest.param([(sound(end=math.inf),)], [], id="an-endless-end"),
        pytest.param([(sound(start=math.inf, end=math.inf),)], [], id="an-endless-start"),
        pytest.param(
            [(sound(start=0.2, end=0.3), sound(start=0.2, end=0.3))], [0], id="two-sounds-that-start-together"
        ),
        pytest.param([(sound(start=0.2, end=0.3), sound(start=0.1, end=0.3))], [], id="a-fall-inside-a-voice-sentence"),
        pytest.param(
            [(sound(start=0.2, end=0.3),), (sound(start=0.1, end=0.3),)], [0], id="a-fall-against-the-last-kept-sound"
        ),
        pytest.param([(sound(""),), (sound(),)], [1], id="a-good-voice-sentence-after-a-bad-one"),
        pytest.param(
            [(sound(start=0.2, end=0.3), sound(start=0.1, end=0.3)), (sound(start=0.0, end=0.1),)],
            [1],
            id="a-refused-voice-sentence-moves-no-last-start",
        ),
        pytest.param([(), (sound(),)], [1], id="a-voice-sentence-without-sounds-has-no-line"),
        pytest.param([a_run_of(4096)], [0], id="4096-sounds"),
        pytest.param([a_run_of(4097)], [], id="4097-sounds"),
        pytest.param([a_run_of(4095), a_run_of(1)], [0, 1], id="4096-sounds-over-two-voice-sentences"),
        pytest.param([a_run_of(4096), a_run_of(1)], [0], id="a-voice-sentence-past-4096-sounds"),
    ],
)
@pytest.mark.asyncio
async def test_call_465_a_voice_sentences_sounds_are_kept_only_within_the_bounds(voice_sentences, kept):
    """CALL-465."""

    async def pieces():
        for sounds in voice_sentences:
            yield VoiceSentenceMarks(None, sounds)
        yield SoundLength(1500)

    voice = VoiceStore().open("room", "agent")
    ended = asyncio.get_running_loop().create_future()

    await fill(voice, ended, SoundMarks(), pieces(), lambda seconds: None)

    lines = [json.loads(line) async for line in voice.read_sounds()]
    assert [[(each["ipa"], each["start"], each["end"]) for each in line] for line in lines] == [
        [(each.ipa, each.start, each.end) for each in voice_sentences[index]] for index in kept
    ]
    assert ended.result() == 1500
