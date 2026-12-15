import ipaddress
import string
from urllib.parse import urlsplit

from webauth.https_client import is_https_url

_HOST_NAME_CHARACTERS = frozenset(string.ascii_lowercase + string.digits + ".-")


def _is_plain_host(hostname: str) -> bool:
    # A bracketed address has no zone id; a name is ASCII letters, digits, dots and hyphens.
    if ":" in hostname:
        return ipaddress.IPv6Address(hostname).scope_id is None
    return bool(hostname) and set(hostname) <= _HOST_NAME_CHARACTERS


def require_https_origin(origin: str) -> str:
    """The origin when it is https, a plain ASCII host (any case) and an optional port, nothing else. A setting that
    names an origin is judged here, so a bad one is refused at the start and not blamed on the party that receives
    it; a setting that needs a stricter form adds its own refusals."""
    if not is_https_url(origin):
        raise ValueError("must be an https origin")
    # Case folding maps some non-ASCII characters (the Kelvin sign) to ASCII ones, so the origin is judged before it.
    if not origin.isascii():
        raise ValueError("must be an https origin: a plain host and an optional port, with nothing after them")
    parts = urlsplit(origin)
    hostname = parts.hostname or ""
    host = f"[{hostname}]" if ":" in hostname else hostname
    authority = host if parts.port is None else f"{host}:{parts.port}"
    # urlsplit lowercases the host, and the host's case is not part of its identity.
    if not _is_plain_host(hostname) or parts.netloc.lower() != authority or origin != f"https://{parts.netloc}":
        raise ValueError("must be an https origin: a plain host and an optional port, with nothing after them")
    return origin
