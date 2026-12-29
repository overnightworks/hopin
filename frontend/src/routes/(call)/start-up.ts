import {
    pinLast,
    receiveLine,
    registerChatHandlers,
    releaseChatFiles,
    setLineReaders,
    showCard,
} from "#lib/ui/chat.svelte.ts";
import {
    addMoreItems,
    confirmLockChange,
    hideLockButton,
    installLeaveRequested,
    renderControls,
    showLockButton,
} from "#lib/ui/controls.svelte.ts";
import { END_KIND, endKindOfClosedRoom, endKindOfRefusal, showEnd } from "#lib/ui/end.svelte.ts";
import { closeOpenMenu } from "#lib/ui/menus.ts";
import { hideWaitingCard, setCallLink, showWaitingCard } from "#lib/ui/invite.svelte.ts";
import { cancelLeave, installLeaveConfirmed, leaveOnPagehide, showLeaveDialog } from "#lib/ui/leave-dialog.svelte.ts";
import { stopLocalMedia } from "#lib/call/media.ts";
import { registerMediaStateHandlers } from "#lib/call/media-state.ts";
import { microphoneChanged, onMicrophone } from "#lib/call/microphone.ts";
import { takePicture } from "#lib/call/picture.ts";
import {
    IceServersUnavailableError,
    loadIceServers,
    onPeersChanged,
    peerCount,
    registerMeshHandlers,
    removeAllPeers,
    SignedOutError,
} from "#lib/call/mesh.ts";
import type { FeatureCore } from "#lib/call/feature-port.ts";
import { loadFeatures } from "#lib/call/features.ts";
import { lines } from "#lib/call/lines.ts";
import { playJoinSound, playLeaveSound } from "#lib/call/sounds.ts";
import {
    connect,
    disconnect,
    isConnected,
    on,
    onFeatureFrame,
    onSessionEnded,
    onSessionLive,
    isLive,
    onSessionDown,
    onConnectionLost,
    onSessionLost,
    sendFeatureFrame,
} from "#lib/call/signaling.ts";
import { SIGNAL_TYPE } from "#lib/wire.ts";
import { installStage, showLocalStream, showRemoteName } from "#lib/call/stage-port.ts";
import { monitorOwnSpeaking } from "#lib/call/speaking.ts";
import * as stageFigures from "#lib/ui/stage-figures.ts";
import * as stageModule from "#lib/ui/stage.svelte.ts";
import { state } from "#lib/call/state.ts";
import { hideParticipantCount, setStatus, showLockIndicator, showParticipantCount } from "#lib/ui/status.svelte.ts";
import { readAccount } from "#lib/ui/account.svelte.ts";
import { installStartRequested, showGreeting } from "#lib/ui/home.svelte.ts";
import { TOAST_KIND, clearToast, showToast } from "#lib/ui/toast.svelte.ts";
import { PREJOIN_KIND, installPrejoinStart, openPrejoin } from "#lib/ui/prejoin.svelte.ts";
import {
    callUrl,
    getRoomIdFromUrl,
    getStartLinkFromUrl,
    goThroughSignIn,
    showCallAddress,
} from "#lib/ui/navigation.ts";
import { SCREEN, showScreen } from "#lib/ui/screens.svelte.ts";
import { words } from "#lib/words.ts";

