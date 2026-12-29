import type { FeatureCore } from "#lib/call/feature-port.ts";

/** The slots of a fake core for a feature that does none of the stage's work: it shows nothing on the stage, places no tile, marks none and does nothing when the session changes. */
export const INERT_SLOTS: Pick<
    FeatureCore,
    | "showStage"
    | "placeTiles"
    | "showHearingMarks"
    | "onSessionLive"
    | "onSessionDown"
    | "onSessionLost"
    | "isSessionLive"
    | "onAgentVideoShown"
    | "onAgentVideoEnded"
> = {
    showHearingMarks: () => undefined,
    showStage: () => undefined,
    placeTiles: () => [],
    onSessionLive: () => undefined,
    onSessionDown: () => undefined,
    onSessionLost: () => undefined,
    isSessionLive: () => true,
    onAgentVideoShown: () => undefined,
    onAgentVideoEnded: () => undefined,
};
