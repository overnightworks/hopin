import pytest

from hopin.stage.person_key import person_key

# The vector skat's own tests derive the same key from: same bytes in, same key out.
VECTOR_ISSUER = "https://issuer.example/realms/hallucinai"
VECTOR_SUBJECT = "f3a1c9e7-77b2-4d0a-9c53-2e8d5a1b6f40"
VECTOR_TABLE = "00112233445566778899aabbccddeeff"
SKAT_VECTOR_DIGEST = "353301ccc7ee3bc965f8709f628dc16f25e6b9a18b529b59c9ec0a74060be9af"
CHESS_VECTOR_DIGEST = "b080e5836b87bade296c40c8619dfdf120d3b9f7e458ffa8e149b9993e435216"


def test_skats_vector_derives_skats_key():
    """ST-17."""
    assert person_key("skat", VECTOR_ISSUER, VECTOR_SUBJECT, VECTOR_TABLE) == SKAT_VECTOR_DIGEST


def test_a_second_app_derives_its_keys_under_its_own_name():
    """ST-17."""
    assert person_key("chess", VECTOR_ISSUER, VECTOR_SUBJECT, VECTOR_TABLE) == CHESS_VECTOR_DIGEST


@pytest.mark.parametrize(
    ("issuer", "subject", "table"),
    [
        pytest.param("https://issuer.example/realms/other", VECTOR_SUBJECT, VECTOR_TABLE, id="another-issuer"),
        pytest.param(VECTOR_ISSUER, "another-subject", VECTOR_TABLE, id="another-subject"),
        pytest.param(VECTOR_ISSUER, VECTOR_SUBJECT, "ffeeddccbbaa99887766554433221100", id="another-table"),
    ],
)
def test_each_of_issuer_subject_and_table_changes_the_key(issuer, subject, table):
    """ST-17."""
    assert person_key("skat", issuer, subject, table) != SKAT_VECTOR_DIGEST


def test_the_parts_cannot_be_shifted_into_one_another():
    """ST-17."""
    assert person_key("skat", "a", "bc", VECTOR_TABLE) != person_key("skat", "ab", "c", VECTOR_TABLE)
