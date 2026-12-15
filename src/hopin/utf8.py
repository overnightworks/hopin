"""The one measure of a text in UTF-8 bytes, which every feature that budgets or relays text reads."""


def utf8_length(text: str) -> int | None:
    """The bytes the text takes in UTF-8, or nothing when it does not encode (a lone surrogate) or is empty."""
    try:
        return len(text.encode()) or None
    except UnicodeEncodeError:
        return None
