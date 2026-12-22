"""The switches of a joined agent: whether the agent hears a seat, which every seat sets for itself, and whether it sees
its sponsor, which only the sponsor sets. A seat presses its own and is answered with the server's record of it."""

from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

from agents.member import Sense

from hopin.errors import InvalidMessageError
from hopin.participation.frames import AgentHearingFrame, AgentRefusedFrame, AgentSeeingFrame
from hopin.participation.vocabulary import AgentRefusal, LookRefusal, ParticipationSignal, control_refusal_of

if TYPE_CHECKING:
    from hopin.participation.ear_marks import EarMarks
    from hopin.participation.hearing import Hearing
    from hopin.participation.participants import DialedAgent
    from hopin.participation.places import Places
    from hopin.participation.seeing import Seeing
    from hopin.participation.speech_in_windows import SpeechInWindows
    from hopin.signaling.frames import ForeignFrame, PeerId
    from hopin.signaling.transition import RoomView, Transition


@dataclass(frozen=True)
class SwitchAsked:
    """A seat's press of a switch of an agent: which sense, the agent it names and whether it turns it on."""

    sense: Sense
    agent_id: str
    on: bool


def switch_in(frame: ForeignFrame) -> SwitchAsked:
    """The press the frame carries."""
    agent_id = frame.data.get("agent_id")
    on = frame.data.get("on")
    if not isinstance(agent_id, str) or not isinstance(on, bool):
        raise InvalidMessageError("A switch needs the agent's id and on or off")
    sense = Sense.HEARING if frame.signal_type == ParticipationSignal.AGENT_HEARING else Sense.SEEING
    return SwitchAsked(sense, agent_id, on)


class Switches:
    """Applies the seats' switch frames, each in the transition of the sender's room."""

    def __init__(
        self, places: Places, hearing: Hearing, speech: SpeechInWindows, seeing: Seeing, ear_marks: EarMarks
    ) -> None:
        self._places = places
        self._hearing = hearing
        self._speech = speech
        self._seeing = seeing
        self._ear_marks = ear_marks

    def on_frame(self, peer_id: PeerId, asked: SwitchAsked, view: RoomView, transition: Transition) -> None:
        """Apply a switch frame to the agent it names: a hearing frame sets the sending seat's own switch, and a seeing
        frame the sponsor's, any other seat being refused; an agent that is not joined in the seat's room is refused.
        The switch and what it ends follow the transition's commit, and the seat is answered with the record the
        switch left."""
        on = asked.on
        joined = self._places.joined_in(view.room_id)
        agent = next((agent for agent in joined if agent.agent_id == asked.agent_id), None)
        if agent is None:
            transition.send(peer_id, AgentRefusedFrame(control_refusal_of(AgentRefusal.GONE)).to_json())
        elif asked.sense is Sense.HEARING:
            if on:
                self._ear_marks.hearer_gained(view, transition, peer_id)
            transition.after_commit(
                partial(self._hearing.switch, agent, peer_id, on=on),
                partial(self._speech.hearing_switched, agent, peer_id, on=on),
            )
            transition.follow(partial(self._tell_after_a_press, agent, peer_id))
        elif agent.sponsor != peer_id:
            transition.send(peer_id, AgentRefusedFrame(control_refusal_of(AgentRefusal.NOT_SPONSOR)).to_json())
        else:
            transition.after_commit(partial(self._hearing.switch_seeing, agent, on=on))
            if not on:
                transition.after_commit(partial(self._seeing.ended, agent, LookRefusal.NOT_ALLOWED))
            transition.follow(partial(self._tell_seeing_after, agent))

    def tell_joined_agent(self, agent: DialedAgent, view: RoomView, transition: Transition) -> None:
        """Tell each seat of the room, parked ones included, its own record of the agent that has just joined, the
        sponsor also its seeing switch, and every seat the ear marks they leave."""
        for seat in view.members:
            self.tell_hearing(agent, seat, transition)
        self.tell_seeing(agent, transition)
        self._ear_marks.tell(view, transition, view.members)

    def tell_hearing(self, agent: DialedAgent, seat: PeerId, transition: Transition) -> None:
        """Tell the seat the server's record of its hearing switch for the agent: only while the call lets agents
        hear."""
        hearing = self._hearing.switch_of(agent, seat)
        if hearing is not None:
            transition.send(seat, AgentHearingFrame(agent.agent_id, on=hearing).to_json())

    def tell_seeing(self, agent: DialedAgent, transition: Transition) -> None:
        """Tell the agent's sponsor the server's record of its seeing switch for the agent."""
        transition.send(agent.sponsor, AgentSeeingFrame(agent.agent_id, on=self._hearing.sees(agent)).to_json())

    def _tell_after_a_press(self, agent: DialedAgent, seat: PeerId, view: RoomView, transition: Transition) -> None:
        self.tell_hearing(agent, seat, transition)
        self._ear_marks.tell(view, transition, view.members)

    def _tell_seeing_after(self, agent: DialedAgent, _view: RoomView, transition: Transition) -> None:
        self.tell_seeing(agent, transition)
