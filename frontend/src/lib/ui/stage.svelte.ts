// The whole stage port: the own picture of the call tile and the pre-join preview and the remote tiles, which
// `Tiles.svelte` renders. The tiles' streams stay in plain maps outside the reactive state, in `remote-media-registry.ts`.

import type { Attachment } from "svelte/attachments";
import { SvelteMap } from "svelte/reactivity";
import { untrack } from "svelte";
import {
    AGENT_ACTIVITY,
    AGENT_FIGURE,
    DEFAULT_AGENT_KEY,
    type AgentFigureDrawer,
    type AgentFigureHandle,
    type AgentGestureClips,
    type AgentTile,
    type AgentVideo,
    type HearingMark,
    type TilePlacement,
} from "#lib/call/feature-port.ts";
import type { ConnectionQuality, RemoteMediaState } from "#lib/call/stage-port.ts";
import { iceServers } from "#lib/call/mesh.ts";
import { state } from "#lib/call/state.ts";
import type { FeatureView } from "#lib/ui/chat.svelte.ts";
import { chairStyle } from "#lib/ui/chairs.ts";
import {
    dropRemoteStreamAndQuality,
    dropRemoteVideo,
    dropScreenStream,
    keepRemoteQuality,
    keepRemoteStream,
    keepRemoteVideo,
    keepScreenStream,
    remoteVideoOf,
} from "#lib/ui/remote-media-registry.ts";
import { dropDrawnFigure, forgetThinking, keepDrawnFigure, turnFigures } from "#lib/ui/stage-figures.ts";
import "./chairs.css";

// The starting values are what the layout's markup shows before the first call.
export const ownPicture = $state<{
    stream: MediaStream | null;
    delivery: number;
    showsVideo: boolean;
    muted: boolean;
}>({ stream: null, delivery: 0, showsVideo: true, muted: false });

export function showLocalStream(stream: MediaStream | null) {
    ownPicture.stream = stream;
    // The same stream arrives again after a track swap; the counter is what makes the video take it again.
    ownPicture.delivery += 1;
}

export function updateLocalPreview() {
    ownPicture.showsVideo = state.videoEnabled;
    ownPicture.muted = !state.audioEnabled;
}

export interface RemoteTile {
    readonly id: string;
    name: string;
    pictureReady: boolean;
    streamDelivery: number;
    qualityDelivery: number;
    readonly showsVideo: boolean;
    readonly isMuted: boolean;
    readonly isSpeaking: boolean;
}

// In join order: appended on add, spliced on remove, never sorted.
export const remoteTiles = $state<RemoteTile[]>([]);

export interface ScreenShare {
    readonly participantId: string;
    readonly name: string;
    streamDelivery: number;
}

// The screens being shared, each a tile of its own beside the sharer's camera tile.
export const screenShares = $state<ScreenShare[]>([]);

// The agents' tiles come from the features that own the agents; an agent is no person, so it has no stream and no place in the call. They stay in the order they were shown.
export const agentTiles = new SvelteMap<string, AgentTile>();

export function showAgentTile(tile: AgentTile | null, key: string = DEFAULT_AGENT_KEY) {
    if (tile === null) {
        agentTiles.delete(key);
        forgetThinking(key);
    } else agentTiles.set(key, tile);
    refreshListening();
}

// The ear marks each person's tile shows, by participant id and the own tile by `OWN_TILE_ID`: a mark can arrive before its tile and goes with it.
const hearingMarks = new SvelteMap<string, readonly HearingMark[]>();

export function showHearingMarks(participantId: string | null, marks: readonly HearingMark[]) {
    const key = participantId ?? OWN_TILE_ID;
    if (marks.length === 0) hearingMarks.delete(key);
    else hearingMarks.set(key, marks);
}

export function hearingMarksOf(participantId: string | null): readonly HearingMark[] {
    return hearingMarks.get(participantId ?? OWN_TILE_ID) ?? [];
}

// The narrowest tile that shows an ear mark's pill: hopin.css puts every chip, shrunk to its track, into a corner below it. It is the narrowest hearing chip (hopin.css's --hear-narrowest, 81px) plus the tile's two 8px insets.
const NARROW_TILE_WIDTH = 97;

