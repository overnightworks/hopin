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
        ["a tile not yet measured has the column", sized(undefined, undefined), [wordy], "column"],
        ["a tile too narrow for the pill shows the ear", sized(96, 300), [mark], "ears"],
        ["a tile wide enough for the pill begins it below the icon", sized(97, 300), [mark], "below-icon"],
        ["a tile at a chair shows the ear", { ...sized(400, 300), placed: true }, [mark], "ears"],
        ["a short narrow tile shows a row of ears even without a reason", sized(183, 103), [mark], "ear-row"],
        ["a tall narrow tile holds the longest reason", sized(184, 168), [wordy], "below-icon"],
        ["two reasons outgrow the same tile", sized(184, 168), [wordy, wordy], "ear-row"],
        [
            "a short reason is judged as the longest",
            sized(130, 140),
            [{ ...mark, notHearingReason: "technische Störung" }],
            "ear-row",
        ],
        ["three bare marks fit a tall enough tile", sized(184, 174), [mark, mark, mark], "below-icon"],
        ["three bare marks outgrow a shorter one", sized(184, 173), [mark, mark, mark], "ear-row"],
        ["a narrower tile wraps the reason over more lines", sized(150, 167), [wordy], "ear-row"],
        ["a narrower tile with room for those lines keeps the words", sized(150, 168), [wordy], "below-icon"],
        ["a tile too narrow for the reason's longest word shows the ear", sized(149, 300), [wordy], "ear-row"],
        ["a wide tile too short for the reason beside the icon shows the ear", sized(202, 114), [wordy], "ear-row"],
        ["a wide tile with room keeps its column", sized(202, 168), [wordy], "column"],
        ["three reasons outgrow a wide short tile", sized(321, 181), [wordy, wordy, wordy], "ear-row"],
        ["three reasons fit a taller wide tile", sized(321, 198), [wordy, wordy, wordy], "column"],
    ] as const)("CALL-365, CALL-454, CALL-455, CALL-456: %s", async (_case, tile, marks, form) => {
        const { earMarkForm } = await freshStage();

        expect(earMarkForm(tile, marks, true)).toBe(form);
    });

    it("CALL-455: a tile without the icon gives the column the room above it", async () => {
        const { earMarkForm } = await freshStage();

        expect([true, false].map((underIcon) => earMarkForm(sized(183, 120), [wordy], underIcon))).toEqual([
            "ear-row",
            "column",
        ]);
    });

    it.each([
        ["without room for the reason shows the ear", [wordy], 88, "ear-row"],
        ["with room inside it keeps the words, with no name pill to clear", [mark], 38, "column"],
        ["a pixel lower than its column shows the ear", [mark], 37, "ear-row"],
    ] as const)("CALL-455: a strip tile %s", async (_case, marks, height, form) => {
        const { earMarkForm, showStage } = await freshStage();
        showStage((() => undefined) as unknown as Parameters<typeof showStage>[0]);

        expect(earMarkForm(sized(140, height), marks, true)).toBe(form);
    });
});
