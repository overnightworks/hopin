# Generated from the catalogs by design-catalogs. Do not edit.
# fmt: off
from collections.abc import Mapping
from string import Formatter
from typing import Final, Literal, TypedDict, Unpack, cast, overload

type Key = Literal[
    'call.unexpectedError',
    'call.pageTitle',
    'call.brandName',
    'call.leaveQuestion',
    'call.leaveCancelButton',
    'call.leaveConfirmButton',
    'call.lockedTag',
    'call.participantCountLabel',
    'call.ownTileName',
    'call.waitingTitle',
    'call.waitingText',
    'call.waitingCopyLinkButton',
    'call.waitingShareButton',
    'call.controlBarLabel',
    'call.muteButton',
    'call.cameraOffButton',
    'call.shareScreenButton',
    'call.inviteButton',
    'call.chatButton',
    'call.moreButton',
    'call.leaveButton',
    'call.statusNotConnected',
    'call.statusJoining',
    'call.statusInCall',
    'call.statusReconnecting',
    'call.statusConnectionLost',
    'call.statusDisconnected',
    'call.statusConnectionError',
    'call.statusCameraMissing',
    'call.statusScreenShareFailed',
    'call.statusIceServersFailed',
    'call.addOnLoadFailedToast',
    'end.accountButton',
    'end.retryButton',
    'end.homeButton',
    'end.rejoinButton',
    'end.callEndedTitle',
    'end.endedByHostNamedText',
    'end.endedByHostUnnamedText',
    'end.hostGoneNamedText',
    'end.hostGoneUnnamedText',
    'end.leftTitle',
    'end.leftText',
    'end.expiredTitle',
    'end.expiredText',
    'end.lockedTitle',
    'end.lockedText',
    'end.fullTitle',
    'end.fullPill',
    'end.fullText',
    'end.tooManyCallsTitle',
    'end.tooManyCallsText',
    'home.accountButton',
    'home.greetingUnnamed',
    'home.greetingNamed',
    'home.invitation',
    'home.startButton',
    'prejoin.accountButton',
    'prejoin.backButton',
    'prejoin.muteButton',
    'prejoin.cameraOffButton',
    'prejoin.unopenedHeading',
    'prejoin.hostTitle',
    'prejoin.hostHeading',
    'prejoin.hostSubLine',
    'prejoin.hostStartCameraAndMicrophone',
    'prejoin.hostStartCameraOnly',
    'prejoin.hostStartMicrophoneOnly',
    'prejoin.hostStartWithoutDevices',
    'prejoin.guestTitle',
    'prejoin.guestHeading',
    'prejoin.guestJoinCameraAndMicrophone',
    'prejoin.guestJoinCameraOnly',
    'prejoin.guestJoinMicrophoneOnly',
    'prejoin.guestJoinWithoutDevices',
    'prejoin.mediaRefused',
    'more.menuLabel',
    'more.lockSwitch',
    'more.lockLineLocked',
    'more.lockLineUnlocked',
    'more.lockedToast',
    'more.unlockedToast',
    'invite.menuLabel',
    'invite.heading',
    'invite.closeButton',
    'invite.copyButton',
    'invite.membersNote',
    'invite.copyLinkButton',
    'invite.shareButton',
    'invite.linkCopiedToast',
    'invite.copyFailedToast',
    'invite.shareFailedToast',
    'chat.header',
    'chat.inputPlaceholder',
    'chat.inputLabel',
    'chat.sendButton',
    'chat.closeButton',
    'chat.lineTooLong',
    'chat.lineRefusedCharacter',
    'chat.lineUndelivered',
    'chat.readersNote',
    'chat.attachButton',
    'chat.fileLoadButton',
    'chat.fileDownloadLink',
    'chat.fileLoading',
    'chat.fileIncomplete',
    'chat.fileRefused',
    'chat.fileBusyReceiving',
    'chat.fileTotalReceived',
    'chat.fileTooLarge',
    'chat.fileEmpty',
    'chat.fileBusy',
    'chat.fileSizeKilobytes',
    'chat.fileSizeMegabytes',
    'account.menuLabel',
    'account.unnamedMenuName',
    'account.unnamedRowName',
    'signIn.logOutButton',
    'tile.aiBadge',
    'tile.lookMarkLabel',
    'tile.agentThinkingLabel',
    'tile.agentWaitingLabel',
    'tile.agentSpeakingLabel',
    'tile.agentPresentLabel',
    'tile.notHearingBusy',
    'tile.notHearingFailed',
    'tile.notHearingNoAccess',
    'game.masterName',
    'game.startButton',
    'game.startHint',
    'game.runningLabel',
    'game.endButton',
    'game.thinkingButton',
    'game.thinkingLabel',
    'game.voiceLabel',
    'game.voiceOn',
    'game.voiceOff',
    'game.questionCardLabel',
    'game.revealButton',
    'game.answerLabel',
    'game.sendButton',
    'game.questionProgress',
    'game.scoreLine',
    'game.finalScoreLine',
    'game.scoreEntry',
    'game.answerCountStatus',
    'game.answerSentCountStatus',
    'game.busyRetryToast',
    'game.unavailableToast',
    'game.noAccessToast',
    'game.signInAgainToast',
    'game.signInButton',
    'game.budgetSpentToast',
    'game.alreadyAnsweringToast',
    'game.quizRunningToast',
    'game.notStarterToast',
    'game.notStarterOrHostToast',
    'game.answerClosedToast',
    'game.answerTooLongToast',
    'game.endedToast',
    'game.endedByLeaverToast',
    'stage.menuTitle',
    'stage.menuHint',
    'stage.linkLabel',
    'stage.showButton',
    'stage.badLinkToast',
    'stage.busyToast',
    'stage.notRemovedToast',
    'stage.frameTitle',
    'stage.removeButton',
    'agent.badge',
    'chat.closeGlyph',
]
type MessageKey = Literal[
    'call.unexpectedError',
    'call.pageTitle',
    'call.brandName',
    'call.leaveQuestion',
    'call.leaveCancelButton',
    'call.leaveConfirmButton',
    'call.lockedTag',
    'call.participantCountLabel',
    'call.ownTileName',
    'call.waitingTitle',
    'call.waitingText',
    'call.waitingCopyLinkButton',
    'call.waitingShareButton',
    'call.controlBarLabel',
    'call.muteButton',
    'call.cameraOffButton',
    'call.shareScreenButton',
    'call.inviteButton',
    'call.chatButton',
    'call.moreButton',
    'call.leaveButton',
    'call.statusNotConnected',
    'call.statusJoining',
    'call.statusInCall',
    'call.statusReconnecting',
    'call.statusConnectionLost',
    'call.statusDisconnected',
    'call.statusConnectionError',
    'call.statusCameraMissing',
    'call.statusScreenShareFailed',
    'call.statusIceServersFailed',
    'call.addOnLoadFailedToast',
    'end.accountButton',
    'end.retryButton',
    'end.homeButton',
    'end.rejoinButton',
    'end.callEndedTitle',
    'end.endedByHostNamedText',
    'end.endedByHostUnnamedText',
    'end.hostGoneNamedText',
    'end.hostGoneUnnamedText',
    'end.leftTitle',
    'end.leftText',
    'end.expiredTitle',
    'end.expiredText',
    'end.lockedTitle',
    'end.lockedText',
    'end.fullTitle',
    'end.fullPill',
    'end.fullText',
    'end.tooManyCallsTitle',
    'end.tooManyCallsText',
    'home.accountButton',
    'home.greetingUnnamed',
    'home.invitation',
    'home.startButton',
    'prejoin.accountButton',
    'prejoin.backButton',
    'prejoin.muteButton',
    'prejoin.cameraOffButton',
    'prejoin.unopenedHeading',
    'prejoin.hostTitle',
    'prejoin.hostHeading',
    'prejoin.hostSubLine',
    'prejoin.hostStartCameraAndMicrophone',
    'prejoin.hostStartCameraOnly',
    'prejoin.hostStartMicrophoneOnly',
    'prejoin.hostStartWithoutDevices',
    'prejoin.guestTitle',
    'prejoin.guestHeading',
    'prejoin.guestJoinCameraAndMicrophone',
    'prejoin.guestJoinCameraOnly',
    'prejoin.guestJoinMicrophoneOnly',
    'prejoin.guestJoinWithoutDevices',
    'prejoin.mediaRefused',
    'more.menuLabel',
    'more.lockSwitch',
    'more.lockLineLocked',
    'more.lockLineUnlocked',
    'more.lockedToast',
    'more.unlockedToast',
    'invite.menuLabel',
    'invite.heading',
    'invite.closeButton',
    'invite.copyButton',
    'invite.membersNote',
    'invite.copyLinkButton',
    'invite.shareButton',
    'invite.linkCopiedToast',
    'invite.copyFailedToast',
    'invite.shareFailedToast',
    'chat.header',
    'chat.inputPlaceholder',
    'chat.inputLabel',
    'chat.sendButton',
    'chat.closeButton',
    'chat.lineTooLong',
    'chat.lineRefusedCharacter',
    'chat.lineUndelivered',
    'chat.readersNote',
    'chat.attachButton',
    'chat.fileLoadButton',
    'chat.fileDownloadLink',
    'chat.fileLoading',
    'chat.fileIncomplete',
    'chat.fileRefused',
    'chat.fileBusyReceiving',
    'chat.fileTotalReceived',
    'chat.fileTooLarge',
    'chat.fileEmpty',
    'chat.fileBusy',
    'chat.fileSizeKilobytes',
    'chat.fileSizeMegabytes',
    'account.menuLabel',
    'account.unnamedMenuName',
    'account.unnamedRowName',
    'signIn.logOutButton',
    'tile.aiBadge',
    'tile.lookMarkLabel',
    'tile.agentThinkingLabel',
    'tile.agentWaitingLabel',
    'tile.agentSpeakingLabel',
    'tile.agentPresentLabel',
    'tile.notHearingBusy',
    'tile.notHearingFailed',
    'tile.notHearingNoAccess',
    'game.masterName',
    'game.startButton',
    'game.startHint',
    'game.runningLabel',
    'game.endButton',
    'game.thinkingButton',
    'game.thinkingLabel',
    'game.voiceLabel',
    'game.voiceOn',
    'game.voiceOff',
    'game.questionCardLabel',
    'game.revealButton',
    'game.answerLabel',
    'game.sendButton',
    'game.questionProgress',
    'game.scoreLine',
    'game.finalScoreLine',
    'game.scoreEntry',
    'game.answerCountStatus',
    'game.answerSentCountStatus',
    'game.busyRetryToast',
    'game.unavailableToast',
    'game.noAccessToast',
    'game.signInAgainToast',
    'game.signInButton',
    'game.budgetSpentToast',
    'game.alreadyAnsweringToast',
    'game.quizRunningToast',
    'game.notStarterToast',
    'game.notStarterOrHostToast',
    'game.answerClosedToast',
    'game.answerTooLongToast',
    'game.endedToast',
    'game.endedByLeaverToast',
    'stage.menuTitle',
    'stage.menuHint',
    'stage.linkLabel',
    'stage.showButton',
    'stage.badLinkToast',
    'stage.busyToast',
    'stage.notRemovedToast',
    'stage.frameTitle',
    'stage.removeButton',
    'agent.badge',
    'chat.closeGlyph',
]
type Language = Literal[
    'de',
    'en',
]
type Category = Literal[
    'zero',
    'one',
    'two',
    'few',
    'many',
    'other',
]

