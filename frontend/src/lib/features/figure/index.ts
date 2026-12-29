import {
    AGENT_FIGURE,
    type AgentFigure,
    type AgentFigureHandle,
    type AgentLooks,
    type AgentLooksReports,
    type AgentVideoLook,
    type FeatureCore,
} from "#lib/call/feature-port.ts";
import { FIGURE_END, VIDEO_END } from "#lib/features/participation/wire.ts";
import {
    preload,
    show,
    type FigureFraming,
    type FigureGesture,
    type FigureMood,
    type Look,
    type LookEnd,
    type LookReport,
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

// A video look ends only as `unloaded` or `closed`: the other ends are a figure's.
const VIDEO_ENDING: Record<LookEnd, VIDEO_END> = {
    unloaded: VIDEO_END.UNLOADED,
    closed: VIDEO_END.CLOSED,
    unsupported: VIDEO_END.CLOSED,
    refused: VIDEO_END.CLOSED,
    lost: VIDEO_END.CLOSED,
    slow: VIDEO_END.CLOSED,
};

/** The looks of one tile as figure's step takes them, and what its reports say of the tile. That a face is drawn and that it ended are told for the face the step was last handed alone. */
function tileLooks({ figure, video }: AgentLooks, reports: AgentLooksReports) {
    const figureLook: Look | undefined = figure && { kind: "figure", ...figure };
    let videoLook: Look | undefined;
    let stated: AgentFigure | undefined;
    const state = (next: AgentFigure, reason?: string) => {
        stated = next;
        reports.figure(next, reason);
    };
    const ordered = (next: AgentVideoLook | undefined) => {
        videoLook = next && { kind: "video", ...next };
        return [videoLook, figureLook].filter((look) => look !== undefined);
    };
    const onReport = (told: LookReport) => {
        if (told.state === "shown") {
            state(AGENT_FIGURE.DRAWN);
            if (told.look === videoLook) reports.videoShown();
        } else if (told.state === "none") {
            if (stated !== AGENT_FIGURE.ENDED) state(AGENT_FIGURE.ENDED);
        } else if (told.look.kind === "figure") {
            state(AGENT_FIGURE.ENDED, ENDING[told.reason]);
        } else {
            if (told.look === videoLook) reports.videoEnded(VIDEO_ENDING[told.reason]);
            // Whatever is left loads now; where nothing is, `none` follows at once.
            if (told.wasShown) state(AGENT_FIGURE.LOADING);
        }
    };
    return { first: ordered(video), ordered, onReport };
}

// The looks of one tile, drawn into an element of its own that holds nothing but what the step adds to it. A gesture,
// framing or mood that figure does not know is dropped by figure itself, so the page checks none.
function drawFigure(videoLayer: HTMLElement, looks: AgentLooks, reports: AgentLooksReports): AgentFigureHandle {
    const host = document.createElement("div");
    host.className = "figure-host";
    videoLayer.prepend(host);
    const { first, ordered, onReport } = tileLooks(looks, reports);
    const look = show(host, first, { onReport });
    // The agent's voice comes from HopIn's sound, so the face makes none, set before the step's first try.
    look.mute(true);
    const frame = (name: string) => {
        look.frame(name as FigureFraming);
    };
    if (looks.framing !== undefined) frame(looks.framing);
    return {
        stop: () => {
            look.dispose();
            host.remove();
        },
        video: (video) => {
            look.order(ordered(video));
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
