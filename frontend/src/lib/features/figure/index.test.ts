// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Look, LookEnd, LookHandle, LookReport, preload, show } from "overnightworks-figure/look";
import {
    AGENT_FIGURE,
    type AgentFigure,
    type AgentFigureDrawer,
    type AgentVideoLook,
    type FeatureCore,
} from "#lib/call/feature-port.ts";
import { FIGURE_END, VIDEO_END } from "#lib/features/participation/wire.ts";
import { install } from "./index.ts";

// figure owns the look step and proves it; what hopin owns is what it hands the step and what it does with a report.
const step = vi.hoisted(() => ({ show: vi.fn<typeof show>(), preload: vi.fn<typeof preload>() }));
vi.mock("overnightworks-figure/look", () => step);

const FIGURE_PATH = "/api/participation/figures/abc";

function fakeHandle() {
    return {
        think: vi.fn<LookHandle["think"]>(),
        listen: vi.fn<LookHandle["listen"]>(),
        speak: vi.fn<LookHandle["speak"]>(),
        gesture: vi.fn<LookHandle["gesture"]>(),
        frame: vi.fn<LookHandle["frame"]>(),
        order: vi.fn<LookHandle["order"]>(),
        mute: vi.fn<LookHandle["mute"]>(),
        dispose: vi.fn<LookHandle["dispose"]>(),
    };
}

let look = fakeHandle();

beforeEach(() => {
    vi.resetAllMocks();
    look = fakeHandle();
    step.show.mockReturnValue(look);
});

async function installedDrawer(): Promise<AgentFigureDrawer> {
    let drawer: AgentFigureDrawer | undefined;
    await install({
        drawAgentFigures: (given: AgentFigureDrawer) => {
            drawer = given;
        },
    } as unknown as FeatureCore);
    if (drawer === undefined) throw new Error("install registered no drawer");
    return drawer;
}

interface Tile {
    gestures?: Record<string, string>;
    framing?: string;
    room?: string;
    video?: AgentVideoLook;
    noFigure?: boolean;
}

const VIDEO = { path: "/api/participation/video/a1/me", iceServers: [{ urls: "ice-server-of-the-call" }] };
const VIDEO_LOOK = { kind: "video", ...VIDEO };

async function drawn({ gestures, framing, room, video, noFigure }: Tile = {}) {
    const drawer = await installedDrawer();
    const videoLayer = document.createElement("div");
    const symbol = document.createElement("span");
    videoLayer.append(symbol);
    const shown: AgentFigure[] = [];
    // The reason each report gave, undefined for none.
    const reasons: (string | undefined)[] = [];
    const videoEnds: string[] = [];
    const videoShows: number[] = [];
    const figure = drawer(
        videoLayer,
        { ...(!noFigure && { figure: { path: FIGURE_PATH, gestures, room } }), video, framing },
        {
            figure: (state, reason) => {
                shown.push(state);
                reasons.push(reason);
            },
            videoEnded: (code) => void videoEnds.push(code),
            videoShown: () => void videoShows.push(1),
        },
    );
    const [call] = step.show.mock.calls;
    if (call === undefined) throw new Error("no look was shown");
    const [host, looks, options] = call;
    const tell = (report: LookReport) => options?.onReport?.(report);
    return { ...figure, videoLayer, symbol, host, looks, tell, shown, reasons, videoEnds, videoShows };
}

/** The look of `kind` among those the step was last handed. */
function lookOf(looks: readonly Look[], kind: Look["kind"]): Look {
    const found = looks.find((candidate) => candidate.kind === kind);
    if (found === undefined) throw new Error(`no ${kind} look`);
    return found;
}

