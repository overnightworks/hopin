import {
    AGENT_FIGURE,
    type AgentFigure,
    type AgentFigureHandle,
    type AgentGestureClips,
    type FeatureCore,
} from "#lib/call/feature-port.ts";
import { FIGURE_END } from "#lib/features/participation/wire.ts";
import {
    preload,
    show,
    type FigureFraming,
    type FigureGesture,
    type FigureMood,
    type LookEnd,
} from "overnightworks-figure/look";

// Exhaustive, so an ending figure adds stops the type check instead of reaching the report.
const ENDING: Record<Exclude<LookEnd, "closed">, FIGURE_END> & Record<"closed", undefined> = {
    unsupported: FIGURE_END.UNSUPPORTED,
    refused: FIGURE_END.REFUSED,
    lost: FIGURE_END.LOST,
    slow: FIGURE_END.SLOW,
    unloaded: FIGURE_END.UNLOADED,
    // Only a video look ends so, and CALL-56's codes are a figure's.
    closed: undefined,
};

// One figure on one tile, drawn into an element of its own that holds nothing but what the step adds to it. A gesture,
// framing or mood that figure does not know is dropped by figure itself, so the page checks none.
function drawFigure(
    videoLayer: HTMLElement,
    path: string,
    report: (figure: AgentFigure, reason?: string) => void,
    gestures?: AgentGestureClips,
    framing?: string,
    room?: string,
): AgentFigureHandle {
    const host = document.createElement("div");
    host.className = "figure-host";
    videoLayer.prepend(host);
    const look = show(host, [{ kind: "figure", path, gestures, room }], {
        onReport: (told) => {
            if (told.state === "shown") report(AGENT_FIGURE.DRAWN);
            else if (told.state === "ended") report(AGENT_FIGURE.ENDED, ENDING[told.reason]);
        },
    });
    const frame = (name: string) => {
        look.frame(name as FigureFraming);
    };
    if (framing !== undefined) frame(framing);
    return {
        stop: () => {
            look.dispose();
            host.remove();
        },
        gesture: (name) => {
            look.gesture(name as FigureGesture);
        },
        frame,
        listen: (speaker) => {
            look.listen(speaker);
        },
        speak: (sentence) => {
            look.speak(sentence === null ? null : { ...sentence, mood: sentence.mood as FigureMood | undefined });
        },
        think: (working) => {
            look.think(working);
        },
    };
}

export function install(core: FeatureCore): Promise<void> {
    preload("figure");
    core.drawAgentFigures(drawFigure);
    return Promise.resolve();
}
