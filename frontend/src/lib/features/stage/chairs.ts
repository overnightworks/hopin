/** Where the framed table's chairs are and whose video sits in them: it takes the table's `seats`, the person keys of
 * the room's seats and the frame's rectangle, has the call place the tiles, and answers the table with the keys placed. */

import type { FeatureCore, Rect, TileSpot } from "#lib/call/feature-port.ts";
import type { Chair } from "./messages.ts";
import type { SeatKey } from "./wire.ts";

export interface ChairsPort {
    place: FeatureCore["placeTiles"];
    /** Tells the frame which person keys have their video placed. */
    post(keys: readonly string[]): void;
    /** The id of this page's own seat, whose tile the call knows apart. */
    ownSeatId(): string;
}

interface SeatedChair {
    key: string;
    spot: TileSpot;
}

const sameRect = (a: Rect, b: Rect) => a.x === b.x && a.y === b.y && a.w === b.w && a.h === b.h;

export class Chairs {
    readonly #port: ChairsPort;
    #seatKeys: readonly SeatKey[] = [];
    #chairs: readonly Chair[] | null = null;
    #frame: Rect | null = null;
    #posted = new Set<string>();

    constructor(port: ChairsPort) {
        this.#port = port;
    }

    /** The person key of each seat in the room, in join order. */
    keys(seatKeys: readonly SeatKey[]) {
        this.#seatKeys = seatKeys;
        this.#place(false);
    }

    /** The table's last valid `seats`; each is answered with the keys placed. */
    seats(chairs: readonly Chair[]) {
        this.#chairs = chairs;
        this.#place(true);
    }

    /** The frame's rectangle from the stage view's top-left. */
    frame(frame: Rect) {
        if (this.#frame !== null && sameRect(this.#frame, frame)) return;
        this.#frame = frame;
        this.#place(false);
    }

    /** A new greeting: the table's page has forgotten its seats, so every tile goes back to the strip until it sends them again. */
    hello() {
        this.#chairs = null;
        // Nothing is placed while the frame is unmeasured.
        if (this.#frame !== null) this.#port.place({ frame: this.#frame, spots: [] }, () => undefined);
    }

    /** The chairs whose key a seat holds, with the spot of that seat's tile. */
    #seated(chairs: readonly Chair[], frame: Rect): SeatedChair[] {
        // The seat that joined last holds a key that two seats of one account share.
        const holders = new Map(this.#seatKeys.map((seat) => [seat.key, seat.participant_id]));
        const own = this.#port.ownSeatId();
        return chairs.flatMap((chair) => {
            const holder = holders.get(chair.key);
            if (holder === undefined) return [];
            const { x, y, w, h } = chair.box;
            const rect = { x: frame.x + x, y: frame.y + y, w, h };
            const radius = chair.shape === "rect" ? chair.radius : null;
            return [{ key: chair.key, spot: { participantId: holder === own ? null : holder, rect, radius } }];
        });
    }

    #place(announce: boolean) {
        const chairs = this.#chairs;
        const frame = this.#frame;
        // The page measures the frame at mount, before the framed page can send its `seats`.
        if (chairs === null || frame === null) return;
        const seated = this.#seated(chairs, frame);
        const placed = this.#port.place({ frame, spots: seated.map((chair) => chair.spot) }, () => {
            this.#place(false);
        });
        const keys = new Set(
            seated.filter((chair) => placed.includes(chair.spot.participantId)).map((chair) => chair.key),
        );
        const changed = keys.size !== this.#posted.size || [...keys].some((key) => !this.#posted.has(key));
        if (!announce && !changed) return;
        this.#posted = keys;
        this.#port.post([...keys]);
    }
}
