// The agent figures the stage has drawn, kept in plain collections outside the reactive state: a gesture or a
// thought finds its figure by the key of its tile without becoming dependent on it.

import type { AgentFigureHandle, AgentSentence } from "#lib/call/feature-port.ts";

interface DrawnFigure {
    handle: AgentFigureHandle;
    // The id of the tile the figure was last turned toward, null for nobody.
    listensTo: string | null;
}

// The drawn figures by the key of their tile, which is how a gesture finds its agent; not reactive, as the media maps.
const drawnFigures = new Map<string, DrawnFigure>();

// The keys of the agent tiles whose agent thinks, kept apart from the drawn figures so a figure drawn later starts thinking.
const thinkingKeys = new Set<string>();

/** Play the gesture on the figure of the agent tile under `key`; a tile with no drawn figure drops it. */
export function gestureAgentFigure(key: string, gesture: string) {
    drawnFigures.get(key)?.handle.gesture(gesture);
}

/** Show the figure of the agent tile under `key` in the framing named `framing`; a tile with no drawn figure drops it. */
export function frameAgentFigure(key: string, framing: string) {
    drawnFigures.get(key)?.handle.frame(framing);
}

/** Make the figure of the agent tile under `key` speak the sentence, null stop; a tile with no figure drops it. */
export function speakAgentFigure(key: string, sentence: AgentSentence | null) {
    drawnFigures.get(key)?.handle.speak(sentence);
}

/** Show whether the agent of the tile under `key` thinks, on its figure now and on one drawn there later. */
export function thinkAgentFigure(key: string, thinking: boolean) {
    if (thinking) thinkingKeys.add(key);
    else thinkingKeys.delete(key);
    drawnFigures.get(key)?.handle.think(thinking);
}

/** The agent of the tile under `key` is gone: it thinks no more, whatever figure is drawn there later. */
export function forgetThinking(key: string) {
    thinkingKeys.delete(key);
}

/** Keep the figure just drawn on the tile under `key`, and let it think when its agent does. */
export function keepDrawnFigure(key: string, handle: AgentFigureHandle) {
    drawnFigures.set(key, { handle, listensTo: null });
    if (thinkingKeys.has(key)) handle.think(true);
}

export function dropDrawnFigure(key: string) {
    drawnFigures.delete(key);
}

/** Turn each drawn figure toward the tile `targetOf` names for it, given its tile's key and the tile it listens to now; a figure whose target is unchanged is left alone. */
export function turnFigures(targetOf: (key: string, current: string | null) => string | null) {
    for (const [key, figure] of drawnFigures) {
        const target = targetOf(key, figure.listensTo);
        if (target === figure.listensTo) continue;
        figure.listensTo = target;
        figure.handle.listen(target === null ? null : document.getElementById(target));
    }
}
