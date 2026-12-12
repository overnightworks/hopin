import pytest
from agents.member import HoldPlace, HoldPoint, Interrupted

from hopin.participation.chat_window import TEXT_BYTES_PER_WINDOW, ChatWindow, LineKind, Saying

pytestmark = pytest.mark.imports_adapter

SURROGATE = "\ud800"


def read(window, *, interrupted=None, playing=False):
    return window.read(interrupted=interrupted, playing=playing)


def saying(text, *, account="ada", kind=LineKind.PERSON, spoken=False, number=1):
    return Saying(number, account, "call", text, kind, spoken)


class TestAdmission:
    @pytest.mark.parametrize(
        ("name", "text"),
        [
            pytest.param("Ada", "", id="empty_text"),
            pytest.param("", "hello", id="empty_name"),
            pytest.param("Ada", f"broken {SURROGATE}", id="lone_surrogate_in_the_text"),
            pytest.param(f"Ada {SURROGATE}", "hello", id="lone_surrogate_in_the_name"),
        ],
    )
    def test_call_54_a_line_that_cannot_be_read_is_refused_and_takes_no_seq(self, name, text):
        """CALL-54, CALL-89: An empty line, or one that does not encode as UTF-8, is not held and takes no seq."""
        window = ChatWindow("generation")

        added = window.append(saying(text), name, own=False)
        window.append(saying("fine"), "Ada", own=False)

        assert (added, [line.seq for line in read(window).lines]) == (False, [1])


