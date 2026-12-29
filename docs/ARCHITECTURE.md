# HopIn Architecture

How HopIn is built, how a call runs and what it trusts. For what HopIn is and how to run it, see the [README](../README.md). Each package states its rules in its docstring or header; a call's rules are in [docs/call.md](call.md).

## 1. Context and Scope

A call is a full mesh: every browser sends its media straight to every other browser, or through a TURN relay when the operator switches it on and a direct path fails. Camera video and sound between people never pass the server. Three other things do: the spoken sentences of the game master and the agents, which the server has the speech service render and serves to each browser; while an agent hears a person, that person's microphone sound, forwarded unread to the speech service; and, when an agent the person lets see looks, one still picture of their camera, held in memory until the agent has it. The server signs people in, hands out rooms and relays setup messages and media state within a room, and the small state a table's frame posts in the seat that brought the table to the other seats' frames, unread; chat lines and posted files go from browser to browser over data channels of the mesh (a file on a channel of its own), and only while an agent is joined does a page also send its lines to the server; no file ever reaches the server.

```mermaid
flowchart LR
    subgraph members["Members' browsers"]
        A[Browser A]
        B[Browser B]
        C[Browser C]
    end
    A <-. "media and chat lines, peer to peer" .-> B
    B <-. "media and chat lines, peer to peer" .-> C
    A <-. "media and chat lines, peer to peer" .-> C
    A & B & C -- "https and WebSocket; sound while an agent hears, a picture per look" --> H[HopIn]
    H -. "spoken voices" .-> A & B & C
    A & B & C -. sign-in redirect .-> K[Keycloak]
    A & B & C -. address discovery .-> T[STUN server]
    A & B & C -. media, only when a direct path fails .-> R[TURN relay, optional]
    A & B & C -. "framed table page, optional" .-> SK[Registered app]
    H -. "tokens" .-> K
    H -. TURN credentials .-> R
    H -. quiz run .-> AG[LiteLLM gateway]
    H -. spoken sentences and heard sound .-> SP[Speech service]
    H -. an agent's video session .-> VS[Video service, optional]
```

Caption: who talks to whom, from `auth/`, `web/turn_relay.py` and `agent/`. A chat line or file between people passes no hop but the mesh's data channels, never HopIn. The session gate (`auth/gate.py`) guards every route and `/ws`.

## 2. Building Block View

```mermaid
flowchart TB
    subgraph browser["Browser: SvelteKit shell"]
        shell["start-up: wires the shell"] --> core["call core: signaling, mesh, media"]
        shell -. "loads by name" .-> feats["features: game, participation, stage, figure"]
        feats --> core
    end
    core <-- "WebSocket frames" --> sig
    core -. "address discovery" .-> ST[STUN server]
    feats -. "framed table page, optional" .-> SK[Registered app frame]
    subgraph server["Server: each layer imports only the ones below it"]
        main --> app --> agent --> features --> people --> auth --> web --> sig[signaling] --> rooms --> stores --> config
        features["game, participation, stage"]
    end
    auth -.-> KC[Keycloak]
    stores -.-> RD[Redis]
    stores -.-> PG[Postgres]
    agent -.-> LL[LiteLLM gateway]
    agent -.-> SP[Speech service]
    agent -.-> VS[Video service]
    web -.-> TU[TURN provider]
```

Caption: what each part may import, from the `layers` contract in `pyproject.toml` (`errors`, `words` and `narrowing` stand in the bottom layers) and `frontend/src/lib/`. A dashed arrow leaves HopIn. The browser's `figure` feature draws an agent's tile: its figure, and its live video face, whose viewer connects with the ICE servers the seat holds for its own call, their relay credential included.