SOURCE_LANGUAGE: Final[Language] = 'de'
LANGUAGES: Final[tuple[Language, ...]] = (
    'de',
    'en',
)
WORDS: Mapping[Language, Mapping[Key, str | Mapping[Category, str]]] = {
    'de': {
        'call.unexpectedError': 'Etwas ist schiefgegangen. Bitte versuch es noch einmal.',
        'call.pageTitle': 'HopIn - Videoanruf',
        'call.brandName': 'HopIn',
        'call.leaveQuestion': 'Diesen Anruf verlassen?',
        'call.leaveCancelButton': 'Abbrechen',
        'call.leaveConfirmButton': 'Verlassen',
        'call.lockedTag': 'Gesperrt',
        'call.participantCountLabel': 'Teilnehmende',
        'call.ownTileName': 'Du',
        'call.waitingTitle': 'Warten auf andere',
        'call.waitingText': 'Lade Leute ein, diesem Anruf beizutreten.',
        'call.waitingCopyLinkButton': 'Link kopieren',
        'call.waitingShareButton': 'Teilen',
        'call.controlBarLabel': 'Anrufsteuerung',
        'call.muteButton': 'Stummschalten',
        'call.cameraOffButton': 'Kamera ausschalten',
        'call.shareScreenButton': 'Bildschirm teilen',
        'call.inviteButton': 'Einladen',
        'call.chatButton': 'Chat',
        'call.moreButton': 'Mehr',
        'call.leaveButton': 'Verlassen',
        'call.statusNotConnected': 'Nicht verbunden',
        'call.statusJoining': 'Verbunden, Beitritt läuft …',
        'call.statusInCall': 'Im Anruf',
        'call.statusReconnecting': {
            'one': 'Neu verbinden in {count} Sekunde …',
            'other': 'Neu verbinden in {count} Sekunden …',
        },
        'call.statusConnectionLost': 'Verbindung verloren',
        'call.statusDisconnected': 'Getrennt',
        'call.statusConnectionError': 'Verbindungsfehler',
        'call.statusCameraMissing': 'Keine Kamera gefunden ({errorName})',
        'call.statusScreenShareFailed': 'Bildschirmfreigabe fehlgeschlagen ({errorName})',
        'call.statusIceServersFailed': 'Die Server für die Verbindung konnten nicht geladen werden ({status}).',
        'call.addOnLoadFailedToast': 'Ein Zusatzmodul konnte nicht geladen werden.',
        'end.accountButton': 'Konto',
        'end.retryButton': 'Erneut versuchen',
        'end.homeButton': 'Zurück zum Start',
        'end.rejoinButton': 'Wieder beitreten',
        'end.callEndedTitle': 'Der Anruf ist beendet',
        'end.endedByHostNamedText': '{name} hat den Anruf für alle beendet.',
        'end.endedByHostUnnamedText': 'Der Host hat den Anruf für alle beendet.',
        'end.hostGoneNamedText': '{name} ist nicht innerhalb von {seconds} Sekunden zurückgekommen, deshalb wurde der Anruf für alle beendet.',
        'end.hostGoneUnnamedText': 'Der Host ist nicht innerhalb von {seconds} Sekunden zurückgekommen, deshalb wurde der Anruf für alle beendet.',
        'end.leftTitle': 'Du hast den Anruf verlassen',
        'end.leftText': 'Die anderen sprechen noch.',
        'end.expiredTitle': 'Dieser Link ist abgelaufen',
        'end.expiredText': 'Der Anruf ist vorbei. Bitte um einen neuen Link.',
        'end.lockedTitle': 'Der Anruf ist gesperrt',
        'end.lockedText': 'Der Host lässt gerade niemanden Neues herein. Versuch es gleich noch einmal.',
        'end.fullTitle': 'Der Anruf ist voll',
        'end.fullPill': '{capacity}/{capacity}',
        'end.fullText': 'In einem Anruf ist Platz für {capacity} Personen.',
        'end.tooManyCallsTitle': 'Zu viele offene Anrufe',
        'end.tooManyCallsText': 'Dein Konto ist schon in {limit} Anrufen. Verlass einen, um diesem beizutreten.',
        'home.accountButton': 'Konto',
        'home.greetingUnnamed': 'Hallo',
        'home.greetingNamed': 'Hallo, {name}',
        'home.invitation': 'Starte einen Anruf und schick den Link dann an die Leute, die du dabeihaben möchtest.',
        'home.startButton': 'Anruf starten',
        'prejoin.accountButton': 'Konto',
        'prejoin.backButton': 'Zurück',
        'prejoin.muteButton': 'Stummschalten',
        'prejoin.cameraOffButton': 'Kamera ausschalten',
        'prejoin.unopenedHeading': 'HopIn',
        'prejoin.hostTitle': 'Neuer Anruf',
        'prejoin.hostHeading': 'Bereit zum Starten?',
        'prejoin.hostSubLine': 'Du bekommst einen Link, mit dem du andere einladen kannst.',
        'prejoin.hostStartCameraAndMicrophone': 'Mit Kamera und Mikrofon starten',
        'prejoin.hostStartCameraOnly': 'Nur mit Kamera starten',
        'prejoin.hostStartMicrophoneOnly': 'Nur mit Mikrofon starten',
        'prejoin.hostStartWithoutDevices': 'Ohne Kamera und Mikrofon starten',
        'prejoin.guestTitle': 'Anruf beitreten',
        'prejoin.guestHeading': 'Bereit zum Beitreten?',
        'prejoin.guestJoinCameraAndMicrophone': 'Mit Kamera und Mikrofon beitreten',
        'prejoin.guestJoinCameraOnly': 'Nur mit Kamera beitreten',
        'prejoin.guestJoinMicrophoneOnly': 'Nur mit Mikrofon beitreten',
        'prejoin.guestJoinWithoutDevices': 'Ohne Kamera und Mikrofon beitreten',
        'prejoin.mediaRefused': 'Weder Kamera noch Mikrofon verfügbar ({errorName}). Schließ ein Gerät an oder erlaub den Zugriff und versuch es noch einmal.',
        'more.menuLabel': 'Mehr',
        'more.lockSwitch': 'Anruf sperren',
        'more.lockLineLocked': 'Niemand Neues kann beitreten',
        'more.lockLineUnlocked': 'Neue Leute können beitreten',
        'more.lockedToast': 'Anruf gesperrt',
        'more.unlockedToast': 'Anruf entsperrt',
        'invite.menuLabel': 'Leute einladen',
        'invite.heading': 'Leute einladen',
        'invite.closeButton': 'Schließen',
        'invite.copyButton': 'Kopieren',
        'invite.membersNote': 'Nur HopIn-Mitglieder können beitreten.',
        'invite.copyLinkButton': 'Link kopieren',
        'invite.shareButton': 'Teilen',
        'invite.linkCopiedToast': 'Link kopiert',
        'invite.copyFailedToast': 'Der Link konnte nicht kopiert werden',
        'invite.shareFailedToast': 'Der Link konnte nicht geteilt werden',
        'chat.header': 'Chat',
        'chat.inputPlaceholder': 'Schreib eine Nachricht …',
        'chat.inputLabel': 'Chatnachricht',
        'chat.sendButton': 'Senden',
        'chat.closeButton': 'Chat schließen',
        'chat.lineTooLong': 'Zu lang: Eine Nachricht hat höchstens {max} Zeichen.',
        'chat.lineRefusedCharacter': 'Diese Nachricht enthält Zeichen, die nicht gesendet werden können.',
        'chat.lineUndelivered': 'Nicht angekommen bei {names}',
        'chat.readersNote': 'Mitlesende KI: {names}. Nachrichten gehen dafür über den Server.',
        'chat.attachButton': 'Datei anhängen',
        'chat.fileLoadButton': 'Laden',
        'chat.fileDownloadLink': 'Herunterladen',
        'chat.fileLoading': 'Wird geladen …',
        'chat.fileIncomplete': 'Nicht vollständig angekommen',
        'chat.fileRefused': 'Abgelehnt: größer als {max} MB',
        'chat.fileBusyReceiving': 'Eine andere Datei von {name} wird noch geladen. Versuch es danach noch einmal.',
        'chat.fileTotalReceived': 'In diesem Anruf sind schon {max} MB angekommen, mehr nimmt die Seite nicht an.',
        'chat.fileTooLarge': '„{name}“ ist zu groß: Eine Datei hat höchstens {max} MB.',
        'chat.fileEmpty': '„{name}“ ist leer und wird nicht gesendet.',
        'chat.fileBusy': 'Eine Datei ist noch unterwegs. Warte, bis sie angekommen ist.',
        'chat.fileSizeKilobytes': '{size} KB',
        'chat.fileSizeMegabytes': '{size} MB',
        'account.menuLabel': 'Konto',
        'account.unnamedMenuName': 'Konto',
        'account.unnamedRowName': 'Du',
        'signIn.logOutButton': 'Abmelden',
        'tile.aiBadge': 'KI',
        'tile.lookMarkLabel': '{name} schaut hin',
        'tile.agentThinkingLabel': '{name}, KI, denkt nach',
        'tile.agentWaitingLabel': '{name}, KI, wartet auf Antworten',
        'tile.agentSpeakingLabel': '{name}, KI, spricht',
        'tile.agentPresentLabel': '{name}, KI, ist im Anruf',
        'tile.notHearingBusy': 'Sprachdienst ausgelastet',
        'tile.notHearingFailed': 'technische Störung',
        'tile.notHearingNoAccess': 'kein Zugang zum Sprachdienst',
        'game.masterName': 'Quizmaster',
        'game.startButton': 'Quiz starten',
        'game.startHint': '{name} fragt die Runde',
        'game.runningLabel': 'Quiz läuft',
        'game.endButton': 'Quiz beenden',
        'game.thinkingButton': '{name} denkt nach …',
        'game.thinkingLabel': '{name} denkt nach',
        'game.voiceLabel': '{name}-Stimme',
        'game.voiceOn': 'An',
        'game.voiceOff': 'Aus',
        'game.questionCardLabel': 'Quizfrage',
        'game.revealButton': 'Auflösen',
        'game.answerLabel': 'Deine Antwort',
        'game.sendButton': 'Senden',
        'game.questionProgress': 'Frage {round} von {rounds}',
        'game.scoreLine': 'Stand: {scores}',
        'game.finalScoreLine': 'Endstand: {scores}',
        'game.scoreEntry': '{name} {correct}',
        'game.answerCountStatus': '{answered} von {players} haben geantwortet',
        'game.answerSentCountStatus': 'Antwort gesendet · {answered} von {players} haben geantwortet',
        'game.busyRetryToast': {
            'one': '{name} ist gerade beschäftigt. Versuch es in {count} Sekunde noch einmal.',
            'other': '{name} ist gerade beschäftigt. Versuch es in {count} Sekunden noch einmal.',
        },
        'game.unavailableToast': '{name} ist gerade nicht erreichbar.',
        'game.noAccessToast': 'Dein Konto hat keinen KI-Zugang.',
        'game.signInAgainToast': 'Melde dich noch einmal an, um {name} zu nutzen.',
        'game.signInButton': 'Anmelden',
        'game.budgetSpentToast': 'Dein KI-Budget ist vorerst aufgebraucht.',
        'game.alreadyAnsweringToast': '{name} antwortet schon.',
        'game.quizRunningToast': 'Es läuft schon ein Quiz.',
        'game.notStarterToast': 'Nur wer das Quiz gestartet hat, kann auflösen.',
        'game.notStarterOrHostToast': 'Nur wer das Quiz gestartet hat oder der Host kann es beenden.',
        'game.answerClosedToast': 'Diese Frage ist schon abgeschlossen.',
        'game.answerTooLongToast': 'Deine Antwort ist zu lang. Kürz sie und schick sie noch einmal.',
        'game.endedToast': 'Quiz beendet.',
        'game.endedByLeaverToast': 'Quiz beendet: {leaver} ist gegangen.',
        'stage.menuTitle': '{title} zeigen',
        'stage.menuHint': 'Link eines Tisches einfügen',
        'stage.linkLabel': 'Link zu {title}',
        'stage.showButton': 'Zeigen',
        'stage.badLinkToast': 'Das ist kein Link zu {title}.',
        'stage.busyToast': 'Auf der Bühne steht schon {title}.',
        'stage.notRemovedToast': 'Nur wer den Tisch mitgebracht hat oder der Host kann ihn entfernen.',
        'stage.frameTitle': '{title}',
        'stage.removeButton': 'Tisch entfernen',
        'agent.badge': 'AI',
        'chat.closeGlyph': 'x',
    },
    'en': {
        'call.unexpectedError': 'Something went wrong. Please try again.',
        'call.pageTitle': 'HopIn - Video call',
        'call.brandName': 'HopIn',
        'call.leaveQuestion': 'Leave this call?',
        'call.leaveCancelButton': 'Cancel',
        'call.leaveConfirmButton': 'Leave',
        'call.lockedTag': 'Locked',
        'call.participantCountLabel': 'Participants',
        'call.ownTileName': 'You',
        'call.waitingTitle': 'Waiting for others',
        'call.waitingText': 'Invite people to join this call.',
        'call.waitingCopyLinkButton': 'Copy link',
        'call.waitingShareButton': 'Share',
        'call.controlBarLabel': 'Call controls',
        'call.muteButton': 'Mute',
        'call.cameraOffButton': 'Turn camera off',
        'call.shareScreenButton': 'Share screen',
        'call.inviteButton': 'Invite',
        'call.chatButton': 'Chat',
        'call.moreButton': 'More',
        'call.leaveButton': 'Leave',
        'call.statusNotConnected': 'Not connected',
        'call.statusJoining': 'Connected, joining …',
        'call.statusInCall': 'In call',
        'call.statusReconnecting': {
            'one': 'Reconnecting in {count} second …',
            'other': 'Reconnecting in {count} seconds …',
        },
        'call.statusConnectionLost': 'Connection lost',
        'call.statusDisconnected': 'Disconnected',
        'call.statusConnectionError': 'Connection error',
        'call.statusCameraMissing': 'No camera found ({errorName})',
        'call.statusScreenShareFailed': 'Screen sharing failed ({errorName})',
        'call.statusIceServersFailed': 'The connection servers could not be loaded ({status}).',
        'call.addOnLoadFailedToast': 'An add-on could not be loaded.',
        'end.accountButton': 'Account',
        'end.retryButton': 'Try again',
        'end.homeButton': 'Back to start',
        'end.rejoinButton': 'Rejoin',
        'end.callEndedTitle': 'The call has ended',
        'end.endedByHostNamedText': '{name} ended the call for everyone.',
        'end.endedByHostUnnamedText': 'The host ended the call for everyone.',
        'end.hostGoneNamedText': '{name} did not come back within {seconds} seconds, so the call ended for everyone.',
        'end.hostGoneUnnamedText': 'The host did not come back within {seconds} seconds, so the call ended for everyone.',
        'end.leftTitle': 'You left the call',
        'end.leftText': 'The others are still talking.',
        'end.expiredTitle': 'This link has expired',
        'end.expiredText': 'The call is over. Ask for a new link.',
        'end.lockedTitle': 'The call is locked',
        'end.lockedText': 'The host is not letting anyone new in right now. Try again in a moment.',
        'end.fullTitle': 'The call is full',
        'end.fullPill': '{capacity}/{capacity}',
        'end.fullText': 'A call has room for {capacity} people.',
        'end.tooManyCallsTitle': 'Too many open calls',
        'end.tooManyCallsText': 'Your account is already in {limit} calls. Leave one to join this one.',
        'home.accountButton': 'Account',
        'home.greetingUnnamed': 'Hello',
        'home.greetingNamed': 'Hello, {name}',
        'home.invitation': 'Start a call, then send the link to the people you want with you.',
        'home.startButton': 'Start a call',
        'prejoin.accountButton': 'Account',
        'prejoin.backButton': 'Back',
        'prejoin.muteButton': 'Mute',
        'prejoin.cameraOffButton': 'Turn camera off',
        'prejoin.unopenedHeading': 'HopIn',
        'prejoin.hostTitle': 'New call',
        'prejoin.hostHeading': 'Ready to start?',
        'prejoin.hostSubLine': 'You get a link to invite others with.',
        'prejoin.hostStartCameraAndMicrophone': 'Start with camera and microphone',
        'prejoin.hostStartCameraOnly': 'Start with camera only',
        'prejoin.hostStartMicrophoneOnly': 'Start with microphone only',
        'prejoin.hostStartWithoutDevices': 'Start without camera and microphone',
        'prejoin.guestTitle': 'Join call',
        'prejoin.guestHeading': 'Ready to join?',
        'prejoin.guestJoinCameraAndMicrophone': 'Join with camera and microphone',
        'prejoin.guestJoinCameraOnly': 'Join with camera only',
        'prejoin.guestJoinMicrophoneOnly': 'Join with microphone only',
        'prejoin.guestJoinWithoutDevices': 'Join without camera and microphone',
        'prejoin.mediaRefused': 'Neither camera nor microphone is available ({errorName}). Connect a device or allow access and try again.',
        'more.menuLabel': 'More',
        'more.lockSwitch': 'Lock call',
        'more.lockLineLocked': 'Nobody new can join',
        'more.lockLineUnlocked': 'New people can join',
        'more.lockedToast': 'Call locked',
        'more.unlockedToast': 'Call unlocked',
        'invite.menuLabel': 'Invite people',
        'invite.heading': 'Invite people',
        'invite.closeButton': 'Close',
        'invite.copyButton': 'Copy',
        'invite.membersNote': 'Only HopIn members can join.',
        'invite.copyLinkButton': 'Copy link',
        'invite.shareButton': 'Share',
        'invite.linkCopiedToast': 'Link copied',
        'invite.copyFailedToast': 'The link could not be copied',
        'invite.shareFailedToast': 'The link could not be shared',
        'chat.header': 'Chat',
        'chat.inputPlaceholder': 'Write a message …',
        'chat.inputLabel': 'Chat message',
        'chat.sendButton': 'Send',
        'chat.closeButton': 'Close chat',
        'chat.lineTooLong': 'Too long: a message holds at most {max} characters.',
        'chat.lineRefusedCharacter': 'This message holds characters that cannot be sent.',
        'chat.lineUndelivered': 'Not delivered to {names}',
        'chat.readersNote': 'AI reading along: {names}. Messages go through the server for it.',
        'chat.attachButton': 'Attach a file',
        'chat.fileLoadButton': 'Load',
        'chat.fileDownloadLink': 'Download',
        'chat.fileLoading': 'Loading …',
        'chat.fileIncomplete': 'Did not arrive completely',
        'chat.fileRefused': 'Refused: larger than {max} MB',
        'chat.fileBusyReceiving': 'Another file from {name} is still loading. Try again after it.',
        'chat.fileTotalReceived': 'This call has already brought {max} MB, and the page takes no more.',
        'chat.fileTooLarge': '“{name}” is too large: A file holds at most {max} MB.',
        'chat.fileEmpty': '“{name}” is empty and is not sent.',
        'chat.fileBusy': 'A file is still on its way. Wait until it has arrived.',
        'chat.fileSizeKilobytes': '{size} KB',
        'chat.fileSizeMegabytes': '{size} MB',
        'account.menuLabel': 'Account',
        'account.unnamedMenuName': 'Account',
        'account.unnamedRowName': 'You',
        'signIn.logOutButton': 'Sign out',
        'tile.aiBadge': 'AI',
        'tile.lookMarkLabel': '{name} is looking',
        'tile.agentThinkingLabel': '{name}, AI, is thinking',
        'tile.agentWaitingLabel': '{name}, AI, is waiting for answers',
        'tile.agentSpeakingLabel': '{name}, AI, is speaking',
        'tile.agentPresentLabel': '{name}, AI, is in the call',
        'tile.notHearingBusy': 'speech service busy',
        'tile.notHearingFailed': 'technical fault',
        'tile.notHearingNoAccess': 'no access to the speech service',
        'game.masterName': 'Quiz master',
        'game.startButton': 'Start quiz',
        'game.startHint': '{name} asks the group',
        'game.runningLabel': 'Quiz running',
        'game.endButton': 'End quiz',
        'game.thinkingButton': '{name} is thinking …',
        'game.thinkingLabel': '{name} is thinking',
        'game.voiceLabel': '{name} voice',
        'game.voiceOn': 'On',
        'game.voiceOff': 'Off',
        'game.questionCardLabel': 'Quiz question',
        'game.revealButton': 'Reveal',
        'game.answerLabel': 'Your answer',
        'game.sendButton': 'Send',
        'game.questionProgress': 'Question {round} of {rounds}',
        'game.scoreLine': 'Score: {scores}',
        'game.finalScoreLine': 'Final score: {scores}',
        'game.scoreEntry': '{name} {correct}',
        'game.answerCountStatus': '{answered} of {players} have answered',
        'game.answerSentCountStatus': 'Answer sent · {answered} of {players} have answered',
        'game.busyRetryToast': {
            'one': '{name} is busy right now. Try again in {count} second.',
            'other': '{name} is busy right now. Try again in {count} seconds.',
        },
        'game.unavailableToast': '{name} cannot be reached right now.',
        'game.noAccessToast': 'Your account has no AI access.',
        'game.signInAgainToast': 'Sign in again to use {name}.',
        'game.signInButton': 'Sign in',
        'game.budgetSpentToast': 'Your AI budget is used up for now.',
        'game.alreadyAnsweringToast': '{name} is already answering.',
        'game.quizRunningToast': 'A quiz is already running.',
        'game.notStarterToast': 'Only the person who started the quiz can reveal.',
        'game.notStarterOrHostToast': 'Only the person who started the quiz or the host can end it.',
        'game.answerClosedToast': 'This question is already closed.',
        'game.answerTooLongToast': 'Your answer is too long. Shorten it and send it again.',
        'game.endedToast': 'Quiz ended.',
        'game.endedByLeaverToast': 'Quiz ended: {leaver} left.',
        'stage.menuTitle': 'Show {title}',
        'stage.menuHint': "Paste a table's link",
        'stage.linkLabel': 'Link to {title}',
        'stage.showButton': 'Show',
        'stage.badLinkToast': 'That is not a link to {title}.',
        'stage.busyToast': '{title} is already on the stage.',
        'stage.notRemovedToast': 'Only the person who brought the table or the host can remove it.',
        'stage.frameTitle': '{title}',
        'stage.removeButton': 'Remove table',
        'agent.badge': 'AI',
        'chat.closeGlyph': 'x',
    },
}