/** Whether a tile is under `NARROW_TILE_WIDTH`. A tile not yet measured has no width, and Number(undefined) is NaN, which is never narrow. */
export function isNarrowTile(tileWidth: number | undefined) {
    return Number(tileWidth) < NARROW_TILE_WIDTH;
}

// Under this width the longest not-hearing reason has no room beside the connection-quality icon: the column's 8px inset, the mark's 30px ear, 6px gap and 20px pill padding, "Sprachdienst" in one piece (about 78px), a 4px gap and the icon's 29px at 10px from the edge come to 185px, rounded up.
const NARROW_BESIDE_ICON_WIDTH = 200;
// An ear mark column's top: at the tile's 8px inset, or below the icon (its 10px top, 24px height and a 4px gap).
const EAR_MARKS_TOP = 8;
const EAR_MARKS_TOP_BELOW_ICON = 38;
// The width the column lacks: its two 8px insets, or beside the icon its 8px inset, the icon's 29px at 10px from the edge and a 4px gap.
const EAR_MARKS_INSETS = 16;
const EAR_MARKS_INSETS_BESIDE_ICON = 51;
// What the name pill takes at the tile's foot: 10px from the edge and 28px high.
const NAME_PILL_REACH = 38;
// A mark is its 30px ear, and with a reason a 4px margin and 22px lines: the agent's name and the longest reason of either language, "no access to the speech service". Each row is the least column width that holds them in that many lines. Under the last one no line count holds them: the longest word of a reason, "Sprachdienst" (about 78px), would break beside the ear's 30px, the 6px gap and the pill's 20px padding.
const BARE_MARK_HEIGHT = 30;
const REASON_LINES_BY_COLUMN_WIDTH = [
    [241, 2],
    [157, 3],
    [134, 4],
] as const;
const EAR_MARKS_GAP = 4;

/** A person's tile as its ear marks see it: the measured size, unknown before the first measure, and whether it sits at a chair. */
export interface EarMarkTile {
    readonly width: number | undefined;
    readonly height: number | undefined;
    readonly placed: boolean;
}

/** Whether a stage view or a shared screen has the stage, so that the camera tiles form a strip and show neither name pill nor connection-quality icon. */
export function isStripStage() {
    return stageSurface.view !== null || screenShares.length > 0;
}

/** How a person's ear marks stand on their tile: a column of pills at the top left, that column below the connection-quality icon, a column of bare ears, or a row of bare ears. */
export type EarMarkForm = "column" | "below-icon" | "ears" | "ear-row";

/** The height of the column of every mark at the column's width, each reason counted as the longest one. */
function earMarkColumnHeight(columnWidth: number, marks: readonly HearingMark[]) {
    const lines = REASON_LINES_BY_COLUMN_WIDTH.find(([width]) => columnWidth >= width)?.[1] ?? Number.POSITIVE_INFINITY;
    return marks.reduce(
        (height, mark) => height + (mark.notHearingReason === undefined ? BARE_MARK_HEIGHT : 4 + 22 * lines),
        EAR_MARKS_GAP * (marks.length - 1),
    );
}

/** The form of a person's ear marks: the column of pills only where it fits whole, above the name pill or, on a strip tile, which has none, inside the tile; else only ears, as at a chair and on a narrow tile. A tile not yet measured has the column. `underIcon` says the person's tile shows a connection-quality icon off the strip, below which a column on a tile too narrow beside it begins. */
export function earMarkForm(tile: EarMarkTile, marks: readonly HearingMark[], underIcon: boolean): EarMarkForm {
    if (tile.placed || isNarrowTile(tile.width)) return "ears";
    if (tile.width === undefined) return "column";
    const strip = isStripStage();
    const icon = underIcon && !strip;
    const belowIcon = icon && tile.width < NARROW_BESIDE_ICON_WIDTH;
    const insets = icon && !belowIcon ? EAR_MARKS_INSETS_BESIDE_ICON : EAR_MARKS_INSETS;
    const top = belowIcon ? EAR_MARKS_TOP_BELOW_ICON : EAR_MARKS_TOP;
    const foot = strip ? 0 : NAME_PILL_REACH;
    if (top + earMarkColumnHeight(tile.width - insets, marks) + foot > Number(tile.height)) return "ear-row";
    return belowIcon ? "below-icon" : "column";
}

/** The id of the person's own tile in the layout. */
export const OWN_TILE_ID = "localContainer";

