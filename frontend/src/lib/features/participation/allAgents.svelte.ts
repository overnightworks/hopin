import { mount } from "svelte";
import { words } from "#lib/words.ts";
import AllAgents from "./AllAgents.svelte";
import { redrawKeepingFocus } from "./offers.svelte.ts";
import type { AgentVoices } from "./voice.ts";

/** The three switches a seat holds of an agent, in the order the block lists its rows. */
const SWITCH_KINDS = ["hearing", "seeing", "listening"] as const;
type SwitchKind = (typeof SWITCH_KINDS)[number];

/** What a row of the block shows as pressed: a part only when the records of all covered agents agree. */
export type RowState = "on" | "off" | "mixed";

/** A press of one of a seat's switches for an agent, which the tile's switch and the block share. */
export type SwitchPresses = Readonly<Record<SwitchKind, (agentId: string, on: boolean) => void>>;

export interface AllAgentsRow {
    readonly kind: SwitchKind;
    readonly title: string;
    readonly state: RowState;
    readonly line: string;
    /** Presses the switch of every agent the row covers now. */
    press(on: boolean): void;
}

export interface AllAgentsView {
    block: { readonly heading: string; readonly rows: readonly AllAgentsRow[] } | undefined;
}

/** What the page holds of a joined agent's switches: the server's records, absent until their frames come. */
interface HeldAgent {
    readonly joined: { readonly name: string };
    readonly hearing?: boolean;
    readonly seeing?: boolean;
}

/** Where a row reads the records it covers: the agents joined, and whether this browser muted each. */
interface Records {
    readonly shown: ReadonlyMap<string, HeldAgent>;
    readonly voices: Pick<AgentVoices, "isMuted">;
}

interface CoveredAgent {
    readonly agentId: string;
    readonly name: string;
    readonly on: boolean;
}

const TITLES: Record<SwitchKind, string> = {
    hearing: words["allAgents.hearingTitle"],
    seeing: words["allAgents.seeingTitle"],
    listening: words["allAgents.listeningTitle"],
};

/** The agents whose switch of the kind this seat holds. */
function coveredBy(kind: SwitchKind, { shown, voices }: Records): readonly CoveredAgent[] {
    return [...shown].flatMap(([agentId, agent]) => {
        const on = kind === "listening" ? !voices.isMuted(agentId) : agent[kind];
        return on === undefined ? [] : [{ agentId, name: agent.joined.name, on }];
    });
}

function stateOf(covered: readonly CoveredAgent[]): RowState {
    if (covered.every(({ on }) => on)) return "on";
    return covered.some(({ on }) => on) ? "mixed" : "off";
}

const namesOf = (agents: readonly CoveredAgent[]) => agents.map(({ name }) => name).join(", ");

/** The count of those on, and the smaller group by name; at a tie those that are off. */
function mixedStanding(covered: readonly CoveredAgent[]): string {
    const on = covered.filter((agent) => agent.on);
    const off = covered.filter((agent) => !agent.on);
    const counted = { on: String(on.length), n: String(covered.length) };
    return off.length <= on.length
        ? words["allAgents.someOffLine"]({ ...counted, names: namesOf(off) })
        : words["allAgents.someOnLine"]({ ...counted, names: namesOf(on) });
}

/** How the covered switches stand, where `agreed` words the case that they all read alike. */
function standingOf(covered: readonly CoveredAgent[], agreed: (on: boolean) => string): string {
    const state = stateOf(covered);
    return state === "mixed" ? mixedStanding(covered) : agreed(state === "on");
}

/** The line of a row that covers every agent its switch kind has a record for. */
function plainLine(covered: readonly CoveredAgent[]): string {
    return standingOf(covered, (on) => {
        if (covered.length === 1) {
            return words[on ? "allAgents.oneOnLine" : "allAgents.oneOffLine"]({ name: namesOf(covered) });
        }
        return words[on ? "allAgents.allOnLine" : "allAgents.allOffLine"]({ n: String(covered.length) });
    });
}

/** The line of the seeing row where this seat sponsors only some of the agents: it names them. */
function sponsoredLine(covered: readonly CoveredAgent[]): string {
    const standing = standingOf(covered, (on) => {
        if (covered.length === 1) return words[on ? "allAgents.on" : "allAgents.off"];
        if (covered.length === 2) return words[on ? "allAgents.bothOn" : "allAgents.bothOff"];
        return words[on ? "allAgents.everyOn" : "allAgents.everyOff"];
    });
    if (covered.length === 1) return words["allAgents.sponsoredOneLine"]({ name: namesOf(covered), standing });
    return words["allAgents.sponsoredLine"]({ n: String(covered.length), names: namesOf(covered), standing });
}

function lineOf(
    kind: SwitchKind,
    covered: readonly CoveredAgent[],
    joinedCount: number,
    notHearingReason: string | undefined,
): string {
    if (kind === "seeing" && covered.length < joinedCount) return sponsoredLine(covered);
    const line = plainLine(covered);
    if (kind !== "hearing" || notHearingReason === undefined || !covered.some(({ on }) => on)) return line;
    return words["allAgents.notHeardLine"]({ standing: line, reason: notHearingReason });
}

/** The block for all agents, from two joined agents on; a row without a covered agent is left out. */
function blockOf(
    records: Records,
    notHearingReason: string | undefined,
    presses: SwitchPresses,
): AllAgentsView["block"] {
    const joinedCount = records.shown.size;
    if (joinedCount < 2) return undefined;
    const rows = SWITCH_KINDS.flatMap((kind) => {
        const covered = coveredBy(kind, records);
        if (covered.length === 0) return [];
        const press = (on: boolean) => {
            coveredBy(kind, records).forEach(({ agentId }) => {
                presses[kind](agentId, on);
            });
        };
        const line = lineOf(kind, covered, joinedCount, notHearingReason);
        return [{ kind, title: TITLES[kind], state: stateOf(covered), line, press }];
    });
    return { heading: words["allAgents.heading"]({ n: String(joinedCount) }), rows };
}

/** The block for all agents in More. It holds no switch value: `redraw` reads the records anew, so it is called wherever
 * a record changes. */
export function installAllAgents(records: Records, notHearingReason: () => string | undefined, presses: SwitchPresses) {
    const element = document.createElement("div");
    element.id = "allAgents";
    element.tabIndex = -1;
    const view: AllAgentsView = $state({ block: undefined });
    mount(AllAgents, { target: element, props: { view } });
    return {
        element,
        redraw: () => {
            redrawKeepingFocus(element, () => {
                view.block = blockOf(records, notHearingReason(), presses);
            });
        },
    };
}