def plural_category(language: Language, count: int) -> Category:
    n = abs(count)
    match language:
        case 'de':
            if (n == 1):
                return 'one'
            return 'other'
        case 'en':
            if (n == 1):
                return 'one'
            return 'other'


def _check_count(key: Key, name: str, count: object, /) -> int:
    if isinstance(count, bool) or not isinstance(count, int):
        raise TypeError(f'{key!r}: the gap {name!r} takes an integer, not {count!r}')
    return count


def _sentence(language: Language, key: Key, values: Mapping[str, str | int], /) -> str:
    if language not in WORDS:
        raise KeyError(f'unknown language {language!r}; the languages are {list(WORDS)}')
    if key not in WORDS[language]:
        family = key.rpartition('.')[0]
        is_family = any(name == family and not isinstance(entry, str) for name, entry in WORDS[language].items())
        hint = f'; a plural family is named by its family key {family!r}' if is_family else ''
        raise KeyError(f'unknown key {key!r}{hint}')
    words = WORDS[language][key]
    raw_count = values.get('count')
    count = None if raw_count is None else _check_count(key, 'count', raw_count)
    if isinstance(words, str):
        sentence, counted = words, False
    elif count is None:
        raise TypeError(f'{key!r} is a plural family: pass count')
    else:
        category = plural_category(language, count)
        sentence, counted = words.get(category, words['other']), True
    named = {name for _, name, _, _ in Formatter().parse(sentence) if name is not None}
    # A family's sentence may leave out the count.
    unknown = values.keys() - named - ({'count'} if counted else set())
    if missing := named - values.keys():
        raise TypeError(f'{key!r} in {language!r} is missing the gaps {sorted(missing)}')
    if unknown:
        raise TypeError(f'{key!r} in {language!r} has no gaps {sorted(unknown)}')
    return sentence.format(**values)


