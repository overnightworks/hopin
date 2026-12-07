<script lang="ts">
    import { EarMark, type KitWords } from "overnightworks-design";
    import type { HearingMark } from "#lib/call/feature-port.ts";
    import "./ear-marks.css";

    // `person` is the heard person's name on another person's tile and absent on the own tile.
    const {
        marks,
        person,
        compact,
        words,
    }: { marks: readonly HearingMark[]; person?: string; compact: boolean; words: KitWords } = $props();
</script>

{#if marks.length > 0}
    <div class="ear-marks">
        {#each marks as mark (mark.key)}
            <EarMark agent={mark.agent} notHearingReason={mark.notHearingReason} {person} {compact} {words} />
        {/each}
    </div>
{/if}
