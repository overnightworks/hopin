"""HopIn's real composition around participation: sockets on `/ws`, the MCP endpoint, and a fake issuer that signs
the agents' tokens."""

import inspect
import json
import secrets
import threading
import time
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import anyio
from agents.calling import ControlRowState
from agents.mcp_wire import PROTOCOL_VERSION, PROTOCOL_VERSION_HEADER
from agents.member import STANDING_URI, PlaceRef, place_window_uri
from fastapi.testclient import TestClient
from mcp_types import CLIENT_CAPABILITIES_META_KEY, PROTOCOL_VERSION_META_KEY
from starlette.datastructures import Headers
from webauth.admission import AppRole
from webauth.config import installed_web_auth_config
from webauth.ports import AccountKind

from hopin.agent.mcp import ParticipationFeature
from hopin.agent.tools import CALL_KIND
from hopin.app import create_app
from hopin.config.constants import WEBSOCKET_PATH, ErrorReason, SignalType
from hopin.participation.person import Person
from hopin.participation.vocabulary import ParticipationSignal
from tests.support.in_thread_stores import in_thread_stores
from tests.support.issuer import agent_access_token, grant_groups, issuer_calls, refresh_token_for
from tests.support.manual_scheduler import ManualScheduler
from tests.support.page_build import fixture_page_build
from tests.support.settling import until_every_other_task_is_blocked
from tests.support.sign_in_settings import TEST_ISSUER, TEST_PUBLIC_ORIGIN, TEST_REALM
from tests.support.signed_in import handshake_headers, signed_in_member
from tests.support.stores import InThreadIdentity, WatchedSessions, WatchedVoices, single_process_stores

if TYPE_CHECKING:
    from collections.abc import Iterator

    from webauth.testing import FakeIssuer
    from webauth.testing.single_process_stores import StoredAccount

    from hopin.agent.mcp import BuiltParticipationFeature
    from tests.support.sign_in_settings import SignInSettings

LISTEN_TIMEOUT_SECONDS = 10
METADATA_PATH = "/.well-known/oauth-protected-resource/mcp"


def _refuses_the_frame(frame):
    return frame["type"] == SignalType.ERROR.value and frame["reason"] == ErrorReason.INVALID_MESSAGE.value


