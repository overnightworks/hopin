import type { FeatureCore } from "#lib/call/feature-port.ts";

/** The stage slots of a fake core for a feature that shows nothing on the stage, places no tile and marks none. */
export const NO_STAGE: Pick<FeatureCore, "showStage" | "placeTiles" | "showHearingMarks"> = {
    showHearingMarks: () => undefined,
    showStage: () => undefined,
    placeTiles: () => [],
};
