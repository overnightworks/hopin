"""The owner in a call with an agent of an account of its own, as the feature tests and the stage's tests arrange it."""

import json

from agents.member import ACCEPT_INVITATION_TOOL, STANDING_URI

from hopin.participation.memberships import AGENT_ADDERS_GROUP
from hopin.participation.vocabulary import ParticipationSignal
from tests.support.dialed_call import LISTEN_TIMEOUT_SECONDS, RESOURCE_UPDATED, accept_arguments

OWNER_SUBJECT = "subject-owner"
STANDING_NOT_CHANGED = "the agent's standing did not change after the add"


class Scene:
    """The owner in a call, a member of the adders group in it, and the owner's agent that has called and listened on
    its standing once."""

    agent_name = "Mozart"
    second_agent_name = "Leonardo"
    agent_username = "agent-subject-username"
    agent_subject = "agent-subject"
    owner_subject = OWNER_SUBJECT

    def __init__(self, call, *, member_groups=(AGENT_ADDERS_GROUP,)):
        self.call = call
        self.owner_account, self.owner_login = call.member(subject=OWNER_SUBJECT, groups=(AGENT_ADDERS_GROUP,))
        self.owner = call.seat(self.owner_login)
        self.member_account, self.member_login = call.member(groups=member_groups)
        self.member = call.seat(self.member_login, self.owner.room_id)
        self.token = call.agent_token(
            owner=OWNER_SUBJECT,
            subject=self.agent_subject,
            agent_name=self.agent_name,
            preferred_username=self.agent_username,
        )
        call.standing(self.token)  # the first call registers the agent
        call.listen(self.token, [STANDING_URI])  # its listen on the standing is what offers it

    def offered(self):
        """The offers of the next `agent_offers` frame that lists any; the frames that show the control with none pass
        over."""
        while not (offers := self.member.frame_of_type(ParticipationSignal.AGENT_OFFERS.value)["offers"]):
            pass
        return offers

    def key_of_offer(self):
        [offer] = self.offered()
        return offer["agent_key"]

    def key_of_offer_named(self, name):
        """The key of the offer of that name in the next frame that lists it."""
        while True:
            for offer in self.offered():
                if offer["name"] == name:
                    return offer["agent_key"]

    def keys_of_offers_named(self, *names):
        """The keys of the offers of those names, read from the one next frame that lists them all: an offers frame
        is sent once, so a later read of another name would wait for a frame that never comes."""
        while True:
            keys = {offer["name"]: offer["agent_key"] for offer in self.offered()}
            if all(name in keys for name in names):
                return [keys[name] for name in names]

    def add(self, key):
        self.member.send({"type": ParticipationSignal.AGENT_ADD.value, "agent_key": key})

    def invite(self):
        """The member adds the agent, and the invitation stands as invited once the agent's standing has changed and
        the offers show it as pending."""
        self.add_awaiting_invitation(self.key_of_offer())

    def add_awaiting_invitation(self, key, *, name=None, token=None, timeout_seconds=LISTEN_TIMEOUT_SECONDS):
        """The member adds the agent of the key (the one of that name and token, when given) and returns once the
        invitation stands in the agent's standing and the member is told it is pending. The standing's own change is
        awaited, as an offers frame the member was sent before the add was decided shows no invitation."""
        with self.call.open_listen(token or self.token, [STANDING_URI]) as standing_changed:
            self.add(key)
            assert standing_changed.wait_for(RESOURCE_UPDATED, timeout_seconds), STANDING_NOT_CHANGED
        self.until_pending(name)

    def until_pending(self, name=None):
        """The member has been told the offer of the agent (the one of that name, when given) is pending."""
        self.member.until_offer_pending(name)

    def standings(self):
        return self.call.standing(self.token)

    def owner_parks(self, seat_changes):
        """The owner's seat drops and is parked once the call has told the change."""
        seat_changes.clear()
        self.owner.drop()
        assert seat_changes.wait(timeout=10)

    def window(self, token=None):
        """The agent's chat window in the owner's call, as the agent reads it; another agent's with its `token`."""
        answer = self.call.window(self.token if token is None else token, self.owner.room_id)
        return json.loads(answer["result"]["contents"][0]["text"])

    def entries(self):
        """The lines of the agent's chat window in the owner's call."""
        return self.window()["entries"]

    def accept(self, standing, **more):
        """The agent accepts the invitation; `more` is what else its accept names, such as its voice."""
        return self.call.call(self.token, ACCEPT_INVITATION_TOOL, accept_arguments(standing) | more)

    def agent_joins(self, **more):
        """The owner adds the agent from its own seat and the agent accepts, with `more` named in its accept; the agent
        holds a joined place in the owner's call, and the answer is the id the seats are told."""
        self.owner.adds_the_offered_agent()
        return self.agent_accepts(**more)

    def agent_accepts(self, **more):
        """The agent accepts the invitation it stands under, with `more` named in its accept, and the owner is told it
        has joined; the answer is the id the seats are told."""
        self.accept(self.standings()[0], **more)
        return self.owner.frame_of_type(ParticipationSignal.AGENT_JOINED.value)["agent_id"]

    def offer_second_agent(self):
        """A second agent of an account of its own, Leonardo, stands and listens, so it is offered to the owner;
        `second_token` is its token."""
        self.second_token = self.call.agent_token(
            owner=self.owner_subject, subject="agent-two", agent_name=self.second_agent_name
        )
        self.call.standing(self.second_token)
        self.call.listen(self.second_token, [STANDING_URI])

    def add_second_agent(self, **more):
        """The owner also adds the second agent from its own seat and it accepts with `more`; `second_token` is the
        second agent's and `second_agent_id` the id the seats are told."""
        self.offer_second_agent()
        self.owner.adds_the_offered_agent(self.second_agent_name)
        [standing] = self.call.standing(self.second_token)
        self.call.call(self.second_token, ACCEPT_INVITATION_TOOL, accept_arguments(standing) | more)
        self.second_agent_id = self.owner.frame_of_type(ParticipationSignal.AGENT_JOINED.value)["agent_id"]
        return self