class Seat:
    """One browser's socket: it numbers each frame after the join, as the page does."""

    def __init__(self, socket):
        self._socket = socket
        self._sent = 0
        self.participant_id = None
        self.resume_token = None
        self.room_id = None
        self.received = []
        # Frames read while waiting for a later one, still to be handed out.
        self._passed_over = deque()
        self.listen_timeout_seconds = LISTEN_TIMEOUT_SECONDS
        self._reading = ThreadPoolExecutor(max_workers=1)

    def join(self, room_id=None):
        join = {"type": SignalType.JOIN.value}
        if room_id is not None:
            join["room_id"] = room_id
        self._socket.send_json(join)
        joined = self._socket.receive_json()
        self.participant_id = joined["participant_id"]
        self.resume_token = joined["resume_token"]
        self.room_id = joined.get("room_id", room_id)
        return joined

    def settle(self):
        """Wait until the server has finished handling the join: it handles a seat's frames one after another, so
        the answer to a later frame comes after everything the join does, the offers it sends included. Only the host
        of a call may lock it; the call is left unlocked."""
        self._sent += 1
        self._socket.send_json({"type": SignalType.LOCK_ROOM.value, "seq": self._sent})
        self.frame_of_type(SignalType.ROOM_LOCKED.value)
        self._sent += 1
        self._socket.send_json({"type": SignalType.UNLOCK_ROOM.value, "seq": self._sent})
        self.frame_of_type(SignalType.ROOM_UNLOCKED.value)

    def until_handled(self):
        """Wait until the server has handled every frame the seat sent: it answers a frame of no known type, sent after
        them, with an error. The frames read on the way to that answer."""
        self.send({"type": "no_such_type"})
        passed_over = []
        while not _refuses_the_frame(frame := self.next_frame()):
            passed_over.append(frame)
        return passed_over

    def settle_as_guest(self):
        """`settle` for a seat that is not the host, which may not lock the call. The frames read on the way stay to
        be read."""
        passed_over = self.until_handled()
        self._passed_over.extend(passed_over)

    def drop(self, code=1006):
        """Close the socket abnormally, so the seat parks."""
        self._socket.close(code=code)

    def send(self, frame):
        self._sent += 1
        self._socket.send_json({**frame, "seq": self._sent})

    def resume(self, socket):
        """Take the parked seat up on a new socket, as the page does after its connection was lost, so the frames the
        seat was sent meanwhile are read from it."""
        self._socket = socket
        socket.send_json(
            {
                "type": SignalType.RESUME.value,
                "participant_id": self.participant_id,
                "token": self.resume_token,
                "last_seq": 0,
                "sent_floor": 0,
            }
        )
        self.frame_of_type(SignalType.RESUMED.value)

    def frame_of_type(self, signal_type):
        """The next frame of this type the server sends, those before it passed over."""
        while True:
            frame = self.next_frame()
            if frame["type"] == signal_type:
                return frame

    def adds_the_offered_agent(self, agent_name=None):
        """The owner adds the agent its seat is offered, the one named `agent_name` else the first, once the agent's
        listen on its standing has offered it; returns when the offer is pending, the invitation open."""
        key = None
        while key is None:
            offers = self.frame_of_type(ParticipationSignal.AGENT_OFFERS.value)["offers"]
            key = next((offer["agent_key"] for offer in offers if agent_name in (None, offer["name"])), None)
        self.send({"type": ParticipationSignal.AGENT_ADD.value, "agent_key": key})
        self.until_offer_pending(agent_name)

    def until_offer_pending(self, agent_name=None):
        """Read the offers until one lists the agent (the one named `agent_name`, when given) as inviting: an offers
        frame sent before an add was decided does not show the invitation open."""
        while not any(
            offer["state"] == ControlRowState.INVITING.value and agent_name in (None, offer["name"])
            for offer in self.frame_of_type(ParticipationSignal.AGENT_OFFERS.value)["offers"]
        ):
            pass

    def until_offer_ended(self):
        """Read the offers until one lists an agent ended; that row."""
        while True:
            for offer in self.frame_of_type(ParticipationSignal.AGENT_OFFERS.value)["offers"]:
                if offer["state"] == ControlRowState.ENDED.value:
                    return offer

    def ended_rows_received(self):
        """The ended rows of the offers frames the seat has been sent so far."""
        return [
            offer
            for frame in self.received
            if frame["type"] == ParticipationSignal.AGENT_OFFERS.value
            for offer in frame["offers"]
            if offer["state"] == ControlRowState.ENDED.value
        ]

    def next_frame(self):
        """The next frame the server sends; a frame that does not arrive within the deadline fails the test with the
        frames read so far, instead of waiting out the job. A seat whose read timed out is not read again: its
        abandoned read stays blocked and would take the next frame."""
        if self._passed_over:
            return self._passed_over.popleft()
        reading = self._reading.submit(self._socket.receive_json)
        try:
            frame = reading.result(timeout=self.listen_timeout_seconds)
        except TimeoutError:
            message = f"No frame in {self.listen_timeout_seconds} seconds; the frames read so far: {self.received}"
            raise AssertionError(message) from None
        self.received.append(frame)
        return {key: value for key, value in frame.items() if key != "seq"}


ACKNOWLEDGED = b"subscriptions/acknowledged"
RESOURCE_UPDATED = b"notifications/resources/updated"
TOOLS_LIST_CHANGED = b"notifications/tools/list_changed"


class OpenListen:
    """The frames an open `subscriptions/listen` has written so far."""

    def __init__(self) -> None:
        self._frames: list[bytes] = []
        self._arrival = threading.Condition()
        self._disconnected: anyio.Event | None = None

    async def serve(self, app, scope, body) -> None:
        self._disconnected = anyio.Event()
        requested = False

        async def receive():
            nonlocal requested
            if not requested:
                requested = True
                return {"type": "http.request", "body": body, "more_body": False}
            await self._disconnected.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            with self._arrival:
                self._frames.append(message.get("body", b""))
                self._arrival.notify_all()

        await app(scope, receive, send)

    async def disconnect(self) -> None:
        self._disconnected.set()

    def count(self, marker: bytes) -> int:
        with self._arrival:
            return sum(marker in frame for frame in self._frames)

    def arrivals(self, *markers: bytes) -> list[bytes]:
        """The markers of the frames written so far, in the order the frames arrived."""
        with self._arrival:
            return [marker for frame in self._frames for marker in markers if marker in frame]

    def wait_for(self, marker: bytes, seconds: float, *, times: int = 1) -> bool:
        """Whether `times` frames carrying the marker arrived within the seconds."""
        with self._arrival:
            return self._arrival.wait_for(lambda: sum(marker in frame for frame in self._frames) >= times, seconds)


