import type { FeatureCore } from "#lib/call/feature-port.ts";

/** The stage slots of a fake core for a feature that shows nothing on the stage and places no tile. */
export const NO_STAGE: Pick<FeatureCore, "showStage" | "placeTiles" | "releaseTiles"> = {
    showStage: () => undefined,
    placeTiles: () => [],
    releaseTiles: () => undefined,
};
