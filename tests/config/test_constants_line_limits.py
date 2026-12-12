import unicodedata
from pathlib import Path

import pytest
from pydantic import BaseModel, TypeAdapter

from hopin.config.constants import LINE_LIMITS
from hopin.participation.text import clean_line

pytestmark = pytest.mark.imports_adapter

BYTE_ORDER_MARK = "﻿"


class LineCase(BaseModel):
    name: str
    text: str
    expected: str | None
    repeat: int = 1

    def expanded(self) -> tuple[str, str | None]:
        return self.text * self.repeat, None if self.expected is None else self.expected * self.repeat


CASES = TypeAdapter(list[LineCase]).validate_json(
    (Path(__file__).parent / "fixtures" / "line_cases.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize("case", CASES, ids=[case.name for case in CASES])
def test_a_text_is_judged_as_the_case_file_says(case):
    text, expected = case.expanded()

    assert clean_line(text) == expected


def test_the_refused_characters_are_the_control_characters():
    every_character = [chr(code_point) for code_point in range(0x110000)]

    controls = {character for character in every_character if unicodedata.category(character) == "Cc"}

    assert LINE_LIMITS.refused == controls


def test_the_trimmed_characters_are_the_whitespace_python_trims_and_the_byte_order_mark():
    every_character = [chr(code_point) for code_point in range(0x110000)]

    whitespace = {character for character in every_character if character.isspace()}

    assert LINE_LIMITS.trimmed == whitespace | {BYTE_ORDER_MARK}
