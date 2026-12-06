import { type FeatureCore, type HearingMark } from "#lib/call/feature-port.ts";
import { SIGNAL_TYPE } from "#lib/wire.ts";
import { PARTICIPATION_SIGNAL, type AgentJoinedFrame, type HeardSeat, type ParticipationFrameByType } from "./wire.ts";

/** Shows the ear marks of the agents `shown` holds, in the order they were shown, on the tile of each person they hear, as the server's last `heard_seats` snapshot says; the marks follow `shown` after the handlers of the feature that fills it. */
export function installEarMarks(
    core: FeatureCore<ParticipationFrameByType>,
    shown: ReadonlyMap<string, { readonly joined: AgentJoinedFrame }>,
    tileKey: (agentId: string) => string,
) {
    let seatId = "";
    let heardSeats: readonly HeardSeat[] = [];
    // The participants (null is the own tile) whose tile shows marks now.
    let marked = new Set<string | null>();

    function draw() {
        const next = new Map<string | null, HearingMark[]>();
        for (const { seat, agent_ids: agentIds } of heardSeats) {
            const marks = [...shown.values()]
                .filter(({ joined }) => agentIds.includes(joined.agent_id))
                .map(({ joined }) => ({ key: tileKey(joined.agent_id), agent: joined.name }));
            if (marks.length > 0) next.set(seat === seatId ? null : seat, marks);
        }
        for (const participant of marked) if (!next.has(participant)) core.showHearingMarks(participant, []);
        for (const [participant, marks] of next) core.showHearingMarks(participant, marks);
        marked = new Set(next.keys());
    }

    function tell(seats: readonly HeardSeat[]) {
        heardSeats = seats;
        draw();
    }

    const seated = (frame: { participant_id: string }) => {
        seatId = frame.participant_id;
        tell([]);
    };
    core.on(SIGNAL_TYPE.ROOM_CREATED, seated);
    core.on(SIGNAL_TYPE.EXISTING_PARTICIPANTS, seated);
    core.on(PARTICIPATION_SIGNAL.AGENT_JOINED, draw);
    core.on(PARTICIPATION_SIGNAL.AGENT_LEFT, draw);
    core.on(PARTICIPATION_SIGNAL.HEARD_SEATS, (frame) => {
        tell(frame.seats);
    });
    core.on(SIGNAL_TYPE.PARTICIPANT_LEFT, (frame) => {
        tell(heardSeats.filter(({ seat }) => seat !== frame.participant_id));
    });
    core.onCallEnded(() => {
        tell([]);
    });
}
