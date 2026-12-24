from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, TypeGuard

import structlog

from hopin.errors import InvalidMessageError
from hopin.rooms.reference import room_reference
from hopin.signaling.features import TransitionFeature
from hopin.signaling.replay import Supersedes
from hopin.signaling.transition import Section, failure_fields
from hopin.stage.frames import (
    AgentKey,
    AppEntry,
    AppsFrame,
    AttachedTableFrame,
    EmptyTableFrame,
    KeysFrame,
    RefusedFrame,
    SeatKey,
    StateFrame,
)
from hopin.stage.person_key import person_key
from hopin.stage.settings import (
    LinkedContext,
    StageApp,
    StageSettings,
    check_origins_differ,
    linked_context,
    named_context,
)
from hopin.stage.stage import Attachment, OpenCalls, RoomState
from hopin.stage.start_link import create_start_link_router
from hopin.stage.vocabulary import AGE_MAX_MS, FEATURE_NAME, SIGNAL_TYPES, STATE_MAX_BYTES, StageRefusal, StageSignal
from hopin.utf8 import utf8_length
from hopin.web.routes import always_alive

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from fastapi import APIRouter
    from starlette.requests import HTTPConnection
    from webauth.config import WebAuthConfig
    from webauth.middleware import ProtectedResource
    from webauth.oidc import OidcRelyingParty
    from webauth.page_shell import PageShell
    from webauth.policies import BodySizeRule
    from webauth.ports import SessionTransaction

    from hopin.signaling.frames import ForeignFrame, PeerId
    from hopin.signaling.scheduler import Deadlines, Scheduler
    from hopin.signaling.transition import RoomView, Transition
    from hopin.web.ice_servers import TurnRelay

logger: structlog.stdlib.BoundLogger = structlog.get_logger()


STAGE = Section[RoomState](FEATURE_NAME)
# The newest state is the only one a seat's replay log keeps.
NEWEST_STATE = Supersedes(frozenset({StageSignal.STAGE_STATE}))


