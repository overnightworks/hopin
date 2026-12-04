// Where a tile lies when it sits at a chair of a framed table: the inline style that puts the tile in its spot, shapes
// it and clips it to the frame. The tile stays in its own parent, so its video never restarts.

import type { Corners, Rect, TileSpot } from "#lib/call/feature-port.ts";

/** A distance from the stage view's top-left to the tiles' own origin, in CSS px. */
export interface Shift {
    x: number;
    y: number;
}

const px = (value: number) => `${String(value)}px`;

function radiusOf(radius: Corners | null): string {
    return radius === null ? "50%" : [radius.tl, radius.tr, radius.br, radius.bl].map(px).join(" ");
}

/** What of the spot lies beyond the frame, as the `inset()` of a clip: top, right, bottom and left, each at least 0. */
function clipOf(rect: Rect, frame: Rect): string {
    const beyond = [
        frame.y - rect.y,
        rect.x + rect.w - (frame.x + frame.w),
        rect.y + rect.h - (frame.y + frame.h),
        frame.x - rect.x,
    ].map((distance) => Math.max(0, distance));
    return beyond.every((distance) => distance === 0) ? "none" : `inset(${beyond.map(px).join(" ")})`;
}

/** The style of the tile at `spot`, which is in stage view coordinates and which `shift` takes to the tiles' own. */
export function chairStyle(spot: TileSpot, frame: Rect, shift: Shift): string {
    const { rect } = spot;
    return [
        `left:${px(rect.x + shift.x)}`,
        `top:${px(rect.y + shift.y)}`,
        `width:${px(rect.w)}`,
        `height:${px(rect.h)}`,
        `border-radius:${radiusOf(spot.radius)}`,
        `clip-path:${clipOf(rect, frame)}`,
    ].join(";");
}
