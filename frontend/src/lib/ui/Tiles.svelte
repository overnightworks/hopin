<script lang="ts">
    import { HearingSwitch, loadKitWords, TurnState, type KitWords } from "overnightworks-design";
    import { onMount, untrack } from "svelte";
    import { fromAction } from "svelte/attachments";
    import { qualityPill, remoteMedia } from "#lib/ui/stage-media.ts";
    import { language, words } from "#lib/words.ts";
    import { AGENT_ACTIVITY } from "#lib/call/feature-port.ts";
    import HearingMarks from "#lib/ui/HearingMarks.svelte";
    import {
        agentFigure,
        agentTiles,
        atChair,
        chairStyles,
        compactChips,
        hearingMarksOf,
        isNarrowTile,
        isStripStage,
        remoteTiles,
        tileIdOf,
    } from "#lib/ui/stage.svelte.ts";

    const ACTIVITY_LABEL = {
        [AGENT_ACTIVITY.THINKING]: words["tile.agentThinkingLabel"],
        [AGENT_ACTIVITY.WAITING]: words["tile.agentWaitingLabel"],
        [AGENT_ACTIVITY.SPEAKING]: words["tile.agentSpeakingLabel"],
        [AGENT_ACTIVITY.PRESENT]: words["tile.agentPresentLabel"],
    };

    // From this width the hearing chip's and the listen chip's whole label fit (the chip may take the tile's width less its two 8px insets);
    // a tile not yet measured is not spacious, so its chip starts compact.
    const SPACIOUS_TILE_WIDTH = 292;
    // Stacked chips reach 84px down on a touch screen; a full caption takes 98px and stands 10px up.
    const STACKED_CHIPS_HEIGHT = 192;

    let kitWords = $state<KitWords>();
    let agentTileWidths = $state<Record<string, number>>({});
    let agentTileHeights = $state<Record<string, number>>({});
    let remoteTileWidths = $state<Record<string, number>>({});
    let remoteTileHeights = $state<Record<string, number>>({});

    function onlyShown<Size>(sizes: Record<string, Size>, shown: { has(key: string): boolean }) {
        return Object.fromEntries(Object.entries(sizes).filter(([key]) => shown.has(key)));
    }

    // A record of sizes keeps only the tiles still shown; the effect follows the tiles, not the sizes it prunes.
    $effect(() => {
        const shown = new Set(remoteTiles.map((tile) => tile.id));
        const shownAgents = new Set(agentTiles.keys());
        untrack(() => {
            remoteTileWidths = onlyShown(remoteTileWidths, shown);
            remoteTileHeights = onlyShown(remoteTileHeights, shown);
            agentTileWidths = onlyShown(agentTileWidths, shownAgents);
            agentTileHeights = onlyShown(agentTileHeights, shownAgents);
        });
    });
    onMount(async () => {
        kitWords = await loadKitWords(language);
    });
</script>

