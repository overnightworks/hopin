"""Participation: who besides the seats' own people is in a call. Agents a person dials in are its first kind; `main`
switches it in, and it names no agent runtime and has no AI in it.

An agent is dialed in by a seat, whichever seat sponsors it (`feature.py`: presence, bounds, the frames), and takes a
place of the call that `rooms` counts with its people, of both kinds. A place (`places.py`) is an open invitation, bound
to the owner's exact seat with an epoch, or a joined tile that holds the agent's chat window (`chat_window.py`: plain
Python that names no agent runtime; `hopin.agent.mcp` maps and serves it). A seat's park, resume or departure signals
the agents it sponsors through the call core's `seat_changed`.

An agent with an account of its own is live while it calls, on a lease of the connector's `LEASE_SECONDS` that each
admitted call renews; the lease's expiry, or a change of owner, ends its places and signals its standing
(`live_agents.py`).

Who may add and send away an agent with an account of its own is its owner, without any group, and a holder of that
owner's callers group (the calling standard's CALLING-19, which `agents.calling` decides): each is offered the live
agent in More while the owner's one seat is in the call, and the call's host and each holder of some owner's callers
group are shown that control even with no agent listed. A person's own agent is the host's and its sponsor's seat's
to send away. `offers.py` keeps the callers groups each seat's read found, for the display alone, and decides the offers
and each act's refusals; an act reads the person's groups fresh.

What a joined agent says aloud is ordered per agent by the agents library's floor (`speaking.py`) and kept as a sound
(`voice.py`) until a moment after it has played; who may hear a seat is that seat's own switch for each agent
(`hearing.py`), told to a port that the connector fills. `figures.py` holds an agent's figure.
"""
