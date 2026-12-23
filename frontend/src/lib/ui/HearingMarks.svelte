<script lang="ts">
    import { EarMark, type KitWords } from "overnightworks-design";
    import type { HearingMark } from "#lib/call/feature-port.ts";
    import { earMarkForm, type EarMarkTile } from "#lib/ui/stage.svelte.ts";
    import "./ear-marks.css";

    // `person` is the heard person's name on another person's tile and absent on the own tile, which has no
    // connection-quality icon.
    const {
        marks,
        person,
        tile,
        words,
    }: { marks: readonly HearingMark[]; person?: string; tile: EarMarkTile; words: KitWords } = $props();

    const form = $derived(earMarkForm(tile, marks, person !== undefined));
    const compact = $derived(form === "ears" || form === "ear-row");
</script>

{#if marks.length > 0}
    <div class="ear-marks" class:in-a-row={form === "ear-row"} class:below-icon={form === "below-icon"}>
        {#each marks as mark (mark.key)}
            <EarMark agent={mark.agent} notHearingReason={mark.notHearingReason} {person} {compact} {words} />
        {/each}
    </div>
{/if}
