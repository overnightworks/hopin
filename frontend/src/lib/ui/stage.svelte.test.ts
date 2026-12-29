// @vitest-environment jsdom
import { describe, expect, it, onTestFinished, vi } from "vitest";

import {
    AGENT_ACTIVITY,
    AGENT_FIGURE,
    type AgentFigure,
    type AgentLooks,
    type AgentLooksReports,
} from "#lib/call/feature-port.ts";
import type { FeatureView } from "#lib/ui/chat.svelte.ts";
import { freshStage } from "./stage.fixture.ts";

const someStream = () => new EventTarget() as MediaStream;

describe("own picture", () => {
    it("starts as the layout's markup shows it", async () => {
        const { ownPicture } = await freshStage();

        expect(ownPicture).toEqual({ stream: null, delivery: 0, showsVideo: true, muted: false });
    });

    it("holds the stream", async () => {
        const { ownPicture, showLocalStream } = await freshStage();
        const stream = someStream();

        showLocalStream(stream);

        expect(ownPicture.stream).toBe(stream);
    });

    it("counts a delivery for the same stream again", async () => {
        const { ownPicture, showLocalStream } = await freshStage();
        const stream = someStream();

        showLocalStream(stream);
        const first = ownPicture.delivery;
        showLocalStream(stream);

        expect(ownPicture.delivery).toBeGreaterThan(first);
    });

    it("clears the stream and still counts a delivery when the call is torn down", async () => {
        const { ownPicture, showLocalStream } = await freshStage();
        showLocalStream(someStream());
        const before = ownPicture.delivery;

        showLocalStream(null);

        expect(ownPicture.stream).toBeNull();
        expect(ownPicture.delivery).toBeGreaterThan(before);
    });

    it.each([true, false])("shows the video as the camera state %s says", async (videoEnabled) => {
        const { ownPicture, state, updateLocalPreview } = await freshStage();
        state.videoEnabled = videoEnabled;

        updateLocalPreview();

        expect(ownPicture.showsVideo).toBe(videoEnabled);
    });

    it.each([true, false])("marks the picture muted when the microphone state is %s", async (audioEnabled) => {
        const { ownPicture, state, updateLocalPreview } = await freshStage();
        state.audioEnabled = audioEnabled;

        updateLocalPreview();

        expect(ownPicture.muted).toBe(!audioEnabled);
    });
});

function fakeTrack(kind: "audio" | "video", { muted = false, readyState = "live" } = {}) {
    return Object.assign(new EventTarget(), { kind, muted, readyState }) as unknown as MediaStreamTrack;
}

function streamOf(...tracks: MediaStreamTrack[]) {
    return {
        getTracks: () => tracks,
        getVideoTracks: () => tracks.filter((track) => track.kind === "video"),
    } as unknown as MediaStream;
}

function videoShowing(stream: MediaStream | null, readyState: number) {
    const video = document.createElement("video");
    Object.defineProperty(video, "srcObject", { value: stream });
    Object.defineProperty(video, "readyState", { value: readyState });
    return video;
}

describe("shared screens", () => {
    it("shows a person's screen as a tile of its own beside their camera tile", async () => {
        const { addRemoteTile, remoteTiles, screenShares, screenStreamOf, showRemoteScreen, state } =
            await freshStage();
        state.namesByParticipant.set("a", "Ada");
        addRemoteTile("a");
        const screen = streamOf(fakeTrack("video"));

        showRemoteScreen("a", screen);

        expect(remoteTiles.map((tile) => tile.id)).toEqual(["a"]);
        expect(screenShares.map((share) => [share.participantId, share.name])).toEqual([["a", "Ada"]]);
        expect(screenStreamOf("a")).toBe(screen);
    });

    it("counts a delivery when the same person's screen arrives again", async () => {
        const { screenShares, showRemoteScreen } = await freshStage();
        showRemoteScreen("a", streamOf(fakeTrack("video")));
        const first = screenShares[0]?.streamDelivery ?? 0;

        showRemoteScreen("a", streamOf(fakeTrack("audio")));

        expect(screenShares).toHaveLength(1);
        expect(screenShares[0]?.streamDelivery).toBeGreaterThan(first);
    });

    it("removes the screen when it ends and leaves the camera tile", async () => {
        const { addRemoteTile, remoteTiles, screenShares, screenStreamOf, showRemoteScreen } = await freshStage();
        addRemoteTile("a");
        showRemoteScreen("a", streamOf(fakeTrack("video")));

        showRemoteScreen("a", null);

        expect(screenShares).toEqual([]);
        expect(screenStreamOf("a")).toBeUndefined();
        expect(remoteTiles).toHaveLength(1);
    });

    it("removes the screen with the person", async () => {
        const { addRemoteTile, removeRemoteTile, screenShares, showRemoteScreen } = await freshStage();
        addRemoteTile("a");
        showRemoteScreen("a", streamOf(fakeTrack("video")));

        removeRemoteTile("a");

        expect(screenShares).toEqual([]);
    });
});

