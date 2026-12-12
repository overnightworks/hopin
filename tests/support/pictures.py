"""The look frames of the tests of a look."""

import base64

from hopin.participation.vocabulary import ParticipationSignal


def parts_of(picture, characters):
    """The base64 text of the picture cut into parts of at most `characters` characters."""
    encoded = base64.b64encode(picture).decode("ascii")
    return [encoded[start : start + characters] for start in range(0, len(encoded), characters)]


def part(request_id, text, index=0, count=1):
    """The browser's frame that carries one part of the picture it answers a look with."""
    return {
        "type": ParticipationSignal.AGENT_LOOK_PART.value,
        "request_id": request_id,
        "index": index,
        "count": count,
        "data": text,
    }
