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

    const wordy = { ...mark, notHearingReason: "kein Zugang zum Sprachdienst" };
    const sized = (width: number | undefined, height: number | undefined) => ({ width, height, placed: false });

    it.each([
        ["a tile not yet measured shows the pill", sized(undefined, undefined), [wordy], false],
        ["a tile too narrow for the pill shows the ear", sized(96, 300), [mark], true],
        ["a tile wide enough for the pill shows it", sized(97, 300), [mark], false],
        ["a tile at a chair shows the ear", { ...sized(400, 300), placed: true }, [mark], true],
        ["a short narrow tile shows the ear even without a reason", sized(183, 103), [mark], true],
        ["a tall narrow tile holds the longest reason", sized(184, 168), [wordy], false],
        ["two reasons outgrow the same tile", sized(184, 168), [wordy, wordy], true],
        ["three bare marks fit a tall enough tile", sized(184, 174), [mark, mark, mark], false],
        ["three bare marks outgrow a shorter one", sized(184, 173), [mark, mark, mark], true],
        ["a narrower tile wraps the reason over more lines", sized(149, 200), [wordy], true],
        ["a tile as wide as the icon needs keeps its pill however short", sized(200, 103), [wordy], false],
    ])("CALL-365: %s", async (_case, tile, marks, compact) => {
        const { isCompactEarMark } = await freshStage();

        expect(isCompactEarMark(tile, marks, true)).toBe(compact);
    });

    it("CALL-365: a tile without the icon gives the column the room above it", async () => {
        const { isCompactEarMark } = await freshStage();

        expect([true, false].map((underIcon) => isCompactEarMark(sized(183, 120), [wordy], underIcon))).toEqual([
            true,
            false,
        ]);
    });

    it("CALL-365: a strip tile, which shows no name pill, keeps its pill however short", async () => {
        const { isCompactEarMark, stageSurface } = await freshStage();
        stageSurface.view = (() => undefined) as unknown as NonNullable<typeof stageSurface.view>;

        expect(isCompactEarMark(sized(140, 88), [mark], true)).toBe(false);
    });
});
