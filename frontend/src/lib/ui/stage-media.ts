// The Svelte actions through which the videos take their streams and the quality bars their reports.

import { ownPicture, refreshPictureReady, registerRemoteVideo } from "#lib/ui/stage.svelte.ts";
import { remoteQualityOf, remoteStreamOf, remoteVideoOf, screenStreamOf } from "#lib/ui/remote-media-registry.ts";

// Svelte runs `update` when the delivery changes, never at mount: the own videos mount before any stream arrives.
// The delivery is the action's argument only so that Svelte calls `update` when it changes.
export function ownPictureMedia(video: HTMLVideoElement, _delivery: number) {
    return {
        update() {
            video.srcObject = ownPicture.stream;
        },
    };
}

// The delivery is what makes Svelte call `update` for a stream that arrives after the mount.
export interface RemoteDelivery {
    participantId: string;
    delivery: number;
}

const tracksWatched = new WeakSet<MediaStreamTrack>();

// A media element does not start playing while the stream holds a video track that
// has received no frame yet, which silences the person's voice until the camera is on.
// So the element gets the audio, and each video track joins when its first frame arrives.
function attachTracksThatHaveData(video: HTMLVideoElement, stream: MediaStream) {
    const attached = (video.srcObject as MediaStream | null)?.getTracks() ?? [];
    const wanted = stream.getTracks().filter((track) => track.kind === "audio" || !track.muted);
    const unchanged = wanted.length === attached.length && wanted.every((track) => attached.includes(track));
    if (!unchanged) video.srcObject = new MediaStream(wanted);
}

// A received video carries a person's voice or a shared screen's sound, so it plays unmuted. It gets its autoplay
// here: svelte-check rejects the attribute on a video without `muted`.
function startByItself(video: HTMLVideoElement) {
    video.autoplay = true;
}

function watchVideoTrack(participantId: string, stream: MediaStream, track: MediaStreamTrack) {
    if (tracksWatched.has(track)) return;
    tracksWatched.add(track);
    track.addEventListener("unmute", () => {
        const video = remoteVideoOf(participantId);
        if (video) attachTracksThatHaveData(video, stream);
        refreshPictureReady(participantId);
    });
    track.addEventListener("mute", () => {
        refreshPictureReady(participantId);
    });
}

function attachRemoteStream(video: HTMLVideoElement, participantId: string) {
    const stream = remoteStreamOf(participantId);
    if (!stream) return;
    attachTracksThatHaveData(video, stream);
    for (const track of stream.getVideoTracks()) watchVideoTrack(participantId, stream, track);
    refreshPictureReady(participantId);
}

// Svelte never calls `update` for the first value, so the mount attaches a stream that arrived before the video.
// `update` reads plain maps only, so another tile's add or remove does not run it.
export function remoteMedia(video: HTMLVideoElement, { participantId }: RemoteDelivery) {
    startByItself(video);
    const unregister = registerRemoteVideo(participantId, video);
    attachRemoteStream(video, participantId);
    return {
        update() {
            attachRemoteStream(video, participantId);
        },
        destroy: unregister,
    };
}

// The video of a shared screen takes the stream that arrived before it mounted, and each one that arrives later.
// A track can outlive its tile (the sender's transceiver is reused for the next share), so each video listens to the
// tracks itself and stops when it goes.
export function screenMedia(video: HTMLVideoElement, { participantId }: RemoteDelivery) {
    startByItself(video);
    const watched = new Set<MediaStreamTrack>();
    const attachCurrent = () => {
        const stream = screenStreamOf(participantId);
        if (!stream) return;
        attachTracksThatHaveData(video, stream);
        for (const track of stream.getVideoTracks()) {
            watched.add(track);
            track.addEventListener("unmute", attachCurrent);
        }
    };
    attachCurrent();
    return {
        update: attachCurrent,
        destroy() {
            for (const track of watched) track.removeEventListener("unmute", attachCurrent);
        },
    };
}

// Written on every report, so a repaint follows even when the quality is the same as before.
export function qualityPill(indicator: HTMLElement, { participantId }: RemoteDelivery) {
    const paint = () => {
        const quality = remoteQualityOf(participantId);
        if (quality) indicator.dataset.quality = quality;
    };
    paint();
    return { update: paint };
}