def text(language: Language, key: Key, /, *, count: int | None = None, **gaps: str) -> str:
    return _sentence(language, key, gaps if count is None else {**gaps, 'count': count})


_MARKED_KEYS: Final[frozenset[str]] = frozenset({
    'home.greetingNamed',
})


class Message(TypedDict):
    """The token of a text for a person: a catalog key and its values."""

    key: MessageKey
    values: dict[str, str | int]


def _check_values(key: Key, values: Mapping[str, str | int], /) -> None:
    for name, value in values.items():
        if not isinstance(cast('object', name), str):
            raise TypeError(f'{key!r}: the gap name {name!r} is no string')
        if name == 'count':
            _check_count(key, name, value)
        elif not isinstance(value, str):
            raise TypeError(f'{key!r}: the gap {name!r} takes a string, not {value!r}')


class _Values1(TypedDict):
    count: int


class _Values2(TypedDict):
    errorName: str


class _Values3(TypedDict):
    status: str


class _Values4(TypedDict):
    name: str


class _Values5(TypedDict):
    name: str
    seconds: str


class _Values6(TypedDict):
    seconds: str


class _Values7(TypedDict):
    capacity: str


class _Values8(TypedDict):
    limit: str


class _Values9(TypedDict):
    max: str


class _Values10(TypedDict):
    names: str


