// The seam where a feature's browser module reaches the call core. The page hands `FeatureCore` to each
// feature's `install` before signaling connects; besides `featureView`, which builds what it hands over, a
// feature imports only the generated wires (the core's `lib/wire.ts` and its own `wire.ts`) and the core's types.
// The slots are the call core's few: a frame handler, sending a frame and asking whether the socket is connected,
// a toast, an item in More, a chat line no person wrote or a line pinned last, a card between the chat's header
// and its lines, the agents that read the chat's lines, a view on the stage and the places of the tiles in it, the ear marks on the tiles of the people agents hear, an agent's tile and the drawer of its
// figure, the person's microphone, hooks for the call's end and for the session turning live and the start link the page was opened at. The three chat slots take a feature view, a component bound to its props that a feature
// builds with core chat's `featureView`; the core renders it and never names what it shows or any agent kind.

import type { TurnOutcome } from "overnightworks-design";
import type { AgentLink } from "#lib/call/lines.ts";
import type { FeatureView } from "#lib/ui/chat.svelte.ts";
import type { StartLink } from "#lib/ui/navigation.ts";
import type { TOAST_KIND, ToastAction, ToastKind } from "#lib/ui/toast.svelte.ts";
import type { ServerFrameByType } from "#lib/wire.ts";

export interface OutgoingFrame {
    type: string;
    [field: string]: unknown;
}

export interface SendOptions {
    transient?: boolean;
}

export const AGENT_ACTIVITY = {
    THINKING: "thinking",
    WAITING: "waiting",
    SPEAKING: "speaking",
    PRESENT: "present",
} as const;
export type AgentActivity = (typeof AGENT_ACTIVITY)[keyof typeof AGENT_ACTIVITY];

export const AGENT_FIGURE = {
    LOADING: "loading",
    DRAWN: "drawn",
    ENDED: "ended",
} as const;
export type AgentFigure = (typeof AGENT_FIGURE)[keyof typeof AGENT_FIGURE];

/** The sounds of a sentence read so far, as IPA with the seconds from its audio's first sample at which each starts and ends, and a read of how many of those seconds have played. */
export interface AgentSounds {
    sounds: readonly { readonly ipa: string; readonly start: number; readonly end: number }[];
    played: () => number;
}

/** A sentence the agent speaks: the audio node its voice plays through, which the mouth follows, the name of the mood its face shows and the sounds the mouth takes its shape from; a field it lacks leaves the mouth still, the face neutral or the mouth to the voice's loudness. */
export interface AgentSentence {
    voice?: AudioNode;
    mood?: string;
    sounds?: AgentSounds;
}

/** What the drawn looks of a tile offer the page: `stop` takes them away and is the last the drawer reports; `gesture` plays the gesture of that name once, and is dropped while the figure is loading; `frame` takes the framing of that name, which a figure still loading shows once it is drawn; `listen` turns the figure toward the tile of whoever speaks, null toward nobody; `speak` makes the figure speak the sentence, null makes it stop; `think` shows whether its agent thinks; one `listen`, `speak` or `think` given while the figure loads holds once it is drawn; `video` gives the tile another face, or none, without drawing its figure again. */
export interface AgentFigureHandle {
    stop: () => void;
    gesture: (name: string) => void;
    frame: (name: string) => void;
    listen: (speaker: Element | null) => void;
    speak: (sentence: AgentSentence | null) => void;
    think: (working: boolean) => void;
    video: (video: AgentVideoLook | undefined) => void;
}

/** The same-origin paths of a persona's clips, by the name of the gesture each replaces. */
export type AgentGestureClips = Readonly<Record<string, string>>;

/** An agent's live video face, by the same-origin path this seat starts its viewer at. The object is the look: the same object is the same viewer, and an equal new one starts another, because a resumed seat has lost its viewer. */
export interface AgentVideo {
    readonly path: string;
}

/** A video face with the ICE servers its viewer's media may go through; their relay credential is never logged. */
export interface AgentVideoLook extends AgentVideo {
    readonly iceServers: readonly RTCIceServer[];
}

/** The looks of one tile, the face ahead of the figure: the figure at the same-origin `path`, with the clips at `gestures` where it has any, behind it the persona's room read from the same-origin path `room` when it has one; `framing` names the framing the figure is seen in from its first frame (the figure's own default when none). */
export interface AgentLooks {
    readonly figure?: { readonly path: string; readonly gestures?: AgentGestureClips; readonly room?: string };
    readonly video?: AgentVideoLook;
    readonly framing?: string;
}

/** How a tile's looks tell the stage what it shows: `figure` says how the tile stands, `LOADING`, `DRAWN` or `ENDED`, an end of the figure with the `reason` it ended for; `videoShown` says that the face is drawn, `videoEnded` gives the code it ended with. */
export interface AgentLooksReports {
    readonly figure: (figure: AgentFigure, reason?: string) => void;
    readonly videoShown: () => void;
    readonly videoEnded: (code: string) => void;
}