| Package | Job |
|---|---|
| `config` | settings, constants, enums and the secret-file reader |
| `stores` | the Redis every process shares (windows, place signals and every running call), the ports `create_app` takes (`SharedStores`, `IdentityStores`), and the Postgres engine, its schema, `hopin migrate` and the accounts and sessions |
| `rooms` | the records of a call (rooms, participants, seats, the places people and agents share, the lock) and the pure rules that decide on them; no registry |
| `signaling` | the WebSocket: identity, frames, the call store and its one commit, the process's lease and the lapse that frees a lost process's seats, seats, timers, the feature port |
| `web` | the app's offered languages (webauth decides each request's language), the routes that answer the page, health, the ICE server list; webauth's page shell serves the build |
| `auth` | sign-in against Keycloak through webauth, built once by `WebAuth.build` before the routes and installed by `auth.install` after the last, and the session gate |
| `people` | what HopIn holds about one person, for webauth's people routes, which `app` hands to webauth's installer, and webauth mounts them |
| `game` | optional: one quiz per call |
| `participation` | optional: the agents a person dials in or calls, with no AI in it; `agents.calling` decides each agent row's offer and key, the call and the end of an invitation and maps their refusals and outcomes to the control's tokens, `agents.floor` the order of an agent's sentences, its holds and which agent of a call speaks |
| `stage` | optional: the table of a registered app that a call shows, the state its driver's frame relays to the other seats, and its start link `/c/new`, which sends a member to the open call showing a table or starts one |
| `agent` | optional connector: the MCP surface of a person's agents, the routes by which a seat starts and ends a viewer of an agent's face, and the quiz agent; the only speaker to LiteLLM, the speech service and the video service |
| `app` | the composition root: wires the packages, names no feature |
| `main` | starts the server and switches the optional features in |

