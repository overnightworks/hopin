"""The switches of a joined agent's sponsor: whether the agent hears them and whether it sees them. Only the sponsor
presses one, and is answered with the server's record of it."""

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
    """Applies the sponsor's switch frames, each in the transition of the sponsor's room."""

    def __init__(
        self, places: Places, hearing: Hearing, speech: SpeechInWindows, seeing: Seeing, ear_marks: EarMarks
    ) -> None:
        self._places = places
        self._hearing = hearing
        self._speech = speech
        self._seeing = seeing
        self._ear_marks = ear_marks

    def on_frame(self, peer_id: PeerId, asked: SwitchAsked, view: RoomView, transition: Transition) -> None:
        """Apply a switch frame to the agent it names and answer the sponsor with the record; a seat other than the
        agent's sponsor is refused, and so is an agent that is not joined in the seat's room. The switch and what it
        ends follow the transition's commit, and the sponsor is answered with the record the switch left."""
        on = asked.on
        room_id = view.room_of(peer_id)
        agent = next((agent for agent in self._places.joined_in(room_id) if agent.agent_id == asked.agent_id), None)
        if agent is None:
            transition.send(peer_id, AgentRefusedFrame(control_refusal_of(AgentRefusal.GONE)).to_json())
        elif agent.sponsor != peer_id:
            transition.send(peer_id, AgentRefusedFrame(control_refusal_of(AgentRefusal.NOT_SPONSOR)).to_json())
        elif asked.sense is Sense.HEARING:
            transition.after_commit(
                partial(self._hearing.switch, agent, on=on),
                partial(self._ear_marks.forget_unheard, agent.room_id),
                partial(self._speech.hearing_switched, agent, on=on),
            )
            transition.follow(partial(self.tell_with_ear_marks, agent))
        else:
            transition.after_commit(partial(self._hearing.switch_seeing, agent, on=on))
            if not on:
                transition.after_commit(partial(self._seeing.ended, agent, LookRefusal.NOT_ALLOWED))
            transition.follow(partial(self._tell_after, agent))

    def tell_with_ear_marks(self, agent: DialedAgent, view: RoomView, transition: Transition) -> None:
        """Tell the agent's sponsor its switches and every seat of the room the ear marks they leave, for an agent that
        has just joined or whose hearing switch has just changed."""
        self.tell(agent, transition)
        self._ear_marks.tell(view, transition, view.members)

    def _tell_after(self, agent: DialedAgent, _view: RoomView, transition: Transition) -> None:
        self.tell(agent, transition)

    def tell(self, agent: DialedAgent, transition: Transition) -> None:
        """Tell the agent's sponsor, who sits in the room, the server's record of the agent's switches: the hearing
        one only while the call lets agents hear."""
        hearing = self._hearing.switch_of(agent)
        if hearing is not None:
            transition.send(agent.sponsor, AgentHearingFrame(agent.agent_id, on=hearing).to_json())
        transition.send(agent.sponsor, AgentSeeingFrame(agent.agent_id, on=self._hearing.sees(agent)).to_json())