const callEndedHooks: (() => void)[] = [];
const sessionLiveHooks: (() => void)[] = [];
const sessionDownHooks: (() => void)[] = [];
const sessionLostHooks: (() => void)[] = [];
const START_LINK = getStartLinkFromUrl();
// What a feature's browser module may reach; its `install` gets it before signaling connects.
const FEATURE_CORE: FeatureCore<never> = Object.freeze({
    on: onFeatureFrame,
    send: sendFeatureFrame,
    isConnected,
    showToast,
    toastKind: TOAST_KIND,
    addMoreItems,
    closeMore: closeOpenMenu,
    receiveChatLine: receiveLine,
    pinLastChatLine: pinLast,
    showChatCard: showCard,
    setLineReaders,
    showAgentTile: stageModule.showAgentTile,
    drawAgentFigures: stageModule.drawAgentFigures,
    onAgentFigureEnded: stageModule.onAgentFigureEnded,
    onAgentVideoShown: stageModule.onAgentVideoShown,
    onAgentVideoEnded: stageModule.onAgentVideoEnded,
    gestureAgentFigure: stageFigures.gestureAgentFigure,
    frameAgentFigure: stageFigures.frameAgentFigure,
    speakAgentFigure: stageFigures.speakAgentFigure,
    thinkAgentFigure: stageFigures.thinkAgentFigure,
    showStage: stageModule.showStage,
    placeTiles: stageModule.placeTiles,
    showHearingMarks: stageModule.showHearingMarks,
    onMicrophone,
    takePicture,
    onCallEnded: (hook: () => void) => {
        callEndedHooks.push(hook);
    },
    onSessionLive: (hook: () => void) => {
        sessionLiveHooks.push(hook);
    },
    onSessionDown: (hook: () => void) => {
        sessionDownHooks.push(hook);
    },
    onSessionLost: (hook: () => void) => {
        sessionLostHooks.push(hook);
    },
    isSessionLive: isLive,
    startLink: START_LINK,
});
// Signaling drops a frame no handler takes for good, so every feature is installed before it connects.
// A feature that fails to load never stops the call; it resolves to whether every feature is in.
// The gated feature list is asked when the first call starts, never at page load.
let featuresInstalled: Promise<boolean> | undefined;

function updateParticipantCount() {
    if (state.roomId) {
        showParticipantCount(peerCount() + 1);
    } else {
        hideParticipantCount();
    }
}

function updateLockUI() {
    if (state.isHost) showLockButton(state.isLocked);
    showLockIndicator(state.isLocked);
}

function startCall() {
    renderControls();
    showScreen(SCREEN.CALL);
    state.intentionalLeave = false;
    state.reconnectAttempt = 0;
    featuresInstalled ??= loadFeatures(import.meta.glob("#lib/features/*/index.ts"), FEATURE_CORE);
    return Promise.all([loadIceServers(), featuresInstalled]).then(
        ([, everyFeatureInstalled]) => {
            if (state.intentionalLeave) return;
            if (!everyFeatureInstalled) showToast(words["call.addOnLoadFailedToast"], TOAST_KIND.WARNING);
            connect();
        },
        (error_: unknown) => {
            if (state.intentionalLeave) return;
            if (error_ instanceof SignedOutError) {
                goThroughSignIn();
                return;
            }
            stopLocalMedia();
            renderControls();
            setStatus(
                error_ instanceof IceServersUnavailableError
                    ? words["call.statusIceServersFailed"]({ status: String(error_.status) })
                    : words["call.unexpectedError"],
                "error",
            );
        },
    );
}

function enterCall() {
    state.inCall = true;
    microphoneChanged();
}

function tearDownCall() {
    state.intentionalLeave = true;
    state.inCall = false;
    removeAllPeers();
    releaseChatFiles();
    stopLocalMedia();
    disconnect();
    showLocalStream(null);
    clearToast();
    for (const hook of callEndedHooks) hook();
    stageModule.showStage(null);
    hideWaitingCard();
    hideLockButton();
    hideParticipantCount();
    state.isHost = false;
    state.isLocked = false;
    state.roomId = null;
    state.namesByParticipant.clear();
    updateLockUI();
}

function leaveCall() {
    const wasHost = state.isHost;
    tearDownCall();
    showEnd(wasHost ? END_KIND.HOST_LEFT : END_KIND.LEFT);
}

function requestLeave() {
    if (state.roomId) {
        showLeaveDialog();
    } else {
        leaveCall();
    }
}

