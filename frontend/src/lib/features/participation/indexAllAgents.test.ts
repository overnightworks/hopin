// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";
import { words } from "#lib/words.ts";
import type { CaptureOptions } from "overnightworks-speech-browser";
import { fakeCaptures } from "./capture.fixture.ts";
import { SIGNAL_TYPE } from "#lib/wire.ts";
import { ME, hereRowsOf, installedParticipation } from "./page.fixture.ts";
import { CONTROL_REFUSAL, HEARING_FAILURE, PARTICIPATION_SIGNAL } from "./wire.ts";

type Page = Awaited<ReturnType<typeof installedParticipation>>;

// The real chat module loads the call sounds, which build an audio context when first imported.
vi.hoisted(() => {
    globalThis.AudioContext = function AudioContextStub() {} as unknown as typeof AudioContext;
});

const captures = fakeCaptures();

// The page's `install` has no seam for the capture, so the package's `startCapture` is the fake one.
vi.mock("overnightworks-speech-browser", async (importActual) => ({
    ...(await importActual<typeof import("overnightworks-speech-browser")>()),
    startCapture: (options: CaptureOptions) => captures.startCapture(options),
}));

beforeEach(() => {
    captures.clear();
    document.body.replaceChildren();
});

const MICROPHONE = {} as MediaStream;
const NAMES = ["Mozart", "Ada", "Kepler", "Clara", "Darwin"];

/** The switch of a row, the frame that presses it and records it, and the tile's switch that shows it. */
const SWITCHES = {
    hearing: { title: words["allAgents.hearingTitle"], frame: PARTICIPATION_SIGNAL.AGENT_HEARING },
    seeing: { title: words["allAgents.seeingTitle"], frame: PARTICIPATION_SIGNAL.AGENT_SEEING },
    listening: { title: words["allAgents.listeningTitle"], frame: undefined },
} as const;
type Kind = keyof typeof SWITCHES;
type RecordedKind = "hearing" | "seeing";

const idOf = (index: number) => `a${String(index + 1)}`;
const idsOf = (count: number) => Array.from({ length: count }, (_, index) => idOf(index));

function join(page: Page, ...indexes: number[]) {
    for (const index of indexes) {
        const joined = { agent_id: idOf(index), name: NAMES[index], sponsor: "Bea" };
        page.emit(PARTICIPATION_SIGNAL.AGENT_JOINED, joined);
    }
}

function record(page: Page, kind: RecordedKind, on: boolean, ...indexes: number[]) {
    for (const index of indexes) page.emit(SWITCHES[kind].frame, { agent_id: idOf(index), on });
}

/** A seat in a call with `count` agents whose records of the switches it holds read on. */
async function callWith(count: number, held: readonly RecordedKind[] = ["hearing", "seeing"]) {
    const page = await installedParticipation();
    page.seat(false);
    join(page, ...idsOf(count).keys());
    for (const kind of held) record(page, kind, true, ...idsOf(count).keys());
    return page;
}

const rowOf = (page: Page, kind: Kind) =>
    [...page.allAgents().querySelectorAll("[role=group]")].find(
        (row) => row.querySelector("span")?.textContent === SWITCHES[kind].title,
    );

const lineOf = (page: Page, kind: Kind) => rowOf(page, kind)?.querySelector("small")?.textContent.trim();

const partsOf = (page: Page, kind: Kind) => [...(rowOf(page, kind)?.querySelectorAll("button") ?? [])];

const pressedParts = (page: Page, kind: Kind) =>
    partsOf(page, kind).map((button) => button.getAttribute("aria-pressed") === "true");

function press(page: Page, kind: Kind, on: boolean) {
    partsOf(page, kind)[on ? 0 : 1]?.click();
}

const rowTitles = (page: Page) =>
    [...page.allAgents().querySelectorAll("[role=group] [id$=-title]")].map((title) => title.textContent);

const tileSwitches = (page: Page, kind: Kind, count: number) =>
    idsOf(count).map((id) => page.tiles.get(`agent-${id}`)?.[kind]?.on);

const pressTile = (page: Page, kind: Kind, index: number, on: boolean) =>
    page.tiles.get(`agent-${idOf(index)}`)?.[kind]?.onChange(on);

/** The switch frames the page sent, each as its agent and value. */
function sentOf(page: Page, kind: RecordedKind) {
    const sent = page.sent as { type: PARTICIPATION_SIGNAL; agent_id: string; on: boolean }[];
    return sent.filter(({ type }) => type === SWITCHES[kind].frame);
}

