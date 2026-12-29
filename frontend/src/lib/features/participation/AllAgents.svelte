<script lang="ts">
    import { words } from "#lib/words.ts";
    import type { AllAgentsView } from "./allAgents.svelte.ts";

    let { view }: { view: AllAgentsView } = $props();

    const PARTS = [
        { on: true, state: "on", label: words["allAgents.onButton"] },
        { on: false, state: "off", label: words["allAgents.offButton"] },
    ] as const;
</script>

{#if view.block}
    <section class="all-agents">
        <h3>{view.block.heading}</h3>
        {#each view.block.rows as row (row.kind)}
            <div
                class="all-agents-row"
                role="group"
                aria-labelledby="allAgents-{row.kind}-title"
                aria-describedby="allAgents-{row.kind}-line"
            >
                <div class="all-agents-text">
                    <span id="allAgents-{row.kind}-title">{row.title}</span>
                    <small id="allAgents-{row.kind}-line">
                        <span class="all-agents-dot" data-state={row.state} aria-hidden="true"></span>{row.line}
                    </small>
                </div>
                <div class="all-agents-parts">
                    {#each PARTS as part (part.state)}
                        <button
                            type="button"
                            class={["all-agents-part", part.state]}
                            aria-pressed={row.state === part.state}
                            onclick={() => {
                                row.press(part.on);
                            }}
                        >
                            <svg
                                width="14"
                                height="14"
                                viewBox="0 0 24 24"
                                fill="none"
                                stroke="currentColor"
                                stroke-width="3"
                                stroke-linecap="round"
                                stroke-linejoin="round"
                                aria-hidden="true"
                            >
                                <path d="M5 12.5l4.5 4.5L19 7.5" />
                            </svg>
                            {part.label}
                        </button>
                    {/each}
                </div>
            </div>
        {/each}
        <p>{words["allAgents.newcomerNote"]}</p>
    </section>
{/if}
