import type { OutgoingFrame } from "#lib/call/feature-port.ts";
import type { CurrentTable } from "./messages.ts";
import { STAGE_SIGNAL, type SeatKey, type StageFrameByType } from "./wire.ts";

export interface TableStage {
    show(src: string, table: Table): void;
    hide(): void;
}

/** The room's table as the server last said it: frames of an older revision are dropped, and the frame of the table
 * is rebuilt only for another attachment, never for a change of its opener. */
export class Table {
    readonly #stage: TableStage;
    readonly #send: (frame: OutgoingFrame) => void;
    #highestRevision = -1;
    #seatId = $state("");
    #isHost = $state(false);
    #openerId = $state<string | null>(null);
    #attachment = $state<number | null>(null);
    #tableId = $state<string | null>(null);
    #app = $state<string | null>(null);
    #keys = $state.raw<SeatKey[]>([]);

    constructor(stage: TableStage, send: (frame: OutgoingFrame) => void) {
        this.#stage = stage;
        this.#send = send;
    }

    /** Whether this seat may remove the table: the host, the opener, or anyone once the opener has left. */
    get mayRemove() {
        return this.#isHost || this.#openerId === this.#seatId || this.#openerId === null;
    }

    /** The table attached now, or null while none is. */
    get current(): CurrentTable | null {
        return this.#attachment === null ? null : { attachment: this.#attachment, table: this.#tableId as string };
    }

    /** The name of the app whose table is attached now, or null while none is. */
    get app() {
        return this.#app;
    }

    /** The person key of each seat in the room for the attached table, in join order; empty while none is attached. */
    get keys() {
        return this.#keys;
    }

    /** The id the server gave this seat. */
    get seatId() {
        return this.#seatId;
    }

    seated(seatId: string, isHost: boolean) {
        this.#seatId = seatId;
        this.#isHost = isHost;
    }

    receive(frame: StageFrameByType[STAGE_SIGNAL.STAGE_TABLE]) {
        if (frame.revision < this.#highestRevision) return;
        this.#highestRevision = frame.revision;
        this.#openerId = frame.opener_id;
        if (frame.attachment === null) {
            if (this.#attachment !== null) this.#stage.hide();
            this.#attachment = null;
            this.#tableId = null;
            this.#app = null;
            this.#keys = [];
            return;
        }
        if (frame.attachment === this.#attachment) return;
        this.#keys = [];
        this.#attachment = frame.attachment;
        this.#tableId = frame.table;
        this.#app = frame.app;
        this.#stage.show(frame.src, this);
    }

    /** Take the keys of the attachment shown now; a frame of any other attachment is dropped. */
    receiveKeys(frame: StageFrameByType[STAGE_SIGNAL.STAGE_KEYS]) {
        if (frame.attachment === this.#attachment) this.#keys = frame.seats;
    }

    remove() {
        if (this.#attachment !== null) this.#send({ type: STAGE_SIGNAL.STAGE_DETACH, attachment: this.#attachment });
    }

    reset() {
        if (this.#attachment !== null) this.#stage.hide();
        this.#attachment = null;
        this.#tableId = null;
        this.#app = null;
        this.#keys = [];
        this.#openerId = null;
        this.#highestRevision = -1;
    }
}
