<script lang="ts">
    import { fromAction } from "svelte/attachments";
    import { ownPictureMedia } from "#lib/ui/stage-media.ts";
    import { ownPicture } from "#lib/ui/stage.svelte.ts";
</script>

<video {@attach fromAction(ownPictureMedia, () => ownPicture.delivery)}></video>