/** The id of the tile of a person or an agent, by its participant id or its key. */
export function tileIdOf(key: string) {
    return "container-" + key;
}

/** Which of an agent tile's chips shrink to their icon: the see chip on a narrow tile and while the tile shows a figure, which leave less room; the hearing chip on a narrow tile, on a tile too small for its label (`spacious` is false) and while the tile shows a figure; the listen chip wherever its whole label and the see chip would not fit in one row: on a narrow or figured tile, on a tile too small for its label (`spacious` is false) and beside the see chip, which is whole only on a spacious tile with no figure. Only a sponsor's tile has a see chip; the hearing chip is on every agent's tile, while the call lets agents hear. All of them shrink where they stand in one row. */
export function compactChips(tile: {
    figured: boolean;
    narrow: boolean;
    spacious: boolean;
    seeing: boolean;
    inOneRow: boolean;
}) {
    const shrunk = tile.narrow || tile.figured || tile.inOneRow;
    return {
        hearing: shrunk || !tile.spacious,
        seeing: shrunk,
        listening: shrunk || tile.seeing || !tile.spacious,
    };
}

// The call core draws no figure itself: the feature that does hands over its drawer, and a tile without one or without a figure and a face stays as it is.
let figureDrawer: AgentFigureDrawer | null = null;

export function drawAgentFigures(drawer: AgentFigureDrawer) {
    figureDrawer = drawer;
}

let figureEndedHook: ((key: string, reason: string) => void) | null = null;

export function onAgentFigureEnded(hook: (key: string, reason: string) => void) {
    figureEndedHook = hook;
}

let videoShownHook: ((key: string) => void) | null = null;

export function onAgentVideoShown(hook: (key: string) => void) {
    videoShownHook = hook;
}

let videoEndedHook: ((key: string, reason: string) => void) | null = null;

export function onAgentVideoEnded(hook: (key: string, reason: string) => void) {
    videoEndedHook = hook;
}

let ownSpeaking = false;

/** The ids of the tiles of everyone who speaks now, in the stage's order: the own tile, the people's, the agents'. */
function speakingTileIds(): string[] {
    return [
        ...(ownSpeaking ? [OWN_TILE_ID] : []),
        ...remoteTiles.filter((tile) => tile.isSpeaking).map((tile) => tileIdOf(tile.id)),
        ...[...agentTiles]
            .filter(([, agent]) => agent.activity === AGENT_ACTIVITY.SPEAKING)
            .map(([key]) => tileIdOf(key)),
    ];
}

/** Whom a figure listens to: the one it listens to while they still speak, else the first who speaks; never its own tile, and nobody in silence. */
function listeningTarget(current: string | null, speaking: readonly string[], ownTile: string): string | null {
    const others = speaking.filter((tileId) => tileId !== ownTile);
    if (current !== null && others.includes(current)) return current;
    return others[0] ?? null;
}

function refreshListening() {
    const speaking = speakingTileIds();
    turnFigures((key, current) => listeningTarget(current, speaking, tileIdOf(key)));
}

export function setOwnSpeaking(speaking: boolean) {
    ownSpeaking = speaking;
    refreshListening();
}

interface AgentFigureSpot {
    key: string;
    path?: string;
    gestures?: AgentGestureClips;
    room?: string;
    framing?: string;
    video?: AgentVideo;
}

/** The face with the ICE servers the call holds, which its viewer is made with. */
function videoLookOf(video: AgentVideo | undefined) {
    return video && { path: video.path, iceServers: iceServers() };
}

/** Draws the looks the tile names, which report to `host` and to the hooks under the tile's key. */
function drawLooks(drawer: AgentFigureDrawer, host: HTMLElement, spot: AgentFigureSpot): AgentFigureHandle {
    const { key, path, gestures, room, framing, video } = spot;
    return drawer(
        host,
        {
            figure: path === undefined ? undefined : { path, gestures, room },
            video: videoLookOf(video),
            framing,
        },
        {
            figure: (state, reason) => {
                host.dataset.figure = state;
                if (reason === undefined) return;
                host.dataset.figureEnd = reason;
                figureEndedHook?.(key, reason);
            },
            videoShown: () => {
                videoShownHook?.(key);
            },
            videoEnded: (code) => {
                videoEndedHook?.(key, code);
            },
        },
    );
}