class StageTransitions(TransitionFeature):
    """The table each call shows on its stage: any seat attaches one of a registered app's while none is shown, its
    opener or the host removes it, and nobody else does. Every seat is sent the registered apps and the room's whole
    state. The first call to attach a table is the open call that shows it, which the start link sends a member to.
    While a table is attached, every seat is sent the person key of each seat in the room for it and of each joined
    agent that has an account of its own, again on each join and leave and whenever an agent takes a place or frees
    one. Only the opener's `stage_state` is relayed to the other seats: nothing of the state is logged, each
    recipient's replay log keeps the newest, and the detach or the opener's leaving drops it. `stage.attached` and
    `stage.detached` carry the room reference and the attachment number; a table id, link or
    key is never logged."""

    def __init__(self, apps: Sequence[StageApp], issuer: str) -> None:
        self._apps = tuple(apps)
        self._issuer = issuer
        self._open_calls = OpenCalls()
        self._handlers = {
            StageSignal.STAGE_ATTACH.value: self._on_attach,
            StageSignal.STAGE_DETACH.value: self._on_detach,
            StageSignal.STAGE_STATE.value: self._on_state,
        }

    @property
    def name(self) -> str:
        return FEATURE_NAME

    @property
    def browser_modules(self) -> tuple[str, ...]:
        return (FEATURE_NAME,)

    @property
    def signal_types(self) -> Mapping[str, str]:
        return SIGNAL_TYPES

    def room_showing(self, app: str, context: str) -> str | None:
        """The open call that shows the table of that app and key, as this process knows it."""
        return self._open_calls.showing(app, context)

    def room_ended(self, room_id: str) -> None:
        self._open_calls.ended(room_id)

    def on_frame(self, view: RoomView, peer_id: PeerId, frame: ForeignFrame, transition: Transition) -> bool:
        handle = self._handlers.get(frame.signal_type)
        if handle is None:
            return False
        handle(view, peer_id, frame, transition)
        return True

    def seat_joined(self, view: RoomView, peer_id: PeerId, transition: Transition) -> None:
        """Tell a seat that just joined which apps it may show and what its room shows, also when that is nothing."""
        transition.send(peer_id, AppsFrame([AppEntry(app.name, app.title) for app in self._apps]).to_json())
        transition.send(peer_id, _table_frame(_state_of(view)).to_json())
        self._tell_keys(view, _state_of(view), transition)

    def seat_left(self, view: RoomView, peer_id: PeerId, transition: Transition) -> None:
        """Tell the room's seats the person keys of the seats left while a table is attached; when the seat that
        brought the table left, no seat's log keeps its state."""
        state = _state_of(view)
        held = state.attachment
        gone_with_state = NEWEST_STATE if held is not None and held.opener == peer_id else None
        self._tell_keys(view, state, transition, gone_with_state)

    def agent_places_changed(self, view: RoomView, transition: Transition) -> None:
        """An agent took a place or freed one: tell every seat the keys of the room's people and agents again."""
        self._tell_keys(view, _state_of(view), transition)

    def _on_attach(self, view: RoomView, peer_id: PeerId, frame: ForeignFrame, transition: Transition) -> None:
        requested = self._requested_table(frame)
        if requested is None:
            transition.send(peer_id, RefusedFrame(StageRefusal.BAD_LINK).to_json())
            return
        attached = _state_of(view).attached(
            app=requested.app.name, table=requested.context, source=requested.source, opener=peer_id
        )
        if attached is None:
            transition.send(peer_id, RefusedFrame(StageRefusal.BUSY).to_json())
            return
        transition.put(STAGE, attached)
        transition.after_commit(
            partial(logger.info, "stage.attached", room_ref=room_reference(view.room_id), attachment=attached.revision),
            partial(self._open_calls.attached, requested.app.name, requested.context, view.room_id),
        )
        _tell_room(view, attached, transition)
        self._tell_keys(view, attached, transition)

    def _tell_keys(
        self, view: RoomView, state: RoomState, transition: Transition, supersedes: Supersedes | None = None
    ) -> None:
        """Send every seat the keys of the room's seats and agents while a table is attached."""
        held = state.attachment
        if held is None:
            return
        keys = self._keys_frame(view, held).to_json()
        for member in view.members:
            transition.send(member, keys, supersedes)

    def _keys_frame(self, view: RoomView, held: Attachment) -> KeysFrame:
        seats = [
            SeatKey(member, person_key(held.app, self._issuer, view.accounts[member], held.table))
            for member in view.members
        ]
        agents = [
            AgentKey(agent_id, person_key(held.app, self._issuer, account, held.table))
            for agent_id, account in view.agent_accounts.items()
        ]
        return KeysFrame(held.number, seats, agents)

    def _requested_table(self, frame: ForeignFrame) -> LinkedContext | None:
        """The table an attach names, by a pasted link or by an app and a key, or nothing when it names none of a
        registered app's."""
        link = frame.data.get("link")
        if isinstance(link, str):
            return linked_context(self._apps, link)
        app = frame.data.get("app")
        context = frame.data.get("context")
        if isinstance(app, str) and isinstance(context, str):
            return named_context(self._apps, app, context)
        raise InvalidMessageError("An attach needs the table's link, or its app and key")

    def _on_detach(self, view: RoomView, peer_id: PeerId, frame: ForeignFrame, transition: Transition) -> None:
        attachment = frame.data.get("attachment")
        if not _is_integer(attachment):
            raise InvalidMessageError("A detach needs the attachment's number")
        state = _state_of(view)
        held = state.attachment
        if held is None or held.number != attachment:
            return
        if held.opener != peer_id and not view.is_host(peer_id):
            transition.send(peer_id, RefusedFrame(StageRefusal.NOT_OPENER_OR_HOST).to_json())
            return
        detached = state.detached()
        transition.put(STAGE, detached)
        transition.after_commit(
            partial(logger.info, "stage.detached", room_ref=room_reference(view.room_id), attachment=attachment),
            partial(self._open_calls.detached, held.app, held.table, view.room_id),
        )
        _tell_room(view, detached, transition, NEWEST_STATE)

    def _on_state(self, view: RoomView, peer_id: PeerId, frame: ForeignFrame, transition: Transition) -> None:
        """Relay the state of the seat that brought the table, unread, to every other seat; nothing is stored or
        logged of it beyond each seat's newest."""
        attachment = frame.data.get("attachment")
        state = frame.data.get("state")
        age_ms = frame.data.get("age_ms")
        if not (_is_integer(attachment) and isinstance(state, str) and _is_age(age_ms)):
            raise InvalidMessageError("A state needs the attachment's number, a text and an age in milliseconds")
        held = _state_of(view).attachment
        if held is None or held.number != attachment or held.opener != peer_id:
            return
        size = utf8_length(state)
        if size is None or size > STATE_MAX_BYTES:
            return
        # A follower's broken write must not fail the opener's frame, which a state every tenth of a second would make
        # likely; the log carries the error's type alone.
        transition.log_broken_writes_with(lambda error: logger.error("stage_state.failed", **failure_fields(error)))
        relayed = StateFrame(attachment, state, age_ms).to_json()
        for member in view.members:
            if member != peer_id:
                transition.send(member, relayed, NEWEST_STATE)