class HeldPost:
    """A POST on the app's ASGI interface whose body arrives in two pieces, the second once the test hands it over."""

    def __init__(self) -> None:
        self.reading_on = threading.Event()
        self._handed_over: anyio.Event | None = None
        self.status: int | None = None
        self._goes = False

    async def serve(self, app, scope, first: bytes, rest: bytes) -> None:
        self._handed_over = anyio.Event()
        pieces = [first]

        async def receive():
            if pieces:
                return {"type": "http.request", "body": pieces.pop(), "more_body": True}
            self.reading_on.set()
            await self._handed_over.wait()
            if self._goes:
                return {"type": "http.disconnect"}
            return {"type": "http.request", "body": rest, "more_body": False}

        async def send(message):
            if message["type"] == "http.response.start":
                self.status = message["status"]

        await app(scope, receive, send)

    async def hand_over(self) -> None:
        self._handed_over.set()

    async def go_away(self) -> None:
        """The client closes its connection while the body still arrives."""
        self._goes = True
        self._handed_over.set()


@dataclass
class Dialed:
    """What a tool call answered: the HTTP status and, for a call that ran, the tool's own answer."""

    status: int
    outcome: dict | None
    is_error: bool | None
    response: object
    text: str | None = None


@dataclass
class DialedCall:
    """A HopIn instance whose issuer is a fake, with the means to seat people and to call its MCP endpoint as a raw wire
    probe: it sends the headers and `_meta` it is given and shows the gate's status codes, protocol errors, undeclared
    tools and frame order, which a typed client never sends or shows."""

    issuer: FakeIssuer
    stores: InThreadIdentity
    client: TestClient
    sockets: ExitStack
    audience: str
    scheduler: ManualScheduler
    participation: BuiltParticipationFeature
    voices: WatchedVoices
    unanswered: Counter[str]

    def member(self, *, role=AppRole.USER, subject=None, groups=None):
        """A person with a login. With `groups` the issuer holds those groups for them and their login holds a refresh
        token, so a read of their current groups succeeds."""
        config = installed_web_auth_config(self.client.app)
        name = f"member-{secrets.token_hex(4)}"
        account = self.stores.accounts.create_for_subject(
            f"subject-{name}" if subject is None else subject, name, role=role, kind=AccountKind.PERSON
        )
        refresh_token = None
        if groups is not None:
            grant_groups(self.issuer, account.id, groups)
            refresh_token = refresh_token_for(self.issuer, account.id)
        return account, signed_in_member(self.stores, config, account=account, refresh_token=refresh_token)

    def another_device(self, account):
        """A further login of the account, which its other logins do not share a session with."""
        return signed_in_member(self.stores, installed_web_auth_config(self.client.app), account=account)

    def seated(self, **member_options):
        """A person in a call of their own: their account for a token, their login and their seat."""
        account, member = self.member(**member_options)
        return account, member, self.seat(member)

    def seat(self, seeded, room_id=None):
        socket = self.sockets.enter_context(
            self.client.websocket_connect(WEBSOCKET_PATH, headers=handshake_headers(seeded))
        )
        seat = Seat(socket)
        seat.join(room_id)
        if room_id is None:
            seat.settle()
        return seat

    def token(
        self,
        account: StoredAccount,
        *,
        audience=None,
        authorized_party=TEST_REALM.mcp_client_id,
        scope=TEST_REALM.mcp_scope,
        groups=(str(TEST_REALM.login_group), str(TEST_REALM.mcp_group)),
        age_seconds=0,
    ):
        return agent_access_token(
            self.issuer,
            account.id,
            audience=self.audience if audience is None else audience,
            authorized_party=authorized_party,
            scope=scope,
            groups=groups,
            issued_at=int(time.time()) - age_seconds,
        )

    def agent_token(self, *, owner, subject="agent-subject", agent_name="Claude", preferred_username=None, groups=()):
        """The token of an agent's own account: client credentials shape, any client; a `preferred_username` is the
        account's username, which the realm sets equal to the subject, and `groups` are held beside the agents' own."""
        username = {} if preferred_username is None else {"preferred_username": preferred_username}
        return agent_access_token(
            self.issuer,
            subject,
            audience=self.audience,
            authorized_party="some-agent-client",
            scope=TEST_REALM.mcp_scope,
            groups=(str(TEST_REALM.agent_group), str(TEST_REALM.mcp_group), *groups),
            extra_claims={"agent_owner": owner, "agent_name": agent_name, **username},
        )

    def call(self, token, tool, arguments, *, meta=None, **headers):
        response = self.request(
            token, "tools/call", {"name": tool, "arguments": arguments}, routing_name=tool, meta=meta, **headers
        )
        return self._dialed(response)

    def request(self, token, method, params=None, *, routing_name=None, meta=None, **headers):
        """One 2026-07-28 request: the version and capabilities in `_meta` beside what else `meta` names, the routing
        headers beside it."""
        return self.mcp(
            "POST",
            token,
            extra_headers={**self._routing(method, routing_name), **headers},
            content=self._request_body(method, params, meta),
        )

    def listen(self, token, uris):
        """Open `subscriptions/listen` on the app's ASGI interface, wait for its acknowledgement and disconnect, as a
        client does that closes its stream. A TestClient returns only once the response is complete, which a stream
        never is."""
        with self.open_listen(token, uris):
            pass

    @contextmanager
    def open_listen(self, token, uris, *, tools=False) -> Iterator[OpenListen]:
        """A `subscriptions/listen` that stays open, acknowledged on entry, and disconnects on exit; with `tools` it
        also asks to be told when its tool list changes."""
        method = "subscriptions/listen"
        notifications = {"resourceSubscriptions": list(uris)} | ({"toolsListChanged": True} if tools else {})
        body = self._request_body(method, {"notifications": notifications})
        scope = self._posted_scope("/mcp", self._mcp_headers(token, self._routing(method, None)))
        stream = OpenListen()
        running = self.client.portal.start_task_soon(stream.serve, self.client.app, scope, body.encode())
        try:
            assert stream.wait_for(ACKNOWLEDGED, LISTEN_TIMEOUT_SECONDS)
            yield stream
        finally:
            self.client.portal.call(stream.disconnect)
            running.result(LISTEN_TIMEOUT_SECONDS)

    @contextmanager
    def held_post(self, path, headers, *, first: bytes, rest: bytes) -> Iterator[HeldPost]:
        """A POST of `first` and `rest` that stands with the app waiting for `rest`; leaving the block hands it over and
        returns once the app has answered."""
        post = HeldPost()
        running = self.client.portal.start_task_soon(
            post.serve, self.client.app, self._posted_scope(path, headers), first, rest
        )
        try:
            assert post.reading_on.wait(LISTEN_TIMEOUT_SECONDS), "the app never read on"
            yield post
        finally:
            self.client.portal.call(post.hand_over)
            running.result(LISTEN_TIMEOUT_SECONDS)

    def _posted_scope(self, path, headers):
        """The ASGI scope of a POST of the headers to the path, as the server would build it."""
        host = urlsplit(str(self.client.base_url))
        headers = {**headers, "host": host.netloc}
        return {
            "type": "http",
            "http_version": "1.1",
            "method": "POST",
            "path": path,
            "raw_path": path.encode(),
            "root_path": "",
            "scheme": host.scheme,
            "query_string": b"",
            "headers": [(name.lower().encode(), value.encode()) for name, value in headers.items()],
            "client": ("testclient", 50000),
            "server": ("testserver", 443),
            "state": self.client.app_state.copy(),
        }

    @staticmethod
    def _routing(method, routing_name):
        routing = {"mcp-method": method}
        if routing_name is not None:
            routing["mcp-name"] = routing_name
        return routing

    @staticmethod
    def _request_body(method, params, extra_meta=None):
        meta = {PROTOCOL_VERSION_META_KEY: PROTOCOL_VERSION, CLIENT_CAPABILITIES_META_KEY: {}, **(extra_meta or {})}
        return json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": {**(params or {}), "_meta": meta}})

    def standing(self, token):
        """The `MemberStanding` the agent reads at `member://standing`, as its places in a list."""
        response = self.request(token, "resources/read", {"uri": STANDING_URI}, routing_name=STANDING_URI)
        return json.loads(response.json()["result"]["contents"][0]["text"])["standings"]

    def listed(self, token):
        """The URIs `resources/list` answers the token's principal, in the order it answers them."""
        return [resource["uri"] for resource in self.request(token, "resources/list").json()["result"]["resources"]]

    def window(self, token, room_id):
        """The JSON-RPC answer to reading the chat window of the call: its `result` or its `error`."""
        uri = window_uri(room_id)
        return self.request(token, "resources/read", {"uri": uri}, routing_name=uri).json()

    def places_held_by(self, subject):
        """The places participation holds for the agent as it reads now; a call of the agent would first end a lease
        that has run out."""
        return self.client.portal.call(self.participation.feature.standings_of, Person(TEST_ISSUER, subject))

    def voice(self, member, path):
        """What a seat's browser gets fetching the voice at the path its frame names, on its session cookie."""
        return self.client.get(path, headers={"cookie": member.session.cookie_header})

    def shut_down(self):
        """Shut the call's features down as the app's lifespan does, while the sockets of the test are still open."""
        self.client.portal.call(self._signaling_handler().shut_down)

    def stop(self):
        """Close the sockets and run the app's lifespan shutdown, as the app's stop does."""
        self.sockets.close()
        self.client.__exit__(None, None, None)

    def end_room_after(self, room_id, before):
        """End the call's room for participation on the app's own loop in the same turn as `before`, which runs first:
        what `before` queues for a reader of the loop is already waiting when the end is set."""
        [participation_host] = [
            host for host in self._signaling_handler().features if host.feature is self.participation.feature
        ]

        def ending():
            before()
            participation_host.room_ended(room_id)

        self.client.portal.call(ending)

    def after_sounds_stored(self, stored, timeout_seconds=LISTEN_TIMEOUT_SECONDS):
        """Return once `stored` sounds were put in the voice store and the app has run until nothing is left to do: the
        sentence of the last sound is queued by then."""
        self.voices.wait_for(stored, timeout_seconds)
        self.run_until_blocked()

    def after_sounds_released(self, released, timeout_seconds=LISTEN_TIMEOUT_SECONDS):
        """Return once `released` sounds were dropped from the voice store and the app has run until nothing is left to
        do: the sentence of the last sound has ended and entered the windows by then."""
        self.voices.wait_for_released(released, timeout_seconds)
        self.run_until_blocked()

    def run_until_blocked(self):
        """Return once every task of the app waits for something from outside: the test, a timer, a thread or a
        socket."""
        self.client.portal.call(until_every_other_task_is_blocked)

    def unanswered_calls(self, tool):
        """How many calls of the tool the app has in hand and has not answered, once it has run until blocked."""
        self.run_until_blocked()
        return self.unanswered[tool]

    def _signaling_handler(self):
        """The app's signaling handler, which the call's socket route hands its sockets."""
        [route] = [route for route in _routes_of(self.client.app.router) if route.path == WEBSOCKET_PATH]
        return inspect.getclosurevars(route.endpoint).nonlocals["signaling_handler"]

    def pass_time(self, seconds):
        """Move the app's clock on its own loop, running the timers that fall due."""
        self.client.portal.call(self.scheduler.advance, seconds)

    def mcp(self, method, token, extra_headers=None, **options):
        # A header set to None is left off the request.
        return self.client.request(method, "/mcp", headers=self._mcp_headers(token, extra_headers), **options)

    @staticmethod
    def _mcp_headers(token, extra_headers=None):
        extra_headers = extra_headers or {}
        authorization = {} if token is None else {"authorization": f"Bearer {token}"}
        headers = {
            "content-type": "application/json",
            PROTOCOL_VERSION_HEADER: PROTOCOL_VERSION,
            "accept": "application/json, text/event-stream",
            **authorization,
            **extra_headers,
        }
        return {name: value for name, value in headers.items() if value is not None}

    @staticmethod
    def _dialed(response):
        if response.status_code != 200:
            return Dialed(response.status_code, None, None, response)
        result = response.json()["result"]
        text = next((block["text"] for block in result["content"] if block["type"] == "text"), None)
        try:
            outcome = None if text is None else json.loads(text)
        except json.JSONDecodeError:
            outcome = None  # a tool error that is plain text
        return Dialed(200, outcome, result["isError"], response, text)


