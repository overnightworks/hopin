// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { SIGNAL_TYPE } from "#lib/wire.ts";
import { ME, installedParticipation, joined } from "./page.fixture.ts";
import { PARTICIPATION_SIGNAL, VIDEO_END } from "./wire.ts";

// The real chat module loads the call sounds, which build an audio context when first imported.
vi.hoisted(() => {
    globalThis.AudioContext = function AudioContextStub() {} as unknown as typeof AudioContext;
});

const VIDEO = "/api/participation/video/a1";
const AGENT_TILE = "agent-a1";

async function seatedWithFace() {
    const page = await installedParticipation();
    page.seat(true);
    page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, { ...joined(), video: VIDEO });
    const face = () => page.tiles.get(AGENT_TILE)?.video;
    return { page, face };
}

describe("an agent's video face", () => {
    it("CALL-502: names the face on the tile under the seat's own path, and none for an agent without one", async () => {
        const { page, face } = await seatedWithFace();
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined("a2"));

        expect([face(), page.tiles.get("agent-a2")?.video]).toEqual([{ path: `${VIDEO}/${ME}` }, undefined]);
    });

    it("CALL-502: names a face told after the agent joined", async () => {
        const page = await installedParticipation();
        page.seat(true);
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined());

        page.emit(PARTICIPATION_SIGNAL.AGENT_VIDEO, { agent_id: "a1", video: VIDEO });

        expect(page.tiles.get(AGENT_TILE)?.video).toEqual({ path: `${VIDEO}/${ME}` });
    });

    it("CALL-503: keeps one look object while the path is the same, and drops it when the session ends", async () => {
        const { page, face } = await seatedWithFace();
        const first = face();

        page.emit(PARTICIPATION_SIGNAL.AGENT_VIDEO, { agent_id: "a1", video: VIDEO });
        const repeated = face();
        page.emit(PARTICIPATION_SIGNAL.AGENT_VIDEO, { agent_id: "a1", video: null });

        expect([repeated === first, face()]).toEqual([true, undefined]);
    });

    it("CALL-503: names a new look object after a resume, for the park ended the seat's viewer", async () => {
        const { page, face } = await seatedWithFace();
        const first = face();

        page.turnDown();
        page.turnLive();

        expect(face()).toEqual(first);
        expect(face()).not.toBe(first);
    });

    it("CALL-503: drops the face of a lost seat, and names the new seat's path on the next join", async () => {
        const { page, face } = await seatedWithFace();

        page.loseSeat();
        const lost = face();
        page.turnLive();
        const afterLive = face();
        page.seat(true, SIGNAL_TYPE.ROOM_CREATED, "me-again");
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, { ...joined(), video: VIDEO });

        expect([lost, afterLive, face()]).toEqual([undefined, undefined, { path: `${VIDEO}/me-again` }]);
    });

    it("CALL-503: tells the server why a face ended, with the id of its agent", async () => {
        const { page } = await seatedWithFace();

        page.endVideo(AGENT_TILE, VIDEO_END.CLOSED);
        page.endVideo("agent-gone", VIDEO_END.CLOSED);

        expect(page.sent).toContainEqual({
            type: PARTICIPATION_SIGNAL.AGENT_VIDEO_ENDED,
            agent_id: "a1",
            code: VIDEO_END.CLOSED,
        });
        expect(
            page.sent.filter(
                (frame) => (frame as { type: PARTICIPATION_SIGNAL }).type === PARTICIPATION_SIGNAL.AGENT_VIDEO_ENDED,
            ),
        ).toHaveLength(1);
    });

    it("CALL-517: tells the server that a face is drawn, with the id of its agent", async () => {
        const { page } = await seatedWithFace();

        page.showVideo(AGENT_TILE);
        page.showVideo("agent-gone");

        expect(
            page.sent.filter(
                (frame) => (frame as { type: PARTICIPATION_SIGNAL }).type === PARTICIPATION_SIGNAL.AGENT_VIDEO_SHOWN,
            ),
        ).toEqual([{ type: PARTICIPATION_SIGNAL.AGENT_VIDEO_SHOWN, agent_id: "a1" }]);
    });
});