describe("remote tiles", () => {
    it("appends tiles in join order and removes one from the middle", async () => {
        const { addRemoteTile, remoteTiles, removeRemoteTile } = await freshStage();

        for (const id of ["b", "a", "c"]) addRemoteTile(id);
        removeRemoteTile("a");

        expect(remoteTiles.map((tile) => tile.id)).toEqual(["b", "c"]);
    });

    it("reports whether a tile was removed", async () => {
        const { addRemoteTile, removeRemoteTile } = await freshStage();
        addRemoteTile("a");

        expect([removeRemoteTile("a"), removeRemoteTile("a")]).toEqual([true, false]);
    });

    it("takes the name at add time and again when the name is shown", async () => {
        const { addRemoteTile, remoteTiles, showRemoteName, state } = await freshStage();
        state.namesByParticipant.set("a", "Ada");
        addRemoteTile("a");
        state.namesByParticipant.set("a", "Ada L.");

        const snapshot = remoteTiles[0]?.name;
        showRemoteName("a");

        expect([snapshot, remoteTiles[0]?.name]).toEqual(["Ada", "Ada L."]);
    });

    it("leaves the name empty for a person without one and ignores a name for a missing tile", async () => {
        const { addRemoteTile, remoteTiles, showRemoteName } = await freshStage();
        addRemoteTile("a");

        showRemoteName("a");
        showRemoteName("gone");

        expect(remoteTiles[0]?.name).toBe("");
    });

    it("stores a stream and counts a delivery only for a person with a tile", async () => {
        const { addRemoteTile, remoteStreamOf, remoteTiles, showRemoteStream } = await freshStage();
        const stream = streamOf();
        showRemoteStream("a", stream);
        addRemoteTile("a");

        const before = remoteTiles[0]?.streamDelivery ?? 0;
        showRemoteStream("a", stream);

        expect([remoteStreamOf("a"), (remoteTiles[0]?.streamDelivery ?? 0) - before]).toEqual([stream, 1]);
        showRemoteStream("b", stream);
        expect(remoteStreamOf("b")).toBeUndefined();
    });

    it("drops the stream and the quality with the tile", async () => {
        const {
            addRemoteTile,
            remoteQualityOf,
            remoteStreamOf,
            removeRemoteTile,
            setConnectionQuality,
            showRemoteStream,
        } = await freshStage();
        addRemoteTile("a");
        showRemoteStream("a", streamOf());
        setConnectionQuality("a", "good");

        removeRemoteTile("a");

        expect([remoteStreamOf("a"), remoteQualityOf("a")]).toEqual([undefined, undefined]);
    });

    it("counts a quality delivery for the same quality again, and ignores a missing tile", async () => {
        const { addRemoteTile, remoteQualityOf, remoteTiles, setConnectionQuality } = await freshStage();
        addRemoteTile("a");

        setConnectionQuality("a", "fair");
        setConnectionQuality("a", "fair");
        setConnectionQuality("gone", "poor");

        expect([remoteQualityOf("a"), remoteTiles[0]?.qualityDelivery, remoteQualityOf("gone")]).toEqual([
            "fair",
            2,
            undefined,
        ]);
    });

    it("applies a media state that arrived before its tile", async () => {
        const { addRemoteTile, remoteTiles, setRemoteMediaState } = await freshStage();
        setRemoteMediaState("a", { audio: false, video: false });

        addRemoteTile("a");

        expect(remoteTiles[0]?.isMuted).toBe(true);
    });

    it("forgets the media state and the speaking of a removed person, tile or not", async () => {
        const { addRemoteTile, remoteTiles, removeRemoteTile, setRemoteMediaState, setRemoteSpeaking } =
            await freshStage();
        setRemoteMediaState("a", { audio: false, video: false });
        setRemoteSpeaking("a", true);

        removeRemoteTile("a");
        addRemoteTile("a");

        expect([remoteTiles[0]?.isMuted, remoteTiles[0]?.isSpeaking]).toEqual([false, false]);
    });

    it.each([
        { speaking: true, audio: true, isSpeaking: true },
        { speaking: true, audio: false, isSpeaking: false },
        { speaking: false, audio: true, isSpeaking: false },
    ])("speaking $speaking with audio $audio gives isSpeaking $isSpeaking", async ({ speaking, audio, isSpeaking }) => {
        const { addRemoteTile, remoteTiles, setRemoteMediaState, setRemoteSpeaking } = await freshStage();
        addRemoteTile("a");

        setRemoteSpeaking("a", true);
        setRemoteSpeaking("a", speaking);
        setRemoteMediaState("a", { audio, video: true });

        expect(remoteTiles[0]?.isSpeaking).toBe(isSpeaking);
    });

    it("stops speaking when the person stops", async () => {
        const { addRemoteTile, remoteTiles, setRemoteSpeaking } = await freshStage();
        addRemoteTile("a");
        setRemoteSpeaking("a", true);

        setRemoteSpeaking("a", false);

        expect(remoteTiles[0]?.isSpeaking).toBe(false);
    });

    it.each([
        {
            name: "a live picture with a frame",
            muted: false,
            readyState: "live",
            ready: 2,
            announced: true,
            shows: true,
        },
        { name: "an announced-off camera", muted: false, readyState: "live", ready: 2, announced: false, shows: false },
        { name: "a muted track", muted: true, readyState: "live", ready: 2, announced: true, shows: false },
        { name: "an ended track", muted: false, readyState: "ended", ready: 2, announced: true, shows: false },
        { name: "no frame yet", muted: false, readyState: "live", ready: 1, announced: true, shows: false },
    ])("shows the video for $name: $shows", async ({ muted, readyState, ready, announced, shows }) => {
        const { addRemoteTile, registerRemoteVideo, remoteTiles, setRemoteMediaState } = await freshStage();
        addRemoteTile("a");
        registerRemoteVideo("a", videoShowing(streamOf(fakeTrack("video", { muted, readyState })), ready));

        setRemoteMediaState("a", { audio: true, video: announced });

        expect(remoteTiles[0]?.showsVideo).toBe(shows);
    });

    it("shows no video for a picture without a stream", async () => {
        const { addRemoteTile, registerRemoteVideo, remoteTiles, setRemoteMediaState } = await freshStage();
        addRemoteTile("a");
        registerRemoteVideo("a", videoShowing(null, 2));

        setRemoteMediaState("a", { audio: true, video: true });

        expect(remoteTiles[0]?.showsVideo).toBe(false);
    });

    it("refreshes the picture when the video loads data", async () => {
        const { addRemoteTile, registerRemoteVideo, remoteTiles } = await freshStage();
        addRemoteTile("a");
        const video = videoShowing(streamOf(fakeTrack("video")), 2);
        registerRemoteVideo("a", video);

        video.dispatchEvent(new Event("loadeddata"));

        expect(remoteTiles[0]?.showsVideo).toBe(true);
    });

    it("leaves a missing video or tile alone when refreshing", async () => {
        const { addRemoteTile, refreshPictureReady, registerRemoteVideo, remoteTiles } = await freshStage();
        addRemoteTile("a");
        registerRemoteVideo("b", videoShowing(streamOf(fakeTrack("video")), 2));

        refreshPictureReady("a");
        refreshPictureReady("b");

        expect(remoteTiles[0]?.showsVideo).toBe(false);
    });

    it("forgets the video and its listener when it is unregistered", async () => {
        const { addRemoteTile, registerRemoteVideo, remoteTiles, remoteVideoOf } = await freshStage();
        addRemoteTile("a");
        const video = videoShowing(streamOf(fakeTrack("video")), 2);

        registerRemoteVideo("a", video)();
        video.dispatchEvent(new Event("loadeddata"));

        expect([remoteVideoOf("a"), remoteTiles[0]?.showsVideo]).toEqual([undefined, false]);
    });
});