class _CountsUnanswered:
    """Keeps, per name an MCP request routes by, how many of them the app has not yet answered to their end."""

    def __init__(self, app, unanswered: Counter[str]) -> None:
        self._app = app
        self._unanswered = unanswered

    async def __call__(self, scope, receive, send):
        name = Headers(scope=scope).get("mcp-name") if scope["type"] == "http" else None
        if name is None:
            await self._app(scope, receive, send)
            return
        self._unanswered[name] += 1

        async def answering(message):
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                self._unanswered[name] -= 1
            await send(message)

        await self._app(scope, receive, answering)


class _ParticipationBuilt:
    """The participation feature as the app builds it, keeping what it built."""

    def __init__(self, feature: ParticipationFeature) -> None:
        self._feature = feature
        self.built: BuiltParticipationFeature | None = None

    @property
    def sign_in_scopes(self):
        return self._feature.sign_in_scopes

    @property
    def frame_sources(self):
        return self._feature.frame_sources

    @property
    def body_size_rules(self):
        return self._feature.body_size_rules

    def __call__(self, **parts):
        self.built = self._feature(**parts)
        return self.built


def _routes_of(router):
    """The routes a router serves, those of the routers it includes among them."""
    for route in router.routes:
        included = getattr(route, "original_router", None)
        if included is None:
            yield route
        else:
            yield from _routes_of(included)