The feature port is `TransitionFeature` in `signaling`: each optional feature plugs into it and runs on transitions, so the call core compiles and runs without any of them. A hook of a room that stands gets that room's `RoomView` and a `Transition`, which alone puts state, takes agent places and dispatches work; a hook that may meet no room (`seat_changed`, `person_part`) gets a `RoomView` or a `NoRoom` and a `Change`, which frees places and registers effects only, and a frame from a seat in no call reaches `on_frame_outside`, which can only send to that seat. A hook changes what its feature keeps in this process only through its transition's `after_commit`, which runs once the store holds the change; a hook that must show what that left does so in a follower. `seat_joined`, `seat_left` and `seat_changed`, which the call core calls once its own commit holds the seat's join, departure, park or resume, mirror that fact at once. What the core does itself with a commit, letting sockets go and setting and cancelling deadlines, comes first; the features hear of a seat's change or a room's end after it, in the same turn of the room, and a `seat_changed` that fails is logged and holds nothing back. The call core and the features commit through one store in Redis, and its commit, one Lua script per transition, is the only writer of rooms, seats and seat logs; a seat's log never holds its resume token, only its SHA-256 is stored. The script runs only while the committing process's lease is live (tandem's `lease_state`, read in the script) and only for a seat that the committer's generation owns; a process that lost its lease, or a stalled one, writes nothing, and the lapse of a generation frees every seat and agent place it held. A room's record holds each own-account agent's account beside its place, so a feature learns it from the room's view alone. `agent_places_changed` tells each feature, in a turn of its own on the room's view after the commit, that an agent took a place or freed one, by any path (a feature transition, the sponsor's leave, a lapse, a lease end or an erasure). Three of its other hooks serve the people routes: `person_part` reads what a feature holds of a person and `take_out` removes it, each over every room whose sections this process holds and every room a feature keeps state for beside them (`rooms_kept`), such as the rooms where participation holds agents' places and chat windows; `forget` is called once per feature after the erasure has ended the person's seats, for what the feature holds of the account beside any room, such as participation's agent registrations and the tokens held for them. The browser mirrors it: `GET /api/call-features` names the wired features, and the shell imports them before signaling connects. Each process follows HopIn's wake channel (tandem's `WakeChannel`, which `app.py` hands to the call store). After a commit it wakes, by peer id, every seat it logged for or forgot whose socket it does not hold; the process holding that socket writes the seat's log, or closes it when the store lost the seat or its call ended. A resubscription and each connection's minute check catch up a lost wake.

`make frontend` builds the page into `src/hopin/web/build/`; webauth's page shell reads it once at start, and the server refuses to start without it or with a build the shell refuses, in one line that names the file, the cause and `make frontend`.

## 3. Runtime View

```mermaid
sequenceDiagram
    participant A as Browser A
    participant K as Keycloak
    participant H as HopIn
    participant B as Browser B
    H->>K: at start, read the discovery document
    A->>H: open the page
    H-->>A: redirect to sign-in
    A->>K: sign in
    K-->>A: redirect to /auth/callback
    A->>H: /auth/callback
    H->>K: exchange the code
    H-->>A: session cookie
    A->>H: WebSocket /ws, join
    H-->>A: room_created, own peer id, resume token
    Note over A,B: A shares the call link
    B->>H: WebSocket /ws (own sign-in), join
    H-->>B: existing_participants
    H-->>A: participant_joined
    B->>H: offer
    H-->>A: offer relayed
    A->>H: answer and ICE candidates
    H-->>B: relayed
    A-->B: audio and video, peer to peer (or through the TURN relay)
```

An agent's turn, from the MCP tool to the people who hear it, and the other way round:

```mermaid
sequenceDiagram
    participant G as Agent (MCP client)
    participant H as HopIn
    participant SP as Speech service
    participant S as A person's browser
    participant B as Every seat's browser
    participant VS as Video service
    G->>H: POST /mcp, speak(text)
    H->>SP: the text, the agent's exchanged token, HopIn's workload token
    SP-->>H: sound, chunk by chunk, then the marks of its words and sounds (kept in memory)
    H->>VS: the sentence's samples, while the agent has an open video session and a seat shows the face
    VS-->>H: the sentence's first frame left, which a watched sentence's start waits for
    H-->>B: agent_voice frame over /ws
    H-->>G: answers when the sentence starts
    B->>H: GET /api/game/voice/id
    H-->>B: the sound, unchanged
    B->>H: GET /api/game/voice/id/sounds, where the agent shows a figure
    H-->>B: the timed sounds, line by line, for the figure's mouth
    G->>H: POST /mcp, continue_speaking after a hold
    H->>VS: the held sentence's rest, then the waiting sentences, while a seat shows the face
    VS-->>H: the rest's first frame left, which a watched continue waits for
    H-->>B: agent_continued frame over /ws
    Note over S,G: hearing hop, only while that person's switch for the agent is on
    S->>H: microphone sound over /ws/hearing
    H->>SP: the sound, forwarded unread
    SP-->>H: each finished sentence
    H-->>G: the line in the agent's chat window (MCP resource)
```

Caption: from the `agent/` and `participation/` packages. The video service gets the sentences only while a seat shows the face, one already handed over then whole (CALL-506, CALL-517, CALL-518), in the order they play, ahead of the playout by no more than half its session's limit, and a clear at a stop or a hold (CALL-506 to CALL-511). A watched continue hands over the held sentence's rest (CALL-525). A watched sentence's start, and a watched continue, wait for the face within a bound (CALL-519, CALL-520, CALL-526); a hidden page does not watch (CALL-521).

The rules of a room (host, lock, resume window, host grace, stage table, quiz run, hearing hop, speaking queue) are in [docs/call.md](call.md). The frames are in `src/hopin/signaling/__init__.py`; the limits are constants in `config/constants.py`.

## 4. Deployment View

One container, built from `Dockerfile`, runs as the one pod of the `hopin` namespace on the platform (k3s with Flux) from its attested private GHCR image. The platform's repository owns the manifests under `apps/hopin/`, which hold the live settings; secret files come from `platform-secrets` under `/run/secrets`. The Cloudflare tunnel terminates https and runs through Traefik to HopIn on 8080; readiness is `GET /health`, and liveness is `GET /health/live`, which reads no store and fails only while the agents' front, the call lapse service, the serving of due host graces or the following of the wake channel is dead, so that the platform restarts the pod. Keycloak's back-channel logout reaches HopIn there: the platform's realm names `/auth/backchannel-logout` for the `hopin` client and the pod admits Keycloak's pods to it.

Every process reaches one Redis at `HOPIN_REDIS_URL`, holding the rate limit windows, the agent connector's member-place signals and every running call's rooms, seats and frames; the server refuses to start without it and `/health` is not ready while it does not answer. Every process also reaches one Postgres at `HOPIN_DATABASE_URL`, whose schema (`accounts` and `sessions`) `hopin migrate` brings to the image's head under an advisory lock, so concurrent init containers wait for one another; migrations only expand. `hopin serve` refuses to start on a database that is not at that head and `/health` is not ready while the database does not answer. Accounts and sessions live there, so a sign-in survives a restart and every process admits the same session; a call's state lives in Redis under the generation of the process that serves it, and a restart of HopIn still ends every call whose seats all sit on the restarted process, because the lapse of the old generation frees them; a call its host left that nobody sits in keeps the rest of its grace; a Redis restart forgets every call, and the sockets close with 1011 within one lease renewal. Sections of the features, every deadline but a host's grace, and the sockets themselves stay in a process's memory.

## 5. Crosscutting Concepts

**Sign-in and sessions.** webauth runs the OIDC code flow against Keycloak, whose endpoints HopIn reads once at start from the issuer's discovery document through webauth (`auth/sign_in.py`), and the gate admits the members of the login group `REALM_LOGIN_GROUP` names (`src/hopin/auth/__init__.py`). The accounts and sessions live in HopIn's Postgres behind `IdentityStores`, the one port `create_app` takes (`stores/identity.py`): sessions are webauth's Postgres session store, accounts are `stores/accounts.py`, and each sign-in entry holds an advisory lock so entries of every process run one at a time. A back-channel logout ends every session of the person and keeps the account.

**Limits.** Request budgets, the body cap and the origin check are webauth's, set in `config/web_policy.py`; Redis holds the windows.

**Headers.** webauth's Content-Security-Policy with the script and style hashes of webauth's page shell, a Permissions-Policy and the cache rules for the answers that are no page (`config/web_policy.py`); the shell sets the cache rule of every page and build file it answers.

**Persistence.** Only the accounts and sessions in Postgres, Redis's rate limit windows and the connector's place records outlast a restart; rooms, seats and replay logs live in Redis, which never writes to disk, and a restart of Redis forgets them. docs/person-data.md says what HopIn holds about a person.

**Deadlines.** Every timer that outlives a connection is a named deadline behind the `Deadlines` port (`signaling/scheduler.py`), kept in the process that set it, except a host's grace. That one the call store keeps in Redis (tandem's `Deadlines`): the commit that changes a room's grace sets or cancels it in the same script, on Redis time, and every process that holds its lease claims the due ones each second and ends each room on what it reads in that turn. So the call ends when the minute is over also when the process that saw the host leave is gone. **Logging.** Conventions are in the docstring of `src/hopin/main.py`.