/** Draws the looks into `host` and reports how they stand; the tile shows its symbol until `DRAWN`. */
export type AgentFigureDrawer = (host: HTMLElement, looks: AgentLooks, reports: AgentLooksReports) => AgentFigureHandle;

/** The switch on an agent's tile that lets the agent hear the person: the tile shows `on` and hands each press, as the value it asks for, to `onChange`; it holds no state of its own. An on switch may carry `notHearingReason`, the sentence that says why the agent does not hear the person right now: the tile shows the switch in the kit's not-hearing look. */
export type AgentHearing =
    | { on: false; onChange: (on: boolean) => void }
    | { on: true; onChange: (on: boolean) => void; notHearingReason?: string };

/** The switch on an agent's tile that lets the person hear the agent in their own browser: the tile shows `on` and hands each press, as the value it asks for, to `onChange`; it holds no state of its own. */
export interface AgentListening {
    on: boolean;
    onChange: (on: boolean) => void;
}

/** The switch on an agent's tile that lets the agent see the person: the tile shows `on` and hands each press, as the value it asks for, to `onChange`; it holds no state of its own. */
export interface AgentSeeing {
    on: boolean;
    onChange: (on: boolean) => void;
}

/** What the stage shows of an agent in the call: a tile with its name, an AI badge and what it is doing; a dialed-in agent also names its sponsor, one with a stated `turnState` shows it beside the name, and one with a figure names the same-origin path that serves it the paths of the clips it brings, the path of the room it is seen in and the framing its agent has taken, and one with a live face names it; a tile with `hearing`, `listening` or `seeing` carries the person's switch for the agent, and a tile with `looking` shows the mark of a look. */
export interface AgentTile {
    name: string;
    activity: AgentActivity;
    sponsor?: string;
    keepDays?: number;
    figure?: string;
    gestures?: AgentGestureClips;
    room?: string;
    framing?: string;
    video?: AgentVideo;
    hearing?: AgentHearing;
    listening?: AgentListening;
    seeing?: AgentSeeing;
    looking?: boolean;
    turnState?: TurnOutcome;
}

/** The key of the tile a feature shows without naming one: a feature with several agents gives each its own. */
export const DEFAULT_AGENT_KEY = "agent";

/** What a still picture of the person's camera may be: the longer side in pixels, the encoded picture's bytes and the time the camera may take for its frame. */
export interface PictureBounds {
    maxPixels: number;
    maxBytes: number;
    maxMilliseconds: number;
}

/** A rectangle in CSS px; `x` and `y` are its top-left corner. */
export interface Rect {
    x: number;
    y: number;
    w: number;
    h: number;
}

/** The four corner radii of a tile in CSS px. */
export interface Corners {
    tl: number;
    tr: number;
    br: number;
    bl: number;
}

/** Where one person's tile goes: the participant (null is the person's own tile), the rectangle it fills and the radii
 * of its corners, null for the ellipse inscribed in the rectangle. Every coordinate is from the stage view's top-left. */
export interface TileSpot {
    participantId: string | null;
    rect: Rect;
    radius: Corners | null;
}

/** The rectangle the tiles are clipped to, beside the spots they fill. */
export interface TilePlacement {
    frame: Rect;
    spots: readonly TileSpot[];
}

/** The ear mark of one agent on a person's tile: `key` is the agent's own and tells the marks of one tile apart, `agent` is the name the mark shows, and the mark shows the kit's not-hearing look when it carries a reason. */
export interface HearingMark {
    key: string;
    agent: string;
    /** Why the agent does not hear the person right now, as a sentence; absent while it hears them. */
    notHearingReason?: string;
}

