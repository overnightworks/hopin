import { vi } from "vitest";

// The modules hold their state, so each case loads fresh copies.
export async function freshStage() {
    vi.resetModules();
    const { state } = await import("#lib/call/state.ts");
    return {
        state,
        ...(await import("#lib/ui/stage.svelte.ts")),
        ...(await import("#lib/ui/stage-figures.ts")),
        ...(await import("#lib/ui/remote-media-registry.ts")),
    };
}