def _no_figure_source(url, timeout_seconds):
    raise AssertionError("this call has no figure source")


def window_uri(room_id):
    return place_window_uri(PlaceRef(kind=CALL_KIND, id=room_id))


def join_arguments(seat, name="Claude"):
    return {"room": seat.room_id, "name": name}


def accept_arguments(standing):
    """The shared arguments of accepting the invitation a read standing carries."""
    invitation = standing["invitation"]
    return {"place": standing["place"], "invitation": invitation["id"], "epoch": invitation["epoch"]}


def decline_arguments(standing):
    """The shared arguments of declining, as busy, the invitation a read standing carries."""
    return accept_arguments(standing) | {"reason": "busy"}


def admin_groups():
    return (str(TEST_REALM.login_group), str(TEST_REALM.admin_group), str(TEST_REALM.mcp_group))


@contextmanager
def serving_dialed_call(
    sign_in: SignInSettings,
    issuer: FakeIssuer,
    *,
    more_call_features=(),
    figure_sources=(),
    figure_transport=None,
    hearing=None,
    speaking=None,
    video=None,
    turn_transport=None,
    monotonic_clock=time.monotonic,
    shared_stores=None,
    participation_stores=None,
    realm=TEST_REALM,
) -> Iterator[DialedCall]:
    """HopIn serving participation; `figure_transport` is the figures' source, and a figure fetch without one fails the
    test. `hearing` is the speech service agents hear through and `speaking` the one they speak through, none with
    the setting off; `video` is the video service agents open sessions on and `turn_transport` the TURN provider's
    port, which the sign-in settings must switch on for it to be asked.
    `shared_stores` are the processes' shared stores, a Redis of the test's own in memory unless a test names the real
    ones; `participation_stores` are the ones participation reads its places and listeners through, `shared_stores`
    unless a test breaks the one and keeps the other. `realm` is the realm the app is created with, one with the people
    client when the test calls the people routes."""
    stores = single_process_stores()
    stores.sessions = WatchedSessions(stores.sessions)
    scheduler = ManualScheduler()
    voices = WatchedVoices()
    shared_stores = shared_stores or in_thread_stores()
    participation_stores = participation_stores or shared_stores
    participation = _ParticipationBuilt(
        ParticipationFeature(
            sign_in.settings.public_origin,
            figure_sources,
            figure_transport or _no_figure_source,
            hearing=hearing,
            speaking=speaking,
            video=video,
            voices=voices,
            redis=participation_stores.async_redis,
            realm=TEST_REALM,
        )
    )
    app = create_app(
        sign_in.settings,
        realm,
        page_build=fixture_page_build(),
        shared_stores=shared_stores,
        issuer_calls=issuer_calls(issuer, monotonic_clock=monotonic_clock),
        identity=stores,
        scheduler=scheduler,
        call_features=(*more_call_features, participation),
        **({} if turn_transport is None else {"turn_transport": turn_transport}),
    )
    unanswered: Counter[str] = Counter()
    app.add_middleware(_CountsUnanswered, unanswered=unanswered)
    with TestClient(app, base_url=TEST_PUBLIC_ORIGIN, follow_redirects=False) as client, ExitStack() as sockets:
        audience = client.get(METADATA_PATH).json()["resource"]
        yield DialedCall(issuer, stores, client, sockets, audience, scheduler, participation.built, voices, unanswered)