/** `Frames` is the feature's own `<Feature>FrameByType`; a handler takes the frame of the signal it registers for, from the feature's frames or the core's. */
export interface FeatureCore<Frames extends object = object> {
    on<Type extends (keyof Frames | keyof ServerFrameByType) & string>(
        type: Type,
        handler: (frame: (Frames & ServerFrameByType)[Type]) => void,
    ): void;
    /** A `transient` frame is sent once and nothing keeps it: a reconnect does not replay it and one sent while the session is not live is dropped, so a payload that must not outlast its use is not retained. */
    send(frame: OutgoingFrame, options?: SendOptions): void;
    isConnected(): boolean;
    showToast(text: string, kind: ToastKind, action: ToastAction | null): void;
    toastKind: typeof TOAST_KIND;
    addMoreItems(...items: Element[]): void;
    /** Close the More menu, as after an action in one of its items that shows its effect elsewhere. */
    closeMore(): void;
    /** Show a line no person wrote, counted as unread like a person's. */
    receiveChatLine(view: FeatureView): void;
    /** Keep a view below every later line until another view, or null, takes its place. */
    pinLastChatLine(view: FeatureView | null): void;
    /** Show a view between the chat's header and its lines until another view, or null, takes its place. */
    showChatCard(view: FeatureView | null): void;
    /** Name the agents the page shows as joined and say how a person's line reaches them: the chat sends each line through `send` while an agent is named, and says above its composer who reads along. Called again with none named when the last leaves. */
    setLineReaders(link: AgentLink): void;
    /** Show an agent's tile on the stage under its key, beside the people's and taking none of the call's places, until null takes it away. */
    showAgentTile(tile: AgentTile | null, key?: string): void;
    /** Hand the drawer that draws the looks of each agent tile that names a figure or a face. The core keeps it and an action on the tile's video layer, which writes their state as `data-figure` and stops them when the tile goes or names neither. */
    drawAgentFigures(drawer: AgentFigureDrawer): void;
    /** Register a handler told, with the key of the agent tile and the reason, each time that tile's figure ends; the tile keeps the reason as `data-figure-end`. */
    onAgentFigureEnded(hook: (key: string, reason: string) => void): void;
    /** Register a handler told, with the key of the agent tile, each time that tile's video face is drawn. */
    onAgentVideoShown(hook: (key: string) => void): void;
    /** Register a handler told, with the key of the agent tile and the reason, each time that tile's video face ends. */
    onAgentVideoEnded(hook: (key: string, reason: string) => void): void;
    /** Play the gesture on the figure of the agent tile shown under `key`; dropped when that tile has no drawn figure. */
    gestureAgentFigure(key: string, gesture: string): void;
    /** Show the figure of the agent tile shown under `key` in the framing named `framing`; dropped when that tile has no drawn figure. */
    frameAgentFigure(key: string, framing: string): void;
    /** Make the figure of the agent tile shown under `key` speak the sentence, null stop; dropped when that tile has no figure. */
    speakAgentFigure(key: string, sentence: AgentSentence | null): void;
    /** Show whether the agent of the tile under `key` thinks, until the next call or the tile goes; a figure drawn on that tile meanwhile starts so. */
    thinkAgentFigure(key: string, thinking: boolean): void;
    /** Show a view on the stage; the tiles move into a strip at the top, right-aligned, and picture-in-picture is off, until another view, or null, takes its place; the call's end clears it. */
    showStage(view: FeatureView | null): void;
    /** Place tiles at the spots of the placement, each clipped to its frame and shaped as its spot says, until another call or the view on the stage going takes them back into the strip; a tile keeps its video, as it stays in its own parent. Answers the participants (null for the own tile) whose tile it placed, which are those it has. A spot whose tile arrives later is placed then, and `changed` is told the participants placed from then on, again whenever a placed tile goes or a tile of a spot arrives; the call's own answer is the first. */
    placeTiles(placement: TilePlacement, changed: (placed: (string | null)[]) => void): (string | null)[];
    /** Show the ear marks of the agents that hear the person, in the order given, on that person's tile (null is the own tile) until the next call for it; an empty list takes them away. A mark for a person whose tile has not arrived yet shows when it does. The core draws the kit's ear mark: only its ear on a tile under 97 px wide and at a chair, never on an agent's tile or a screen share's, and none while the own tile is the picture-in-picture window. */
    showHearingMarks(participantId: string | null, marks: readonly HearingMark[]): void;
    /** Register a handler for the person's microphone; it is told the current state at once and then on every change: a stream that holds only the local microphone track while the person is in a call and the microphone is on, and null otherwise (the pre-join included). The stream is never a screen share's audio, a peer's or an agent's. */
    onMicrophone(handler: (stream: MediaStream | null) => void): void;
    /** One still picture of the person's own camera as JPEG base64 within the bounds, or null when no camera is on: the camera is off, a screen share replaces it, or the person is not in a call. Never a screen share's, a peer's or an agent's picture. */
    takePicture(bounds: PictureBounds): Promise<string | null>;
    onCallEnded(hook: () => void): void;
    /** Register a handler run each time the session turns live: after the first join, after a resume and after the fallback join a refused resume sends, once the frames the page sent are written again. A frame sent with `transient` before then was dropped, so a feature sends again what it must not lose. */
    onSessionLive(hook: () => void): void;
    /** Register a handler run each time the session stops being live while the person has not left. */
    onSessionDown(hook: () => void): void;
    /** Register a handler run when the person's seat is gone: a refused resume, before the fallback join, or a connection given up. Nothing can be sent for that seat any more, and a frame sent in the handler must not be relied on. */
    onSessionLost(hook: () => void): void;
    /** Whether the session is live now. */
    isSessionLive(): boolean;
    /** The start link the page was opened at, null at any other address; it does not change, so a feature that acts on it does so once. */
    startLink: StartLink | null;
}

export interface FeatureModule {
    install(core: FeatureCore<never>): Promise<void>;
}
