<script lang="ts">
    import { untrack } from "svelte";
    import type { FeatureCore } from "#lib/call/feature-port.ts";
    import { words } from "#lib/words.ts";
    import { Chairs } from "./chairs.ts";
    import { greetingFor, placedMessage, seatsFor, type Received } from "./messages.ts";
    import type { Table } from "./table.svelte.ts";

    let {
        src,
        table,
        title,
        place,
        release,
    }: {
        src: string;
        table: Table;
        title: string;
        place: FeatureCore["placeTiles"];
        release: FeatureCore["releaseTiles"];
    } = $props();

    let frame = $state<HTMLIFrameElement>();
    let root = $state<HTMLElement>();
    const frameOrigin = $derived(new URL(src).origin);
    // The attachment the last `hello` named: the frame's `seats` count only after one.
    let greeted: number | null = null;

    const chairs = new Chairs({
        place: (placement, changed) => place(placement, changed),
        release: () => {
            release();
        },
        ownSeatId: () => table.seatId,
        post: (keys) => {
            const current = table.current;
            if (current === null || !frame?.contentWindow) return;
            const { message, targetOrigin } = placedMessage(current.table, keys, frameOrigin);
            frame.contentWindow.postMessage(message, targetOrigin);
        },
    });

    $effect(() => {
        const answer = (event: MessageEvent) => {
            const received: Received = {
                origin: event.origin,
                source: event.source,
                frameWindow: frame?.contentWindow,
                data: event.data,
            };
            const greeting = greetingFor(received, frameOrigin, table.current);
            if (greeting !== null) {
                (event.source as Window).postMessage(greeting.hello, greeting.targetOrigin);
                greeted = greeting.hello.attachment;
                chairs.hello();
                return;
            }
            const seats = seatsFor(received, frameOrigin, table.current, greeted);
            if (seats !== null) chairs.seats(seats);
        };
        window.addEventListener("message", answer);
        return () => {
            window.removeEventListener("message", answer);
        };
    });

    $effect(() => {
        const keys = table.keys;
        untrack(() => {
            chairs.keys(keys);
        });
    });

    // The frame's rectangle within the stage view moves with the window, the screen split and the view's own size.
    $effect(() => {
        const [view, framed] = [root, frame];
        if (!view || !framed) return;
        const measure = () => {
            const origin = view.getBoundingClientRect();
            const box = framed.getBoundingClientRect();
            chairs.frame({ x: box.left - origin.left, y: box.top - origin.top, w: box.width, h: box.height });
        };
        const observer = new ResizeObserver(measure);
        observer.observe(framed);
        observer.observe(view);
        window.addEventListener("resize", measure);
        measure();
        return () => {
            observer.disconnect();
            window.removeEventListener("resize", measure);
        };
    });
</script>

<div class="stage-table" bind:this={root}>
    <iframe
        bind:this={frame}
        class="stage-frame"
        title={words["stage.frameTitle"]({ title })}
        {src}
        sandbox="allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox"
        allow=""
        referrerpolicy="no-referrer"
    ></iframe>
    {#if table.mayRemove}
        <button
            class="button stage-remove"
            type="button"
            onclick={() => {
                table.remove();
            }}
        >
            {words["stage.removeButton"]}
        </button>
    {/if}
</div>
