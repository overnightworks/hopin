import { flushSync } from "svelte";
import type { AgentControlOutcome, AgentControlRefusal, AgentRow, TurnOutcome } from "overnightworks-design";
import { CONTROL_OUTCOME, CONTROL_REFUSAL, TURN_OUTCOME, type HereRow, type Offer } from "./wire.ts";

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

/** How an agent's last invitation ended, with the name its row shows when the agent is no longer offered. */
export interface Ending {
    name: string;
    outcome: AgentControlOutcome;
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

/** The rows of the control: the agents in the call first, then those of an offers frame; an agent whose last invitation
 * ended shows that outcome until it is invited again, and an ended agent that is not offered keeps its ended row after
 * the offered ones. */
export function rowsOf(here: readonly AgentRow[], offers: Offer[], endings: ReadonlyMap<string, Ending>): AgentRow[] {
    const offeredRows = offers.map((offer): AgentRow => {
        const ending = endings.get(offer.agent_key);
        if (offer.pending) return { key: offer.agent_key, name: offer.name, state: "inviting" };
        if (ending !== undefined)
            return { key: offer.agent_key, name: offer.name, state: "ended", outcome: ending.outcome };
        return { key: offer.agent_key, name: offer.name, state: "available" };
    });
    const unlistedRows = [...endings]
        .filter(([key]) => !offers.some((offer) => offer.agent_key === key))
        .map(([key, { name, outcome }]): AgentRow => ({ key, name, state: "ended", outcome }));
    return [...here, ...offeredRows, ...unlistedRows];
}

/** Keeps the ended rows an offers frame leaves standing: an owner-away row outlives the agent's absence from the list
 * and goes when the owner is back; any other goes when the agent is invited again or no longer listed; one goes too
 * when the agent is here, so no key shows twice. */
export function keepStandingEndings(
    endings: Map<string, Ending>,
    offers: readonly Offer[],
    here: readonly HereRow[],
): void {
    for (const [key, { outcome }] of endings) {
        const offer = offers.find((candidate) => candidate.agent_key === key);
        const stays =
            !here.some((row) => row.agent_key === key) &&
            (outcome === "owner-absent" ? offer === undefined : offer !== undefined && !offer.pending);
        if (!stays) endings.delete(key);
    }
}

/** Drops the ended row of an agent the seat is no longer offered once its outcome has run out; the row of an offered
 * agent stays, and the control then shows its call key. */
export function dropLapsedEnding(endings: Map<string, Ending>, offers: readonly Offer[], key: string): void {
    if (!offers.some((offer) => offer.agent_key === key)) endings.delete(key);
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