/** The server's answers to the presses of the kind from the `from`th on, each in the order pressed. */
function answer(page: Page, kind: RecordedKind, from = 0, until = sentOf(page, kind).length) {
    for (const { agent_id, on } of sentOf(page, kind).slice(from, until)) {
        page.emit(SWITCHES[kind].frame, { agent_id, on });
    }
}

const live = () => captures.live().length;

const all = (count: number, value: boolean) => Array.from({ length: count }, () => value);

describe("the block for all agents", () => {
    it("CALL-535: comes with the second joined agent and goes when only one is left, on a seat with no offers", async () => {
        const page = await callWith(1, ["hearing"]);
        const alone = page.allAgents().textContent;

        join(page, 1);
        const together = rowTitles(page);
        page.emit(PARTICIPATION_SIGNAL.AGENT_LEFT, { agent_id: idOf(0) });

        expect([alone, together, page.allAgents().textContent]).toEqual([
            "",
            [SWITCHES.hearing.title, SWITCHES.listening.title],
            "",
        ]);
    });

    it("CALL-535: moves the focus to the block's place when it goes while a part has the focus", async () => {
        const page = await callWith(2);
        partsOf(page, "listening")[0]?.focus();

        page.emit(PARTICIPATION_SIGNAL.AGENT_LEFT, { agent_id: idOf(0) });

        expect(page.focused()?.id).toBe("allAgents");
    });

    it.each(
        (["hearing", "seeing", "listening"] as const).flatMap((kind) =>
            [
                { start: "all on", off: [] as number[] },
                { start: "all off", off: [0, 1, 2] },
                { start: "mixed", off: [1] },
            ].flatMap((starting) => [true, false].map((on) => ({ kind, ...starting, on }))),
        ),
    )("CALL-536, CALL-537: one press sets every agent's $kind switch from $start to $on", async ({ kind, off, on }) => {
        const page = await callWith(3);
        for (const index of off) {
            if (kind === "listening") pressTile(page, kind, index, false);
            else record(page, kind, false, index);
        }

        press(page, kind, on);
        if (kind !== "listening") answer(page, kind);

        expect([tileSwitches(page, kind, 3), pressedParts(page, kind)]).toEqual([all(3, on), [on, !on]]);
        if (kind !== "listening") {
            expect(sentOf(page, kind).map(({ agent_id, on }) => [agent_id, on])).toEqual(
                idsOf(3).map((id) => [id, on]),
            );
        }
    });

    it.each(["hearing", "seeing"] as const)(
        "CALL-537: a press off after a press on, both still unanswered, leaves every %s switch off",
        async (kind) => {
            const page = await callWith(3);
            record(page, kind, false, 0, 1, 2);

            press(page, kind, true);
            press(page, kind, false);
            answer(page, kind);

            expect([tileSwitches(page, kind, 3), pressedParts(page, kind)]).toEqual([all(3, false), [false, true]]);
        },
    );

    it("CALL-419, CALL-420: stops the capture at a press off for all and sends no sound until each press is answered", async () => {
        const page = await callWith(3);
        page.hear(MICROPHONE);
        press(page, "hearing", true);

        press(page, "hearing", false);
        const atThePress = live();
        answer(page, "hearing", 0, 3);
        const beforeTheLastAnswers = live();
        answer(page, "hearing", 3);

        expect([atThePress, beforeTheLastAnswers, live()]).toEqual([0, 0, 0]);
    });

    it.each(["hearing", "seeing"] as const)(
        "CALL-537: a press on after a press off, both still unanswered, leaves every %s switch on",
        async (kind) => {
            const page = await callWith(3);
            press(page, kind, false);
            press(page, kind, true);
            answer(page, kind);

            expect([tileSwitches(page, kind, 3), pressedParts(page, kind)]).toEqual([all(3, true), [true, false]]);
        },
    );

    it("CALL-420: opens the capture again once every press on for all is answered after a press off", async () => {
        const page = await callWith(3);
        page.hear(MICROPHONE);

        press(page, "hearing", false);
        press(page, "hearing", true);
        answer(page, "hearing");

        expect(live()).toBe(1);
    });

    it("CALL-538: counts as the answers arrive one by one, and a tile's press meanwhile wins for its agent", async () => {
        const page = await callWith(3);
        press(page, "hearing", false);

        answer(page, "hearing", 0, 1);
        const afterTheFirst = [lineOf(page, "hearing"), pressedParts(page, "hearing")];
        pressTile(page, "hearing", 2, true);
        answer(page, "hearing", 1);

        expect([afterTheFirst, lineOf(page, "hearing"), pressedParts(page, "hearing")]).toEqual([
            [words["allAgents.someOffLine"]({ on: "2", n: "3", names: "Mozart" }), [false, false]],
            words["allAgents.someOnLine"]({ on: "1", n: "3", names: "Kepler" }),
            [false, false],
        ]);
    });

    it.each([
        { case: "all on", off: [], line: words["allAgents.allOnLine"]({ n: "4" }), pressed: [true, false] },
        {
            case: "all off",
            off: [0, 1, 2, 3],
            line: words["allAgents.allOffLine"]({ n: "4" }),
            pressed: [false, true],
        },
        {
            case: "more on than off",
            off: [2],
            line: words["allAgents.someOffLine"]({ on: "3", n: "4", names: "Kepler" }),
            pressed: [false, false],
        },
        {
            case: "more off than on",
            off: [0, 2, 3],
            line: words["allAgents.someOnLine"]({ on: "1", n: "4", names: "Ada" }),
            pressed: [false, false],
        },
        {
            case: "a tie",
            off: [1, 3],
            line: words["allAgents.someOffLine"]({ on: "2", n: "4", names: "Ada, Clara" }),
            pressed: [false, false],
        },
    ])("CALL-538: shows a part pressed only on agreement and names the smaller group: $case", async (stand) => {
        const page = await callWith(4);

        record(page, "hearing", false, ...stand.off);

        expect([lineOf(page, "hearing"), pressedParts(page, "hearing")]).toEqual([stand.line, stand.pressed]);
    });

    it.each([
        { sponsored: 1, on: true, line: words["allAgents.sponsoredOneLine"]({ name: "Mozart", standing: "an" }) },
        { sponsored: 1, on: false, line: words["allAgents.sponsoredOneLine"]({ name: "Mozart", standing: "aus" }) },
        {
            sponsored: 2,
            on: true,
            line: words["allAgents.sponsoredLine"]({ n: "2", names: "Mozart, Ada", standing: "beide an" }),
        },
        {
            sponsored: 2,
            on: false,
            line: words["allAgents.sponsoredLine"]({ n: "2", names: "Mozart, Ada", standing: "beide aus" }),
        },
        {
            sponsored: 3,
            on: true,
            line: words["allAgents.sponsoredLine"]({ n: "3", names: "Mozart, Ada, Kepler", standing: "alle an" }),
        },
        {
            sponsored: 3,
            on: false,
            line: words["allAgents.sponsoredLine"]({ n: "3", names: "Mozart, Ada, Kepler", standing: "alle aus" }),
        },
    ])(
        "CALL-539: names the $sponsored sponsored agents of four in the seeing row, on: $on",
        async ({ sponsored, on, line }) => {
            const page = await callWith(4, ["hearing"]);

            record(page, "seeing", on, ...idsOf(sponsored).keys());

            expect(lineOf(page, "seeing")).toBe(line);
        },
    );

    it("CALL-539: counts within the sponsored agents when their records differ", async () => {
        const page = await callWith(4, ["hearing"]);
        record(page, "seeing", true, 0, 1);

        record(page, "seeing", false, 2);

        expect(lineOf(page, "seeing")).toBe(
            words["allAgents.sponsoredLine"]({
                n: "3",
                names: "Mozart, Ada, Kepler",
                standing: words["allAgents.someOffLine"]({ on: "2", n: "3", names: "Kepler" }),
            }),
        );
    });

    it.each([
        { case: "a seat that sponsors none", held: ["hearing"] as const, absent: "seeing" as const },
        { case: "a call that lets no agent hear", held: ["seeing"] as const, absent: "hearing" as const },
    ])("CALL-539: leaves out the $absent row for $case", async ({ held, absent }) => {
        const page = await callWith(2, held);

        expect([rowOf(page, absent), rowTitles(page)]).toEqual([
            undefined,
            [SWITCHES[held[0]].title, SWITCHES.listening.title],
        ]);
    });

    it("CALL-540: covers only an agent whose record is here, and shows it once the record comes", async () => {
        const page = await callWith(2, ["hearing"]);
        join(page, 2);

        press(page, "hearing", false);
        const coveredAtThePress = sentOf(page, "hearing").map(({ agent_id }) => agent_id);
        answer(page, "hearing");
        record(page, "hearing", true, 2);

        expect([coveredAtThePress, lineOf(page, "hearing"), tileSwitches(page, "hearing", 3)]).toEqual([
            [idOf(0), idOf(1)],
            words["allAgents.someOnLine"]({ on: "1", n: "3", names: "Kepler" }),
            [false, false, true],
        ]);
    });

    it("CALL-538: names the one covered agent while the other's record is not here yet", async () => {
        const page = await callWith(1, ["hearing"]);

        join(page, 1);
        const whileOn = lineOf(page, "hearing");
        record(page, "hearing", false, 0);

        expect([whileOn, lineOf(page, "hearing")]).toEqual([
            words["allAgents.oneOnLine"]({ name: "Mozart" }),
            words["allAgents.oneOffLine"]({ name: "Mozart" }),
        ]);
    });

    it("CALL-540: leaves an agent that joins after a press off for all with its voice on", async () => {
        const page = await callWith(4, ["hearing"]);
        press(page, "listening", false);

        join(page, 4);

        expect([tileSwitches(page, "listening", 5), lineOf(page, "listening")]).toEqual([
            [...all(4, false), true],
            words["allAgents.someOnLine"]({ on: "1", n: "5", names: "Darwin" }),
        ]);
    });

    it("CALL-537: the others follow when an agent leaves between a press and its answer, and the refusal shows", async () => {
        const page = await callWith(3, ["hearing"]);
        page.emit(PARTICIPATION_SIGNAL.AGENT_OFFERS, { shown: false, full: false, offers: [], here: hereRowsOf() });
        press(page, "hearing", false);

        page.emit(PARTICIPATION_SIGNAL.AGENT_LEFT, { agent_id: idOf(1) });
        page.emit(PARTICIPATION_SIGNAL.AGENT_REFUSED, { reason: CONTROL_REFUSAL.AGENT_UNAVAILABLE });
        answer(page, "hearing");

        expect([lineOf(page, "hearing"), page.alert()]).toEqual([
            words["allAgents.allOffLine"]({ n: "2" }),
            expect.stringContaining("Der Agent ist gerade nicht erreichbar."),
        ]);
    });

    it("CALL-538: shows the records the server tells after a lost session and a new seat", async () => {
        const page = await callWith(2, ["hearing"]);

        page.loseSeat();
        const whileLost = rowTitles(page);
        page.emit(SIGNAL_TYPE.EXISTING_PARTICIPANTS, { participant_id: "new-seat", is_host: false });
        const atTheNewSeat = page.allAgents().textContent;
        join(page, 0, 1);
        record(page, "hearing", false, 0, 1);

        expect([whileLost, atTheNewSeat, lineOf(page, "hearing")]).toEqual([
            [SWITCHES.listening.title],
            "",
            words["allAgents.allOffLine"]({ n: "2" }),
        ]);
    });

    it("CALL-541: says why the agents do not hear this seat while a hearing switch is on, for one as for all", async () => {
        const page = await callWith(2, ["hearing"]);
        const heardSeats = {
            seats: [{ seat: ME, agent_ids: idsOf(2), not_hearing: HEARING_FAILURE.FAILED }],
        };
        const notHeard = (standing: string) =>
            words["allAgents.notHeardLine"]({ standing, reason: words["tile.notHearingFailed"] });

        page.emit(PARTICIPATION_SIGNAL.HEARD_SEATS, heardSeats);
        const onForAll = lineOf(page, "hearing");
        record(page, "hearing", false, 1);
        const onForOne = lineOf(page, "hearing");
        record(page, "hearing", false, 0);

        expect([onForAll, onForOne, lineOf(page, "hearing")]).toEqual([
            notHeard(words["allAgents.allOnLine"]({ n: "2" })),
            notHeard(words["allAgents.someOffLine"]({ on: "1", n: "2", names: "Ada" })),
            words["allAgents.allOffLine"]({ n: "2" }),
        ]);
    });

    it("CALL-420: opens the capture once a record says on after a press on, though a press off for all was never answered", async () => {
        const page = await callWith(2, ["hearing"]);
        page.hear(MICROPHONE);
        press(page, "hearing", false);
        press(page, "hearing", true);

        record(page, "hearing", true, 0, 1);

        expect(live()).toBe(1);
    });
});
