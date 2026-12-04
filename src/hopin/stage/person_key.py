import hashlib

# Written into every key, so a key is one app's and one derivation's alone; the framed app derives the same bytes.
PERSON_KEY_LABEL = "hallucinai/{app}/person-key/v1"


def person_key(app: str, issuer: str, account_id: str, context: str) -> str:
    """The pseudonym of an account at one table of an app: hex SHA-256 over the app's label, the issuer, the account's
    id (its subject) and the table's context key, joined by NUL."""
    parts = (PERSON_KEY_LABEL.format(app=app), issuer, account_id, context)
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()