describe("a figure on an agent's tile", () => {
    it("preloads the figure look when the feature is installed, before any figure is drawn", async () => {
        await installedDrawer();

        expect(step.preload.mock.calls).toEqual([["figure"]]);
        expect(step.show).not.toHaveBeenCalled();
    });

    it("CALL-56: shows the look in an element of its own below the symbol", async () => {
        const { videoLayer, symbol, host } = await drawn();

        expect([...videoLayer.children]).toEqual([host, symbol]);
        expect(host.childElementCount).toBe(0);
    });

    it.each<[string, Tile]>([
        ["CALL-56: the figure's address alone", {}],
        ["CALL-65: each clip's address under the gesture it replaces", { gestures: { wave: "/clips/def" } }],
        ["CALL-80: the room's address", { room: "/persona-rooms/ghi" }],
    ])("hands the look step %s", async (_name, tile) => {
        const { looks } = await drawn(tile);

        expect(looks).toEqual([{ kind: "figure", path: FIGURE_PATH, gestures: tile.gestures, room: tile.room }]);
    });

    it.each<[string, Tile, string[][]]>([
        ["the framing the tile carried", { framing: "upperBody" }, [["upperBody"]]],
        ["no framing for a tile that carries none", {}, []],
    ])("CALL-78: hands the look %s", async (_name, tile, framings) => {
        await drawn(tile);

        expect(look.frame.mock.calls).toEqual(framings);
    });

    it("CALL-56: reports drawn once the step says the look is shown", async () => {
        const { tell, looks, shown, reasons } = await drawn();
        const [figure] = looks;
        if (figure === undefined) throw new Error("no look");

        tell({ state: "shown", look: figure, carriesVoice: false });

        expect([shown, reasons]).toEqual([[AGENT_FIGURE.DRAWN], [undefined]]);
    });

    it.each<[LookEnd, boolean, FIGURE_END | undefined]>([
        ["unsupported", true, FIGURE_END.UNSUPPORTED],
        ["refused", true, FIGURE_END.REFUSED],
        ["lost", true, FIGURE_END.LOST],
        ["slow", true, FIGURE_END.SLOW],
        ["unloaded", true, FIGURE_END.UNLOADED],
        ["unloaded", false, FIGURE_END.UNLOADED],
        ["closed", true, undefined],
    ])(
        "CALL-56: reports a look that ended as %s, shown before: %s, with the reason %s, and nothing more for none",
        async (end, wasShown, reason) => {
            const { tell, looks, shown, reasons } = await drawn();
            const [figure] = looks;
            if (figure === undefined) throw new Error("no look");

            tell({ state: "ended", look: figure, reason: end, wasShown });
            tell({ state: "none" });

            expect([shown, reasons]).toEqual([[AGENT_FIGURE.ENDED], [reason]]);
        },
    );

    it("CALL-502, CALL-504: hands the step the video look before the figure, muted before anything else", async () => {
        const { looks } = await drawn({ video: VIDEO, framing: "upperBody" });

        expect(looks).toEqual([VIDEO_LOOK, { kind: "figure", path: FIGURE_PATH }]);
        expect(look.mute.mock.calls).toEqual([[true]]);
        expect(look.mute.mock.invocationCallOrder[0]).toBeLessThan(look.frame.mock.invocationCallOrder[0] ?? 0);
    });

    it("CALL-502: hands the step a video look alone for a tile without a figure", async () => {
        const { looks } = await drawn({ video: VIDEO, noFigure: true });

        expect(looks).toEqual([VIDEO_LOOK]);
    });

    it("CALL-503: orders a new video look ahead of the same figure look", async () => {
        const { video, looks } = await drawn({ video: VIDEO });
        const next = { ...VIDEO, path: "/api/participation/video/a1/other" };

        video(next);

        const [[ordered] = []] = look.order.mock.calls;
        expect(ordered).toEqual([
            { kind: "video", ...next },
            { kind: "figure", path: FIGURE_PATH },
        ]);
        expect(ordered?.[1]).toBe(looks[1]);
    });

    it("CALL-503: orders the figure alone when the video look is gone", async () => {
        const { video, looks } = await drawn({ video: VIDEO });

        video(undefined);

        expect(look.order.mock.calls).toEqual([[[looks[1]]]]);
    });

    it.each<[LookEnd, VIDEO_END]>([
        ["unloaded", VIDEO_END.UNLOADED],
        ["closed", VIDEO_END.CLOSED],
    ])("CALL-502: sends the video's code alone for a face that ended as %s before it was shown", async (end, code) => {
        const { tell, looks, shown, videoEnds } = await drawn({ video: VIDEO });
        tell({ state: "shown", look: lookOf(looks, "figure"), carriesVoice: false });

        tell({ state: "ended", look: lookOf(looks, "video"), reason: end, wasShown: false });

        expect([shown, videoEnds]).toEqual([[AGENT_FIGURE.DRAWN], [code]]);
    });

    it("CALL-503: says the tile loads again when a shown face ends, and ends it when nothing is left", async () => {
        const { tell, looks, shown, videoEnds } = await drawn({ video: VIDEO });
        tell({ state: "shown", look: lookOf(looks, "video"), carriesVoice: true });

        tell({ state: "ended", look: lookOf(looks, "video"), reason: "closed", wasShown: true });
        tell({ state: "none" });

        expect([shown, videoEnds]).toEqual([
            [AGENT_FIGURE.DRAWN, AGENT_FIGURE.LOADING, AGENT_FIGURE.ENDED],
            [VIDEO_END.CLOSED],
        ]);
    });

    it("CALL-502: ends a tile whose face alone ended before it was shown", async () => {
        const { tell, looks, shown } = await drawn({ video: VIDEO, noFigure: true });

        tell({ state: "ended", look: lookOf(looks, "video"), reason: "closed", wasShown: false });
        tell({ state: "none" });

        expect(shown).toEqual([AGENT_FIGURE.ENDED]);
    });

    it("CALL-503: sends nothing for the late end of a replaced face, which still leaves the tile", async () => {
        const { tell, looks, video, shown, videoEnds } = await drawn({ video: VIDEO });
        tell({ state: "shown", look: lookOf(looks, "video"), carriesVoice: true });
        video({ ...VIDEO });

        tell({ state: "ended", look: lookOf(looks, "video"), reason: "closed", wasShown: true });

        expect([shown, videoEnds]).toEqual([[AGENT_FIGURE.DRAWN, AGENT_FIGURE.LOADING], []]);
    });

    it("CALL-517: says the face is drawn once per look that shows, and nothing for the figure", async () => {
        const { tell, looks, videoShows } = await drawn({ video: VIDEO });
        tell({ state: "shown", look: lookOf(looks, "figure"), carriesVoice: false });
        const beforeTheFace = videoShows.length;

        tell({ state: "shown", look: lookOf(looks, "video"), carriesVoice: true });

        expect([beforeTheFace, videoShows.length]).toEqual([0, 1]);
    });

    it("CALL-517: says nothing for a face that is no longer the tile's", async () => {
        const { tell, looks, video, videoShows } = await drawn({ video: VIDEO });
        video({ ...VIDEO });

        tell({ state: "shown", look: lookOf(looks, "video"), carriesVoice: true });

        expect(videoShows).toEqual([]);
    });

    it("CALL-517: says again that the face is drawn when a new one is drawn after the first ended", async () => {
        const { tell, looks, video, videoShows } = await drawn({ video: VIDEO });
        tell({ state: "shown", look: lookOf(looks, "video"), carriesVoice: true });
        tell({ state: "ended", look: lookOf(looks, "video"), reason: "closed", wasShown: true });
        video({ ...VIDEO });
        const [[ordered] = []] = look.order.mock.calls;
        if (ordered === undefined) throw new Error("no new order");

        tell({ state: "shown", look: lookOf(ordered, "video"), carriesVoice: true });

        expect(videoShows).toHaveLength(2);
    });

    it("CALL-56: stop ends the look once and takes its element off the page", async () => {
        const { stop, videoLayer, symbol } = await drawn();

        stop();

        expect(look.dispose).toHaveBeenCalledTimes(1);
        expect([...videoLayer.children]).toEqual([symbol]);
    });

    it("CALL-64: passes a gesture on to the look", async () => {
        const { gesture } = await drawn();

        gesture("wave");

        expect(look.gesture.mock.calls).toEqual([["wave"]]);
    });

    it("CALL-77: passes a framing on to the look", async () => {
        const { frame } = await drawn();

        frame("fullBody");

        expect(look.frame.mock.calls).toEqual([["fullBody"]]);
    });

    it("CALL-66: passes each speaker on to the look, and nobody", async () => {
        const { listen } = await drawn();
        const speaker = document.createElement("div");

        listen(speaker);
        listen(null);

        expect(look.listen.mock.calls).toEqual([[speaker], [null]]);
    });

    it("CALL-67: passes each sentence on with its voice and mood, and its end", async () => {
        const { speak } = await drawn();
        const voice = {} as AudioNode;

        speak({ voice, mood: "happy" });
        speak({ voice });
        speak(null);

        expect(look.speak.mock.calls).toEqual([[{ voice, mood: "happy" }], [{ voice }], [null]]);
    });

    it("CALL-466: passes on the sounds of a sentence with the read of its played seconds", async () => {
        const { speak } = await drawn();
        const sounds = { sounds: [{ ipa: "a", start: 0, end: 1 }], played: () => 0.5 };

        speak({ voice: {} as AudioNode, sounds });

        expect(look.speak.mock.calls[0]?.[0]).toHaveProperty("sounds", sounds);
    });

    it("CALL-68: passes on that the agent thinks, and that it stopped", async () => {
        const { think } = await drawn();

        think(true);
        think(false);

        expect(look.think.mock.calls).toEqual([[true], [false]]);
    });
});