describe("agent tiles", () => {
    const tile = { name: "Game master", activity: "waiting" } as const;
    const dialed = { name: "Claude", activity: "present", sponsor: "Ada" } as const;

    it("CALL-47: an agent tile adds one tile beside the people on stage", async () => {
        const { addRemoteTile, showAgentTile, stageTileCount } = await freshStage();
        for (const person of ["a", "b", "c"]) addRemoteTile(person);
        const peopleOnly = stageTileCount();

        showAgentTile(tile);

        expect([peopleOnly, stageTileCount()]).toEqual([4, 5]);
    });

    it("CALL-47: shows every agent tile it is told beside four people, seven tiles with the quiz master and two dialed-in agents", async () => {
        const { addRemoteTile, showAgentTile, stageTileCount } = await freshStage();
        for (const person of ["a", "b", "c"]) addRemoteTile(person);

        showAgentTile(tile);
        showAgentTile(dialed, "agent-one");
        showAgentTile({ ...dialed, name: "Codex" }, "agent-two");

        expect(stageTileCount()).toBe(7);
    });

    it("CALL-47: leaves the participant count to people", async () => {
        vi.resetModules();
        const { showAgentTile } = await import("#lib/ui/stage.svelte.ts");
        const { participantCount, showParticipantCount } = await import("#lib/ui/status.svelte.ts");
        showParticipantCount(3);

        showAgentTile(tile);
        showAgentTile(dialed, "agent-one");

        expect(participantCount.count).toBe(3);
    });

    it("holds each tile under its key in the order shown until null takes it away", async () => {
        const { agentTiles, showAgentTile, stageTileCount } = await freshStage();

        showAgentTile(tile);
        showAgentTile(dialed, "agent-one");
        const shown = [...agentTiles.values()];
        showAgentTile(null);
        showAgentTile(null, "agent-one");

        expect([shown, agentTiles.size, stageTileCount()]).toEqual([[tile, dialed], 0, 1]);
    });

    it("shows a tile shown again under its key in place", async () => {
        const { agentTiles, showAgentTile } = await freshStage();

        showAgentTile(dialed, "agent-one");
        showAgentTile({ ...dialed, name: "Renamed" }, "agent-one");

        expect([...agentTiles.values()].map((shown) => shown.name)).toEqual(["Renamed"]);
    });
});

