// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { LookEnd, LookHandle, LookReport, preload, show } from "overnightworks-figure/look";
import { AGENT_FIGURE, type AgentFigure, type AgentFigureDrawer, type FeatureCore } from "#lib/call/feature-port.ts";
import { FIGURE_END } from "#lib/features/participation/wire.ts";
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
}

async function drawn({ gestures, framing, room }: Tile = {}) {
    const drawer = await installedDrawer();
    const videoLayer = document.createElement("div");
    const symbol = document.createElement("span");
    videoLayer.append(symbol);
    const shown: AgentFigure[] = [];
    // The reason each report gave, undefined for none.
    const reasons: (string | undefined)[] = [];
    const figure = drawer(
        videoLayer,
        FIGURE_PATH,
        (state, reason) => {
            shown.push(state);
            reasons.push(reason);
        },
        gestures,
        framing,
        room,
    );
    const [call] = step.show.mock.calls;
    if (call === undefined) throw new Error("no look was shown");
    const [host, looks, options] = call;
    const tell = (report: LookReport) => options?.onReport?.(report);
    return { ...figure, videoLayer, symbol, host, looks, tell, shown, reasons };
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
