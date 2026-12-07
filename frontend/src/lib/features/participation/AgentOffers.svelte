<script lang="ts">
    import { AgentControl, type KitWords } from "overnightworks-design";
    import type { AgentOffersView } from "./offers.svelte.ts";

    let {
        view,
        onCall,
        onSendAway,
        onOutcomeEnd,
        words,
    }: {
        view: AgentOffersView;
        onCall: (key: string) => void;
        onSendAway: (key: string) => void;
        onOutcomeEnd: (key: string) => void;
        words: KitWords;
    } = $props();

    // A frame that lists an agent, here ones included, always shows the control, so a control that is not shown has no
    // rows; an ended row of an agent then waits for the control to show again.
    const rows = $derived(view.shown ? view.rows : []);
</script>

<!-- A refusal stays readable when the frame that refused also takes the control away. -->
{#if view.shown || view.refusal}
    <AgentControl
        {rows}
        full={view.shown && view.full}
        {onCall}
        {onSendAway}
        {onOutcomeEnd}
        refusal={view.refusal}
        {words}
    />
{/if}
