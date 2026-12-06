// The streams, qualities and video elements of the remote tiles, in plain maps outside the tiles' reactive state:
// the media actions read them without becoming dependent.

import type { ConnectionQuality } from "#lib/call/stage-port.ts";

const remoteStreams = new Map<string, MediaStream>();
const screenStreams = new Map<string, MediaStream>();
const remoteQualities = new Map<string, ConnectionQuality>();
const remoteVideos = new Map<string, HTMLVideoElement>();

export function remoteStreamOf(participantId: string) {
    return remoteStreams.get(participantId);
}

export function screenStreamOf(participantId: string) {
    return screenStreams.get(participantId);
}

export function remoteQualityOf(participantId: string) {
    return remoteQualities.get(participantId);
}

export function remoteVideoOf(participantId: string) {
    return remoteVideos.get(participantId);
}

export function keepRemoteStream(participantId: string, stream: MediaStream) {
    remoteStreams.set(participantId, stream);
}

export function keepScreenStream(participantId: string, stream: MediaStream) {
    screenStreams.set(participantId, stream);
}

export function dropScreenStream(participantId: string) {
    screenStreams.delete(participantId);
}

export function keepRemoteQuality(participantId: string, quality: ConnectionQuality) {
    remoteQualities.set(participantId, quality);
}

export function keepRemoteVideo(participantId: string, video: HTMLVideoElement) {
    remoteVideos.set(participantId, video);
}

export function dropRemoteVideo(participantId: string) {
    remoteVideos.delete(participantId);
}

/** Forget the camera stream and the quality of a person who left; their screen and video go through their own drops. */
export function dropRemoteStreamAndQuality(participantId: string) {
    remoteStreams.delete(participantId);
    remoteQualities.delete(participantId);
}
