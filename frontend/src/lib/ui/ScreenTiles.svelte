<script lang="ts">
    import { fromAction } from "svelte/attachments";
    import { screenMedia } from "#lib/ui/stage-media.ts";
    import { screenShares } from "#lib/ui/stage.svelte.ts";
</script>

{#if screenShares.length > 0}
    <div class="screens">
        {#each screenShares as share (share.participantId)}
            <div class="tile screen" id={"screen-" + share.participantId}>
                <video
                    id={"screen-video-" + share.participantId}
                    playsinline
                    {@attach fromAction(screenMedia, () => ({
                        participantId: share.participantId,
                        delivery: share.streamDelivery,
                    }))}
                ></video>
                <span class="name"><span class="name-text">{share.name}</span></span>
            </div>
        {/each}
    </div>
{/if}
