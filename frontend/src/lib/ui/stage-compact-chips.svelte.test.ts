// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";

// The modules hold their state, so each case loads fresh copies.
async function freshStage() {
    vi.resetModules();
    return await import("#lib/ui/stage.svelte.ts");
}

describe("an agent tile's compact chips", () => {
    it.each([
        {
            figured: false,
            narrow: false,
            spacious: true,
            seeing: false,
            inOneRow: false,
            expected: { hearing: false, seeing: false, listening: false },
        },
        {
            figured: false,
            narrow: false,
            spacious: false,
            seeing: false,
            inOneRow: false,
            expected: { hearing: true, seeing: false, listening: true },
        },
        {
            figured: false,
            narrow: false,
            spacious: true,
            seeing: true,
            inOneRow: false,
            expected: { hearing: false, seeing: false, listening: true },
        },
        {
            figured: true,
            narrow: false,
            spacious: true,
            seeing: false,
            inOneRow: false,
            expected: { hearing: true, seeing: true, listening: true },
        },
        {
            figured: false,
            narrow: true,
            spacious: true,
            seeing: false,
            inOneRow: false,
            expected: { hearing: true, seeing: true, listening: true },
        },
        {
            figured: true,
            narrow: true,
            spacious: true,
            seeing: false,
            inOneRow: false,
            expected: { hearing: true, seeing: true, listening: true },
        },
        {
            figured: false,
            narrow: true,
            spacious: true,
            seeing: true,
            inOneRow: false,
            expected: { hearing: true, seeing: true, listening: true },
        },
        {
            figured: true,
            narrow: true,
            spacious: true,
            seeing: true,
            inOneRow: false,
            expected: { hearing: true, seeing: true, listening: true },
        },
        {
            figured: false,
            narrow: false,
            spacious: true,
            seeing: true,
            inOneRow: true,
            expected: { hearing: true, seeing: true, listening: true },
        },
    ])(
        "CALL-77, CALL-298, CALL-487: shrinks $expected for figured $figured, narrow $narrow, spacious $spacious, seeing $seeing and in one row $inOneRow",
        async ({ figured, narrow, spacious, seeing, inOneRow, expected }) => {
            const stage = await freshStage();

            expect(stage.compactChips({ figured, narrow, spacious, seeing, inOneRow })).toEqual(expected);
        },
    );
});

describe("an agent tile's chips in one row", () => {
    it.each([
        { height: undefined, captionHeight: 119, expected: false },
        { height: 109, captionHeight: undefined, expected: false },
        { height: 109, captionHeight: 0, expected: false },
        { height: 73, captionHeight: 34, expected: false },
        { height: 74, captionHeight: 34, expected: true },
        { height: 212, captionHeight: 119, expected: true },
        { height: 213, captionHeight: 119, expected: false },
    ])(
        "CALL-487: is $expected for a tile $height px high with a caption of $captionHeight px",
        async ({ height, captionHeight, expected }) => {
            const stage = await freshStage();

            expect(stage.chipsGoInOneRow({ height, captionHeight })).toBe(expected);
        },
    );
});
