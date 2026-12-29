import { flushSync } from "svelte";
import { expect, vi } from "vitest";
import type { AgentSentence, AgentTile, FeatureCore, HearingMark, PictureBounds } from "#lib/call/feature-port.ts";
import type { AgentLink } from "#lib/call/lines.ts";
import type { FeatureView } from "#lib/ui/chat.svelte.ts";
import { TOAST_KIND } from "#lib/ui/toast.svelte.ts";
import { SIGNAL_TYPE } from "#lib/wire.ts";
import { install, installWith } from "./index.ts";
import { fakePlayers } from "./player.fixture.ts";
import { INERT_SLOTS } from "../inert-slots.fixture.ts";

export const ME = "me";

export const joined = (agentId = "a1") => ({
    agent_id: agentId,
    name: "Claude",
    sponsor: "Ada",
});

/** The here rows an offers frame lists for the agents with these ids, each under a row key of its own. */
export const hereRowsOf = (...agentIds: string[]) =>
    agentIds.map((agentId) => ({ agent_key: `row-${agentId}`, agent_id: agentId }));

export const tileActivities = (page: { tiles: Map<string, AgentTile> }) =>
    [...page.tiles.values()].map(({ activity }) => activity);

/** What the page's More dialog shows of the agent control and the block for all agents, read after the flush that draws
 * what the page's state changed. */
function moreReaders(moreItems: Element[]) {
    const onThePage = (id = "agentOffers") => {
        flushSync();
        return moreItems.filter((item) => item.id === id);
    };
    return {
        offers: () => onThePage().flatMap((item) => [...item.querySelectorAll("li")]),
        buttons: () => onThePage().flatMap((item) => [...item.querySelectorAll("button")]),
        alert: () =>
            onThePage()
                .flatMap((item) => [...item.querySelectorAll("[role=alert]")])
                .at(0)?.textContent,
        shown: () => onThePage().some((item) => item.textContent !== ""),
        sentence: () =>
            onThePage()
                .flatMap((item) => [...item.querySelectorAll("p")])
                .at(0)?.textContent,
        focused: () => moreItems.find((item) => item.contains(document.activeElement)),
        allAgents: () => onThePage("allAgents")[0] as Element,
    };
}

/** Hooks the page registers with the core: `add` takes one as the core's slot does, and `run` calls them all. */
function hookList<Arguments extends unknown[] = []>() {
    const hooks: ((...told: Arguments) => void)[] = [];
    return {
        add: (hook: (...told: Arguments) => void) => {
            hooks.push(hook);
        },
        run: (...told: Arguments) => {
            hooks.forEach((hook) => {
                hook(...told);
            });
        },
    };
}

/** The slots that register a feature's hooks for how a tile's looks ended, and what a test does to them. */
function fakeLookEnds() {
    const figureEnded = hookList<[key: string, reason: string]>();
    const videoEnded = hookList<[key: string, reason: string]>();
    const videoShown = hookList<[key: string]>();
    return {
        slots: {
            onAgentFigureEnded: figureEnded.add,
            onAgentVideoEnded: videoEnded.add,
            onAgentVideoShown: videoShown.add,
        } satisfies Partial<FeatureCore>,
        drivers: {
            // The tile under `key` ended its figure or its face for `reason`, as the stage tells the feature.
            endFigure: figureEnded.run,
            endVideo: videoEnded.run,
            // The face of the tile under `key` is drawn, as the stage tells the feature.
            showVideo: videoShown.run,
        },
    };
}

/** The page's session: the core's slots that tell of it, and what a test does to it. */
function fakeSession() {
    const sessionLive = hookList();
    const sessionDown = hookList();
    const sessionLost = hookList();
    let isLive = true;
    let isConnected = true;
    return {
        slots: {
            isConnected: () => isConnected,
            onSessionLive: sessionLive.add,
            onSessionDown: sessionDown.add,
            onSessionLost: sessionLost.add,
            isSessionLive: () => isLive,
        } satisfies Partial<FeatureCore>,
        drivers: {
            turnLive: () => {
                isLive = true;
                sessionLive.run();
            },
            // The socket drops: the page's session is no longer live.
            turnDown: () => {
                isLive = false;
                sessionDown.run();
            },
            // The server ended the session: signaling has dropped its socket, so nothing can be sent.
            endSession: () => {
                isConnected = false;
            },
            // The server refused the resume: the seat is gone, and the page joins anew.
            loseSeat: sessionLost.run,
        },
    };
}