**Proof.** Python tests under `tests/` judge logic per package; Vitest judges the browser's logic; Playwright tests drive the built page, the start-up module and the `.svelte` files; the shared-stores job runs two processes against one Redis and one Postgres and webauth's checks for store adapters against the Postgres accounts and sessions. CI merges their coverage and judges it at 100 %. Import-linter contracts and `make wire-check` prove structure (the `core-imports-no-adapter` contract names the pure core, which imports neither the sign-in library nor the agents library beyond its calling standard and member records; its unit tests import no adapter, and the `integration` mark tells apart the tests that reach one), and the removal drill (`scripts/remove_feature.py`) proves the call survives the deletion of the game and of Skat. Each call rule's id (CALL-nn) is cited in the test that proves it.

### Trust

Each line: what the party sees and what HopIn trusts of it. 

- **A member's browser** sends media state and connection descriptions with a session, its chat lines to the other browsers over the mesh's data channel and a posted file over a channel of its own, and its chat lines, never a file, to the server only while the page shows a joined agent, as `line_for_agents`, which the server checks (1 to 600 characters, a burst of ten lines then one a second per seat) and drops when no agent is joined; HopIn trusts none beyond the session: names come from the Keycloak account, senders are server-minted peer ids, host actions are checked against the account; a send-away is checked against the account, which the owner's own right is, the host's seat and, for the right of the owner's callers group (the calling standard's CALLING-19), a fresh read of the account's groups, so a failed read grants no group's right; its hearing switch frame sets only its own seat's switch, by its server-minted peer id. It reports why an agent's figure ended as one of five closed codes only, which HopIn checks against the set and logs with ids. It also reports why an agent's video look ended as `unloaded` or `closed` only, which HopIn checks against the set and logs with ids. It also reports that it shows an agent's face and that its page hid it, which HopIn counts for the sending seat alone, so a member who claims to show a face nobody sees can make that agent's sentence wait for it, at its start and at a continue, by up to 1.5 s for everyone (CALL-517, CALL-520, CALL-521, CALL-526). At a hold, a member's browser reports how far the held sentence played, a number HopIn checks as finite and not negative and bounds by its own clock; HopIn takes the smallest bounded time of the seats that played it as how far every seat heard the sentence, so a member can make the agent's record of its sentence shorter, never longer. While an agent hears its seat, it reports whether its hearing capture stays closed, a boolean HopIn keeps for the sending seat alone and shows on that seat's marks in every seat, so a member can make their own seat show not hearing, even while heard, and never another's.
- **Another member's file** is trusted with nothing before the receiving page has checked it: the announced name, size and type are the sender's word, so the page sanitizes the name, refuses a file over the per-file cap, one while the same sender has another in flight and one beyond its total received bytes (`FileLimits` in `config/constants.py`), and shows a picture only when its first bytes are a PNG, JPEG, GIF or WebP, and plays a song or video only when its first bytes are an MP3, AAC, M4A, MP4, MOV, WebM, Ogg or WAV container the browser can decode, in a blob typed as that media type. Everything else, an SVG included, is a download of a blob typed `application/octet-stream`, never opened in the page. A song or video is decoded by the browser's own media stack, which is the attack surface the container check narrows and does not remove; it never starts by itself. The page's CSP already admits `blob:` for images and media. The files stay in the receiving page's memory and are released at leave and at the call's end; the TURN relay, when it carries them, bills the operator for the bytes it relays, bounded by the caps.
- **Anyone without a session** reaches the sign-in routes and a few static files only (`auth/gate.py`); HopIn trusts nothing they send.
- **Keycloak** decides who is a member and admin; HopIn trusts its signed tokens from the one issuer, and its logout token to end sessions, so that route stays off the public internet. The document that names the issuer's endpoints decides where the client secret, the code and the PKCE verifier are sent, so HopIn reads it once at start, refuses a document that names another issuer than `HOPIN_OIDC_ISSUER` or lists code challenge methods without `S256`, and does not start while the issuer cannot be reached. The document says the issuer sends `iss` in every authorization response, so the callback refuses a response without it (RFC 9207). The session row holds each login's ID token and refresh token, both secrets, in plain text, and the session id only as its SHA-256. Three residuals follow: a database dump together with the client secret renews access until the Keycloak session ends, backups keep the tokens of ended sessions (a deleted row stays in them up to three months), and a copied ID token allows a logout without a prompt.
- **The proxy hops** in `HOPIN_TRUSTED_PROXIES` are trusted to state the person's address in `X-Forwarded-For`; empty trusts none.
- **The other members of a call** see each other's addresses and relayed frames, and read each other's lines, which reach them end to end under DTLS, so neither HopIn's server nor the Cloudflare tunnel in front of it sees a line unless an agent is joined; the parties who deliver the page, HopIn's server (its operator, or an intruder in it), Cloudflare's tunnel and whoever reaches the shared Redis can still swap the relayed connection descriptions with their DTLS fingerprints, or change the page's script, and read along, a risk HopIn leaves as the mesh's media has it, and it shows no safety code because the same parties would deliver the code; they cannot address people outside their room or act as host.
- **The STUN server** learns each asking browser's address; a wrong answer at worst prevents a connection.
- **The TURN provider** sees who connects to whom, when and how much, never media content; HopIn trusts only its credential answer, over https, and it bills the operator.
- **Each registered app's frame** (`HOPIN_STAGE_APPS`) is a sandboxed page of another origin; it cannot use camera, microphone or screen, and HopIn reads from it only a checked `ready`, a checked `seats`, which says where the chairs are, and, in the seat that brought the table, a checked `state` of 1 to 1024 bytes that it relays to the other seats unread, whose frames get it with its age and learn only from `role` whether they drive; it can misplace the call's own tiles within its frame, and through `placed` it learns which of the person keys it listed have their video in the call, so a compromised app can probe whether a person is in the call. It reads no media and no account id. Each person key is an unkeyed pseudonym that whoever holds the account ids, which are HopIn's server, the app's server and the realm's admins, can derive and link across tables; a member holds the keys of the seats and of the joined agents that have an account of their own in their own call for the attached table only. The operator's registry is the only source of origins the page may frame.
- **A person's own agent** reaches only `/mcp` with a realm token checked for issuer, audience, `azp`, scope and group, as a plain `user` with no host or admin right; HopIn trusts it to join its person's call, write a bounded line, read the chat and leave. Its here row's key in the control is a keyed pseudonym of the person's account under the session signing key, which the host and the sponsor receive and which grants no right.
- **Platform's people command** reaches only `/api/admin/people/` with an access token of the client `REALM_PEOPLE_CLIENT_ID` names, from a member of the admin group; webauth checks the token as on every machine path. An admin's browser session reaches neither route, and without the setting neither route exists.
- **An agent with an account of its own** is trusted for its standing alone: it accepts only an invitation its owner or a holder of its owner's callers group opened for it and never adds or hosts. Its token exchanged for the speech audience is held in memory; with the video on, a token exchanged for the video audience alone at its accept opens its video session and is held in memory while a video session of that agent opens or is open. Its row's key in the control is a keyed pseudonym of its account under the session signing key and grants no right: every add and send-away is decided on the facts of the call at the act, the owner's own by their account and everyone else's by a fresh read of the person's groups, so a failed read leaves only the owner's and the host's right.
- **A figure source** (`HOPIN_FIGURE_SOURCES`) is a host the operator allows; HopIn sends it one credential-less GET for a figure, a clip or a persona's room and trusts none of the answer beyond the size bound (4 MiB for a room), the named sha256 and a glTF header; the source decides where its one redirect to https goes.
- **The LiteLLM gateway** receives per run HopIn's key, the quiz prompt, the given answers with players' names and the tapper's fingerprint; HopIn trusts one cut line from it, shown as text.
- **The speech service** is the operator's own, on an isolated network over plain HTTP; it receives a line's text, the starter's or agent's token, HopIn's workload token and, while an agent hears, a member's microphone sound. HopIn trusts it to answer one bounded sound, serves that unchanged and reads its word marks only where their ends lie inside the text and rise, else as no marks, and trusts the wait a busy answer names. Its sounds are the sentence in phonetic writing: HopIn relays those of a voice sentence to the room's seats only within the bounds of CALL-465, never logs them and keeps them no longer than the sound.
- **The video service** (`HOPIN_VIDEO__ORIGIN`) is the operator's own, on an isolated network over plain HTTP; it receives an agent's token exchanged for the video audience alone, HopIn's workload token, a TURN credential for the relay it is to use, while the session is open and a seat shows the face the sound of the sentences the agent says, one already handed over then whole, and, from a seat that starts a viewer of the agent's face, that seat's offer with its network addresses, whose answer HopIn passes on to the seat unread. HopIn trusts only its events, its health and the outcome of a viewer call, never what the session shows. It holds the card's one place for a session's whole length, which is the agent's place in the call.
- **The shared Redis** is trusted to hold the windows and every running call and to answer; it has no password and only the `hopin` namespace reaches it. For every running call it holds:
  - its rooms: host account id and name, lock, members, and the agent places with the ids of the accounts of the agents that have one of their own;
  - its seats: account id, name, and the resume token only as SHA-256;
  - each seat's newest 256 frames: descriptions with DTLS fingerprints, candidates with addresses, names, media state, and the lines and texts features send. A table's relayed state rests there as one frame per seat, the newest, until the detach, the leaving of the seat that brought the table or that seat's end.

  Whoever reaches it can, for every running call, read those frames, swap a relayed description and so read along, unlock or end the call and free seats; and could read counted addresses or clear a budget. The hash keeps a reader, not a writer, from resuming a seat.
