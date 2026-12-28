<script lang="ts">
    import { AccountMenu, LegalLinks, Marked } from "overnightworks-design";
    import { onMount } from "svelte";
    import { fromAction } from "svelte/attachments";
    import type { LayoutProps } from "./$types";
    import { DELIVERY } from "#lib/call/lines.ts";
    import { LEGAL_LINKS } from "#lib/legal.ts";
    import { words } from "#lib/words.ts";
    import ScreenTiles from "#lib/ui/ScreenTiles.svelte";
    import HearingMarks from "#lib/ui/HearingMarks.svelte";
    import Tiles from "#lib/ui/Tiles.svelte";
    import Toasts from "#lib/ui/Toasts.svelte";
    import { cancelLeave, confirmLeave, leaveDialog } from "#lib/ui/leave-dialog.svelte.ts";
    import { avatarInitials, menuName, ownRowName } from "#lib/ui/account.svelte.ts";
    import { greeting, requestStart } from "#lib/ui/home.svelte.ts";
    import {
        chat,
        chatFileInput,
        chatInput,
        chatList,
        closeChat,
        downloadFile,
        draftProblem,
        fileNote,
        filePicked,
        fileSize,
        isPending,
        loadFile,
        mediaUndecodable,
        pickFile,
        readersNote,
        sendChatMessage,
        sendOnEnter,
        toggleChat,
        undeliveredNote,
        unpostedNote,
    } from "#lib/ui/chat.svelte.ts";
    import { FILE_DISPLAY } from "#lib/call/file.ts";
    import { FILE_STATE } from "#lib/call/files.ts";
    import { actionClasses, END_ACTION, END_ICON, rejoinCall, shownEndView } from "#lib/ui/end.svelte.ts";
    import { copyCallLink, invite, shareCallLink } from "#lib/ui/invite.svelte.ts";
    import { goHome } from "#lib/ui/navigation.ts";
    import {
        cameraClicked as prejoinCameraClicked,
        isPrejoinInert,
        microphoneClicked as prejoinMicrophoneClicked,
        prejoin,
        prejoinTexts,
        startClicked,
        startLabel,
    } from "#lib/ui/prejoin.svelte.ts";
    import {
        cameraClicked,
        deviceButtons,
        lockClicked,
        lockSwitch,
        muteClicked,
        requestLeave,
        screenClicked,
    } from "#lib/ui/controls.svelte.ts";
    import { closeOpenMenu, initMenus, registerMenu } from "#lib/ui/menus.ts";
    import { SCREEN, screens } from "#lib/ui/screens.svelte.ts";
    import { pictureInPicture } from "#lib/ui/pip.ts";
    import { ownPictureMedia } from "#lib/ui/stage-media.ts";
    import {
        atChair,
        chairStyles,
        hearingMarksOf,
        isStripStage,
        OWN_TILE_ID,
        ownPicture,
        STAGE_VIEW_ID,
        stageSurface,
        stageTileCount,
    } from "#lib/ui/stage.svelte.ts";
    import { ACCOUNT_CONSOLE_PATH, LOGOUT_PATH } from "#lib/wire.ts";

    import { lockTag, participantCount, statusLine } from "#lib/ui/status.svelte.ts";
    import { startUp } from "./start-up.ts";

    const { children, data }: LayoutProps = $props();
    const shownEnd = $derived(shownEndView());

    let ownTileWidth = $state<number>();
    let ownTileHeight = $state<number>();
    let inviteButton: HTMLButtonElement;
    let moreButton: HTMLButtonElement;
    let overlayScrim: HTMLElement;
    let moreMenu: HTMLDialogElement;
    let inviteMenu: HTMLDialogElement;
    let accountScrim: HTMLElement;
    let accountMenu: HTMLDialogElement;

    onMount(() => {
        document.title = words["call.pageTitle"];
        const removeMenus = initMenus();
        registerMenu({
            button: moreButton,
            dialog: moreMenu,
            firstFocus: ".mi, a[href]",
            scrim: overlayScrim,
        });
        registerMenu({
            button: inviteButton,
            dialog: inviteMenu,
            firstFocus: ".invite-copy",
            scrim: overlayScrim,
        });
        for (const button of document.querySelectorAll<HTMLButtonElement>(".account-button")) {
            registerMenu({ button, dialog: accountMenu, firstFocus: "a[href]", scrim: accountScrim });
        }
        startUp();
        return removeMenus;
    });