{#each remoteTiles as tile (tile.id)}
    <div
        bind:clientWidth={remoteTileWidths[tile.id]}
        bind:clientHeight={remoteTileHeights[tile.id]}
        class={["tile", tile.isSpeaking && "speaking", chairStyles.has(tileIdOf(tile.id)) && "placed"]}
        {@attach atChair(tileIdOf(tile.id))}
        id={tileIdOf(tile.id)}
    >
        <video
            id={"video-" + tile.id}
            class={{ hidden: !tile.showsVideo }}
            {@attach fromAction(remoteMedia, () => ({ participantId: tile.id, delivery: tile.streamDelivery }))}
        ></video>
        <div class={["vid off", tile.showsVideo && "hidden"]} id={"placeholder-" + tile.id}>
            <span class="av">
                <svg
                    class="icon"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="2"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                    aria-hidden="true"
                >
                    <circle cx="9" cy="8" r="3.5" /><path d="M2.5 19.5c.7-3.4 3.3-5.2 6.5-5.2s5.8 1.8 6.5 5.2" />
                </svg>
            </span>
        </div>
        <!-- prettier-ignore -->
        <span class="name"><span class={["muted", !tile.isMuted && "hidden"]}><svg class="icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 9.5V6a3 3 0 0 0-5.6-1.5M9 9v2.5a3 3 0 0 0 4.6 2.5M18.5 11a6.5 6.5 0 0 1-1 3.4M5.5 11a6.5 6.5 0 0 0 10 5.5M12 17.5V21M4 4l16 16"/></svg></span><span class={["wave", !tile.isSpeaking && "hidden"]} aria-hidden="true"><i></i><i></i><i></i></span><span class="name-text">{tile.name}</span></span>
        <div
            class="connection-quality"
            {@attach fromAction(qualityPill, () => ({ participantId: tile.id, delivery: tile.qualityDelivery }))}
        >
            <div class="quality-bar"></div>
            <div class="quality-bar"></div>
            <div class="quality-bar"></div>
        </div>
        {#if kitWords !== undefined}
            <HearingMarks
                marks={hearingMarksOf(tile.id)}
                person={tile.name}
                tile={{
                    width: remoteTileWidths[tile.id],
                    height: remoteTileHeights[tile.id],
                    placed: chairStyles.has(tileIdOf(tile.id)),
                }}
                words={kitWords}
            />
        {/if}
    </div>
{/each}
{#each [...agentTiles] as [key, agent] (key)}
    {const tileClass = $derived("tile agent activity-" + agent.activity)}
    {const tileId = $derived(tileIdOf(key))}
    {const tileLabel = $derived(ACTIVITY_LABEL[agent.activity]({ name: agent.name }))}
    {const narrow = $derived(isNarrowTile(agentTileWidths[key]))}
    {const keeps = $derived(agent.keepDays === undefined ? undefined : kitWords?.["aiMark.keeps"](agent.keepDays))}
    {const inOneRow = $derived(
        !isStripStage() &&
            (Number(agentTileWidths[key]) < SPACIOUS_TILE_WIDTH ||
                Number(agentTileHeights[key]) < STACKED_CHIPS_HEIGHT),
    )}
    {const chips = $derived(
        compactChips({
            figured: agent.figure !== undefined || agent.video !== undefined,
            narrow,
            spacious: Number(agentTileWidths[key]) >= SPACIOUS_TILE_WIDTH,
            seeing: agent.seeing !== undefined,
            inOneRow,
        }),
    )}
    <div
        bind:clientWidth={agentTileWidths[key]}
        bind:clientHeight={agentTileHeights[key]}
        class={[tileClass, inOneRow && "chips-in-a-row", agent.activity === AGENT_ACTIVITY.SPEAKING && "speaking"]}
        id={tileId}
        role="status"
        aria-label={tileLabel}
        title={isStripStage() ? keeps : undefined}
    >
        <div
            class="vid off"
            {@attach fromAction(agentFigure, () => ({
                key,
                path: agent.figure,
                gestures: agent.gestures,
                room: agent.room,
                framing: agent.framing,
                video: agent.video,
            }))}
        >
            <span class="av">
                <svg
                    class="icon"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="2"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                    aria-hidden="true"
                >
                    <path d="M10.5 4l1.9 5.6 5.6 1.9-5.6 1.9-1.9 5.6-1.9-5.6L3 11.5l5.6-1.9z" /><path
                        d="M18.5 3v4M16.5 5h4"
                    />
                </svg>
            </span>
            <span class="agent-activity" aria-hidden="true"><i></i><i></i><i></i></span>
        </div>
        {#if kitWords !== undefined && (agent.hearing !== undefined || agent.listening !== undefined || agent.seeing !== undefined)}
            <div class={["hear-set", narrow && !inOneRow && "narrow"]}>
                {#if agent.hearing !== undefined}
                    <HearingSwitch
                        kind="hear"
                        {...agent.hearing}
                        words={kitWords}
                        agent={agent.name}
                        compact={chips.hearing}
                    />
                {/if}
                <div class="hear-row">
                    {#if agent.listening !== undefined}
                        <div class={["listen-slot", agent.seeing !== undefined && "beside-consents"]}>
                            <HearingSwitch
                                kind="listen"
                                on={agent.listening.on}
                                onChange={agent.listening.onChange}
                                words={kitWords}
                                agent={agent.name}
                                compact={chips.listening}
                            />
                        </div>
                    {/if}
                    {#if agent.seeing !== undefined}
                        <HearingSwitch
                            kind="see"
                            on={agent.seeing.on}
                            onChange={agent.seeing.onChange}
                            words={kitWords}
                            agent={agent.name}
                            compact={chips.seeing}
                        />
                    {/if}
                </div>
            </div>
        {/if}
        {#if agent.looking === true}
            <span class="look-mark" role="img" aria-label={words["tile.lookMarkLabel"]({ name: agent.name })}>
                <svg
                    class="icon"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="2"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                    aria-hidden="true"
                >
                    <path d="M2 12s3.6-6.5 10-6.5S22 12 22 12s-3.6 6.5-10 6.5S2 12 2 12z" /><circle
                        cx="12"
                        cy="12"
                        r="2.8"
                    />
                </svg>
            </span>
        {/if}
        <span class={["name", agent.turnState !== undefined && "stated"]}>
            <span class={["wave", agent.activity !== AGENT_ACTIVITY.SPEAKING && "hidden"]} aria-hidden="true">
                <i></i><i></i><i></i>
            </span><span class="name-text">{agent.name}</span><span class="ai-badge">
                {words["tile.aiBadge"]}
            </span>{#if keeps !== undefined}<span class="keeps">
                    {keeps}
                </span>{/if}{#if agent.sponsor !== undefined}<span class="sponsor">
                    {agent.sponsor}
                </span>{/if}{#if kitWords !== undefined}<TurnState outcome={agent.turnState} words={kitWords} />{/if}
        </span>
    </div>
{/each}
