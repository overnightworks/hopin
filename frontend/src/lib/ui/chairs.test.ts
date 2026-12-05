import { describe, expect, it } from "vitest";
import type { TileSpot } from "#lib/call/feature-port.ts";
import { chairStyle } from "./chairs.ts";

const FRAME = { x: 0, y: 0, w: 400, h: 300 };
const SPOT: TileSpot = { participantId: "p1", rect: { x: 30, y: 50, w: 100, h: 80 }, radius: null };
const NO_SHIFT = { x: 0, y: 0 };

describe("ST-24: the style of a tile at a chair", () => {
    it("fills the spot's rectangle and is the ellipse inscribed in it when it has no corners", () => {
        expect(chairStyle(SPOT, FRAME, NO_SHIFT)).toBe(
            "left:30px;top:50px;width:100px;height:80px;border-radius:50%;clip-path:none",
        );
    });

    it("takes the four corner radii in the order top-left, top-right, bottom-right, bottom-left", () => {
        const spot = { ...SPOT, radius: { tl: 1, tr: 2, br: 3.5, bl: 0 } };

        expect(chairStyle(spot, FRAME, NO_SHIFT)).toContain("border-radius:1px 2px 3.5px 0px");
    });

    it("moves to the tiles' own origin by the shift, which is where the stage view lies from it", () => {
        expect(chairStyle(SPOT, FRAME, { x: 8, y: 116 })).toContain("left:38px;top:166px;");
    });

    it("clips the part that lies beyond the frame, each side by how far it reaches out, in the tile's own terms", () => {
        const spot = { ...SPOT, rect: { x: -10, y: 250, w: 100, h: 80 } };

        expect(chairStyle(spot, FRAME, { x: 8, y: 116 })).toContain("clip-path:inset(0px 0px 30px 10px)");
    });

    it("clips a tile that lies wholly beyond the frame to nothing", () => {
        const spot = { ...SPOT, rect: { x: 500, y: 10, w: 100, h: 80 } };

        expect(chairStyle(spot, FRAME, NO_SHIFT)).toContain("clip-path:inset(0px 200px 0px 0px)");
    });
});
