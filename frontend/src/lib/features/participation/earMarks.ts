import { type FeatureCore, type HearingMark } from "#lib/call/feature-port.ts";
import { words } from "#lib/words.ts";
import { SIGNAL_TYPE } from "#lib/wire.ts";
import {
    HEARING_FAILURE,
    PARTICIPATION_SIGNAL,
    type AgentJoinedFrame,
    type HeardSeat,
    type ParticipationFrameByType,
} from "./wire.ts";
import type { HearingCapture } from "./hearing.ts";

const NOT_HEARING_REASONS: Record<HEARING_FAILURE, string> = {
    [HEARING_FAILURE.BUSY]: words["tile.notHearingBusy"],
    [HEARING_FAILURE.FAILED]: words["tile.notHearingFailed"],
    [HEARING_FAILURE.NO_ACCESS]: words["tile.notHearingNoAccess"],
};

const reasonOf = (notHearing: HeardSeat["not_hearing"]) =>
    notHearing === null ? undefined : NOT_HEARING_REASONS[notHearing];

/** The marks each heard seat's tile shows, keyed by the seat's participant, or null for the own seat `ownSeat`. */
function marksBySeat(
    heardSeats: readonly HeardSeat[],
    shown: ReadonlyMap<string, { readonly joined: AgentJoinedFrame }>,
    tileKey: (agentId: string) => string,
    ownSeat: string,
    showsOwn: boolean,
) {
    const marksOfSeats = new Map<string | null, HearingMark[]>();
    for (const { seat, agent_ids: agentIds, not_hearing: notHearing } of heardSeats) {
        const notHearingReason = reasonOf(notHearing);
        const marks = [...shown.values()]
            .filter(({ joined }) => agentIds.includes(joined.agent_id))
            .map(({ joined }) => ({
                key: tileKey(joined.agent_id),
                agent: joined.name,
                ...(notHearingReason !== undefined && { notHearingReason }),
            }));
        const isOwn = seat === ownSeat;
        if (marks.length > 0 && (showsOwn || !isOwn)) marksOfSeats.set(isOwn ? null : seat, marks);
    }
    return marksOfSeats;
}

/** Shows the ear marks of the agents `shown` holds, in the order they were shown, on the tile of each person they hear, as the server's last `heard_seats` snapshot says; the marks follow `shown` after the handlers of the feature that fills it, which also holds the own seat `ownSeat` reads. A seat the snapshot says is not heard shows the reason on each of its marks; the own tile shows none while the page's session is not live. `showOwnReason` is told the own seat's reason, or none; a snapshot that lists the own seat heard tells `capture` that the service is free. */
export function installEarMarks(
    core: FeatureCore<ParticipationFrameByType>,
    shown: ReadonlyMap<string, { readonly joined: AgentJoinedFrame }>,
    tileKey: (agentId: string) => string,
    ownSeat: () => string,
    capture: HearingCapture,
    showOwnReason: (reason: string | undefined) => void,
) {
    let heardSeats: readonly HeardSeat[] = [];
    let ownReason: string | undefined;
    // The participants (null is the own tile) whose tile shows marks now.
    let marked = new Set<string | null>();

    const ownEntry = () => heardSeats.find(({ seat }) => seat === ownSeat());
    function draw() {
        const next = marksBySeat(heardSeats, shown, tileKey, ownSeat(), core.isSessionLive());
        const own = ownEntry();
        const reasonOfOwnSeat = own === undefined ? undefined : reasonOf(own.not_hearing);
        if (reasonOfOwnSeat !== ownReason) {
            ownReason = reasonOfOwnSeat;
            showOwnReason(ownReason);
        }
        for (const participant of marked) if (!next.has(participant)) core.showHearingMarks(participant, []);
        for (const [participant, marks] of next) core.showHearingMarks(participant, marks);
        marked = new Set(next.keys());
    }

    function tell(seats: readonly HeardSeat[]) {
        heardSeats = seats;
        draw();
    }

    const seated = () => {
        tell([]);
    };
    core.on(SIGNAL_TYPE.ROOM_CREATED, seated);
    core.on(SIGNAL_TYPE.EXISTING_PARTICIPANTS, seated);
    core.onSessionDown(draw);
    core.onSessionLive(draw);
    core.onSessionLost(seated);
    core.on(PARTICIPATION_SIGNAL.AGENT_JOINED, draw);
    core.on(PARTICIPATION_SIGNAL.AGENT_LEFT, draw);
    core.on(PARTICIPATION_SIGNAL.HEARD_SEATS, (frame) => {
        tell(frame.seats);
        if (ownEntry()?.not_hearing === null) capture.serviceFreed();
    });
    core.on(SIGNAL_TYPE.PARTICIPANT_LEFT, (frame) => {
        tell(heardSeats.filter(({ seat }) => seat !== frame.participant_id));
    });
    core.onCallEnded(() => {
        tell([]);
    });
}