class _Values11(TypedDict):
    max: str
    name: str


class _Values12(TypedDict):
    size: str


class _Values13(TypedDict):
    round: str
    rounds: str


class _Values14(TypedDict):
    scores: str


class _Values15(TypedDict):
    correct: str
    name: str


class _Values16(TypedDict):
    answered: str
    players: str


class _Values17(TypedDict):
    count: int
    name: str


class _Values18(TypedDict):
    leaver: str


class _Values19(TypedDict):
    title: str


@overload
def message(
    key: Literal[
        'call.unexpectedError',
        'call.pageTitle',
        'call.brandName',
        'call.leaveQuestion',
        'call.leaveCancelButton',
        'call.leaveConfirmButton',
        'call.lockedTag',
        'call.participantCountLabel',
        'call.ownTileName',
        'call.waitingTitle',
        'call.waitingText',
        'call.waitingCopyLinkButton',
        'call.waitingShareButton',
        'call.controlBarLabel',
        'call.muteButton',
        'call.cameraOffButton',
        'call.shareScreenButton',
        'call.inviteButton',
        'call.chatButton',
        'call.moreButton',
        'call.leaveButton',
        'call.statusNotConnected',
        'call.statusJoining',
        'call.statusInCall',
        'call.statusConnectionLost',
        'call.statusDisconnected',
        'call.statusConnectionError',
        'call.addOnLoadFailedToast',
        'end.accountButton',
        'end.retryButton',
        'end.homeButton',
        'end.rejoinButton',
        'end.callEndedTitle',
        'end.endedByHostUnnamedText',
        'end.leftTitle',
        'end.leftText',
        'end.expiredTitle',
        'end.expiredText',
        'end.lockedTitle',
        'end.lockedText',
        'end.fullTitle',
        'end.tooManyCallsTitle',
        'home.accountButton',
        'home.greetingUnnamed',
        'home.invitation',
        'home.startButton',
        'prejoin.accountButton',
        'prejoin.backButton',
        'prejoin.muteButton',
        'prejoin.cameraOffButton',
        'prejoin.unopenedHeading',
        'prejoin.hostTitle',
        'prejoin.hostHeading',
        'prejoin.hostSubLine',
        'prejoin.hostStartCameraAndMicrophone',
        'prejoin.hostStartCameraOnly',
        'prejoin.hostStartMicrophoneOnly',
        'prejoin.hostStartWithoutDevices',
        'prejoin.guestTitle',
        'prejoin.guestHeading',
        'prejoin.guestJoinCameraAndMicrophone',
        'prejoin.guestJoinCameraOnly',
        'prejoin.guestJoinMicrophoneOnly',
        'prejoin.guestJoinWithoutDevices',
        'more.menuLabel',
        'more.lockSwitch',
        'more.lockLineLocked',
        'more.lockLineUnlocked',
        'more.lockedToast',
        'more.unlockedToast',
        'invite.menuLabel',
        'invite.heading',
        'invite.closeButton',
        'invite.copyButton',
        'invite.membersNote',
        'invite.copyLinkButton',
        'invite.shareButton',
        'invite.linkCopiedToast',
        'invite.copyFailedToast',
        'invite.shareFailedToast',
        'chat.header',
        'chat.inputPlaceholder',
        'chat.inputLabel',
        'chat.sendButton',
        'chat.closeButton',
        'chat.lineRefusedCharacter',
        'chat.attachButton',
        'chat.fileLoadButton',
        'chat.fileDownloadLink',
        'chat.fileLoading',
        'chat.fileIncomplete',
        'chat.fileBusy',
        'account.menuLabel',
        'account.unnamedMenuName',
        'account.unnamedRowName',
        'signIn.logOutButton',
        'tile.aiBadge',
        'tile.notHearingBusy',
        'tile.notHearingFailed',
        'tile.notHearingNoAccess',
        'game.masterName',
        'game.startButton',
        'game.runningLabel',
        'game.endButton',
        'game.voiceOn',
        'game.voiceOff',
        'game.questionCardLabel',
        'game.revealButton',
        'game.answerLabel',
        'game.sendButton',
        'game.noAccessToast',
        'game.signInButton',
        'game.budgetSpentToast',
        'game.quizRunningToast',
        'game.notStarterToast',
        'game.notStarterOrHostToast',
        'game.answerClosedToast',
        'game.answerTooLongToast',
        'game.endedToast',
        'stage.menuHint',
        'stage.showButton',
        'stage.notRemovedToast',
        'stage.removeButton',
        'agent.badge',
        'chat.closeGlyph',
    ],
    /,
) -> Message: ...
@overload
def message(
    key: Literal[
        'call.statusReconnecting',
    ],
    /,
    **values: Unpack[_Values1],
) -> Message: ...
@overload
def message(
    key: Literal[
        'call.statusCameraMissing',
        'call.statusScreenShareFailed',
        'prejoin.mediaRefused',
    ],
    /,
    **values: Unpack[_Values2],
) -> Message: ...
@overload
def message(
    key: Literal[
        'call.statusIceServersFailed',
    ],
    /,
    **values: Unpack[_Values3],
) -> Message: ...
@overload
def message(
    key: Literal[
        'end.endedByHostNamedText',
        'chat.fileBusyReceiving',
        'chat.fileEmpty',
        'tile.lookMarkLabel',
        'tile.agentThinkingLabel',
        'tile.agentWaitingLabel',
        'tile.agentSpeakingLabel',
        'tile.agentPresentLabel',
        'game.startHint',
        'game.thinkingButton',
        'game.thinkingLabel',
        'game.voiceLabel',
        'game.unavailableToast',
        'game.signInAgainToast',
        'game.alreadyAnsweringToast',
    ],
    /,
    **values: Unpack[_Values4],
) -> Message: ...
@overload
def message(
    key: Literal[
        'end.hostGoneNamedText',
    ],
    /,
    **values: Unpack[_Values5],
) -> Message: ...
@overload
def message(
    key: Literal[
        'end.hostGoneUnnamedText',
    ],
    /,
    **values: Unpack[_Values6],
) -> Message: ...
@overload
def message(
    key: Literal[
        'end.fullPill',
        'end.fullText',
    ],
    /,
    **values: Unpack[_Values7],
) -> Message: ...
@overload
def message(
    key: Literal[
        'end.tooManyCallsText',
    ],
    /,
    **values: Unpack[_Values8],
) -> Message: ...
@overload
def message(
    key: Literal[
        'chat.lineTooLong',
        'chat.fileRefused',
        'chat.fileTotalReceived',
    ],
    /,
    **values: Unpack[_Values9],
) -> Message: ...
@overload
def message(
    key: Literal[
        'chat.lineUndelivered',
        'chat.readersNote',
    ],
    /,
    **values: Unpack[_Values10],
) -> Message: ...
@overload
def message(
    key: Literal[
        'chat.fileTooLarge',
    ],
    /,
    **values: Unpack[_Values11],
) -> Message: ...
@overload
def message(
    key: Literal[
        'chat.fileSizeKilobytes',
        'chat.fileSizeMegabytes',
    ],
    /,
    **values: Unpack[_Values12],
) -> Message: ...
@overload
def message(
    key: Literal[
        'game.questionProgress',
    ],
    /,
    **values: Unpack[_Values13],
) -> Message: ...
@overload
def message(
    key: Literal[
        'game.scoreLine',
        'game.finalScoreLine',
    ],
    /,
    **values: Unpack[_Values14],
) -> Message: ...
@overload
def message(
    key: Literal[
        'game.scoreEntry',
    ],
    /,
    **values: Unpack[_Values15],
) -> Message: ...
@overload
def message(
    key: Literal[
        'game.answerCountStatus',
        'game.answerSentCountStatus',
    ],
    /,
    **values: Unpack[_Values16],
) -> Message: ...
@overload
def message(
    key: Literal[
        'game.busyRetryToast',
    ],
    /,
    **values: Unpack[_Values17],
) -> Message: ...
@overload
def message(
    key: Literal[
        'game.endedByLeaverToast',
    ],
    /,
    **values: Unpack[_Values18],
) -> Message: ...
@overload
def message(
    key: Literal[
        'stage.menuTitle',
        'stage.linkLabel',
        'stage.badLinkToast',
        'stage.busyToast',
        'stage.frameTitle',
    ],
    /,
    **values: Unpack[_Values19],
) -> Message: ...
def message(key: MessageKey, /, **values: str | int) -> Message:
    return message_of(key, values)


def _check_shape(key: object, values: object, /) -> None:
    if not isinstance(key, str) or not isinstance(values, Mapping):
        raise TypeError(f'a message is a key and its values, not {(key, values)!r}')


def message_of(key: MessageKey, values: Mapping[str, str | int], /) -> Message:
    _check_shape(key, values)
    if key in _MARKED_KEYS:
        raise TypeError(f'{key!r} has a marked part, which a message does not carry')
    _check_values(key, values)
    _sentence(SOURCE_LANGUAGE, key, values)
    return {'key': key, 'values': dict(values)}