/** A Svelte action on an agent tile's video layer: `data-figure` holds how its figure or face stands, `data-figure-end` why its figure ended, and a new figure path draws afresh; the clips and the room go with the path they came with, and another face object goes to the looks already drawn. */
export function agentFigure(host: HTMLElement, spot: AgentFigureSpot) {
    // The key is the tile's own and never changes while its action lives.
    const { key } = spot;
    let drawnPath = spot.path;
    let drawnVideo = spot.video;
    let drawn: AgentFigureHandle | null = null;

    function stop() {
        drawn?.stop();
        drawn = null;
        dropDrawnFigure(key);
    }

    function draw(spotted: AgentFigureSpot) {
        const { path, video } = spotted;
        stop();
        delete host.dataset.figureEnd;
        if (figureDrawer === null || (path === undefined && video === undefined)) {
            delete host.dataset.figure;
            return;
        }
        host.dataset.figure = AGENT_FIGURE.LOADING;
        drawn = drawLooks(figureDrawer, host, spotted);
        keepDrawnFigure(key, drawn);
        refreshListening();
    }

    draw(spot);
    return {
        // Svelte calls update with the unchanged path and face whenever the tile's entry re-renders; only a new path
        // draws afresh.
        update(next: AgentFigureSpot) {
            const redrawn = next.path !== drawnPath;
            if (!redrawn && next.video === drawnVideo) return;
            drawnPath = next.path;
            drawnVideo = next.video;
            // A tile that drew nothing yet, or has neither a figure nor a face left, is drawn or cleared whole.
            if (redrawn || drawn === null || (next.path === undefined && next.video === undefined)) draw(next);
            else drawn.video(videoLookOf(next.video));
        },
        destroy: stop,
    };
}

// The one view a feature shows on the stage; while it is there the layout puts every tile into a strip.
export const stageSurface = $state<{ view: FeatureView | null }>({ view: null });

/** The id of the element the stage's view lies in, which the tiles at chairs are measured from. */
export const STAGE_VIEW_ID = "stageView";

// The style of each tile that sits at a chair, by tile id; a tile in it has left the strip, in the parent it stays in.
export const chairStyles = new SvelteMap<string, string>();

interface ChairRequest {
    placement: TilePlacement;
    changed: (placed: (string | null)[]) => void;
}

let chairRequest: ChairRequest | null = null;

/** The rectangle of an element a placement stands on: the stage view and the tile grid are there while one stands. */
const rectOf = (selector: string) => (document.querySelector(selector) as Element).getBoundingClientRect();

/** Where the tiles' own origin lies from the stage view's top-left: the tiles are positioned in their grid's. */
function tilesShift() {
    const view = rectOf(`#${STAGE_VIEW_ID}`);
    const tiles = rectOf("#videoGrid .tiles");
    return { x: view.left - tiles.left, y: view.top - tiles.top };
}

function hasTile(participantId: string | null) {
    return participantId === null || findTile(participantId) !== undefined;
}

/** Put the requested tiles at their spots; those it has are placed, in the order of the spots. */
function placeRequested({ placement: { frame, spots } }: ChairRequest): (string | null)[] {
    chairStyles.clear();
    const shift = tilesShift();
    const placed = spots.filter((spot) => hasTile(spot.participantId));
    for (const spot of placed) {
        const tileId = spot.participantId === null ? OWN_TILE_ID : tileIdOf(spot.participantId);
        chairStyles.set(tileId, chairStyle(spot, frame, shift));
    }
    return placed.map((spot) => spot.participantId);
}

/** An attachment that gives the tile its chair's style while it sits at one and clears its inline style afterwards: no other inline style is live while a view is on the stage. */
export function atChair(tileId: string): Attachment<HTMLElement> {
    return (tile) => {
        const style = chairStyles.get(tileId);
        if (style === undefined) return;
        tile.style.cssText = style;
        return () => {
            tile.style.cssText = "";
        };
    };
}

export function placeTiles(placement: TilePlacement, changed: ChairRequest["changed"]) {
    chairRequest = { placement, changed };
    return placeRequested(chairRequest);
}

/** A tile came or went, one at a time: tell the request that placed tiles if the count of placed tiles changed. */
function tilesChanged() {
    const request = chairRequest;
    if (request === null) return;
    const before = chairStyles.size;
    const placed = placeRequested(request);
    if (before !== chairStyles.size) request.changed(placed);
}

