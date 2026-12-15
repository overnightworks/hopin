import type { FeatureCore } from "#lib/call/feature-port.ts";

/** The slots of a fake core for a feature that does none of the stage's work: it shows nothing on the stage, places no tile, marks none and sends nothing again when the session turns live. */
export const INERT_SLOTS: Pick<FeatureCore, "showStage" | "placeTiles" | "showHearingMarks" | "onSessionLive"> = {
    showHearingMarks: () => undefined,
    showStage: () => undefined,
    placeTiles: () => [],
    onSessionLive: () => undefined,
};