function registerSessionHandlers() {
    on(SIGNAL_TYPE.ROOM_CREATED, (data) => {
        state.roomId = data.room_id;
        state.isHost = data.is_host;
        state.reconnectAttempt = 0;
        enterCall();
        void showCallAddress(state.roomId);
        setCallLink(callUrl(state.roomId));
        showWaitingCard();
        setStatus(words["call.statusInCall"], "connected");
        updateLockUI();
        updateParticipantCount();
    });
    on(SIGNAL_TYPE.EXISTING_PARTICIPANTS, (data) => {
        for (const [participantId, name] of Object.entries(data.names)) {
            state.namesByParticipant.set(participantId, name);
            showRemoteName(participantId);
        }
        state.isHost = data.is_host;
        state.isLocked = data.locked;
        state.reconnectAttempt = 0;
        enterCall();
        // A guest is admitted only from the call's own address.
        setCallLink(callUrl(getRoomIdFromUrl() as string));
        setStatus(words["call.statusInCall"], "connected");
        updateLockUI();
        updateParticipantCount();
    });
    on(SIGNAL_TYPE.PARTICIPANT_JOINED, (frame) => {
        state.namesByParticipant.set(frame.participant_id, frame.name);
        playJoinSound();
        updateParticipantCount();
    });
    on(SIGNAL_TYPE.PARTICIPANT_LEFT, playLeaveSound);
    on(SIGNAL_TYPE.ROOM_LOCKED, () => {
        state.isLocked = true;
        updateLockUI();
        confirmLockChange(true);
    });
    on(SIGNAL_TYPE.ROOM_UNLOCKED, () => {
        state.isLocked = false;
        updateLockUI();
        confirmLockChange(false);
    });
    on(SIGNAL_TYPE.ROOM_CLOSED, (frame) => {
        tearDownCall();
        showEnd(endKindOfClosedRoom(frame.reason), frame);
    });
    on(SIGNAL_TYPE.ERROR, (frame) => {
        const refusal = endKindOfRefusal(frame.reason, { wasInCall: state.inCall });
        if (refusal === null) {
            console.error("Call error", frame.reason, frame.message);
            setStatus(words["call.unexpectedError"], "error");
            return;
        }
        tearDownCall();
        showEnd(refusal, frame);
    });
}

export function startUp() {
    installStage(stageModule);
    monitorOwnSpeaking();
    registerMeshHandlers();
    registerChatHandlers();
    registerMediaStateHandlers();
    registerSessionHandlers();
    onPeersChanged(updateParticipantCount);
    onSessionLost(() => {
        removeAllPeers();
        for (const hook of sessionLostHooks) hook();
    });
    onConnectionLost(() => {
        cancelLeave();
        tearDownCall();
        showEnd(END_KIND.CONNECTION_LOST);
    });
    onSessionDown(() => {
        for (const hook of sessionDownHooks) hook();
    });
    onSessionLive((replayed) => {
        lines.resumeAgents(replayed);
        for (const hook of sessionLiveHooks) hook();
    });
    onSessionEnded(() => {
        tearDownCall();
        goThroughSignIn();
    });
    installLeaveConfirmed(leaveCall);
    installLeaveRequested(requestLeave);
    window.addEventListener("pagehide", (event) => {
        leaveOnPagehide(event, leaveCall);
    });
    installStartRequested(() => {
        openPrejoin(PREJOIN_KIND.HOST);
    });
    installPrejoinStart((kind) => {
        state.isHost = kind === PREJOIN_KIND.HOST;
        void startCall();
    });

    if (getRoomIdFromUrl()) {
        openPrejoin(PREJOIN_KIND.GUEST);
    } else if (START_LINK) {
        openPrejoin(PREJOIN_KIND.HOST);
    } else {
        showScreen(SCREEN.HOME);
    }

    void readAccount().then(showGreeting);
}
