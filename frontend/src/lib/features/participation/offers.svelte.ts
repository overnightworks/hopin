import { flushSync } from "svelte";
import type { AgentControlOutcome, AgentControlRefusal, AgentRow, TurnOutcome } from "overnightworks-design";
import {
    CONTROL_OUTCOME,
    CONTROL_REFUSAL,
    CONTROL_ROW_STATE,
    TURN_OUTCOME,
    type HereRow,
    type Offer,
} from "./wire.ts";

/** What the page shows of the agents a seat may call: whether the control shows, whether no place is free for an agent,
 * its rows and the refusal of the last call. */
export interface AgentOffersView {
    shown: boolean;
    full: boolean;
    rows: AgentRow[];
    refusal: AgentControlRefusal | undefined;
}

export function createAgentOffers(): AgentOffersView {
    const view: AgentOffersView = $state({ shown: false, full: false, rows: [], refusal: undefined });
    return view;
}

const TURN_STATE_OF_OUTCOME: Record<TURN_OUTCOME, TurnOutcome> = {
    [TURN_OUTCOME.NOT_ENABLED]: "not_enabled",
    [TURN_OUTCOME.BUSY]: "busy",
    [TURN_OUTCOME.BUDGET_SPENT]: "budget_spent",
    [TURN_OUTCOME.UNAVAILABLE]: "unavailable",
};

/** The kit's turn state for the outcome an agent stated for its stopped turns, which its tile and its here row show alike. */
export function turnStateOf(outcome: TURN_OUTCOME | undefined): TurnOutcome | undefined {
    return outcome === undefined ? undefined : TURN_STATE_OF_OUTCOME[outcome];
}

/** The rows of an agent that is in the call: the row of one that the seat may send away, given its `here` row, under the
 * key the server gave the agent's row, with the outcome it stated, if any; none for any other. */
export function drawnHereRows(
    here: HereRow | undefined,
    name: string,
    outcome: TURN_OUTCOME | undefined,
): readonly AgentRow[] {
    return here === undefined ? [] : [{ key: here.agent_key, name, state: "here", turnState: turnStateOf(outcome) }];
}

/** The id of the agent whose here row the control sent away under `rowKey`: the control lists only the rows of the last
 * offers frame. */
export function agentIdOfRow(here: ReadonlyMap<string, HereRow>, rowKey: string): string {
    return ([...here.values()].find((row) => row.agent_key === rowKey) as HereRow).agent_id;
}

/** The row of an offer, as the server's frame states it: an ended row shows its outcome until the kit has shown it for
 * its duration, which `over` records by the agent's key, and then the call key when the agent is called again, else no
 * row, so no row offers a call the server refuses. */
function drawnOffer(offer: Offer, over: ReadonlySet<string>): AgentRow | undefined {
    const { agent_key: key, name } = offer;
    if (offer.state === CONTROL_ROW_STATE.INVITING) return { key, name, state: "inviting" };
    if (offer.state !== CONTROL_ROW_STATE.ENDED) return { key, name, state: "available" };
    if (!over.has(key)) return { key, name, state: "ended", outcome: outcomeOf(offer.outcome as CONTROL_OUTCOME) };
    return offer.calls_again ? { key, name, state: "available" } : undefined;
}

/** The rows of the control: the agents in the call first, then the rows of an offers frame as it states them. */
export function drawnRows(here: readonly AgentRow[], offers: readonly Offer[], over: ReadonlySet<string>): AgentRow[] {
    return [...here, ...offers.flatMap((offer) => drawnOffer(offer, over) ?? [])];
}

/** The kit's outcome for the control's outcome token; the kit shows no row for a call refused because not everyone
 * agreed, which hopin never sends. */
export function outcomeOf(outcome: CONTROL_OUTCOME): AgentControlOutcome {
    return outcome === CONTROL_OUTCOME.NOT_EVERYONE_AGREED ? "no-answer" : outcome;
}

/** The kit's reason for the control's refusal token; the kit has none for a refusal because not everyone agreed,
 * which hopin never sends, so it reads as a failed try. */
export function refusalOf(reason: CONTROL_REFUSAL): AgentControlRefusal {
    return reason === CONTROL_REFUSAL.NOT_EVERYONE_AGREED ? "try-again" : reason;
}

/** Redraws and moves focus to `container` when the redraw takes away the button that had it: the kit replaces the
 * button of a row that turns inviting or leaves, and focus would fall to the page. */
export function redrawKeepingFocus(container: HTMLElement, redraw: () => void): void {
    const hadFocus = container.contains(document.activeElement);
    redraw();
    flushSync();
    if (hadFocus && !container.contains(document.activeElement)) container.focus();
}