- **The shared Postgres** is trusted to hold the schema and answer; HopIn's user has the one database, the URL carries no password and the engine hides statement parameters and logs no statement, so neither a password nor a session token reaches a log or an error line.
- **The operator's settings and secret files** are trusted fully; secrets are read from files and never enter the environment.

## 6. Constraints and reasons

- The import-linter contracts hold the dependency direction between packages, so a new top-level module needs a layer decision, and the game and the stage can be deleted without touching a contract.
- HopIn's own markup holds no inline script, `<style>`, `style=` or `on*=` attribute: the page runs under webauth's policy, which admits only the SvelteKit bootstrap script and the announcer style by hash.
- The wire tokens have one owner each in Python, and `make wire` generates the TypeScript, so a drifting token fails `make wire-check`.

## 7. Not chosen

- A media server (SFU) instead of the mesh: the server relays no call media and needs no media bandwidth; a call size the mesh upload cannot carry reopens it.
- An app as a web component, or HopIn and an app linked server to server: the sandboxed frame keeps the app's code and sign-in out of HopIn's page and needs no shared secret; a table that must start from the call, not from a pasted link, reopens it.
- An agent service between HopIn and the LiteLLM gateway: HopIn reaches the gateway directly through the `overnightworks-agents` package; a second consumer needing the same agents, or a tool-running agent that must not run in HopIn's process, reopens it.