def _is_integer(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_age(value: object) -> TypeGuard[int]:
    return _is_integer(value) and 0 <= value <= AGE_MAX_MS


def _state_of(view: RoomView) -> RoomState:
    return view.section(STAGE) or RoomState()


def _table_frame(state: RoomState) -> AttachedTableFrame | EmptyTableFrame:
    held = state.attachment
    if held is None:
        return EmptyTableFrame(state.revision, None, None, None, None, None)
    return AttachedTableFrame(state.revision, held.number, held.app, held.table, held.source, held.opener)


def _tell_room(view: RoomView, state: RoomState, transition: Transition, supersedes: Supersedes | None = None) -> None:
    for member in view.members:
        transition.send(member, _table_frame(state).to_json(), supersedes)


@dataclass(frozen=True)
class BuiltStageFeature:
    """What the stage adds to the app: its call feature and the route of its start link, and no bearer resource."""

    feature: TransitionFeature
    router: APIRouter
    bearer_resource: ProtectedResource | None = None
    alive: Callable[[], bool] = always_alive


@dataclass(frozen=True)
class StageFeature:
    """The stage, built inside `create_app`: the call may frame the tables of the registered apps."""

    apps: tuple[StageApp, ...]

    @property
    def sign_in_scopes(self) -> tuple[str, ...]:
        """None: each frame signs in at its app itself."""
        return ()

    @property
    def frame_sources(self) -> tuple[str, ...]:
        """The origin of every registered app, which are the origins the page may frame."""
        return tuple(app.origin for app in self.apps)

    @property
    def body_size_rules(self) -> tuple[BodySizeRule, ...]:
        """None: the stage takes no body above the default."""
        return ()

    def __call__(
        self,
        *,
        relying_party: OidcRelyingParty,
        session_transaction: SessionTransaction,
        auth_config: WebAuthConfig,
        scheduler: Scheduler,
        deadlines: Deadlines,
        request_language: Callable[[HTTPConnection], str],
        page_shell: PageShell,
        turn_relay: TurnRelay | None,
    ) -> BuiltStageFeature:
        del session_transaction, auth_config, scheduler, deadlines, request_language, turn_relay
        transitions = StageTransitions(self.apps, relying_party.issuer)
        router = create_start_link_router(self.apps, transitions.room_showing, page_shell)
        return BuiltStageFeature(transitions, router)


def configured_stage_feature(public_origin: str) -> tuple[StageFeature, ...]:
    """The stage as the environment configures it: one feature for a registry with apps, none for an empty one."""
    apps = StageSettings().apps
    check_origins_differ(apps, public_origin)
    return (StageFeature(apps),) if apps else ()
