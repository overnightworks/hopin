import { SvelteSet } from "svelte/reactivity";
import type { OutgoingFrame } from "#lib/call/feature-port.ts";
import { agedBy, type CurrentTable } from "./messages.ts";
import { Paced } from "./paced.ts";
import { STAGE_SIGNAL, STATE_PACE_MS, type SeatKey, type StageFrameByType } from "./wire.ts";

export interface TableStage {
    show(src: string, table: Table): void;
    hide(): void;
}

/** The state the frame of the seat that drives posted last, and when this page received it. */
interface Driven {
    state: string;
    postedAt: number;
}

/** The state of the seat that drives as this page received it: the age it carried and when it came. */
export interface Relayed {
    state: string;
    ageMs: number;
    receivedAt: number;
}

/** The room's table as the server last said it: frames of an older revision are dropped, and the frame of the table
 * is rebuilt only for another attachment, never for a change of its opener. */
export class Table {
    readonly #stage: TableStage;
    readonly #send: (frame: OutgoingFrame) => void;
    readonly #now: () => number;
    readonly #sender: Paced<Driven>;
    #highestRevision = -1;
    #seatId = $state("");
    #isHost = $state(false);
    #openerId = $state<string | null>(null);
    #attachment = $state<number | null>(null);
    #tableId = $state<string | null>(null);
    #app = $state<string | null>(null);
    #keys = $state.raw<SeatKey[]>([]);
    readonly #seatsSeen = new SvelteSet<string>();
    #relayed = $state.raw<Relayed | null>(null);

    /** `sendState` carries a frame that is sent once and kept by nothing; `now` is a monotonic clock in milliseconds. */
    constructor(
        stage: TableStage,
        send: (frame: OutgoingFrame) => void,
        sendState: (frame: OutgoingFrame) => void,
        now: () => number,
    ) {
        this.#stage = stage;
        this.#send = send;
        this.#now = now;
        this.#sender = new Paced<Driven>(({ state, postedAt }) => {
            if (!this.drives) return;
            const attachment = this.#attachment as number;
            sendState({ type: STAGE_SIGNAL.STAGE_STATE, attachment, state, age_ms: agedBy(0, now() - postedAt) });
        }, STATE_PACE_MS);
    }

    /** Whether this seat may remove the table: the host or the opener. */
    get mayRemove() {
        return this.#isHost || this.#openerId === this.#seatId;
    }

    /** Whether this seat brought the table shown now, so that its frame drives and every other seat's follows. */
    get drives() {
        return this.#attachment !== null && this.#openerId === this.#seatId;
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
            this.#dropStates();
            this.#attachment = null;
            this.#tableId = null;
            this.#app = null;
            this.#keys = [];
            return;
        }
        if (frame.attachment === this.#attachment) return;
        this.#keys = [];
        this.#dropStates();
        this.#attachment = frame.attachment;
        this.#tableId = frame.table;
        this.#app = frame.app;
        this.#stage.show(frame.src, this);
    }

    /** Take the keys of the attachment shown now; a frame of any other attachment is dropped. */
    receiveKeys(frame: StageFrameByType[STAGE_SIGNAL.STAGE_KEYS]) {
        if (frame.attachment !== this.#attachment) return;
        this.#keys = frame.seats;
        if (!frame.seats.some((seat) => seat.participant_id === this.#openerId)) this.#dropStates();
        const joined = frame.seats.filter((seat) => !this.#seatsSeen.has(seat.participant_id));
        joined.forEach((seat) => this.#seatsSeen.add(seat.participant_id));
        if (joined.length > 0) this.#sender.again();
    }

    /** The state a seat that drives relayed, as this page holds it for its frame; null while it holds none. */
    get relayed() {
        return this.#relayed;
    }

    /** How old the held state is now: the age it came with and the whole milliseconds this page has held it. */
    ageOf(relayed: Relayed) {
        return agedBy(relayed.ageMs, this.#now() - relayed.receivedAt);
    }

    /** Take the state the frame of this seat posted, when this seat drives; it goes on at the pace. */
    drive(state: string) {
        if (this.drives) this.#sender.offer({ state, postedAt: this.#now() });
    }

    /** The session turned live: the state that was posted last goes on again, in case the socket died unnoticed after the write. */
    sessionLive() {
        this.#sender.again();
    }

    /** Take the state of the attachment shown now that the seat which drives relayed; any other is dropped. */
    receiveState(frame: StageFrameByType[STAGE_SIGNAL.STAGE_STATE]) {
        if (frame.attachment === this.#attachment && !this.drives) {
            this.#relayed = { state: frame.state, ageMs: frame.age_ms, receivedAt: this.#now() };
        }
    }

    remove() {
        if (this.#attachment !== null) this.#send({ type: STAGE_SIGNAL.STAGE_DETACH, attachment: this.#attachment });
    }

    reset() {
        if (this.#attachment !== null) this.#stage.hide();
        this.#dropStates();
        this.#attachment = null;
        this.#tableId = null;
        this.#app = null;
        this.#keys = [];
        this.#openerId = null;
        this.#highestRevision = -1;
    }

    /** Forget the state this page holds and what waits to go on, and the seats it has told the driver's state to. */
    #dropStates() {
        this.#sender.clear();
        this.#relayed = null;
        this.#seatsSeen.clear();
    }
}