</script>

<!-- prettier-ignore -->
<div id="leaveConfirm" class={["confirm-overlay", !leaveDialog.isOpen && "hidden"]}>
    <div class="confirm-box">
        <p>{words["call.leaveQuestion"]}</p>
        <div class="confirm-actions">
            <button id="leaveCancel" class="button button-outline" onclick={cancelLeave}>{words["call.leaveCancelButton"]}</button>
            <button id="leaveYes" class="button button-stage" onclick={confirmLeave}>{words["call.leaveConfirmButton"]}</button>
        </div>
    </div>
</div>

<!-- prettier-ignore -->
<main class={["end page", screens.current !== SCREEN.END && "hidden"]} data-screen="end">
    <div class="topbar">
        <div class="brand"><span class="brand-mark"><svg class="icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2.5" y="6.5" width="13" height="11" rx="2.8"/><path d="M15.5 10.4l4.6-2.6a.9.9 0 0 1 1.4.8v6.8a.9.9 0 0 1-1.4.8l-4.6-2.6"/></svg></span>{words["call.brandName"]}</div>
        <button type="button" class="av av-btn account-button" aria-label={words["end.accountButton"]} aria-expanded="false" aria-controls="accountMenu">{#if avatarInitials() === ""}<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 19.5c.7-3.4 3.3-5.2 6.5-5.2s5.8 1.8 6.5 5.2"/></svg>{:else}{avatarInitials()}{/if}</button>
    </div>
    <span id="endIcon" class={["end-icon", shownEnd.isWarning && "warn"]}>
        <svg class={["icon", shownEnd.icon !== END_ICON.ENDED && "hidden"]} data-end-icon="ended" width="52" height="52" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path fill="currentColor" stroke="none" d="M12 8.6c-3.9 0-7.4 1.3-9.2 3.3-.6.7-.7 1.6-.3 2.4l.8 1.5c.4.7 1.2 1 2 .8l2.7-.8c.7-.2 1.1-.8 1.1-1.5v-1.5c.9-.3 1.9-.4 2.9-.4s2 .1 2.9.4v1.5c0 .7.4 1.3 1.1 1.5l2.7.8c.8.2 1.6-.1 2-.8l.8-1.5c.4-.8.3-1.7-.3-2.4-1.8-2-5.3-3.3-9.2-3.3z"/></svg>
        <svg class={["icon", shownEnd.icon !== END_ICON.HOURGLASS && "hidden"]} data-end-icon="hourglass" width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6.5 3.5h11M6.5 20.5h11M8 3.5v3a4 4 0 0 0 8 0v-3M8 20.5v-3a4 4 0 0 1 8 0v3"/></svg>
        <svg class={["icon", shownEnd.icon !== END_ICON.LOCK && "hidden"]} data-end-icon="lock" width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4.5" y="10.5" width="15" height="10" rx="2.6"/><path d="M8 10.5V7.8a4 4 0 0 1 8 0v2.7"/></svg>
        <svg class={["icon", shownEnd.icon !== END_ICON.USERS && "hidden"]} data-end-icon="users" width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 19.5c.7-3.4 3.3-5.2 6.5-5.2s5.8 1.8 6.5 5.2M15.8 4.7a3.5 3.5 0 0 1 0 6.6M18 14.6c2 .7 3.2 2.4 3.5 4.9"/></svg>
    </span>
    <h2 id="endTitle">{shownEnd.title}</h2>
    <span id="endPill" class={["count-pill", shownEnd.pill === null && "hidden"]}>{shownEnd.pill}</span>
    <p id="endText">{shownEnd.text}</p>
    <div class="end-actions">
        <button id="endRetryBtn" class={actionClasses(END_ACTION.RETRY)} onclick={rejoinCall}>{words["end.retryButton"]}</button>
        <button id="endHomeBtn" class={actionClasses(END_ACTION.HOME)} onclick={goHome}>{words["end.homeButton"]}</button>
        <button id="endRejoinBtn" class={actionClasses(END_ACTION.REJOIN)} onclick={rejoinCall}>{words["end.rejoinButton"]}</button>
    </div>
</main>

{#snippet typed({ text }: { text: string })}<span class="as-typed">{text}</span>{/snippet}

<!-- prettier-ignore -->
<main class={["home page", screens.current !== SCREEN.HOME && "hidden"]} data-screen="home">
    <div class="topbar">
        <div class="brand"><span class="brand-mark"><svg class="icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2.5" y="6.5" width="13" height="11" rx="2.8"/><path d="M15.5 10.4l4.6-2.6a.9.9 0 0 1 1.4.8v6.8a.9.9 0 0 1-1.4.8l-4.6-2.6"/></svg></span>{words["call.brandName"]}</div>
        <button type="button" class="av av-btn account-button" aria-label={words["home.accountButton"]} aria-expanded="false" aria-controls="accountMenu">{#if avatarInitials() === ""}<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 19.5c.7-3.4 3.3-5.2 6.5-5.2s5.8 1.8 6.5 5.2"/></svg>{:else}{avatarInitials()}{/if}</button>
    </div>
    <div class="halo"></div>
    <span class="brand-mark brand-mark-xl"><svg class="icon" width="38" height="38" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2.5" y="6.5" width="13" height="11" rx="2.8"/><path d="M15.5 10.4l4.6-2.6a.9.9 0 0 1 1.4.8v6.8a.9.9 0 0 1-1.4.8l-4.6-2.6"/></svg></span>
    <h2 id="homeGreeting" aria-busy={greeting.isBusy || undefined}>{#if greeting.name === null}{words["home.greetingUnnamed"]}{:else}<Marked parts={words["home.greetingNamed"]({ name: greeting.name })} marked={{ typed }} />{/if}</h2>
    <p>{words["home.invitation"]}</p>
    <button id="homeStartBtn" class="button button-primary button-lg" onclick={requestStart}><svg class="icon" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2.5" y="6.5" width="13" height="11" rx="2.8"/><path d="M15.5 10.4l4.6-2.6a.9.9 0 0 1 1.4.8v6.8a.9.9 0 0 1-1.4.8l-4.6-2.6"/></svg>{words["home.startButton"]}</button>
</main>

<!-- prettier-ignore -->
<main class={["prejoin page", screens.current !== SCREEN.PREJOIN && "hidden"]} data-screen="prejoin">
    <div class="topbar">
        <button id="prejoinHomeBtn" class="brand brand-button" type="button" onclick={goHome}><span class="brand-mark"><svg class="icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2.5" y="6.5" width="13" height="11" rx="2.8"/><path d="M15.5 10.4l4.6-2.6a.9.9 0 0 1 1.4.8v6.8a.9.9 0 0 1-1.4.8l-4.6-2.6"/></svg></span>{words["call.brandName"]}</button>
        <button id="prejoinBackBtn" class="iconbtn ghost" type="button" onclick={goHome} aria-label={words["prejoin.backButton"]}><svg class="icon" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 5l-7 7 7 7"/></svg></button>
        <span id="prejoinTitle" class="topbar-title">{prejoinTexts().title}</span>
        <button type="button" class="av av-btn account-button" aria-label={words["prejoin.accountButton"]} aria-expanded="false" aria-controls="accountMenu">{#if avatarInitials() === ""}<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 19.5c.7-3.4 3.3-5.2 6.5-5.2s5.8 1.8 6.5 5.2"/></svg>{:else}{avatarInitials()}{/if}</button>
    </div>
    <div class="prejoin-main">
        <div class="preview">
            <video id="prejoinVideo" autoplay muted playsinline class={{ hidden: !ownPicture.showsVideo }} {@attach fromAction(ownPictureMedia, () => ownPicture.delivery)}></video>
            <div id="prejoinPlaceholder" class={["vid off", ownPicture.showsVideo && "hidden"]}><span class="av"><svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 19.5c.7-3.4 3.3-5.2 6.5-5.2s5.8 1.8 6.5 5.2"/></svg></span></div>
            <p id="prejoinMessage" class={["preview-msg", prejoin.failureMessage === "" && "hidden"]}>{prejoin.failureMessage}</p>
            <div class="preview-ctl">
                <button id="prejoinMicBtn" class={["cb", !prejoin.isMicrophoneOn && "off"]} type="button" aria-label={words["prejoin.muteButton"]} aria-pressed={!prejoin.isMicrophoneOn} disabled={isPrejoinInert()} onclick={prejoinMicrophoneClicked}><svg class="icon shows-on" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11.5" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21"/></svg><svg class="icon shows-off" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 9.5V6a3 3 0 0 0-5.6-1.5M9 9v2.5a3 3 0 0 0 4.6 2.5M18.5 11a6.5 6.5 0 0 1-1 3.4M5.5 11a6.5 6.5 0 0 0 10 5.5M12 17.5V21M4 4l16 16"/></svg></button>
                <button id="prejoinCamBtn" class={["cb", !prejoin.isCameraOn && "off"]} type="button" aria-label={words["prejoin.cameraOffButton"]} aria-pressed={!prejoin.isCameraOn} disabled={isPrejoinInert()} onclick={() => void prejoinCameraClicked()}><svg class="icon shows-on" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2.5" y="6.5" width="13" height="11" rx="2.8"/><path d="M15.5 10.4l4.6-2.6a.9.9 0 0 1 1.4.8v6.8a.9.9 0 0 1-1.4.8l-4.6-2.6"/></svg><svg class="icon shows-off" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 6.5h4.7a2.8 2.8 0 0 1 2.8 2.8v3.2M15.5 15.2a2.8 2.8 0 0 1-2.8 2.3H5.3a2.8 2.8 0 0 1-2.8-2.8V9.3a2.8 2.8 0 0 1 2-2.7M15.5 10.4l4.6-2.6a.9.9 0 0 1 1.4.8v6.8a.9.9 0 0 1-.5.8M3 3l18 18"/></svg></button>
            </div>
        </div>
        <div class="self-row"><span class="av av-28"><svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 19.5c.7-3.4 3.3-5.2 6.5-5.2s5.8 1.8 6.5 5.2"/></svg></span><b>{ownRowName()}</b></div>
        <div class="prejoin-side">
            <h2 id="prejoinHeading">{prejoinTexts().heading}</h2>
            <p id="prejoinSub" class={["prejoin-sub", prejoinTexts().subLine === "" && "hidden"]}>{prejoinTexts().subLine}</p>
            <button id="prejoinStartBtn" class="button button-primary button-block button-lg" type="button" disabled={isPrejoinInert()} onclick={startClicked}>{startLabel()}</button>
        </div>
    </div>
</main>

<!-- prettier-ignore -->
<main class={["call", screens.current !== SCREEN.CALL && "hidden"]} data-screen="call">
    <div class="stage" id="stage" data-count={stageTileCount()} data-surface={isStripStage() ? "" : undefined}>
        <div class="ctop">
            <div class="left">
                <div id="status" class={"status status-" + statusLine.type}>{statusLine.text}</div>
                <span id="lockIndicator" class={["tag-glass", !lockTag.isShown && "hidden"]}><svg class="icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4.5" y="10.5" width="15" height="10" rx="2.6"/><path d="M8 10.5V7.8a4 4 0 0 1 8 0v2.7"/></svg>{words["call.lockedTag"]}</span>
            </div>
            <span id="participantCount" class={["tag-glass", !participantCount.isShown && "hidden"]} aria-label={words["call.participantCountLabel"]}><svg class="icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 19.5c.7-3.4 3.3-5.2 6.5-5.2s5.8 1.8 6.5 5.2M15.8 4.7a3.5 3.5 0 0 1 0 6.6M18 14.6c2 .7 3.2 2.4 3.5 4.9"/></svg><span class="num">{participantCount.count}</span></span>
        </div>
        <div id="videoGrid" class="grid">
            <div class="tiles">
                <div bind:clientWidth={ownTileWidth} bind:clientHeight={ownTileHeight} class={["tile self mirror", chairStyles.has(OWN_TILE_ID) && "placed"]} {@attach atChair(OWN_TILE_ID)} id={OWN_TILE_ID} {@attach pictureInPicture}>
                    <video id="localVideo" autoplay muted playsinline class={{ hidden: !ownPicture.showsVideo }} {@attach fromAction(ownPictureMedia, () => ownPicture.delivery)}></video>
                    <div id="localPlaceholder" class={["vid off", ownPicture.showsVideo && "hidden"]}><span class="av"><svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 19.5c.7-3.4 3.3-5.2 6.5-5.2s5.8 1.8 6.5 5.2"/></svg></span></div>
                    <span class="name"><span class={["muted", !ownPicture.muted && "hidden"]}><svg class="icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 9.5V6a3 3 0 0 0-5.6-1.5M9 9v2.5a3 3 0 0 0 4.6 2.5M18.5 11a6.5 6.5 0 0 1-1 3.4M5.5 11a6.5 6.5 0 0 0 10 5.5M12 17.5V21M4 4l16 16"/></svg></span><span class="name-text">{words["call.ownTileName"]}</span></span>
                    <HearingMarks marks={hearingMarksOf(null)} tile={{ width: ownTileWidth, height: ownTileHeight, placed: chairStyles.has(OWN_TILE_ID) }} words={data.kitWords} />
                </div>
                <Tiles />
            </div>
        </div>
        <ScreenTiles />
        {#if stageSurface.view !== null}<div class="surface" id={STAGE_VIEW_ID}><stageSurface.view /></div>{/if}
        <div id="waitingCard" class={["waiting", !invite.isWaitingCardShown && "hidden"]} data-share={invite.share}>
            <h3>{words["call.waitingTitle"]}</h3>
            <p>{words["call.waitingText"]}</p>
            <span id="waitingLink" class="waiting-link">{invite.link}</span>
            <div class="waiting-actions">
                <button id="waitingCopyBtn" class="button button-stage" type="button" onclick={copyCallLink}><svg class="icon" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="8.5" y="8.5" width="12" height="12" rx="2.6"/><path d="M15.5 8.5V6.1a2.6 2.6 0 0 0-2.6-2.6H6.1a2.6 2.6 0 0 0-2.6 2.6v6.8a2.6 2.6 0 0 0 2.6 2.6h2.4"/></svg>{words["call.waitingCopyLinkButton"]}</button>
                <button id="waitingShareBtn" class="button button-stage" type="button" onclick={shareCallLink}><svg class="icon" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3.5v11.5M8 7.5l4-4 4 4M8.5 10.5H7A2 2 0 0 0 5 12.5v6A2 2 0 0 0 7 20.5h10a2 2 0 0 0 2-2v-6a2 2 0 0 0-2-2h-1.5"/></svg>{words["call.waitingShareButton"]}</button>
            </div>
        </div>
        <fieldset class="cbar" aria-label={words["call.controlBarLabel"]}>
            <button id="muteBtn" class={["cb", !(deviceButtons.hasMedia && deviceButtons.isMicrophoneOn) && "off"]} type="button" aria-label={words["call.muteButton"]} aria-pressed={!(deviceButtons.hasMedia && deviceButtons.isMicrophoneOn)} disabled={!deviceButtons.hasMedia} onclick={muteClicked}><svg class="icon shows-on" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11.5" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21"/></svg><svg class="icon shows-off" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 9.5V6a3 3 0 0 0-5.6-1.5M9 9v2.5a3 3 0 0 0 4.6 2.5M18.5 11a6.5 6.5 0 0 1-1 3.4M5.5 11a6.5 6.5 0 0 0 10 5.5M12 17.5V21M4 4l16 16"/></svg></button>
            <button id="videoBtn" class={["cb", !(deviceButtons.hasMedia && deviceButtons.isCameraOn) && "off"]} type="button" aria-label={words["call.cameraOffButton"]} aria-pressed={!(deviceButtons.hasMedia && deviceButtons.isCameraOn)} disabled={!deviceButtons.hasMedia} onclick={() => void cameraClicked()}><svg class="icon shows-on" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2.5" y="6.5" width="13" height="11" rx="2.8"/><path d="M15.5 10.4l4.6-2.6a.9.9 0 0 1 1.4.8v6.8a.9.9 0 0 1-1.4.8l-4.6-2.6"/></svg><svg class="icon shows-off" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 6.5h4.7a2.8 2.8 0 0 1 2.8 2.8v3.2M15.5 15.2a2.8 2.8 0 0 1-2.8 2.3H5.3a2.8 2.8 0 0 1-2.8-2.8V9.3a2.8 2.8 0 0 1 2-2.7M15.5 10.4l4.6-2.6a.9.9 0 0 1 1.4.8v6.8a.9.9 0 0 1-.5.8M3 3l18 18"/></svg></button>
            <button id="screenBtn" class={["cb", deviceButtons.isSharing && "active"]} type="button" aria-label={words["call.shareScreenButton"]} aria-pressed={deviceButtons.isSharing} disabled={!deviceButtons.hasMedia} onclick={() => void screenClicked()}><svg class="icon" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2.5" y="4" width="19" height="13" rx="2.5"/><path d="M8 21h8M12 17v4M12 13.5V8M9.4 10.4L12 7.8l2.6 2.6"/></svg></button>
            <span class="gap"></span>
            <button bind:this={inviteButton} id="inviteBtn" class="cb" type="button" aria-label={words["call.inviteButton"]} aria-expanded="false" aria-controls="inviteMenu" disabled={invite.link === ""}><svg class="icon" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="9.5" cy="8" r="3.6"/><path d="M3 19.5c.7-3.4 3.3-5.2 6.5-5.2s5.8 1.8 6.5 5.2M19 8v6M16 11h6"/></svg></button>
            <button id="chatBtn" class={["cb", chat.isOpen && "active"]} type="button" aria-label={words["call.chatButton"]} aria-expanded={chat.isOpen} onclick={toggleChat}><svg class="icon" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20.5 11.6a8.1 8.1 0 0 1-11.9 7.1L3.5 20l1.4-4.6A8.1 8.1 0 1 1 20.5 11.6z"/></svg><span id="chatBadge" class={["badge", chat.unread > 0 && "visible"]}>{chat.unread}</span></button>
            <button bind:this={moreButton} id="moreBtn" class="cb" type="button" aria-label={words["call.moreButton"]} aria-expanded="false" aria-controls="moreMenu"><svg class="icon" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="5.5" cy="12" r="1.7" fill="currentColor" stroke="none"/><circle cx="12" cy="12" r="1.7" fill="currentColor" stroke="none"/><circle cx="18.5" cy="12" r="1.7" fill="currentColor" stroke="none"/></svg></button>
            <span class="gap"></span>
            <button id="leaveBtn" class="cb leave" type="button" aria-label={words["call.leaveButton"]} onclick={requestLeave}><svg class="icon" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path fill="currentColor" stroke="none" d="M12 8.6c-3.9 0-7.4 1.3-9.2 3.3-.6.7-.7 1.6-.3 2.4l.8 1.5c.4.7 1.2 1 2 .8l2.7-.8c.7-.2 1.1-.8 1.1-1.5v-1.5c.9-.3 1.9-.4 2.9-.4s2 .1 2.9.4v1.5c0 .7.4 1.3 1.1 1.5l2.7.8c.8.2 1.6-.1 2-.8l.8-1.5c.4-.8.3-1.7-.3-2.4-1.8-2-5.3-3.3-9.2-3.3z"/></svg></button>
        </fieldset>
        <div bind:this={overlayScrim} id="overlayScrim" class="scrim hidden"></div>
        <dialog bind:this={moreMenu} id="moreMenu" class="overlay" aria-label={words["more.menuLabel"]}>
            <div class="grab"></div>
            <button id="lockBtn" class={["mi", !lockSwitch.isShown && "hidden"]} type="button" role="switch" aria-checked={lockSwitch.isLocked} aria-label={words["more.lockSwitch"]} onclick={lockClicked}><svg class="icon" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4.5" y="10.5" width="15" height="10" rx="2.6"/><path d="M8 10.5V7.8a4 4 0 0 1 8 0v2.7"/></svg><span class="grow">{words["more.lockSwitch"]}<small>{lockSwitch.line}</small></span><span class={["switch", lockSwitch.isLocked && "on"]}></span></button>
            <LegalLinks links={LEGAL_LINKS} place="menu" words={data.kitWords} />
        </dialog>
        <dialog bind:this={inviteMenu} id="inviteMenu" class="overlay invite" aria-label={words["invite.menuLabel"]} data-share={invite.share}>
            <div class="grab"></div>
            <div class="sheet-head"><h3>{words["invite.heading"]}</h3><button id="inviteCloseBtn" class="iconbtn ghost" type="button" aria-label={words["invite.closeButton"]} onclick={closeOpenMenu}><svg class="icon" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div>
            <div class="linkbox"><code id="inviteLink">{invite.link}</code><button id="inviteCopyBtn" class="button button-primary invite-copy" type="button" onclick={copyCallLink}><svg class="icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="8.5" y="8.5" width="12" height="12" rx="2.6"/><path d="M15.5 8.5V6.1a2.6 2.6 0 0 0-2.6-2.6H6.1a2.6 2.6 0 0 0-2.6 2.6v6.8a2.6 2.6 0 0 0 2.6 2.6h2.4"/></svg>{words["invite.copyButton"]}</button></div>
            <div class="members-note"><svg class="icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4.5" y="10.5" width="15" height="10" rx="2.6"/><path d="M8 10.5V7.8a4 4 0 0 1 8 0v2.7"/></svg>{words["invite.membersNote"]}</div>
            <div class="invite-actions">
                <button id="inviteCopyLinkBtn" class="button button-primary invite-copy" type="button" onclick={copyCallLink}><svg class="icon" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="8.5" y="8.5" width="12" height="12" rx="2.6"/><path d="M15.5 8.5V6.1a2.6 2.6 0 0 0-2.6-2.6H6.1a2.6 2.6 0 0 0-2.6 2.6v6.8a2.6 2.6 0 0 0 2.6 2.6h2.4"/></svg>{words["invite.copyLinkButton"]}</button>
                <button id="inviteShareBtn" class="button button-primary" type="button" onclick={shareCallLink}><svg class="icon" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3.5v11.5M8 7.5l4-4 4 4M8.5 10.5H7A2 2 0 0 0 5 12.5v6A2 2 0 0 0 7 20.5h10a2 2 0 0 0 2-2v-6a2 2 0 0 0-2-2h-1.5"/></svg>{words["invite.shareButton"]}</button>
            </div>
        </dialog>
    </div>

    <div id="chatPanel" class={["chat-panel", chat.isOpen && "visible"]}>
        <div class="chat-header">
            <span>{words["chat.header"]}</span>
            <button id="chatClose" class="chat-close" aria-label={words["chat.closeButton"]} onclick={closeChat}>{words["chat.closeGlyph"]}</button>
        </div>
        {#if chat.card !== null}<div class="chat-element"><chat.card /></div>{/if}
        <div id="chatMessages" class="chat-messages" {@attach chatList}>
            {#each chat.lines as line (line)}
                {#if line.kind === "feature"}<div class="chat-element"><line.view /></div>
                {:else if line.kind === "self"}<div class={["chat-msg", "self", line.delivery === DELIVERY.PENDING && "pending"]}>{line.text}{#if undeliveredNote(line) !== null}<div class="chat-delivery">{undeliveredNote(line)}</div>{/if}</div>
                {:else if line.kind === "file"}<div class={["chat-msg", "chat-file", line.file.own ? "self" : "other", isPending(line) && "pending"]} data-file-state={line.file.state}>{#if !line.file.own}<div class="chat-sender">{line.file.sender}</div>{/if}{#if line.file.url !== null}{#if line.file.display === FILE_DISPLAY.PICTURE}<img class="chat-picture" src={line.file.url} alt={line.file.name}>{:else if line.file.display === FILE_DISPLAY.AUDIO}<audio class="chat-audio" controls preload="metadata" src={line.file.url} aria-label={line.file.name} onerror={() => { mediaUndecodable(line.file); }}></audio>{:else if line.file.display === FILE_DISPLAY.VIDEO}<!-- svelte-ignore a11y_media_has_caption --><video class="chat-video" controls playsinline preload="metadata" src={line.file.url} aria-label={line.file.name} onerror={() => { mediaUndecodable(line.file); }}></video>{/if}{/if}<div class="chat-file-name">{line.file.name} <span class="chat-file-size">{fileSize(line.file.size)}</span></div>{#if fileNote(line.file) !== null}<div class="chat-delivery chat-file-note">{fileNote(line.file)}</div>{/if}{#if undeliveredNote(line) !== null}<div class="chat-delivery">{undeliveredNote(line)}</div>{/if}{#if !line.file.own && line.file.state === FILE_STATE.OFFERED}<button class="chat-file-action chat-file-load" type="button" onclick={() => { loadFile(line.file.key); }}>{words["chat.fileLoadButton"]}</button>{:else if line.file.url !== null && !line.file.own}<button class="chat-file-action chat-file-download" type="button" onclick={() => { downloadFile(line.file); }}>{words["chat.fileDownloadLink"]}</button>{/if}</div>
                {:else}<div class="chat-msg other"><div class="chat-sender">{line.sender}</div>{line.text}</div>{/if}
            {/each}
            {#if chat.pinned !== null}<div class="chat-element"><chat.pinned /></div>{/if}
        </div>
        {#if readersNote() !== null}<div id="chatReaders" class="chat-note">{readersNote()}</div>{/if}
        {#if draftProblem() !== null}<div id="chatDraftProblem" class="chat-note chat-problem" role="status">{draftProblem()}</div>{/if}
        {#if unpostedNote() !== null}<div id="chatFileProblem" class="chat-note chat-problem" role="status">{unpostedNote()}</div>{/if}
        <div class="chat-input-row">
            <input id="chatInput" type="text" placeholder={words["chat.inputPlaceholder"]} autocomplete="off" aria-label={words["chat.inputLabel"]} bind:value={chat.draft} onkeydown={sendOnEnter} {@attach chatInput}>
            <input id="chatFile" type="file" hidden onchange={filePicked} {@attach chatFileInput}>
            <button id="chatAttach" class="button button-stage" type="button" aria-label={words["chat.attachButton"]} onclick={pickFile}><svg class="icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 11.5l-8.6 8.6a5.5 5.5 0 0 1-7.8-7.8l8.6-8.6a3.7 3.7 0 0 1 5.2 5.2l-8.6 8.6a1.8 1.8 0 0 1-2.6-2.6l7.9-7.9"/></svg></button>
            <button id="chatSend" class="button button-primary" onclick={sendChatMessage}>{words["chat.sendButton"]}</button>
        </div>
    </div>
</main>

<!-- prettier-ignore -->
<Toasts />
<!-- prettier-ignore -->
<div bind:this={accountScrim} id="accountScrim" class="scrim hidden"></div>
<!-- prettier-ignore -->
<dialog bind:this={accountMenu} id="accountMenu" class="account-menu" aria-label={words["account.menuLabel"]}>
    <AccountMenu
        name={menuName()}
        accountHref={ACCOUNT_CONSOLE_PATH}
        onAccountOpen={closeOpenMenu}
        appRows={[]}
        legalLinks={LEGAL_LINKS}
        logOutAction={LOGOUT_PATH}
        words={data.kitWords}
    />
</dialog>

{@render children()}
