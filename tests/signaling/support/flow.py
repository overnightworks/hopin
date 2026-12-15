from tests.support.log_fields import fields_of

POLICY_VIOLATION_CODE = 1008


def without_seq(frame):
    return {key: value for key, value in frame.items() if key != "seq"}


def events_named(logs, event):
    return fields_of(logs.events(event))


def expires_at(stores, member):
    stored = stores.sessions.load(member.session.session_id)
    assert stored is not None
    return stored.expires_at


def number_frames_after_the_first(websocket):
    """Make send_json number each frame after the socket's first, as the browser does."""
    send_unnumbered = websocket.send_json
    sent = 0

    def send_json(data):
        nonlocal sent
        send_unnumbered(data if sent == 0 else {**data, "seq": sent})
        sent += 1

    websocket.send_json = send_json
    return websocket
