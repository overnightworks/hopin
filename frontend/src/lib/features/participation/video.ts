import { type AgentVideo, type FeatureCore } from "#lib/call/feature-port.ts";
import { PARTICIPATION_SIGNAL, type ParticipationFrameByType } from "./wire.ts";

/** The agent among `shown` whose tile `tileKey` puts under `key`. */
export function agentOfTile(
    shown: ReadonlyMap<string, unknown>,
    tileKey: (agentId: string) => string,
    key: string,
): string | undefined {
    return [...shown.keys()].find((agentId) => tileKey(agentId) === key);
}

/** Tells the server which of the `faces` somebody can see: the page has drawn the face and the document is visible. An agent no longer among `shown` is told of no more. */
function reportSeenFaces(
    core: FeatureCore<ParticipationFrameByType>,
    shown: ReadonlyMap<string, unknown>,
    faces: ReadonlyMap<string, AgentVideo>,
) {
    // The faces the page has drawn and not ended: a face that replaces one counts only once it draws itself.
    const drawn = new WeakSet<AgentVideo>();

    function tellShown(agentId: string) {
        core.send({ type: PARTICIPATION_SIGNAL.AGENT_VIDEO_SHOWN, agent_id: agentId });
    }

    document.addEventListener("visibilitychange", () => {
        // An agent no longer shown, after the call's end or a lost seat, has nothing to be told of.
        for (const [agentId, face] of faces) {
            if (!shown.has(agentId) || !drawn.has(face)) continue;
            if (document.hidden) core.send({ type: PARTICIPATION_SIGNAL.AGENT_VIDEO_HIDDEN, agent_id: agentId });
            else tellShown(agentId);
        }
    });

    return {
        drew(agentId: string) {
            const face = faces.get(agentId);
            if (face !== undefined) drawn.add(face);
            // A face drawn in a hidden document is told once somebody can see it.
            if (!document.hidden) tellShown(agentId);
        },
        ended(agentId: string) {
            const face = faces.get(agentId);
            if (face !== undefined) drawn.delete(face);
        },
    };
}

/** Holds the video face of each agent, the object a tile's viewer goes by: it stays while its path does, and another one starts another viewer. It tells the server which drawn faces somebody can see. It is kept from the handlers of the feature that draws the tiles of `shown`, which are therefore installed after this; `tileKey` names an agent's tile, `ownSeat` is the seat each path ends in and `redraw` draws the tile of an agent that is still shown anew. */
export function installAgentVideos(
    core: FeatureCore<ParticipationFrameByType>,
    shown: ReadonlyMap<string, unknown>,
    tileKey: (agentId: string) => string,
    ownSeat: () => string,
    redraw: (agentId: string) => void,
) {
    const faces = new Map<string, AgentVideo>();
    const seen = reportSeenFaces(core, shown, faces);

    function keep(agentId: string, video: string | null | undefined) {
        if (!video) {
            faces.delete(agentId);
            return;
        }
        const path = `${video}/${ownSeat()}`;
        if (faces.get(agentId)?.path !== path) faces.set(agentId, { path });
    }

    core.on(PARTICIPATION_SIGNAL.AGENT_JOINED, (frame) => {
        keep(frame.agent_id, frame.video);
    });
    core.on(PARTICIPATION_SIGNAL.AGENT_VIDEO, (frame) => {
        keep(frame.agent_id, frame.video);
        redraw(frame.agent_id);
    });
    core.on(PARTICIPATION_SIGNAL.AGENT_LEFT, (frame) => {
        faces.delete(frame.agent_id);
    });
    // A resume has lost the seat's viewers, which the server ended when it parked: each face is a new one.
    core.onSessionLive(() => {
        for (const [agentId, face] of faces) {
            faces.set(agentId, { ...face });
            redraw(agentId);
        }
    });
    // Each path ends in the lost seat, under which nothing is asked any more.
    core.onSessionLost(() => {
        const lost = [...faces.keys()];
        faces.clear();
        for (const agentId of lost) redraw(agentId);
    });
    core.onAgentVideoShown((key) => {
        const agentId = agentOfTile(shown, tileKey, key);
        if (agentId !== undefined) seen.drew(agentId);
    });
    core.onAgentVideoEnded((key, code) => {
        const agentId = agentOfTile(shown, tileKey, key);
        if (agentId === undefined) return;
        seen.ended(agentId);
        core.send({ type: PARTICIPATION_SIGNAL.AGENT_VIDEO_ENDED, agent_id: agentId, code });
    });

    return { of: (agentId: string) => faces.get(agentId) };
}
