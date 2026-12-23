<script lang="ts">
    import { EarMark, type KitWords } from "overnightworks-design";
    import type { HearingMark } from "#lib/call/feature-port.ts";
    import { isCompactEarMark, isNarrowBesideIcon, isNarrowTile, type EarMarkTile } from "#lib/ui/stage.svelte.ts";
    import "./ear-marks.css";

    // `person` is the heard person's name on another person's tile and absent on the own tile, which has no
    // connection-quality icon.
    const {
        marks,
        person,
        tile,
        words,
    }: { marks: readonly HearingMark[]; person?: string; tile: EarMarkTile; words: KitWords } = $props();

    const compact = $derived(isCompactEarMark(tile, marks, person !== undefined));
    // Ears that only a short tile calls for stand side by side, so that several stay clear of the name pill.
    const inARow = $derived(compact && !tile.placed && !isNarrowTile(tile.width));
</script>

{#if marks.length > 0}
    <div class="ear-marks" class:in-a-row={inARow} class:below-icon={!compact && isNarrowBesideIcon(tile.width)}>
        {#each marks as mark (mark.key)}
            <EarMark agent={mark.agent} notHearingReason={mark.notHearingReason} {person} {compact} {words} />
        {/each}
    </div>
{/if}
