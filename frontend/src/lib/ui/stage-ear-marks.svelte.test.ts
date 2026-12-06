// @vitest-environment jsdom
import { describe, expect, it } from "vitest";

import { freshStage } from "./stage.fixture.ts";

describe("ear marks", () => {
    const mark = { key: "agent-a1", agent: "Claude" };

    it("CALL-359: shows a mark that arrives before its tile when the tile arrives, and drops it with the tile", async () => {
        const { addRemoteTile, hearingMarksOf, removeRemoteTile, showHearingMarks } = await freshStage();

        showHearingMarks("a", [mark]);
        addRemoteTile("a");
        const withTile = hearingMarksOf("a");
        removeRemoteTile("a");

        expect([withTile, hearingMarksOf("a")]).toEqual([[mark], []]);
    });

    it("CALL-359: keeps the own tile's marks apart from every person's and takes them away with an empty list", async () => {
        const { hearingMarksOf, showHearingMarks } = await freshStage();
        showHearingMarks(null, [mark]);
        showHearingMarks("a", [mark]);

        showHearingMarks(null, []);

        expect([hearingMarksOf(null), hearingMarksOf("a")]).toEqual([[], [mark]]);
    });

    it.each([
        ["a width not yet measured", undefined, false, false],
        ["a tile too narrow for the pill", 96, false, true],
        ["a tile wide enough for the pill", 97, false, false],
    ])("CALL-365: %s", async (_case, width, placed, compact) => {
        const { isCompactEarMark } = await freshStage();

        expect(isCompactEarMark(width, placed)).toBe(compact);
    });
});