class TestTakingAnAccountsLinesOut:
    def test_call_244_exactly_the_accounts_lines_go_and_the_others_keep_their_seq(self):
        """CALL-244: Every other line keeps its `seq`, and the window keeps its generation and its newest `seq`."""
        window = ChatWindow("generation")
        for text, account in [("one", "ada"), ("two", "bob"), ("three", "ada"), ("four", "bob")]:
            window.append(saying(text, account=account), account, own=False)

        counted = len(window.sayings_of("ada"))
        removed = window.remove_lines_of("ada")
        again = window.remove_lines_of("ada")

        window_read = read(window)
        assert (counted, [entry.text for entry in removed], again) == (2, ["one", "three"], ())
        assert [(line.seq, line.text) for line in window_read.lines] == [(2, "two"), (4, "four")]
        assert (window_read.generation, window_read.starts_at, window.last_seq) == ("generation", 2, 4)

    def test_call_244_a_window_holding_only_the_accounts_lines_starts_at_the_next_seq(self):
        """CALL-86, CALL-244: A window emptied of the account's lines reads as one that lost its lines to the bound."""
        window = ChatWindow("generation")
        window.append(saying("one"), "Ada", own=False)

        window.remove_lines_of("ada")

        window_read = read(window)
        assert (window_read.lines, window_read.starts_at) == ((), 2)

    def test_call_244_the_bytes_of_the_removed_lines_are_free_for_the_text_bound(self):
        """CALL-244: The text bound counts only the lines still held."""
        window = ChatWindow("generation")
        big = "a" * (TEXT_BYTES_PER_WINDOW // 4)
        window.append(saying("kept", account="bob"), "Bob", own=False)
        for _ in range(3):
            window.append(saying(big), "Ada", own=False)
        window.remove_lines_of("ada")

        for _ in range(3):
            window.append(saying(big, account="bob"), "Bob", own=False)

        assert [line.text for line in read(window).lines] == ["kept", big, big, big]

    def test_call_244_the_lines_of_other_accounts_are_counted_apart(self):
        """CALL-244: A window counts the lines that another account said."""
        window = ChatWindow("generation")
        for account in ("ada", "bob", "cyd"):
            window.append(saying("hello", account=account), account, own=False)

        assert window.count_of_others("ada") == 2

    def test_call_244_of_two_speakers_with_one_name_only_the_accounts_lines_go(self):
        """CALL-244: A line is found by the account in its saying, never by its name."""
        window = ChatWindow("generation")
        window.append(saying("mine", account="ada"), "Sam", own=False)
        window.append(saying("theirs", account="bob"), "Sam", own=False)

        window.remove_lines_of("ada")

        assert [(line.name, line.text) for line in read(window).lines] == [("Sam", "theirs")]


def talked_over(window, *, playing=False):
    record = read(window, playing=playing).talked_over
    return None if record is None else (record.id, record.playing, [(p.name, p.text) for p in record.speech])


def voice_lasts(window, seat="seat-a", name="Ada", *, began_over=True, opens=True):
    """A person's turn begins, `began_over` the agent, and their voice lasts, the agent speaking then when `opens`."""
    window.turn_began(seat, over=began_over)
    return window.voice_lasted(seat, name, opens=opens)


class TestBeingTalkedOver:
    def test_call_54_a_lasting_voice_while_the_agent_speaks_opens_a_record(self):
        window = ChatWindow("generation")

        changed = voice_lasts(window)

        assert (changed, talked_over(window)) == (True, ("1", False, [("Ada", "")]))

    def test_call_54_the_end_of_a_turn_forgets_that_its_voice_lasted_and_that_it_began_over_the_agent(self):
        window = ChatWindow("generation")
        voice_lasts(window)
        window.turn_ended("seat-a")
        lasted_after_the_end = window.has_lasted("seat-a")

        changed = window.voice_lasted("seat-a", "Ada", opens=True)

        assert (lasted_after_the_end, changed, talked_over(window)) == (False, False, None)

    def test_call_54_a_second_person_adds_a_partial_under_the_same_id_in_the_order_they_started(self):
        window = ChatWindow("generation")
        voice_lasts(window)

        voice_lasts(window, "seat-b", "Bo")
        window.hear_partial("seat-b", "Moment")

        assert talked_over(window) == ("1", False, [("Ada", ""), ("Bo", "Moment")])

    def test_call_54_a_voice_that_lasts_again_in_the_same_turn_changes_nothing(self):
        window = ChatWindow("generation")
        voice_lasts(window)
        window.hear_partial("seat-a", "Hallo")

        changed = voice_lasts(window)

        assert (changed, talked_over(window)) == (False, ("1", False, [("Ada", "Hallo")]))

    def test_call_54_the_words_heard_so_far_replace_the_partial_of_that_person_only(self):
        window = ChatWindow("generation")
        voice_lasts(window)
        voice_lasts(window, "seat-b", "Bo")

        window.hear_partial("seat-a", "Hal")
        window.hear_partial("seat-a", "Hallo")

        assert talked_over(window) == ("1", False, [("Ada", "Hallo"), ("Bo", "")])

    def test_call_54_the_record_goes_with_the_last_turn_and_the_next_record_has_a_new_id(self):
        window = ChatWindow("generation")
        voice_lasts(window)
        voice_lasts(window, "seat-b", "Bo")

        window.turn_ended("seat-a")
        while_bo_speaks = talked_over(window)
        window.turn_ended("seat-b")
        gone = talked_over(window)
        voice_lasts(window, "seat-a", "Ada")

        assert (while_bo_speaks, gone, talked_over(window)) == (
            ("1", False, [("Bo", "")]),
            None,
            ("2", False, [("Ada", "")]),
        )

    def test_call_54_the_record_says_the_playing_its_reader_gives_and_keeps_its_id_while_it_stands(self):
        window = ChatWindow("generation")
        voice_lasts(window)

        assert (talked_over(window, playing=True), talked_over(window, playing=False)) == (
            ("1", True, [("Ada", "")]),
            ("1", False, [("Ada", "")]),
        )

    def test_call_54_a_lasting_voice_after_the_sentence_ended_joins_the_record_that_stands(self):
        window = ChatWindow("generation")
        voice_lasts(window)

        changed = voice_lasts(window, "seat-b", "Bo", opens=False)

        assert (changed, talked_over(window)) == (True, ("1", False, [("Ada", ""), ("Bo", "")]))

    def test_call_54_words_that_do_not_encode_as_utf8_and_words_heard_again_change_nothing(self):
        window = ChatWindow("generation")
        voice_lasts(window)
        window.hear_partial("seat-a", "Hallo")

        changes = (window.hear_partial("seat-a", f"broken {SURROGATE}"), window.hear_partial("seat-a", "Hallo"))

        assert (changes, talked_over(window)) == ((False, False), ("1", False, [("Ada", "Hallo")]))

    def test_call_54_words_and_an_end_of_a_person_who_started_no_turn_change_nothing(self):
        window = ChatWindow("generation")
        voice_lasts(window)

        changes = (window.hear_partial("seat-b", "Hi"), window.turn_ended("seat-b"))

        assert (changes, talked_over(window)) == ((False, False), ("1", False, [("Ada", "")]))


class TestTheHold:
    def test_call_69_a_hold_id_is_the_windows_own_and_never_repeats_within_its_generation(self):
        window = ChatWindow("generation")

        assert [window.new_hold_id() for _ in range(3)] == ["1", "2", "3"]

    def test_call_69_a_read_says_the_hold_its_reader_gives_whether_or_not_a_record_stands(self):
        window = ChatWindow("generation")

        held = Interrupted(id="1", place=HoldPlace(at=HoldPoint.BETWEEN_SENTENCES))

        window_read = read(window, interrupted=held)

        assert (window_read.interrupted, window_read.talked_over) == (held, None)

    def test_call_69_a_cut_line_is_marked_cut(self):
        window = ChatWindow("generation")

        window.append(saying("Guten", kind=LineKind.AGENT, spoken=True), "Mozart", own=True, cut=True)

        assert read(window).lines[0].cut is True

    def test_call_60_a_line_that_continues_into_the_speakers_next_sentence_is_marked_continues(self):
        window = ChatWindow("generation")

        window.append(saying("Guten", kind=LineKind.AGENT, spoken=True), "Mozart", own=True, continues=True)
        window.append(saying("Tag", kind=LineKind.AGENT, spoken=True), "Mozart", own=True)

        assert [line.continues for line in read(window).lines] == [True, False]