export function showStage(view: FeatureView | null) {
    stageSurface.view = view;
    chairRequest = null;
    chairStyles.clear();
}

/** The tiles the stage lays out: the own one, the people's and the agents'. */
export function stageTileCount() {
    return remoteTiles.length + 1 + agentTiles.size;
}

// A media state can arrive before its tile and a speaking report after the tile is gone, so these follow the person, not the tile.
const mediaStates = new SvelteMap<string, RemoteMediaState>();
const speakingByParticipant = new SvelteMap<string, boolean>();

function findTile(participantId: string) {
    return remoteTiles.find((tile) => tile.id === participantId);
}

function createTile(participantId: string): RemoteTile {
    return {
        id: participantId,
        name: state.namesByParticipant.get(participantId) ?? "",
        pictureReady: false,
        streamDelivery: 0,
        qualityDelivery: 0,
        get showsVideo() {
            return this.pictureReady && mediaStates.get(this.id)?.video !== false;
        },
        get isMuted() {
            return mediaStates.get(this.id)?.audio === false;
        },
        get isSpeaking() {
            return speakingByParticipant.get(this.id) === true && !this.isMuted;
        },
    };
}

// Runs inside an action's update, which Svelte tracks; the refresh must not become one of its dependencies.
export function refreshPictureReady(participantId: string) {
    untrack(() => {
        const video = remoteVideoOf(participantId);
        const tile = findTile(participantId);
        if (!video || !tile) return;
        const pictureArrives = (video.srcObject as MediaStream | null)
            ?.getVideoTracks()
            .some((track) => track.readyState === "live" && !track.muted);
        tile.pictureReady = Boolean(pictureArrives) && video.readyState >= video.HAVE_CURRENT_DATA;
    });
}

export function registerRemoteVideo(participantId: string, video: HTMLVideoElement) {
    const onFirstFrame = () => {
        refreshPictureReady(participantId);
    };
    video.addEventListener("loadeddata", onFirstFrame);
    keepRemoteVideo(participantId, video);
    return () => {
        video.removeEventListener("loadeddata", onFirstFrame);
        dropRemoteVideo(participantId);
    };
}

export function addRemoteTile(participantId: string) {
    remoteTiles.push(createTile(participantId));
    tilesChanged();
}

export function removeRemoteTile(participantId: string) {
    mediaStates.delete(participantId);
    speakingByParticipant.delete(participantId);
    hearingMarks.delete(participantId);
    dropRemoteStreamAndQuality(participantId);
    showRemoteScreen(participantId, null);
    const index = remoteTiles.findIndex((tile) => tile.id === participantId);
    if (index === -1) return false;
    remoteTiles.splice(index, 1);
    refreshListening();
    tilesChanged();
    return true;
}

export function showRemoteStream(participantId: string, stream: MediaStream) {
    const tile = findTile(participantId);
    if (!tile) return;
    keepRemoteStream(participantId, stream);
    tile.streamDelivery += 1;
}

export function showRemoteScreen(participantId: string, stream: MediaStream | null) {
    const existing = screenShares.find((share) => share.participantId === participantId);
    if (stream === null) {
        dropScreenStream(participantId);
        if (existing) screenShares.splice(screenShares.indexOf(existing), 1);
        return;
    }
    keepScreenStream(participantId, stream);
    if (existing) {
        existing.streamDelivery += 1;
    } else {
        screenShares.push({
            participantId,
            get name() {
                return findTile(participantId)?.name ?? "";
            },
            streamDelivery: 1,
        });
    }
}

export function showRemoteName(participantId: string) {
    const tile = findTile(participantId);
    if (tile) tile.name = state.namesByParticipant.get(participantId) ?? "";
}

export function setRemoteMediaState(participantId: string, mediaState: RemoteMediaState) {
    mediaStates.set(participantId, mediaState);
    refreshPictureReady(participantId);
    refreshListening();
}

export function setRemoteSpeaking(participantId: string, speaking: boolean) {
    speakingByParticipant.set(participantId, speaking);
    refreshListening();
}

export function setConnectionQuality(participantId: string, quality: ConnectionQuality) {
    const tile = findTile(participantId);
    if (!tile) return;
    keepRemoteQuality(participantId, quality);
    tile.qualityDelivery += 1;
}
