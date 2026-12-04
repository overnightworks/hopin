<script lang="ts">
    import { untrack } from "svelte";
    import type { FeatureCore } from "#lib/call/feature-port.ts";
    import { words } from "#lib/words.ts";
    import { Chairs } from "./chairs.ts";
    import { greetingFor, placedMessage, seatsFor, type CurrentTable, type Received } from "./messages.ts";
    import type { Table } from "./table.svelte.ts";

    let {
        src,
        table,
        title,
        place,
    }: {
        src: string;
        table: Table;
        title: string;
        place: FeatureCore["placeTiles"];
    } = $props();

    let frame = $state<HTMLIFrameElement>();
    let root = $state<HTMLElement>();
    const frameOrigin = $derived(new URL(src).origin);
    // The attachment the last `hello` named: the frame's `seats` count only after one.
    let greeted: number | null = null;

    const chairs = new Chairs({
        place: (placement, changed) => place(placement, changed),
        ownSeatId: () => table.seatId,
        // Keys are posted only while this component shows an attached table, in a mounted frame.
        post: (keys) => {
            const { table: tableId } = table.current as CurrentTable;
            const { message, targetOrigin } = placedMessage(tableId, keys, frameOrigin);
            ((frame as HTMLIFrameElement).contentWindow as Window).postMessage(message, targetOrigin);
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
        const [view, framed] = [root as HTMLElement, frame as HTMLIFrameElement];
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