describe("feature view on the stage", () => {
    it("holds the view a feature shows until null clears it", async () => {
        const { showStage, stageSurface } = await freshStage();
        const view = (() => undefined) as unknown as FeatureView;

        showStage(view);
        const shown = stageSurface.view;
        showStage(null);

        expect([shown, stageSurface.view]).toEqual([view, null]);
    });
});

describe("an agent tile's figure", () => {
    const PATH = "/api/participation/figures/abc";
    const KEY = "agent-a1";

    function drawerOf() {
        const started: {
            host: HTMLElement;
            looks: AgentLooks;
            path: string | undefined;
            gestures: Readonly<Record<string, string>> | undefined;
            show: (figure: AgentFigure, reason?: string) => void;
            videoEnded: (code: string) => void;
            videoShown: () => void;
            stop: ReturnType<typeof vi.fn>;
            gesture: ReturnType<typeof vi.fn>;
            frame: ReturnType<typeof vi.fn>;
            framing: string | undefined;
            room: string | undefined;
            listen: ReturnType<typeof vi.fn>;
            speak: ReturnType<typeof vi.fn>;
            think: ReturnType<typeof vi.fn>;
            video: ReturnType<typeof vi.fn>;
        }[] = [];
        const drawer = (host: HTMLElement, looks: AgentLooks, reports: AgentLooksReports) => {
            const stop = vi.fn();
            const gesture = vi.fn();
            const frame = vi.fn();
            const listen = vi.fn();
            const speak = vi.fn();
            const think = vi.fn();
            const video = vi.fn();
            const { figure, framing } = looks;
            started.push({
                host,
                looks,
                path: figure?.path,
                gestures: figure?.gestures,
                room: figure?.room,
                framing,
                show: reports.figure,
                videoEnded: reports.videoEnded,
                videoShown: reports.videoShown,
                stop,
                gesture,
                frame,
                listen,
                speak,
                think,
                video,
            });
            return { stop, gesture, frame, listen, speak, think, video };
        };
        return { drawer, started };
    }

    it("CALL-56: shows the symbol with a ring while the drawer loads, and hides the symbol only when it is drawn", async () => {
        const { agentFigure, drawAgentFigures } = await freshStage();
        const { drawer, started } = drawerOf();
        drawAgentFigures(drawer);
        const host = document.createElement("div");

        agentFigure(host, { key: KEY, path: PATH });
        const loading = host.dataset.figure;
        started[0]?.show(AGENT_FIGURE.DRAWN);

        expect([loading, host.dataset.figure, started[0]?.host, started[0]?.path]).toEqual([
            AGENT_FIGURE.LOADING,
            AGENT_FIGURE.DRAWN,
            host,
            PATH,
        ]);
    });

    it("CALL-65: hands the paths of the persona's clips to the drawer with the figure's", async () => {
        const { agentFigure, drawAgentFigures } = await freshStage();
        const { drawer, started } = drawerOf();
        drawAgentFigures(drawer);

        agentFigure(document.createElement("div"), {
            key: KEY,
            path: PATH,
            gestures: { wave: "/api/participation/clips/def" },
        });

        expect(started[0]?.gestures).toEqual({ wave: "/api/participation/clips/def" });
    });

    it.each([
        { given: "a room", room: "/api/participation/persona-rooms/ghi" },
        { given: "no room", room: undefined },
    ])("CALL-80: hands the drawer the path of the persona's room, $given", async ({ room }) => {
        const { agentFigure, drawAgentFigures } = await freshStage();
        const { drawer, started } = drawerOf();
        drawAgentFigures(drawer);

        agentFigure(document.createElement("div"), { key: KEY, path: PATH, room });

        expect(started[0]?.room).toBe(room);
    });

    it("CALL-56: brings the symbol back when the drawer ends the figure", async () => {
        const { agentFigure, drawAgentFigures } = await freshStage();
        const { drawer, started } = drawerOf();
        drawAgentFigures(drawer);
        const host = document.createElement("div");
        agentFigure(host, { key: KEY, path: PATH });

        started[0]?.show(AGENT_FIGURE.ENDED);

        expect(host.dataset.figure).toBe(AGENT_FIGURE.ENDED);
    });

    it("CALL-56: keeps the reason the figure ended with on the tile and hands it to the ended hook with the tile's key", async () => {
        const { agentFigure, drawAgentFigures, onAgentFigureEnded } = await freshStage();
        const { drawer, started } = drawerOf();
        drawAgentFigures(drawer);
        const ended: [string, string][] = [];
        onAgentFigureEnded((key, reason) => void ended.push([key, reason]));
        const host = document.createElement("div");
        agentFigure(host, { key: KEY, path: PATH });
        const before = host.dataset.figureEnd;

        started[0]?.show(AGENT_FIGURE.ENDED, "lost");

        expect([before, host.dataset.figureEnd, ended]).toEqual([undefined, "lost", [[KEY, "lost"]]]);
    });

    it("CALL-56: takes the reason off the tile when the figure draws afresh", async () => {
        const { agentFigure, drawAgentFigures } = await freshStage();
        const { drawer, started } = drawerOf();
        drawAgentFigures(drawer);
        const host = document.createElement("div");
        const spot = agentFigure(host, { key: KEY, path: PATH });
        started[0]?.show(AGENT_FIGURE.ENDED, "slow");

        spot.update({ key: KEY, path: "/api/participation/figures/other" });

        expect([host.dataset.figure, host.dataset.figureEnd]).toEqual([AGENT_FIGURE.LOADING, undefined]);
    });

    it.each([
        ["no drawer", PATH, false],
        ["no path", undefined, true],
    ])("CALL-56: leaves the tile as it was with %s", async (_name, path, hasDrawer) => {
        const { agentFigure, drawAgentFigures } = await freshStage();
        const { drawer, started } = drawerOf();
        if (hasDrawer) drawAgentFigures(drawer);
        const host = document.createElement("div");

        agentFigure(host, { key: KEY, path: path }).destroy();

        expect([host.dataset.figure, started.length]).toEqual([undefined, 0]);
    });

    it("CALL-56: stops the figure once when the tile goes", async () => {
        const { agentFigure, drawAgentFigures } = await freshStage();
        const { drawer, started } = drawerOf();
        drawAgentFigures(drawer);
        const action = agentFigure(document.createElement("div"), { key: KEY, path: PATH });

        action.destroy();
        action.destroy();

        expect(started[0]?.stop).toHaveBeenCalledTimes(1);
    });

    it("CALL-56: stops the old figure and starts the new path afresh when the path changes", async () => {
        const { agentFigure, drawAgentFigures } = await freshStage();
        const { drawer, started } = drawerOf();
        drawAgentFigures(drawer);
        const host = document.createElement("div");
        const action = agentFigure(host, { key: KEY, path: PATH });
        started[0]?.show(AGENT_FIGURE.ENDED);

        action.update({ key: KEY, path: "/api/participation/figures/def" });

        expect([started[0]?.stop.mock.calls.length, started[1]?.path, host.dataset.figure]).toEqual([
            1,
            "/api/participation/figures/def",
            AGENT_FIGURE.LOADING,
        ]);
    });

    it("CALL-56: keeps the drawn figure when the same path arrives again", async () => {
        const { agentFigure, drawAgentFigures } = await freshStage();
        const { drawer, started } = drawerOf();
        drawAgentFigures(drawer);
        const host = document.createElement("div");
        const action = agentFigure(host, { key: KEY, path: PATH });
        started[0]?.show(AGENT_FIGURE.DRAWN);

        action.update({ key: KEY, path: PATH });

        expect([started.length, started[0]?.stop.mock.calls.length, host.dataset.figure]).toEqual([
            1,
            0,
            AGENT_FIGURE.DRAWN,
        ]);
    });

    const VIDEO = { path: "/api/participation/video/a1/me" };

    it("CALL-502: draws a tile with a video face and no figure, and hands the drawer the ICE servers", async () => {
        const { agentFigure, drawAgentFigures } = await freshStage();
        const { loadIceServers } = await import("#lib/call/mesh.ts");
        const servers = [{ urls: "ice-server-from-the-endpoint", username: "seat", credential: "secret" }];
        vi.stubGlobal("fetch", () => Promise.resolve(Response.json({ iceServers: servers })));
        onTestFinished(() => {
            vi.unstubAllGlobals();
        });
        await loadIceServers();
        const { drawer, started } = drawerOf();
        drawAgentFigures(drawer);
        const host = document.createElement("div");

        agentFigure(host, { key: KEY, video: VIDEO });

        expect([started[0]?.looks.video, started[0]?.looks.figure, host.dataset.figure]).toEqual([
            { path: VIDEO.path, iceServers: servers },
            undefined,
            AGENT_FIGURE.LOADING,
        ]);
    });

    it("CALL-503: hands a new video object on without drawing afresh, and nothing for the same one", async () => {
        const { agentFigure, drawAgentFigures } = await freshStage();
        const { drawer, started } = drawerOf();
        drawAgentFigures(drawer);
        const action = agentFigure(document.createElement("div"), { key: KEY, path: PATH });

        action.update({ key: KEY, path: PATH, video: VIDEO });
        action.update({ key: KEY, path: PATH, video: VIDEO });
        action.update({ key: KEY, path: PATH, video: { ...VIDEO } });
        action.update({ key: KEY, path: PATH });

        expect([started.length, started[0]?.stop.mock.calls.length]).toEqual([1, 0]);
        expect(started[0]?.video.mock.calls).toEqual([
            [{ path: VIDEO.path, iceServers: [] }],
            [{ path: VIDEO.path, iceServers: [] }],
            [undefined],
        ]);
    });

    it("CALL-503: stops the tile once neither a figure nor a face is left", async () => {
        const { agentFigure, drawAgentFigures } = await freshStage();
        const { drawer, started } = drawerOf();
        drawAgentFigures(drawer);
        const host = document.createElement("div");
        const action = agentFigure(host, { key: KEY, video: VIDEO });

        action.update({ key: KEY });

        expect([started[0]?.stop.mock.calls.length, host.dataset.figure]).toEqual([1, undefined]);
    });

    it("CALL-503: hands the code a face ended with to the video hook with the tile's key", async () => {
        const { agentFigure, drawAgentFigures, onAgentVideoEnded } = await freshStage();
        const { drawer, started } = drawerOf();
        drawAgentFigures(drawer);
        const ended: [string, string][] = [];
        onAgentVideoEnded((key, code) => void ended.push([key, code]));
        agentFigure(document.createElement("div"), { key: KEY, video: VIDEO });

        started[0]?.videoEnded("closed");

        expect(ended).toEqual([[KEY, "closed"]]);
    });

    it("CALL-517: tells the video hook that a face is drawn, under the tile's key", async () => {
        const { agentFigure, drawAgentFigures, onAgentVideoShown } = await freshStage();
        const { drawer, started } = drawerOf();
        drawAgentFigures(drawer);
        const drawnUnder: string[] = [];
        onAgentVideoShown((key) => void drawnUnder.push(key));
        agentFigure(document.createElement("div"), { key: KEY, video: VIDEO });

        started[0]?.videoShown();

        expect(drawnUnder).toEqual([KEY]);
    });

    it("CALL-56: takes the figure away when the path goes", async () => {
        const { agentFigure, drawAgentFigures } = await freshStage();
        const { drawer, started } = drawerOf();
        drawAgentFigures(drawer);
        const host = document.createElement("div");
        const action = agentFigure(host, { key: KEY, path: PATH });

        action.update({ key: KEY, path: undefined });

        expect([started[0]?.stop.mock.calls.length, started.length, host.dataset.figure]).toEqual([1, 1, undefined]);
    });
    it("CALL-64: plays a gesture on the figure drawn for the tile key", async () => {
        const { agentFigure, drawAgentFigures, gestureAgentFigure } = await freshStage();
        const { drawer, started } = drawerOf();
        drawAgentFigures(drawer);
        agentFigure(document.createElement("div"), { key: KEY, path: PATH });
        agentFigure(document.createElement("div"), { key: "agent-a2", path: PATH });

        gestureAgentFigure(KEY, "wave");

        expect([started[0]?.gesture.mock.calls, started[1]?.gesture.mock.calls]).toEqual([[["wave"]], []]);
    });

    it("CALL-64: drops a gesture for a tile that has no figure and for one whose figure went", async () => {
        const { agentFigure, drawAgentFigures, gestureAgentFigure } = await freshStage();
        const { drawer, started } = drawerOf();
        drawAgentFigures(drawer);
        agentFigure(document.createElement("div"), { key: KEY, path: PATH }).destroy();

        gestureAgentFigure("agent-none", "wave");
        gestureAgentFigure(KEY, "wave");

        expect(started[0]?.gesture).not.toHaveBeenCalled();
    });

    it("CALL-77: takes a framing on the figure drawn for the tile key, and drops one for a tile without a figure", async () => {
        const { agentFigure, drawAgentFigures, frameAgentFigure } = await freshStage();
        const { drawer, started } = drawerOf();
        drawAgentFigures(drawer);
        agentFigure(document.createElement("div"), { key: KEY, path: PATH });
        agentFigure(document.createElement("div"), { key: "agent-a2", path: PATH });

        frameAgentFigure(KEY, "fullBody");
        frameAgentFigure("agent-none", "face");

        expect([started[0]?.frame.mock.calls, started[1]?.frame.mock.calls]).toEqual([[["fullBody"]], []]);
    });

    it("CALL-78: draws a figure in the framing its tile names from its first frame", async () => {
        const { agentFigure, drawAgentFigures } = await freshStage();
        const { drawer, started } = drawerOf();
        drawAgentFigures(drawer);

        agentFigure(document.createElement("div"), { key: KEY, path: PATH, framing: "upperBody" });

        expect(started[0]?.framing).toBe("upperBody");
    });

    it("CALL-67: makes the figure drawn for the tile key speak each sentence and stop, and drops one for a tile without a figure", async () => {
        const { agentFigure, drawAgentFigures, speakAgentFigure } = await freshStage();
        const { drawer, started } = drawerOf();
        drawAgentFigures(drawer);
        agentFigure(document.createElement("div"), { key: KEY, path: PATH });
        agentFigure(document.createElement("div"), { key: "agent-a2", path: PATH });
        const sentence = { voice: {} as AudioNode, mood: "happy" };

        speakAgentFigure(KEY, sentence);
        speakAgentFigure(KEY, null);
        speakAgentFigure("agent-none", sentence);

        expect([started[0]?.speak.mock.calls, started[1]?.speak.mock.calls]).toEqual([[[sentence], [null]], []]);
    });

    it("CALL-68: shows the thinking of the agent of the tile key on its figure, and its end", async () => {
        const { agentFigure, drawAgentFigures, thinkAgentFigure } = await freshStage();
        const { drawer, started } = drawerOf();
        drawAgentFigures(drawer);
        agentFigure(document.createElement("div"), { key: KEY, path: PATH });
        agentFigure(document.createElement("div"), { key: "agent-a2", path: PATH });

        thinkAgentFigure(KEY, true);
        thinkAgentFigure(KEY, false);

        expect([started[0]?.think.mock.calls, started[1]?.think.mock.calls]).toEqual([[[true], [false]], []]);
    });

    it("CALL-68: a figure drawn on a tile whose agent thinks starts thinking, and none once its tile went", async () => {
        const { agentFigure, drawAgentFigures, thinkAgentFigure, showAgentTile } = await freshStage();
        const { drawer, started } = drawerOf();
        drawAgentFigures(drawer);
        thinkAgentFigure(KEY, true);
        agentFigure(document.createElement("div"), { key: KEY, path: PATH }).destroy();
        showAgentTile(null, KEY);
        agentFigure(document.createElement("div"), { key: KEY, path: PATH });

        expect([started[0]?.think.mock.calls, started[1]?.think.mock.calls]).toEqual([[[true]], []]);
    });

    // The tiles the layout and the tile list render, by the ids the stage names them with.
    function tilesOnThePage(...ids: string[]) {
        document.body.replaceChildren(...ids.map((id) => Object.assign(document.createElement("div"), { id })));
        return (id: string) => document.getElementById(id);
    }

    function agentTile(activity: (typeof AGENT_ACTIVITY)[keyof typeof AGENT_ACTIVITY]) {
        return { name: "Ada", activity, figure: PATH };
    }

    it("CALL-66: turns every figure toward the one who speaks, keeps it there while a second joins in, and toward nobody in silence", async () => {
        const stage = await freshStage();
        const { drawer, started } = drawerOf();
        stage.drawAgentFigures(drawer);
        stage.addRemoteTile("p1");
        stage.addRemoteTile("p2");
        const tile = tilesOnThePage(stage.tileIdOf("p1"), stage.tileIdOf("p2"));
        stage.agentFigure(document.createElement("div"), { key: KEY, path: PATH });
        stage.agentFigure(document.createElement("div"), { key: "agent-a2", path: PATH });

        stage.setRemoteSpeaking("p2", true);
        stage.setRemoteSpeaking("p1", true);
        stage.setRemoteSpeaking("p2", false);
        stage.setRemoteSpeaking("p1", false);

        const turns = [[tile("container-p2")], [tile("container-p1")], [null]];
        expect([started[0]?.listen.mock.calls, started[1]?.listen.mock.calls]).toEqual([turns, turns]);
    });

    it("CALL-66: turns a figure toward the person's own tile while they speak", async () => {
        const stage = await freshStage();
        const { drawer, started } = drawerOf();
        stage.drawAgentFigures(drawer);
        const tile = tilesOnThePage(stage.OWN_TILE_ID);
        stage.agentFigure(document.createElement("div"), { key: KEY, path: PATH });

        stage.setOwnSpeaking(true);
        stage.setOwnSpeaking(false);

        expect(started[0]?.listen.mock.calls).toEqual([[tile(stage.OWN_TILE_ID)], [null]]);
    });

    it("CALL-66: turns the other figures toward a speaking agent's tile, never the agent's own figure", async () => {
        const stage = await freshStage();
        const { drawer, started } = drawerOf();
        stage.drawAgentFigures(drawer);
        const tile = tilesOnThePage(stage.tileIdOf(KEY), stage.tileIdOf("agent-a2"));
        stage.agentFigure(document.createElement("div"), { key: KEY, path: PATH });
        stage.agentFigure(document.createElement("div"), { key: "agent-a2", path: PATH });

        stage.showAgentTile(agentTile(AGENT_ACTIVITY.SPEAKING), KEY);

        expect([started[0]?.listen.mock.calls, started[1]?.listen.mock.calls]).toEqual([
            [],
            [[tile(stage.tileIdOf(KEY))]],
        ]);
    });

    it("CALL-66: turns a figure toward nobody when the speaking person mutes or leaves", async () => {
        const stage = await freshStage();
        const { drawer, started } = drawerOf();
        stage.drawAgentFigures(drawer);
        stage.addRemoteTile("p1");
        stage.addRemoteTile("p2");
        const tile = tilesOnThePage(stage.tileIdOf("p1"), stage.tileIdOf("p2"));
        stage.agentFigure(document.createElement("div"), { key: KEY, path: PATH });

        stage.setRemoteSpeaking("p1", true);
        stage.setRemoteMediaState("p1", { audio: false, video: true });
        stage.setRemoteSpeaking("p2", true);
        stage.removeRemoteTile("p2");

        expect(started[0]?.listen.mock.calls).toEqual([[tile("container-p1")], [null], [tile("container-p2")], [null]]);
    });

    it("CALL-66: turns a figure drawn while someone speaks toward them at once", async () => {
        const stage = await freshStage();
        const { drawer, started } = drawerOf();
        stage.drawAgentFigures(drawer);
        stage.addRemoteTile("p1");
        const tile = tilesOnThePage(stage.tileIdOf("p1"));
        stage.setRemoteSpeaking("p1", true);

        stage.agentFigure(document.createElement("div"), { key: KEY, path: PATH });

        expect(started[0]?.listen.mock.calls).toEqual([[tile("container-p1")]]);
    });
});
