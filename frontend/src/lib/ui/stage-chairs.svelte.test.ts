// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";
import { freshStage } from "./stage.fixture.ts";

beforeEach(() => {
    document.body.innerHTML = '<div id="videoGrid"><div class="tiles"></div></div><div id="stageView"></div>';
});

describe("tiles at a chair", () => {
    const FRAME = { x: 0, y: 0, w: 400, h: 300 };
    const spotOf = (participantId: string | null, x = 10) => ({
        participantId,
        rect: { x, y: 20, w: 100, h: 80 },
        radius: null,
    });

    it("ST-24: places the tiles it has, the own one included, and answers which", async () => {
        const { addRemoteTile, chairStyles, placeTiles, tileIdOf, OWN_TILE_ID } = await freshStage();
        addRemoteTile("p1");

        const placed = placeTiles(
            { frame: FRAME, spots: [spotOf("p1"), spotOf(null, 200), spotOf("absent", 300)] },
            vi.fn(),
        );

        expect(placed).toEqual(["p1", null]);
        expect([...chairStyles.keys()]).toEqual([tileIdOf("p1"), OWN_TILE_ID]);
        expect(chairStyles.get(tileIdOf("p1"))).toContain("left:10px;top:20px;width:100px;height:80px");
    });

    it("ST-24: measures a spot from the stage view, whichever way the tile grid lies from it", async () => {
        const { addRemoteTile, chairStyles, placeTiles, tileIdOf } = await freshStage();
        addRemoteTile("p1");
        const lyingAt = (selector: string, left: number, top: number) =>
            vi.spyOn(document.querySelector(selector) as Element, "getBoundingClientRect").mockReturnValue({
                left,
                top,
            } as DOMRect);
        lyingAt("#stageView", 30, 50);
        lyingAt("#videoGrid .tiles", 10, 20);

        placeTiles({ frame: FRAME, spots: [spotOf("p1")] }, vi.fn());

        expect(chairStyles.get(tileIdOf("p1"))).toContain("left:30px;top:50px");
    });

    it("ST-24: gives every tile back to the strip for a placement without spots and for the next view on the stage", async () => {
        const { addRemoteTile, chairStyles, placeTiles, showStage } = await freshStage();
        addRemoteTile("p1");
        placeTiles({ frame: FRAME, spots: [spotOf("p1")] }, vi.fn());
        placeTiles({ frame: FRAME, spots: [] }, vi.fn());
        const afterNoSpots = chairStyles.size;
        placeTiles({ frame: FRAME, spots: [spotOf("p1")] }, vi.fn());

        showStage(null);

        expect([afterNoSpots, chairStyles.size]).toEqual([0, 0]);
    });

    it("ST-24: replaces the earlier placement with the next", async () => {
        const { addRemoteTile, chairStyles, placeTiles, tileIdOf } = await freshStage();
        addRemoteTile("p1");
        addRemoteTile("p2");
        placeTiles({ frame: FRAME, spots: [spotOf("p1")] }, vi.fn());

        placeTiles({ frame: FRAME, spots: [spotOf("p2")] }, vi.fn());

        expect([...chairStyles.keys()]).toEqual([tileIdOf("p2")]);
    });

    it("ST-27: places the tile of a spot that arrives later and tells which tiles are placed now", async () => {
        const { addRemoteTile, chairStyles, placeTiles, tileIdOf } = await freshStage();
        const changed = vi.fn();
        placeTiles({ frame: FRAME, spots: [spotOf("p1")] }, changed);

        addRemoteTile("p1");

        expect(changed).toHaveBeenCalledExactlyOnceWith(["p1"]);
        expect([...chairStyles.keys()]).toEqual([tileIdOf("p1")]);
    });

    it("ST-27: takes the tile of a person who leaves back out of the placed and says so", async () => {
        const { addRemoteTile, chairStyles, placeTiles, removeRemoteTile } = await freshStage();
        addRemoteTile("p1");
        const changed = vi.fn();
        placeTiles({ frame: FRAME, spots: [spotOf("p1")] }, changed);

        removeRemoteTile("p1");

        expect(changed).toHaveBeenCalledExactlyOnceWith([]);
        expect(chairStyles.size).toBe(0);
    });

    it("ST-27: says nothing for a tile no spot names, nor once the placement is gone", async () => {
        const { addRemoteTile, placeTiles, removeRemoteTile, showStage } = await freshStage();
        const changed = vi.fn();
        placeTiles({ frame: FRAME, spots: [spotOf("p1")] }, changed);
        addRemoteTile("other");
        showStage(null);

        addRemoteTile("p1");
        removeRemoteTile("p1");

        expect(changed).not.toHaveBeenCalled();
    });
});

describe("a tile's attachment to its chair", () => {
    it("ST-24: gives the tile its chair's style while it sits there and the strip's own afterwards", async () => {
        const { addRemoteTile, atChair, placeTiles, tileIdOf } = await freshStage();
        addRemoteTile("p1");
        const tile = document.createElement("div");
        const cleanup = atChair(tileIdOf("p1"));
        const place = (x: number) =>
            placeTiles(
                {
                    frame: { x: 0, y: 0, w: 99, h: 99 },
                    spots: [{ participantId: "p1", rect: { x, y: 0, w: 9, h: 9 }, radius: null }],
                },
                vi.fn(),
            );

        place(3);
        const stop = cleanup(tile) as () => void;
        const placed = tile.style.left;
        stop();

        expect([placed, tile.style.left]).toEqual(["3px", ""]);
    });

    it("ST-24: leaves the tile alone while it sits in no chair", async () => {
        const { atChair, tileIdOf } = await freshStage();
        const tile = document.createElement("div");

        const stop = atChair(tileIdOf("p1"))(tile);

        expect([stop, tile.getAttribute("style")]).toEqual([undefined, null]);
    });
});