## 8. Risks and Technical Debt

- Mesh upload grows with every participant, so a call is capped at `MAX_PARTICIPANTS_PER_ROOM`; with TURN off, calls on networks that block direct paths cannot connect.
- TURN costs money and stops slowly: HopIn sets no cap of its own (the provider's usage alert is the guard), and a credential handed out stays valid at the provider up to 12 hours.
- Whoever delivers the page, HopIn's server with its operator and Cloudflare's tunnel, can read people's lines, files and media by swapping the relayed fingerprints or the page's script; no safety code closes this, because those parties would deliver it, and only an app installed apart from HopIn would, which the vision rules out.
- A table's state is relayed at the pace the opener's page keeps, one in 100 ms; the server has no rate window, so an opener with a modified page relays at the socket's speed, each relay a commit that scans every recipient's whole replay log for the state it replaces. That cost is unmeasured and is the same class as media state and `relay`.
- The agent link has no receipts: a line for the agents shows delivered once handed on, and the server drops one beyond a seat's budget, or when no agent is joined, without telling the page. The page paces its lines to the budget, holds them while the socket is cut and charges the lines a resume writes again, but it cannot see when the server counts a line: a socket that dies unnoticed or stalls and then delivers its frames together can bring more than a burst at once, and the server drops the rest, so a line for the agents may be lost then. Only a server receipt for the agent link closes this; it waits for usage evidence.
- A file is sent once to each person, so a sender's upload grows with the people in the call times the per-file cap; it is fetched only while the sender stays, and a later joiner or a page that reloads gets nothing earlier. A receiver's memory holds up to the total received-bytes cap.
- A restart of HopIn ends every call whose seats all sit on the restarted process, because the old generation's lapse frees its calls; a call its host left that nobody sits in keeps the rest of its grace; sessions survive it. A Redis restart forgets every call.
- A wake subscription that dies half-open is noticed only when the operating system reports it; until then other processes' frames reach that process's seats at their minute check.
- Each frame for a seat on another process costs one publish and one `wake_publication.ended` line, so a table's state relayed every 100 ms costs ten of each a second per such seat.
- A process that was killed leaves its seats counting toward the account's cap of 8 for up to about 20 s, until its lease lapses and another process frees them; a process stalled longer than its lease lasts loses its calls though it lives, and its sockets close with 1011 at the wake of the lapse's leave, or once its renewal shows the new generation, whichever comes first. That process frees its own lapsed generation only once its lease holds a new one (the renewal watch wakes a lapse that waits for it), so its leaves commit and the lapse closes its old sockets only once a page can be served again; until then a socket whose frame meets the refused commit is closed with 1011, and so is a page that joins. A lapse freed there closes every seat's socket of the lapsed generation itself (`CallOwner`), even when a leave is refused; the refusal still reaches the lapse handler, and the renewal's close is a backstop. A lapse that another process serves wakes this one, so its socket may close before its lease holds a new generation, and the page's reconnect to it is refused with 1011 until the renewal.
- Redis holds up to 256 frames per seat, each at most `STORED_FRAME_MAX_BYTES` (4 bytes per inbound character and an envelope), about 64 MiB per seat, about 384 MiB per call of 6 and 512 MiB per account of 8, on a Redis with `noeviction` and no `maxmemory`.
- Redis is a hard dependency with no in-memory fallback, because a fallback would grant each process the full budget again: while it does not answer, budgeted routes answer `503` and `/health` is not ready, so HopIn is down for everyone; a call act fails and closes its socket with 1011, and no call survives a Redis that loses its data.