export async function installedParticipation(installOn?: typeof install) {
    const players = fakePlayers();
    // The handlers of each frame type, in the order they registered, as the page's signaling calls them.
    const handlers = new Map<string, ((frame: never) => void)[]>();
    const sent: unknown[] = [];
    // The frames sent as transient: the parts of a look's picture, which nothing keeps.
    const sentTransient: unknown[] = [];
    const tiles = new Map<string, AgentTile>();
    // The marks each person's tile shows now, by participant (null is the own tile); a tile with none is not in it.
    const hearingMarks = new Map<string | null, readonly HearingMark[]>();
    // The tile key and gesture of each call the page made to an agent's figure.
    const gestures: [string, string][] = [];
    // The tile key and sentence of each call the page made to an agent's figure's speak, null for none.
    const figureSentences: [string, AgentSentence | null][] = [];
    // The tile key and framing of each call the page made to frame an agent's figure.
    const framings: [string, string][] = [];
    const thoughts: [string, boolean][] = [];
    const toasts: { text: string; kind: string }[] = [];
    const lines: FeatureView[] = [];
    // The link the page last handed the chat for the agents that read its lines.
    let lineReaders: AgentLink = { names: [], frameType: "", send: vi.fn() };
    const moreItems: Element[] = [];
    const callEnded = hookList();
    const session = fakeSession();
    const lookEnds = fakeLookEnds();
    // What the camera gives: a picture's base64 text, none or an error it fails with; the bounds each request named.
    let picture: string | Error | null | Promise<string | null> = null;
    const pictureBounds: PictureBounds[] = [];
    const microphoneHandlers: ((stream: MediaStream | null) => void)[] = [];
    const more = document.createElement("dialog");
    more.open = true;
    document.body.append(more);
    const core: FeatureCore = {
        on: (type, handler) => {
            handlers.set(type, [...(handlers.get(type) ?? []), handler]);
        },
        send: (frame, options) => {
            (options?.transient === true ? sentTransient : sent).push(frame);
        },
        showToast: (text, kind) => {
            toasts.push({ text, kind });
        },
        toastKind: TOAST_KIND,
        ...INERT_SLOTS,
        ...session.slots,
        showHearingMarks: (participantId, marks) => {
            if (marks.length === 0) hearingMarks.delete(participantId);
            else hearingMarks.set(participantId, marks);
        },
        drawAgentFigures: vi.fn(),
        ...lookEnds.slots,
        gestureAgentFigure: (key, gesture) => {
            gestures.push([key, gesture]);
        },
        frameAgentFigure: (key, framing) => {
            framings.push([key, framing]);
        },
        speakAgentFigure: (key, sentence) => {
            figureSentences.push([key, sentence]);
        },
        thinkAgentFigure: (key, thinking) => {
            thoughts.push([key, thinking]);
        },
        closeMore: vi.fn(),
        showAgentTile: (tile, key = "agent") => {
            if (tile === null) tiles.delete(key);
            else tiles.set(key, tile);
        },
        addMoreItems: (...items) => {
            moreItems.push(...items);
            more.append(...items);
        },
        receiveChatLine: (view: FeatureView) => {
            lines.push(view);
        },
        pinLastChatLine: vi.fn(),
        showChatCard: vi.fn(),
        setLineReaders: (link) => {
            lineReaders = link;
        },
        onMicrophone: (handler) => {
            microphoneHandlers.push(handler);
            handler(null);
        },
        takePicture: (bounds) => {
            pictureBounds.push(bounds);
            return picture instanceof Error ? Promise.reject(picture) : Promise.resolve(picture);
        },
        onCallEnded: callEnded.add,
        startLink: null,
    };
    await (installOn ?? ((on) => installWith(on, players.createPlayer)))(core);
    const emit = (type: string, frame: object) => {
        const registered = handlers.get(type) ?? [];
        expect(registered, `no handler for ${type}`).not.toHaveLength(0);
        registered.forEach((handler) => {
            (handler as (frame: object) => void)(frame);
        });
    };
    return {
        emit,
        players,
        sent,
        sentTransient,
        tiles,
        hearingMarks,
        gestures,
        framings,
        figureSentences,
        thoughts,
        toasts,
        lines,
        lineReaders: () => lineReaders,
        ...moreReaders(moreItems),
        ...lookEnds.drivers,
        ...session.drivers,
        endCall: callEnded.run,
        pictureBounds,
        cameraGives: (base64: string | Error | null) => {
            picture = base64;
        },
        // The camera gives its picture only when the returned function is called.
        cameraGivesLater: () => {
            const { promise, resolve } = Promise.withResolvers<string | null>();
            picture = promise;
            return resolve;
        },
        hear: (stream: MediaStream | null) => {
            microphoneHandlers.forEach((handler) => {
                handler(stream);
            });
        },
        seat: (isHost: boolean, signal: string = SIGNAL_TYPE.ROOM_CREATED, participantId: string = ME) => {
            emit(signal, { participant_id: participantId, is_host: isHost });
        },
    };
}
