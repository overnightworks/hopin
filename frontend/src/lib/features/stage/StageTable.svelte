<script lang="ts">
    import { untrack } from "svelte";
    import type { FeatureCore } from "#lib/call/feature-port.ts";
    import { words } from "#lib/words.ts";
    import { Chairs } from "./chairs.ts";
    import {
        greetingFor,
        placedMessage,
        roleMessage,
        seatsFor,
        stateFor,
        stateMessage,
        type CurrentTable,
        type Received,
    } from "./messages.ts";
    import { Paced } from "./paced.ts";
    import type { Relayed, Table } from "./table.svelte.ts";
    import { STATE_PACE_MS } from "./wire.ts";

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
    // Whether this seat brought the table, which is told to the frame again only when it changes.
    const drives = $derived(table.drives);

    // Messages go to the mounted frame's exact origin.
    const postToFrame = ({ message, targetOrigin }: { message: object; targetOrigin: string }) => {
        ((frame as HTMLIFrameElement).contentWindow as Window).postMessage(message, targetOrigin);
    };
    const isGreeted = () => greeted !== null && greeted === table.current?.attachment;
    const postRole = (told: boolean) => {
        if (!isGreeted()) return;
        const { table: tableId } = table.current as CurrentTable;
        postToFrame(roleMessage(tableId, told, frameOrigin));
    };
    // The state of the seat that drives goes to the frame once it has said hello and been told its role, at the pace.
    const poster = new Paced<Relayed>((relayed) => {
        if (!isGreeted()) return;
        const { table: tableId } = table.current as CurrentTable;
        postToFrame(stateMessage(tableId, relayed.state, table.ageOf(relayed), frameOrigin));
    }, STATE_PACE_MS);

    const chairs = new Chairs({
        place: (placement, changed) => place(placement, changed),
        ownSeatId: () => table.seatId,
        // Keys are posted only while this component shows an attached table, in a mounted frame.
        post: (keys) => {
            postToFrame(placedMessage((table.current as CurrentTable).table, keys, frameOrigin));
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
                postRole(drives);
                poster.again();
                return;
            }
            const seats = seatsFor(received, frameOrigin, table.current, greeted);
            if (seats !== null) {
                chairs.seats(seats);
                return;
            }
            const state = stateFor(received, frameOrigin, table.current, greeted, table.drives);
            if (state !== null) table.drive(state);
        };
        window.addEventListener("message", answer);
        return () => {
            window.removeEventListener("message", answer);
        };
    });

    $effect(() => {
        const told = drives;
        untrack(() => {
            postRole(told);
        });
    });

    $effect(() => {
        const relayed = table.relayed;
        untrack(() => {
            if (relayed === null) poster.clear();
            else poster.offer(relayed);
        });
    });

    $effect(() => () => {
        poster.clear();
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
