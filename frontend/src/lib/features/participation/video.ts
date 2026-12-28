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

/** Holds the video face of each agent, the object a tile's viewer goes by: it stays while its path does, and another one starts another viewer. It is kept from the handlers of the feature that draws the tiles of `shown`, which are therefore installed after this; `tileKey` names an agent's tile, `ownSeat` is the seat each path ends in and `draw` draws an agent's tile anew. */
export function installAgentVideos<Shown>(
    core: FeatureCore<ParticipationFrameByType>,
    shown: ReadonlyMap<string, Shown>,
    tileKey: (agentId: string) => string,
    ownSeat: () => string,
    draw: (agent: Shown) => void,
) {
    const faces = new Map<string, AgentVideo>();

    function keep(agentId: string, video: string | null | undefined) {
        if (!video) {
            faces.delete(agentId);
            return;
        }
        const path = `${video}/${ownSeat()}`;
        if (faces.get(agentId)?.path !== path) faces.set(agentId, { path });
    }

    function redraw(agentId: string) {
        const agent = shown.get(agentId);
        if (agent !== undefined) draw(agent);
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
        lost.forEach(redraw);
    });
    core.onAgentVideoEnded((key, code) => {
        const agentId = agentOfTile(shown, tileKey, key);
        if (agentId === undefined) return;
        core.send({ type: PARTICIPATION_SIGNAL.AGENT_VIDEO_ENDED, agent_id: agentId, code });
    });

    return { of: (agentId: string) => faces.get(agentId) };
}
