import { describe, expect, it } from "vitest";
import type { TilePlacement } from "#lib/call/feature-port.ts";
import { Chairs } from "./chairs.ts";
import type { Chair } from "./messages.ts";

const ME = "me";
const KEY = (letter: string) => letter.repeat(64);
const BOX = { x: 10, y: 20, w: 100, h: 80 };
const FRAME = { x: 0, y: 30, w: 400, h: 300 };
const round = (letter: string, box = BOX): Chair => ({ key: KEY(letter), box, shape: "round" });
const rect = (letter: string): Chair => ({
    key: KEY(letter),
    box: BOX,
    shape: "rect",
    radius: { tl: 1, tr: 2, br: 3, bl: 4 },
});
const seat = (participantId: string, letter: string) => ({ participant_id: participantId, key: KEY(letter) });

// A core whose tiles are `present`; each of its answers is recorded.
function chairsWith(...present: (string | null)[]) {
    const placements: TilePlacement[] = [];
    const posted: string[][] = [];
    let changed: (placed: (string | null)[]) => void = () => undefined;
    const tiles = new Set(present);
    const chairs = new Chairs({
        place: (placement, onChanged) => {
            placements.push(placement);
            changed = onChanged;
            return placement.spots.map((spot) => spot.participantId).filter((id) => tiles.has(id));
        },
        post: (keys) => void posted.push([...keys]),
        ownSeatId: () => ME,
    });
    chairs.frame(FRAME);
    return {
        chairs,
        placements,
        posted,
        tiles,
        tellChanged: () => {
            changed([...tiles]);
        },
    };
}

describe("ST-24: the chairs placed", () => {
    it("puts each listed seat's tile at its chair, measured from the stage view, and the own one as null", () => {
        const { chairs, placements } = chairsWith("p1", null);
        chairs.keys([seat("p1", "a"), seat(ME, "b")]);

        chairs.seats([round("a"), rect("b")]);

        expect(placements.at(-1)).toEqual({
            frame: FRAME,
            spots: [
                { participantId: "p1", rect: { x: 10, y: 50, w: 100, h: 80 }, radius: null },
                { participantId: null, rect: { x: 10, y: 50, w: 100, h: 80 }, radius: { tl: 1, tr: 2, br: 3, bl: 4 } },
            ],
        });
    });

    it("leaves a chair whose key no seat holds without a tile", () => {
        const { chairs, placements } = chairsWith("p1");
        chairs.keys([seat("p1", "a")]);

        chairs.seats([round("a"), round("c")]);

        expect(placements.at(-1)?.spots.map((spot) => spot.participantId)).toEqual(["p1"]);
    });

    it("ST-19: gives a chair held by two seats of one account to the seat that joined last", () => {
        const { chairs, placements } = chairsWith("first", "second");
        chairs.keys([seat("first", "a"), seat("second", "a")]);

        chairs.seats([round("a")]);

        expect(placements.at(-1)?.spots.map((spot) => spot.participantId)).toEqual(["second"]);
    });

    it("places a chair when the keys arrive after its seats", () => {
        const { chairs, placements } = chairsWith("p1");
        chairs.seats([round("a")]);

        chairs.keys([seat("p1", "a")]);

        expect(placements.at(-1)?.spots.map((spot) => spot.participantId)).toEqual(["p1"]);
    });

    it("measures again when the frame moves, and does nothing when it stays", () => {
        const { chairs, placements } = chairsWith("p1");
        chairs.keys([seat("p1", "a")]);
        chairs.seats([round("a")]);
        const count = placements.length;

        chairs.frame({ ...FRAME });
        chairs.frame({ ...FRAME, x: 5 });

        expect(placements).toHaveLength(count + 1);
        expect(placements.at(-1)?.spots[0]?.rect.x).toBe(15);
    });

    it("measures nothing before any seats came", () => {
        const { chairs, placements } = chairsWith("p1");

        chairs.keys([seat("p1", "a")]);
        chairs.frame({ ...FRAME, x: 5 });

        expect(placements.every((placement) => placement.spots.length === 0)).toBe(true);
    });

    it("ST-23: takes every tile back to the strip at a hello and places none until seats come again", () => {
        const { chairs, placements } = chairsWith("p1");
        chairs.keys([seat("p1", "a")]);
        chairs.seats([round("a")]);

        chairs.hello();
        chairs.keys([seat("p1", "a"), seat("p2", "b")]);

        expect(placements.at(-1)?.spots).toEqual([]);
    });

    it("ST-23: releases the placed tiles at the hello itself and says no key is placed any more", () => {
        const { chairs, placements, posted } = chairsWith("p1");
        chairs.keys([seat("p1", "a")]);
        chairs.seats([round("a")]);

        chairs.hello();

        expect([placements.at(-1)?.spots, posted.at(-1)]).toEqual([[], []]);
    });
});

describe("ST-27: the placed keys", () => {
    it("names exactly the keys whose tile the core placed, after each valid seats", () => {
        const { chairs, posted } = chairsWith("p1");
        chairs.keys([seat("p1", "a"), seat("p2", "b")]);

        chairs.seats([round("a"), round("b")]);
        chairs.seats([round("a"), round("b")]);

        expect(posted).toEqual([[KEY("a")], [KEY("a")]]);
    });

    it("names no key for seats with no entry", () => {
        const { chairs, posted } = chairsWith("p1");
        chairs.keys([seat("p1", "a")]);

        chairs.seats([]);

        expect(posted).toEqual([[]]);
    });

    it("names the key of a seat whose listed key joins after the seats", () => {
        const { chairs, posted, tiles } = chairsWith("p1");
        chairs.seats([round("a"), round("b")]);
        tiles.add("p2");

        chairs.keys([seat("p1", "a")]);
        chairs.keys([seat("p1", "a"), seat("p2", "b")]);

        expect(posted).toEqual([[], [KEY("a")], [KEY("a"), KEY("b")]]);
    });

    it("names the keys left after a placed seat leaves", () => {
        const { chairs, posted } = chairsWith("p1", "p2");
        chairs.keys([seat("p1", "a"), seat("p2", "b")]);
        chairs.seats([round("a"), round("b")]);

        chairs.keys([seat("p1", "a")]);

        expect(posted.at(-1)).toEqual([KEY("a")]);
    });

    it("says nothing again while the placed keys stay", () => {
        const { chairs, posted } = chairsWith("p1");
        chairs.keys([seat("p1", "a")]);
        chairs.seats([round("a")]);

        chairs.keys([seat("p1", "a")]);
        chairs.frame({ ...FRAME, x: 5 });

        expect(posted).toEqual([[KEY("a")]]);
    });

    it("names the key of a tile that arrives later, as the core tells", () => {
        const { chairs, posted, tiles, tellChanged } = chairsWith();
        chairs.keys([seat("p1", "a")]);
        chairs.seats([round("a")]);
        tiles.add("p1");

        tellChanged();

        expect(posted).toEqual([[], [KEY("a")]]);
    });
});
