"""What the seats report of a hold on their player: that its sound stopped, and for a sound held at a place or ended
before the hold, how far the player stood in the sentence. Kept in memory by the hold's id until the hold ends. A seat
is trusted for nothing beyond its session, so a report is checked as input, its played time is bounded above by the
server's own clock for the sentence, and the seats' reports place a stopping hold: the smallest played time of the
seats that played the sentence is how far every seat heard it, so a member can make the agent's record of its sentence
shorter, never longer. A seat that reports nothing is waited for only as long as the report bound."""

import math
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING

from hopin.errors import InvalidMessageError
from hopin.participation.sentence_sound import milliseconds
from hopin.participation.stopping import EmptyAudience
from hopin.participation.vocabulary import HoldOutcome

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping

    from hopin.participation.participants import DialedAgent
    from hopin.participation.places import Places
    from hopin.participation.speaking import AgentHold
    from hopin.signaling.frames import ForeignFrame, PeerId
    from hopin.signaling.transition import RoomView, Transition


def _finite_non_negative_seconds(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        seconds = float(value)
    except OverflowError:
        return None
    return seconds if math.isfinite(seconds) and seconds >= 0 else None


@dataclass(frozen=True)
class _Report:
    """A seat's report for one hold: the sound it held at or that ended before the hold, the voice and the seconds the
    player had played of it, none for a seat that played none of the hold's sentence."""

    agent_id: str
    hold_id: str
    held_at: tuple[str, float] | None


def _report_in(data: Mapping[str, object]) -> _Report:
    """The report a frame carries; an invalid message when it breaks the grammar: the agent's id, the hold's id, one of
    the outcomes of the hold, and for a sound that was held or ended before it its voice's id and the finite played
    seconds."""
    agent_id, hold_id, voice_id = data.get("agent_id"), data.get("hold_id"), data.get("voice_id")
    outcome = next((outcome for outcome in HoldOutcome if outcome == data.get("outcome")), None)
    played = _finite_non_negative_seconds(data.get("played_seconds"))
    if not isinstance(agent_id, str) or not isinstance(hold_id, str) or outcome is None:
        raise InvalidMessageError("A hold report needs the agent's id, the hold's id and the outcome of the hold")
    if outcome is HoldOutcome.OVERTAKEN:
        return _Report(agent_id, hold_id, None)
    if not isinstance(voice_id, str) or played is None:
        raise InvalidMessageError("A played sound's report needs the voice's id and the finite played seconds")
    return _Report(agent_id, hold_id, (voice_id, played))


@dataclass
class _Reports:
    """What is known of one hold: the seats it was told to, the seats that reported for it, the played seconds those
    that played the hold's sentence reported, by the seat's peer id, how many were cut down to the server's clock, and
    whether a seat reported a sound of another voice, which leaves how far it heard unknown."""

    told: frozenset[PeerId] = frozenset()
    seats: set[PeerId] = field(default_factory=set)
    played: dict[PeerId, float] = field(default_factory=dict)
    cut: int = 0
    other_voice: bool = False

    def heard(self) -> float | EmptyAudience | None:
        """How far every seat heard the sentence: the smallest seconds a seat reported, that no seat played any of it
        when every seat reported so, none when a seat reported a sound of another voice."""
        if self.other_voice:
            return None
        return min(self.played.values()) if self.played else EmptyAudience.EMPTY


class HoldReports:
    """The reports of the seats for the holds that stop or stand, by the agent's id and the hold's id, which is only
    its window's own. `current_hold` names the hold of an agent, and `stopped` places a stopping hold, with how far
    every seat heard its sentence, once every seat it was told to that is still in the room reported."""

    def __init__(
        self,
        places: Places,
        current_hold: Callable[[DialedAgent], AgentHold | None],
        stopped: Callable[[DialedAgent, str, float | EmptyAudience | None], None],
    ) -> None:
        self._places = places
        self._current_hold = current_hold
        self._stopped = stopped
        self._reports: dict[tuple[str, str], _Reports] = {}

    def told(self, agent_id: str, hold_id: str, seats: Collection[PeerId]) -> None:
        """The agent's hold was told to these seats, which each report once for it."""
        self._reports.setdefault((agent_id, hold_id), _Reports()).told = frozenset(seats)

    def reported(self, peer_id: PeerId, frame: ForeignFrame, view: RoomView, transition: Transition) -> None:
        """Keep, once the transition has committed, what the seat reports of the hold on its player; a report that
        breaks the grammar is an invalid message.
        A report is dropped without an answer when the agent is not joined in the seat's room, no hold of it stops or
        stands under that id, or the seat already reported for the hold. Any report counts as that the seat stopped,
        whatever its voice; the played time of a sound that was held or ended before the hold counts only for the voice
        the hold keeps, and more than the server's clock says the sentence played is cut down to it. Once every seat
        told and still in the room has reported, a stopping hold is placed."""
        report = _report_in(frame.data)
        room_id = view.room_of(peer_id)
        agent = next((place for place in self._places.joined() if place.agent_id == report.agent_id), None)
        if agent is None or agent.room_id != room_id:
            return
        hold = self._current_hold(agent)
        if hold is None or hold.hold_id != report.hold_id:
            return
        reports = self._reports.get((agent.agent_id, hold.hold_id))
        if reports is not None and peer_id in reports.seats:
            return
        transition.after_commit(partial(self._keep, peer_id, view.members, agent, hold, report))

    def _keep(
        self, peer_id: PeerId, members: tuple[PeerId, ...], agent: DialedAgent, hold: AgentHold, report: _Report
    ) -> None:
        reports = self._reports.setdefault((agent.agent_id, hold.hold_id), _Reports())
        reports.seats.add(peer_id)
        if report.held_at is not None and report.held_at[0] == hold.voice_id:
            played = report.held_at[1]
            reports.played[peer_id] = min(played, hold.played_seconds)
            reports.cut += played > hold.played_seconds
        elif report.held_at is not None:
            reports.other_voice = True
        if all(seat in reports.seats for seat in reports.told if seat in members):
            self._stopped(agent, hold.hold_id, reports.heard())

    def counts(self, agent_id: str, hold_id: str) -> dict[str, int]:
        """The fields a hold's line carries of its reports: how many seats reported, the smallest played time in
        milliseconds when any held the hold's sentence, and how many played times were cut."""
        reports = self._reports.get((agent_id, hold_id), _Reports())
        fields = {"seat_report_count": len(reports.seats), "seat_report_cut_count": reports.cut}
        if reports.played:
            fields["seat_played_min_ms"] = milliseconds(min(reports.played.values()))
        return fields

    def clear(self, agent_id: str, hold_id: str) -> None:
        """Forget the reports of a hold that ended."""
        self._reports.pop((agent_id, hold_id), None)
