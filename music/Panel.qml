pragma ComponentBehavior: Bound
import QtQuick
import Quickshell.Services.Mpris
import qs.Commons as Commons
import qs.Ui as Ui
import "Model.js" as Model

// Expanded Corner Music panel (480 px surface / 448 px inner width; Section 4.2).
// Hosts persistent Now Playing, six-tab navigation (Queue, Artists, Albums List/Grid
// with lazy bounded artwork, Folders, Genres, Stored Playlists), debounced global
// search, inline confirmations, and a compact fixed-height bottom notification slot.
Item {
  id: root

  property bool destroying: false
  property var backend: null
  property bool viewActive: false
  property string externalFrontend: ""
  property real maxPanelHeight: 620
  property bool topEdge: false
  property color foreground: Commons.Color.foreground
  property color accent: Commons.Color.accent
  property string fontFamily: Commons.Style.font.family
  property var playersOverride: null
  property int searchDebounceMs: Model.SEARCH_DEBOUNCE_MS

  readonly property real preferredContentHeight: Math.max(384, Math.round(maxPanelHeight) - 76 - (topEdge ? 36 : 0))

  signal backToDashboardRequested()
  signal closeRequested()

  readonly property bool enabledMode: backend ? backend.enabled : false
  readonly property bool connected: backend ? backend.connected : false
  readonly property bool reconnecting: backend ? (backend.enabled && backend.watchDemand && !backend.connected && (backend.watching || backend.reconnectAttempt > 0)) : false
  readonly property var status: backend && backend.status ? backend.status : Model.emptyStatus()
  readonly property var capabilities: backend && backend.capabilities ? backend.capabilities : ({})
  readonly property string activeTab: backend ? backend.sessionActiveTab : "queue"
  readonly property bool isLibraryTab: Model.LIBRARY_TABS.indexOf(activeTab) >= 0
  readonly property bool isPlaylistsTab: activeTab === "playlists"
  readonly property var breadcrumbStack: backend && Array.isArray(backend.sessionBreadcrumbStack) ? backend.sessionBreadcrumbStack : []
  readonly property string activePlaylistName: backend ? backend.activePlaylistName : ""
  readonly property string activePlaylistDisplayName: backend ? backend.activePlaylistDisplayName : ""
  readonly property bool inPlaylistDetail: isPlaylistsTab && activePlaylistName !== ""
  readonly property string albumLayoutMode: backend ? backend.effectiveAlbumLayoutMode : "list"
  readonly property string searchQuery: backend ? backend.sessionSearchQuery : ""
  readonly property bool searchActive: searchQuery.trim() !== ""
  readonly property bool searchDebouncePending: searchActive && (searchDebounceTimer.running || (backend && !backend.searchResultsCurrent && !backend.searchLoading && backend.searchError === ""))
  readonly property var activeContainerSpec: (!searchActive && isLibraryTab) ? Model.containerSpecForBreadcrumb(activeTab, breadcrumbStack) : null
  readonly property string activeTabLabel: {
    for (let i = 0; i < tabSpecs.length; i++) {
      if (tabSpecs[i].id === activeTab) return tabSpecs[i].label
    }
    return "Queue"
  }
  readonly property bool hasValidExternalFrontend: {
    if (!externalFrontend) return false
    let spec = Model.classifyExternalFrontend(externalFrontend)
    return spec.valid && spec.kind !== "none"
  }

  readonly property var rawMprisPlayers: playersOverride !== null ? playersOverride : (Mpris.players ? Mpris.players.values : [])

  // Playback handoff state respecting M2 ambiguous-bridge safeguards.
  property var activeHandoff: null
  property var pendingPlaybackCallback: null
  property double handoffDeadline: 0
  property string handoffError: ""

  // Inline Clear Queue, Save Queue, and M6 Stored Playlist forms (never OS modal dialogs).
  property bool confirmClearOpen: false
  property bool saveQueueOpen: false
  property string saveQueueDraft: ""
  property string saveConflictName: ""
  property bool saveConflictCanReplace: false
  property string saveConflictMessage: ""

  property bool newPlaylistOpen: false
  property string newPlaylistDraft: ""

  property bool renamePlaylistOpen: false
  property string renameSourceName: ""
  property string renameSourceDisplay: ""
  property string renameDraft: ""

  property bool deletePlaylistConfirmOpen: false
  property string deleteTargetName: ""
  property string deleteTargetDisplay: ""

  property bool addToPlaylistOpen: false
  property string addToPlaylistLabel: ""
  property var addToPlaylistUris: null
  property var addToPlaylistContainerSpec: null
  property var addToPlaylistOrigin: null
  property string addToPlaylistNewDraft: ""

  readonly property var saveNameValidation: Model.validatePlaylistName(saveQueueDraft)
  readonly property var newPlaylistValidation: Model.validatePlaylistName(newPlaylistDraft)
  readonly property var renamePlaylistValidation: Model.validatePlaylistName(renameDraft)
  readonly property bool renameMatchesSource: renamePlaylistValidation.valid && renamePlaylistValidation.name === renameSourceName
  readonly property var addToPlaylistNewValidation: Model.validatePlaylistName(addToPlaylistNewDraft)
  readonly property bool canCreatePlaylist: connected
    && capabilities.rename !== false
    && capabilities.listplaylist !== false
    && capabilities.rm !== false
    && (capabilities.save !== false || (capabilities.playlistadd !== false && capabilities.playlistdelete !== false && capabilities.find !== false))
  readonly property string bannerText: {
    if (handoffError !== "") return handoffError
    if (backend && backend.frontendLaunchError !== "") return backend.frontendLaunchError
    if (backend && backend.queueNotice !== "") return backend.queueNotice
    return ""
  }
  readonly property bool bannerIsError: handoffError !== "" || (backend && backend.frontendLaunchError !== "") || (backend && backend.queueNoticeIsError)

  readonly property var tabSpecs: [
    { id: "queue", label: "Queue" },
    { id: "artists", label: "Artists" },
    { id: "albums", label: "Albums" },
    { id: "folders", label: "Folders" },
    { id: "genres", label: "Genres" },
    { id: "playlists", label: "Playlists" }
  ]

  function cancelHandoff() {
    handoffTimer.stop()
    activeHandoff = null
    pendingPlaybackCallback = null
    handoffDeadline = 0
  }

  function startWithHandoff(callbackFn) {
    if (destroying || typeof callbackFn !== "function") return false
    handoffError = ""
    cancelHandoff()
    let h = Model.beginMpdPlaybackHandoff(rawMprisPlayers)
    if (!h || !h.waiting || h.waiting.length === 0) {
      callbackFn()
      return true
    }
    activeHandoff = h
    pendingPlaybackCallback = callbackFn
    handoffDeadline = Date.now() + 1500
    advanceHandoff()
    if (activeHandoff) handoffTimer.start()
    return true
  }

  function advanceHandoff() {
    if (!activeHandoff) return
    let res = Model.mpdPlaybackHandoffStatus(rawMprisPlayers, activeHandoff, Date.now() >= handoffDeadline)
    if (res === "waiting") return
    let cb = pendingPlaybackCallback
    cancelHandoff()
    if (res === "ready" && typeof cb === "function") {
      cb()
    } else if (res === "timeout") {
      handoffError = "Could not pause other player"
      handoffMessageTimer.restart()
    }
  }

  function playNowWithHandoff(uris, expectedOverride, originContext) {
    if (!backend) return false
    if (originContext && !backend._validateActionOrigin(originContext)) return false
    let check = Model.validateUriBatch(uris)
    if (!check.valid) {
      return backend.playNow(uris, expectedOverride, originContext)
    }
    let capturedOrigin = originContext || {
      endpointId: backend.endpointId,
      generation: backend.connectionGeneration
    }
    return startWithHandoff(function() {
      if (root && !root.destroying && root.backend) {
        root.backend.playNow(uris, expectedOverride, capturedOrigin)
      }
    })
  }

  function playContainerNowWithHandoff(containerSpec, expectedOverride, originContext) {
    if (!backend) return false
    if (originContext && !backend._validateActionOrigin(originContext)) return false
    let cArgs = Model.buildContainerActionArgs(containerSpec)
    if (!cArgs) {
      return backend.playContainerNow(containerSpec, expectedOverride, originContext)
    }
    let capturedOrigin = originContext || {
      endpointId: backend.endpointId,
      generation: backend.connectionGeneration
    }
    return startWithHandoff(function() {
      if (root && !root.destroying && root.backend) {
        root.backend.playContainerNow(containerSpec, expectedOverride, capturedOrigin)
      }
    })
  }

  function _ensureActiveTabLoaded() {
    if (!backend || !connected || !viewActive || searchActive) return
    if (activeTab === "queue") {
      if (backend.queueItems.length === 0 && !backend.queueLoading) {
        backend.fetchQueue(backend.sessionPageStartFor("queue"))
      }
    } else if (isLibraryTab) {
      if (!backend.libraryResultsCurrent && !backend.libraryLoading) {
        backend.fetchLibraryView(backend.sessionPageStartFor(activeTab))
      }
    } else if (isPlaylistsTab) {
      if (inPlaylistDetail) {
        if (!backend.playlistDetailCurrent && !backend.playlistDetailLoading) {
          backend.fetchPlaylistTracks(activePlaylistName, backend.sessionPageStartFor("playlists"))
        }
      } else if (!backend.playlistListCurrent && !backend.playlistListLoading) {
        backend.fetchPlaylists()
      }
    }
  }

  function handleOpenLibraryItem(item) {
    if (!backend || !item || typeof item !== "object") return
    // Finding 2: Reject navigation against stale/superseded library items.
    if (!backend.libraryResultsCurrent) return
    if (item._contextKey && item._contextKey !== backend.libraryResultContextKey) return
    // Finding 3: Use exact operational identifiers (`value`, `artist`, `albumArtist`, `uri`),
    // reserving `displayName`/`name` strictly for display `label`.
    if (activeTab === "folders" && item.kind === "folder") {
      backend.navigateToFolder(item.uri || item.value)
      return
    }
    if (item.kind === "artist") {
      let exactArtist = String(item.value || item.artist || "")
      if (!exactArtist) return
      backend.navigateBreadcrumbPush({
        kind: "artist",
        value: exactArtist,
        label: String(item.displayName || item.name || exactArtist),
        artistMode: Model.normalizeArtistMode(item.artistMode)
      })
    } else if (item.kind === "album") {
      let exactAlbum = String(item.value || item.album || "")
      if (!exactAlbum) return
      let effMode = item.artistMode ? Model.normalizeArtistMode(item.artistMode) : Model.normalizeArtistMode(item._parentArtistMode)
      let exactArtist = effMode === "untagged" ? "" : String(item.albumArtist || item.artist || item._parentArtist || "")
      backend.navigateBreadcrumbPush({
        kind: "album",
        value: exactAlbum,
        label: String(item.displayName || item.name || exactAlbum),
        artist: exactArtist,
        artistMode: effMode
      })
    } else if (item.kind === "genre") {
      let exactGenre = String(item.value || item.genre || "")
      if (!exactGenre) return
      backend.navigateBreadcrumbPush({
        kind: "genre",
        value: exactGenre,
        label: String(item.displayName || item.name || exactGenre)
      })
    } else if (item.kind === "all_tracks") {
      backend.navigateBreadcrumbPush({
        kind: "all_tracks",
        value: "all",
        label: "All tracks"
      })
    }
  }

  function handleJumpFromSearch(item) {
    if (!backend || !item || typeof item !== "object") return
    // Finding 2: Reject jump against stale/superseded search results.
    if (!backend.searchResultsCurrent) return
    if (item._contextKey && item._contextKey !== backend.searchResultContextKey) return
    searchDebounceTimer.stop()
    if (item.kind === "artist") {
      let exactArtist = String(item.value || item.artist || "")
      if (!exactArtist) return
      backend.jumpToLibraryTarget("artists", [{
        kind: "artist",
        value: exactArtist,
        label: String(item.displayName || item.name || exactArtist),
        artistMode: Model.normalizeArtistMode(item.artistMode || "dec06")
      }])
      focusPanel()
    } else if (item.kind === "album") {
      let exactAlbum = String(item.value || item.album || "")
      if (!exactAlbum) return
      let exactArtist = String(item.albumArtist || item.artist || "")
      let effMode = item.artistMode
        ? Model.normalizeArtistMode(item.artistMode)
        : (exactArtist !== "" ? "dec06" : "untagged")
      backend.jumpToLibraryTarget("albums", [{
        kind: "album",
        value: exactAlbum,
        label: String(item.displayName || item.name || exactAlbum),
        artist: effMode === "untagged" ? "" : exactArtist,
        artistMode: effMode
      }])
      focusPanel()
    }
  }

  function _libraryRestoreContextKey() {
    if (searchActive) return "search"
    let bc = Array.isArray(breadcrumbStack) ? breadcrumbStack : []
    let parts = []
    for (let i = 0; i < bc.length; i++) {
      let e = bc[i]
      if (!e || typeof e !== "object") continue
      parts.push(String(e.kind || "") + ":" + String(e.value || "") + ":" + String(e.artistMode || ""))
    }
    return "tab:" + String(activeTab || "") + "|bc:" + parts.join("/")
  }

  function _restoreScrollForActiveTab() {
    if (!backend || !backend.rememberPosition || !backend.sessionScrollOffsets) {
      libraryView.cancelScrollRestore()
      return
    }
    if (searchActive) {
      let sy = backend.sessionScrollOffsets.search
      if (typeof sy === "number" && sy > 0) {
        libraryView.requestScrollRestore(sy, backend.sessionPageStartFor("search"), "search")
      } else {
        libraryView.cancelScrollRestore()
      }
      return
    }
    let y = backend.sessionScrollOffsets[activeTab]
    if (activeTab === "queue") {
      libraryView.cancelScrollRestore()
      if (typeof y === "number" && y > 0) queueView.requestScrollRestore(y, backend.sessionPageStartFor("queue"))
    } else if (isLibraryTab) {
      if (typeof y === "number" && y > 0) {
        libraryView.requestScrollRestore(y, backend.sessionPageStartFor(activeTab), _libraryRestoreContextKey())
      } else {
        libraryView.cancelScrollRestore()
      }
    } else if (isPlaylistsTab) {
      libraryView.cancelScrollRestore()
      if (typeof y === "number" && y > 0) playlistsView.requestScrollRestore(y, backend.sessionPageStartFor("playlists"))
    } else {
      libraryView.cancelScrollRestore()
    }
  }

  function closeInlineForms() {
    let wasPickerOpen = addToPlaylistOpen
    confirmClearOpen = false
    saveQueueOpen = false
    saveConflictName = ""
    saveConflictCanReplace = false
    saveConflictMessage = ""
    newPlaylistOpen = false
    newPlaylistDraft = ""
    renamePlaylistOpen = false
    renameSourceName = ""
    renameSourceDisplay = ""
    renameDraft = ""
    deletePlaylistConfirmOpen = false
    deleteTargetName = ""
    deleteTargetDisplay = ""
    addToPlaylistOpen = false
    addToPlaylistLabel = ""
    addToPlaylistUris = null
    addToPlaylistContainerSpec = null
    addToPlaylistOrigin = null
    addToPlaylistNewDraft = ""
    if (wasPickerOpen && backend) {
      backend.releasePlaylistListIfUnused()
    }
  }

  function openNewPlaylistForm() {
    if (!connected || !backend || !canCreatePlaylist) return
    closeInlineForms()
    newPlaylistOpen = true
    Qt.callLater(function() {
      if (root && !root.destroying && root.newPlaylistOpen && newPlaylistNameInput) {
        newPlaylistNameInput.forceActiveFocus()
      }
    })
  }

  function submitNewPlaylist() {
    if (!backend || !newPlaylistValidation.valid) return
    backend.createPlaylist(newPlaylistValidation.name)
  }

  function openRenamePlaylistForm(exactName, displayLabel) {
    if (!connected || !backend || capabilities.rename === false) return
    let valid = Model.validateExistingPlaylistName(String(exactName || ""))
    if (!valid) return
    closeInlineForms()
    renameSourceName = valid
    renameSourceDisplay = Model.sanitizeString(displayLabel || valid, 128) || valid
    renameDraft = valid
    renamePlaylistOpen = true
    Qt.callLater(function() {
      if (root && !root.destroying && root.renamePlaylistOpen && renamePlaylistNameInput) {
        renamePlaylistNameInput.forceActiveFocus()
        renamePlaylistNameInput.selectAll()
      }
    })
  }

  function submitRenamePlaylist() {
    if (!backend || !renameSourceName || !renamePlaylistValidation.valid || renameMatchesSource) return
    backend.renamePlaylist(renameSourceName, renamePlaylistValidation.name)
  }

  function openDeletePlaylistConfirm(exactName, displayLabel) {
    if (!connected || !backend || capabilities.rm === false) return
    let valid = Model.validateExistingPlaylistName(String(exactName || ""))
    if (!valid) return
    closeInlineForms()
    deleteTargetName = valid
    deleteTargetDisplay = Model.sanitizeString(displayLabel || valid, 128) || valid
    deletePlaylistConfirmOpen = true
  }

  function confirmDeletePlaylist() {
    let target = deleteTargetName
    deletePlaylistConfirmOpen = false
    deleteTargetName = ""
    deleteTargetDisplay = ""
    if (backend && target) backend.deletePlaylist(target)
  }

  function openAddToPlaylistPicker(uris, containerSpec, displayLabel, originContext) {
    if (!connected || !backend || capabilities.playlistadd === false) return
    if (originContext && !backend._validateActionOrigin(originContext)) return
    if (!containerSpec && (!Array.isArray(uris) || uris.length === 0)) return
    closeInlineForms()
    addToPlaylistUris = Array.isArray(uris) ? uris.slice() : null
    addToPlaylistContainerSpec = containerSpec ? Object.assign({}, containerSpec) : null
    addToPlaylistOrigin = originContext ? Object.assign({}, originContext) : null
    addToPlaylistLabel = Model.sanitizeString(displayLabel || "Selection", 96) || "Selection"
    addToPlaylistNewDraft = ""
    addToPlaylistOpen = true
    if (!backend.playlistListCurrent && !backend.playlistListLoading) {
      backend.fetchPlaylists()
    }
  }

  function submitAddToPlaylist(targetPlaylistName, createNew) {
    if (!backend || !addToPlaylistOpen) return false
    if (addToPlaylistOrigin && !backend._validateActionOrigin(addToPlaylistOrigin)) {
      closeInlineForms()
      return false
    }
    if (addToPlaylistContainerSpec) {
      return backend.addContainerToPlaylist(targetPlaylistName, addToPlaylistContainerSpec, createNew === true, addToPlaylistOrigin)
    }
    if (Array.isArray(addToPlaylistUris) && addToPlaylistUris.length > 0) {
      return backend.addTracksToPlaylist(targetPlaylistName, addToPlaylistUris, createNew === true, addToPlaylistOrigin)
    }
    return false
  }

  function openClearConfirm() {
    if (!connected || !backend || backend.queueTotalLength <= 0 || capabilities.clear === false) return
    closeInlineForms()
    confirmClearOpen = true
  }

  function confirmClearQueue() {
    confirmClearOpen = false
    if (backend) backend.clearQueue()
  }

  function openSaveQueue() {
    if (!connected || !backend || backend.queueTotalLength <= 0 || capabilities.save === false) return
    closeInlineForms()
    saveQueueOpen = true
    Qt.callLater(function() {
      if (root && !root.destroying && root.saveQueueOpen && saveNameInput) {
        saveNameInput.forceActiveFocus()
      }
    })
  }

  function submitSaveQueue(replaceExisting) {
    if (!backend) return
    let nameToSave = replaceExisting && saveConflictName !== "" ? saveConflictName : saveQueueDraft
    let check = Model.validatePlaylistName(nameToSave)
    if (!check.valid) return
    saveConflictName = ""
    saveConflictCanReplace = false
    saveConflictMessage = ""
    backend.saveQueueAsPlaylist(check.name, replaceExisting === true)
  }

  function dismissBanner() {
    handoffError = ""
    if (backend) {
      backend.frontendLaunchError = ""
      backend.clearQueueNotice()
    }
  }

  function focusPanel() {
    if (viewActive && !destroying) {
      panelKeys.forceActiveFocus()
    }
  }

  onSearchQueryChanged: {
    if (destroying || !backend) return
    if (addToPlaylistOpen) closeInlineForms()
    if (searchQuery.trim() === "") {
      searchDebounceTimer.stop()
      backend.clearSearchResults()
      if (connected && viewActive) {
        _restoreScrollForActiveTab()
        _ensureActiveTabLoaded()
      }
    } else if (connected && viewActive) {
      libraryView.cancelScrollRestore()
      searchDebounceTimer.restart()
    }
  }

  onActiveTabChanged: {
    if (!destroying) {
      closeInlineForms()
      if (viewActive && !searchActive) {
        _restoreScrollForActiveTab()
      }
    }
  }

  onBreadcrumbStackChanged: {
    if (!destroying && addToPlaylistOpen) {
      closeInlineForms()
    }
  }

  onConnectedChanged: {
    if (!destroying && !connected) {
      closeInlineForms()
    }
  }

  onViewActiveChanged: {
    if (viewActive) {
      closeInlineForms()
      handoffError = ""
      _restoreScrollForActiveTab()
      Qt.callLater(function() {
        if (root && !root.destroying && root.viewActive) panelKeys.forceActiveFocus()
      })
    } else {
      searchDebounceTimer.stop()
      cancelHandoff()
      closeInlineForms()
      handoffError = ""
      if (backend && typeof backend.cancelNavigationArtwork === "function") {
        backend.cancelNavigationArtwork()
      }
    }
  }

  Component.onCompleted: {
    if (viewActive) {
      _restoreScrollForActiveTab()
      Qt.callLater(function() {
        if (root && !root.destroying && root.viewActive) panelKeys.forceActiveFocus()
      })
    }
  }

  Component.onDestruction: {
    destroying = true
    searchDebounceTimer.stop()
    cancelHandoff()
    handoffMessageTimer.stop()
    noticeAutoClearTimer.stop()
    if (backend && typeof backend.cancelNavigationArtwork === "function") {
      backend.cancelNavigationArtwork()
    }
  }

  Timer {
    id: searchDebounceTimer
    interval: Math.max(10, root.searchDebounceMs)
    repeat: false
    onTriggered: {
      if (!root || root.destroying || !root.connected || !root.viewActive || !root.backend) return
      if (root.searchQuery.trim() !== "") {
        root.backend.fetchSearch(root.searchQuery, 0)
      } else {
        root.backend.clearSearchResults()
        root._ensureActiveTabLoaded()
      }
    }
  }

  Timer {
    id: handoffTimer
    interval: 75
    repeat: true
    onTriggered: root.advanceHandoff()
  }

  Timer {
    id: handoffMessageTimer
    interval: 4000
    onTriggered: root.handoffError = ""
  }

  Timer {
    id: noticeAutoClearTimer
    interval: 6000
    running: root.bannerText !== "" && !root.bannerIsError
    onTriggered: {
      if (root.backend && !root.backend.queueNoticeIsError) {
        root.backend.clearQueueNotice()
      }
    }
  }

  Connections {
    target: root.backend
    function onSaveQueueConflict(playlistName, canReplace, message) {
      if (!root || root.destroying) return
      root.saveQueueOpen = true
      root.saveConflictName = playlistName
      root.saveConflictCanReplace = canReplace
      root.saveConflictMessage = message
    }
    function onSaveQueueCompleted(ok, playlistName, replaced, errorText) {
      if (!root || root.destroying) return
      if (ok) {
        root.saveQueueOpen = false
        root.saveQueueDraft = ""
        root.saveConflictName = ""
        root.saveConflictCanReplace = false
        root.saveConflictMessage = ""
        root.focusPanel()
      }
    }
    function onPlaylistMutationCompleted(ok, actionName, playlistName, errorText) {
      if (!root || root.destroying) return
      if (ok) {
        if (actionName === "playlist_create" && root.newPlaylistOpen) {
          root.newPlaylistOpen = false
          root.newPlaylistDraft = ""
          root.focusPanel()
        } else if (actionName === "playlist_rename" && root.renamePlaylistOpen) {
          root.renamePlaylistOpen = false
          root.renameSourceName = ""
          root.renameSourceDisplay = ""
          root.renameDraft = ""
          root.focusPanel()
        } else if (actionName === "playlist_add" && root.addToPlaylistOpen) {
          root.closeInlineForms()
          root.focusPanel()
        } else if (actionName === "playlist_delete" && root.deletePlaylistConfirmOpen) {
          root.deletePlaylistConfirmOpen = false
          root.deleteTargetName = ""
          root.deleteTargetDisplay = ""
          root.focusPanel()
        }
      }
    }
    function onStoredPlaylistsChanged() {
      if (!root || root.destroying) return
      if (root.addToPlaylistOpen && root.backend && root.connected) {
        root.backend.fetchPlaylists()
      }
    }
  }

  FocusScope {
    id: panelKeys
    anchors.fill: parent
    focus: root.viewActive

    Keys.onEscapePressed: function(event) {
      if (root.confirmClearOpen || root.deletePlaylistConfirmOpen || root.newPlaylistOpen || root.renamePlaylistOpen || root.addToPlaylistOpen) {
        root.closeInlineForms()
        root.focusPanel()
        event.accepted = true
        return
      }
      if (root.saveConflictName !== "") {
        root.saveConflictName = ""
        root.saveConflictCanReplace = false
        root.saveConflictMessage = ""
        event.accepted = true
        return
      }
      if (root.saveQueueOpen) {
        root.saveQueueOpen = false
        root.focusPanel()
        event.accepted = true
        return
      }
      if (root.searchQuery !== "") {
        if (root.backend) root.backend.setSessionSearchQuery("")
        root.focusPanel()
        event.accepted = true
        return
      }
      if ((root.isLibraryTab || root.isPlaylistsTab) && root.breadcrumbStack.length > 0) {
        if (root.backend) root.backend.navigateBreadcrumbUp()
        event.accepted = true
        return
      }
      root.closeRequested()
      event.accepted = true
    }

    Keys.onPressed: function(event) {
      if (searchInput.activeFocus || saveNameInput.activeFocus || newPlaylistNameInput.activeFocus || renamePlaylistNameInput.activeFocus || addToPlaylistNewInput.activeFocus) return
      if (root.activeTab === "queue" && !root.searchActive) {
        queueView.handleKeyEvent(event)
      } else if (root.searchActive || root.isLibraryTab) {
        libraryView.handleKeyEvent(event)
      } else if (root.isPlaylistsTab && !root.searchActive) {
        playlistsView.handleKeyEvent(event)
      }
    }

    Column {
      id: layoutCol
      anchors.fill: parent
      spacing: 8

      // ----------------------------------------------------------- Header (32px)
      Item {
        id: headerRow
        width: parent.width
        height: 32

        Row {
          anchors.left: parent.left
          anchors.verticalCenter: parent.verticalCenter
          spacing: 8

          PanelActionButton {
            objectName: "musicBackBtn"
            width: 28
            height: 28
            label: "‹"
            iconSize: 16
            tooltipText: "Back to Dashboard"
            accessibleName: "Back to dashboard"
            onClicked: root.backToDashboardRequested()
          }

          Text {
            anchors.verticalCenter: parent.verticalCenter
            text: "Music"
            textFormat: Text.PlainText
            color: root.foreground
            font.family: root.fontFamily
            font.pixelSize: 15
            font.bold: true
          }

          Rectangle {
            id: statusBadge
            objectName: "musicStatusBadge"
            readonly property color statusColor: !root.enabledMode
              ? Qt.alpha(root.foreground, 0.35)
              : root.connected
                ? "#30d158"
                : root.reconnecting
                  ? "#ffb340"
                  : Commons.Color.urgent
            readonly property string statusLabel: !root.enabledMode
              ? "MPD Off"
              : root.connected
                ? "MPD"
                : root.reconnecting
                  ? "Reconnecting…"
                  : "Unavailable"
            readonly property string statusTooltip: !root.enabledMode
              ? "Native MPD integration is turned off"
              : root.connected
                ? ("Connected · " + (root.backend && root.backend.endpointLabel ? root.backend.endpointLabel : "Local MPD") + (root.backend && root.backend.protocolVersion ? (" (MPD " + root.backend.protocolVersion + ")") : ""))
                : root.reconnecting
                  ? "Reconnecting to local MPD…"
                  : (root.backend && root.backend.lastError ? root.backend.lastError : "Local MPD unavailable")
            readonly property real maxBadgeWidth: Math.max(52, headerRow.width - (extLaunchBtn.visible ? extLaunchBtn.width + 8 : 0) - 96)
            anchors.verticalCenter: parent.verticalCenter
            width: Math.min(maxBadgeWidth, badgeRow.implicitWidth + 14)
            height: 22
            radius: 11
            color: Qt.alpha(statusColor, !root.enabledMode ? 0.08 : (badgeMouse.containsMouse ? 0.18 : 0.12))
            border.width: 1
            border.color: Qt.alpha(statusColor, !root.enabledMode ? 0.18 : 0.38)
            Behavior on color { ColorAnimation { duration: Commons.Style.duration(120) } }

            Row {
              id: badgeRow
              anchors.centerIn: parent
              spacing: 5

              Rectangle {
                anchors.verticalCenter: parent.verticalCenter
                width: 6
                height: 6
                radius: 3
                color: statusBadge.statusColor
              }

              Text {
                id: statusBadgeText
                objectName: "musicStatusBadgeText"
                anchors.verticalCenter: parent.verticalCenter
                width: Math.min(implicitWidth, Math.max(24, statusBadge.maxBadgeWidth - 25))
                text: statusBadge.statusLabel
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: root.enabledMode ? root.foreground : Qt.alpha(root.foreground, 0.72)
                font.family: root.fontFamily
                font.pixelSize: 10
                font.bold: true
              }
            }

            MouseArea {
              id: badgeMouse
              anchors.fill: parent
              hoverEnabled: true
              acceptedButtons: Qt.NoButton
            }

            Ui.PanelToolTip {
              objectName: "musicStatusBadgeToolTip"
              visible: statusBadge.visible && badgeMouse.containsMouse && statusBadge.statusTooltip !== ""
              text: statusBadge.statusTooltip
              fontFamily: root.fontFamily
            }

            Accessible.role: Accessible.StaticText
            Accessible.name: statusBadge.statusTooltip
          }
        }

        // Conditional external frontend launch button (REQ-PNL-01, DEC-04)
        PanelActionButton {
          id: extLaunchBtn
          objectName: "musicExternalBtn"
          visible: root.hasValidExternalFrontend
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          height: 26
          width: Math.min(120, extBtnLabel.implicitWidth + 16)
          tooltipText: "Open " + root.externalFrontend
          accessibleName: "Open external MPD frontend " + root.externalFrontend
          onClicked: {
            if (root.backend) root.backend.launchExternalFrontend(root.externalFrontend)
          }

          Text {
            id: extBtnLabel
            anchors.centerIn: parent
            text: "Open Ext ↗"
            textFormat: Text.PlainText
            color: root.foreground
            font.family: root.fontFamily
            font.pixelSize: 11
            font.bold: true
          }
        }
      }

      // --------------------------------------------------- Persistent Now Playing
      NowPlaying {
        id: nowPlaying
        objectName: "musicNowPlaying"
        width: parent.width
        backend: root.backend
        foreground: root.foreground
        accent: root.accent
        fontFamily: root.fontFamily
        animDuration: Commons.Style.duration(120)
        artworkUrl: (root.viewActive && root.connected && root.backend) ? String(root.backend.currentSongArtworkUrl || "") : ""
        handoffPending: root.activeHandoff !== null
        onPlayPauseRequested: {
          if (root.activeHandoff !== null) {
            root.cancelHandoff()
            return
          }
          if (!root.backend || !root.connected) return
          if (root.status.state === "play") {
            root.backend.pause()
          } else {
            root.startWithHandoff(function() {
              if (root && !root.destroying && root.backend) root.backend.play()
            })
          }
        }
        onPreviousRequested: if (root.backend) root.backend.previous()
        onNextRequested: if (root.backend) root.backend.next()
        onSeekRequested: function(sec) { if (root.backend) root.backend.seek(sec) }
        onShuffleToggleRequested: if (root.backend) root.backend.toggleRandom()
        onRepeatToggleRequested: if (root.backend) root.backend.toggleRepeat()
      }

      // ----------------------------------------------------- Six-Tab Strip (30px)
      Flickable {
        id: tabStrip
        objectName: "musicTabStrip"
        width: parent.width
        height: 30
        contentWidth: tabRow.implicitWidth
        contentHeight: height
        flickableDirection: Flickable.HorizontalFlick
        boundsBehavior: Flickable.StopAtBounds
        clip: true

        Row {
          id: tabRow
          spacing: 5
          height: parent.height

          Repeater {
            model: root.tabSpecs
            delegate: Rectangle {
              id: tabPill
              required property var modelData
              readonly property bool selected: root.activeTab === modelData.id
              objectName: "musicTab_" + modelData.id
              width: Math.max(66, tabText.implicitWidth + 16)
              height: 28
              radius: 8
              color: selected
                ? Qt.alpha(root.accent, 0.28)
                : tabMouse.containsMouse
                  ? Qt.alpha(root.foreground, 0.14)
                  : Qt.alpha(root.foreground, 0.06)
              border.width: selected ? 1 : 0
              border.color: root.accent

              Text {
                id: tabText
                anchors.centerIn: parent
                text: tabPill.modelData.label
                textFormat: Text.PlainText
                color: tabPill.selected ? root.foreground : Qt.alpha(root.foreground, 0.78)
                font.family: root.fontFamily
                font.pixelSize: 11
                font.bold: tabPill.selected
              }

              MouseArea {
                id: tabMouse
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: {
                  if (root.backend) {
                    if (root.searchActive) root.backend.setSessionSearchQuery("")
                    if (root.activeTab === tabPill.modelData.id && root.breadcrumbStack.length > 0) {
                      root.backend.navigateBreadcrumbTo(0)
                    } else {
                      root.backend.setSessionTab(tabPill.modelData.id)
                    }
                  }
                  root.focusPanel()
                }
              }

              Accessible.role: Accessible.PageTab
              Accessible.name: tabPill.modelData.label
            }
          }
        }
      }

      // ---------------------------------------------- Global Search Shell (32px)
      Rectangle {
        id: searchBar
        objectName: "musicSearchBar"
        width: parent.width
        height: 32
        radius: 9
        color: Qt.alpha(root.foreground, searchInput.activeFocus ? 0.12 : 0.07)
        border.width: searchInput.activeFocus ? 1 : 0
        border.color: Qt.alpha(root.accent, 0.8)

        Text {
          id: searchIcon
          anchors.left: parent.left
          anchors.leftMargin: 10
          anchors.verticalCenter: parent.verticalCenter
          text: "󰍉"
          textFormat: Text.PlainText
          color: Qt.alpha(root.foreground, 0.55)
          font.family: root.fontFamily
          font.pixelSize: 13
        }

        TextInput {
          id: searchInput
          objectName: "musicSearchInput"
          anchors.left: searchIcon.right
          anchors.leftMargin: 7
          anchors.right: clearSearchBtn.visible ? clearSearchBtn.left : parent.right
          anchors.rightMargin: 8
          anchors.verticalCenter: parent.verticalCenter
          text: root.searchQuery
          maximumLength: Model.MAX_SEARCH_QUERY_LEN
          color: root.foreground
          selectionColor: Qt.alpha(root.accent, 0.4)
          selectedTextColor: root.foreground
          font.family: root.fontFamily
          font.pixelSize: 12
          clip: true
          onTextEdited: {
            if (root.backend) root.backend.setSessionSearchQuery(text)
          }
          onAccepted: {
            searchDebounceTimer.stop()
            if (root.backend && root.connected && text.trim() !== "") {
              root.backend.fetchSearch(text, 0)
            }
            root.focusPanel()
          }
        }

        Text {
          anchors.left: searchInput.left
          anchors.right: searchInput.right
          anchors.verticalCenter: parent.verticalCenter
          visible: searchInput.text === ""
          text: "Search library…"
          textFormat: Text.PlainText
          elide: Text.ElideRight
          color: Qt.alpha(root.foreground, 0.45)
          font.family: root.fontFamily
          font.pixelSize: 12
        }

        PanelActionButton {
          id: clearSearchBtn
          objectName: "musicSearchClearBtn"
          visible: root.searchQuery !== ""
          anchors.right: parent.right
          anchors.rightMargin: 5
          anchors.verticalCenter: parent.verticalCenter
          width: 22
          height: 22
          label: "×"
          iconSize: 13
          tooltipText: "Clear Search"
          accessibleName: "Clear search"
          onClicked: {
            if (root.backend) root.backend.setSessionSearchQuery("")
            root.focusPanel()
          }
        }
      }

      // --------------------------------------------- Context / Breadcrumb (28px)
      Item {
        id: contextBar
        objectName: "musicContextBar"
        width: parent.width
        height: 28

        // Non-library / Search context title
        Text {
          id: contextLabel
          objectName: "musicContextLabel"
          visible: root.searchActive || (!root.isLibraryTab && !root.isPlaylistsTab)
          anchors.left: parent.left
          anchors.right: contextActions.left
          anchors.rightMargin: 8
          anchors.verticalCenter: parent.verticalCenter
          text: {
            if (root.searchActive) {
              let qText = "Search · \"" + root.searchQuery.trim() + "\""
              if (root.backend && (root.backend.searchStart > 0 || root.backend.searchHasMore) && root.backend.searchTracks.length > 0) {
                return qText + " · " + (root.backend.searchStart + 1) + "–" + root.backend.searchEnd
              }
              return qText
            }
            if (root.activeTab === "queue") {
              if (root.backend && root.backend.queueTotalLength > root.backend.queuePageSize && root.backend.queueItems.length > 0) {
                return "Queue · " + (root.backend.queueStart + 1) + "–" + root.backend.queueEnd + " of " + root.backend.queueTotalLength
              }
              return "Queue"
            }
            return root.activeTabLabel
          }
          textFormat: Text.PlainText
          elide: Text.ElideRight
          color: Qt.alpha(root.foreground, 0.72)
          font.family: root.fontFamily
          font.pixelSize: 11
          font.bold: true
        }

        // Clickable Breadcrumb bar for Library tabs & Stored Playlists
        Row {
          id: breadcrumbContainer
          objectName: "musicBreadcrumbBar"
          visible: !root.searchActive && (root.isLibraryTab || root.isPlaylistsTab)
          anchors.left: parent.left
          anchors.right: contextActions.left
          anchors.rightMargin: 8
          anchors.verticalCenter: parent.verticalCenter
          spacing: 4

          PanelActionButton {
            id: breadcrumbBackBtn
            objectName: "breadcrumbBackBtn"
            visible: root.breadcrumbStack.length > 0
            anchors.verticalCenter: parent.verticalCenter
            width: 22
            height: 22
            label: "‹"
            iconSize: 14
            tooltipText: "Up One Level"
            accessibleName: "Navigate up one level"
            onClicked: if (root.backend) root.backend.navigateBreadcrumbUp()
          }

          Flickable {
            id: breadcrumbFlick
            anchors.verticalCenter: parent.verticalCenter
            width: Math.max(40, parent.width - (breadcrumbBackBtn.visible ? breadcrumbBackBtn.width + parent.spacing : 0))
            height: 24
            contentWidth: breadcrumbRow.implicitWidth
            contentHeight: height
            flickableDirection: Flickable.HorizontalFlick
            boundsBehavior: Flickable.StopAtBounds
            clip: true

            Row {
              id: breadcrumbRow
              objectName: "musicBreadcrumbRow"
              anchors.verticalCenter: parent.verticalCenter
              spacing: 4

              Text {
                objectName: "breadcrumbRoot"
                anchors.verticalCenter: parent.verticalCenter
                text: root.activeTabLabel
                textFormat: Text.PlainText
                color: root.breadcrumbStack.length > 0
                  ? (rootCrumbMouse.containsMouse ? root.foreground : root.accent)
                  : Qt.alpha(root.foreground, 0.78)
                font.family: root.fontFamily
                font.pixelSize: 11
                font.bold: true

                MouseArea {
                  id: rootCrumbMouse
                  anchors.fill: parent
                  enabled: root.breadcrumbStack.length > 0
                  hoverEnabled: true
                  cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                  onClicked: if (root.backend) root.backend.navigateBreadcrumbTo(0)
                }
              }

              Repeater {
                model: root.breadcrumbStack
                delegate: Row {
                  id: crumbSeg
                  required property var modelData
                  required property int index
                  readonly property bool isLast: index === root.breadcrumbStack.length - 1
                  anchors.verticalCenter: parent.verticalCenter
                  spacing: 4

                  Text {
                    anchors.verticalCenter: parent.verticalCenter
                    text: "›"
                    textFormat: Text.PlainText
                    color: Qt.alpha(root.foreground, 0.45)
                    font.family: root.fontFamily
                    font.pixelSize: 11
                  }

                  Text {
                    objectName: "breadcrumbSeg_" + crumbSeg.index
                    anchors.verticalCenter: parent.verticalCenter
                    text: crumbSeg.modelData.label || crumbSeg.modelData.value || ""
                    textFormat: Text.PlainText
                    color: crumbSeg.isLast
                      ? Qt.alpha(root.foreground, 0.88)
                      : (segMouse.containsMouse ? root.foreground : root.accent)
                    font.family: root.fontFamily
                    font.pixelSize: 11
                    font.bold: crumbSeg.isLast

                    MouseArea {
                      id: segMouse
                      anchors.fill: parent
                      enabled: !crumbSeg.isLast
                      hoverEnabled: true
                      cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                      onClicked: if (root.backend) root.backend.navigateBreadcrumbTo(crumbSeg.index + 1)
                    }
                  }
                }
              }
            }
          }
        }

        Row {
          id: contextActions
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          spacing: 5

          // Queue pagination controls (only when queue exceeds one bounded page)
          PanelActionButton {
            objectName: "queuePrevPageBtn"
            visible: !root.searchActive && root.activeTab === "queue" && root.connected && root.backend && root.backend.queueStart > 0
            width: 24
            height: 24
            label: "‹"
            iconSize: 14
            tooltipText: "Previous Page"
            accessibleName: "Previous queue page"
            onClicked: if (root.backend) root.backend.fetchQueuePrevPage()
          }

          PanelActionButton {
            objectName: "queueNextPageBtn"
            visible: !root.searchActive && root.activeTab === "queue" && root.connected && root.backend && root.backend.queueHasMore
            width: 24
            height: 24
            label: "›"
            iconSize: 14
            tooltipText: "Next Page"
            accessibleName: "Next queue page"
            onClicked: if (root.backend) root.backend.fetchQueueNextPage()
          }

          // Library & Search pagination controls (for windowed find/search queries)
          PanelActionButton {
            objectName: "libraryPrevPageBtn"
            visible: root.connected && root.backend && (
              (root.searchActive && root.backend.searchStart > 0) ||
              (!root.searchActive && root.isLibraryTab && root.backend.libraryStart > 0)
            )
            width: 24
            height: 24
            label: "‹"
            iconSize: 14
            tooltipText: "Previous Page"
            accessibleName: "Previous page"
            onClicked: {
              if (!root.backend) return
              if (root.searchActive) root.backend.fetchSearchPrevPage()
              else root.backend.fetchLibraryPrevPage()
            }
          }

          PanelActionButton {
            objectName: "libraryNextPageBtn"
            visible: root.connected && root.backend && (
              (root.searchActive && root.backend.searchHasMore) ||
              (!root.searchActive && root.isLibraryTab && root.backend.libraryHasMore)
            )
            width: 24
            height: 24
            label: "›"
            iconSize: 14
            tooltipText: "Next Page"
            accessibleName: "Next page"
            onClicked: {
              if (!root.backend) return
              if (root.searchActive) root.backend.fetchSearchNextPage()
              else root.backend.fetchLibraryNextPage()
            }
          }

          // Play All / Append All for currently browsed container (artist, album, genre, folder)
          PanelActionButton {
            objectName: "containerPlayAllBtn"
            visible: root.connected && root.activeContainerSpec !== null && root.capabilities.addid !== false && root.capabilities.playid !== false
            width: 48
            height: 24
            accentStyle: true
            tooltipText: "Play Now"
            accessibleName: "Play all tracks in current view"
            onClicked: {
              if (root.backend && root.activeContainerSpec) {
                root.playContainerNowWithHandoff(root.activeContainerSpec, undefined, {
                  kind: "breadcrumb",
                  endpointId: root.backend.endpointId,
                  generation: root.backend.connectionGeneration,
                  contextKey: root.backend.currentLibraryContextKey
                })
              }
            }

            Text {
              anchors.centerIn: parent
              text: "󰐊 All"
              textFormat: Text.PlainText
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: 10
              font.bold: true
            }
          }

          PanelActionButton {
            objectName: "containerAppendAllBtn"
            visible: root.connected && root.activeContainerSpec !== null && root.capabilities.addid !== false
            width: 44
            height: 24
            tooltipText: "Append to Queue"
            accessibleName: "Append all tracks in current view"
            onClicked: {
              if (root.backend && root.activeContainerSpec) {
                root.backend.appendContainerToQueue(root.activeContainerSpec, {
                  kind: "breadcrumb",
                  endpointId: root.backend.endpointId,
                  generation: root.backend.connectionGeneration,
                  contextKey: root.backend.currentLibraryContextKey
                })
              }
            }

            Text {
              anchors.centerIn: parent
              text: "+ All"
              textFormat: Text.PlainText
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: 10
              font.bold: true
            }
          }

          PanelActionButton {
            objectName: "containerAddToPlaylistBtn"
            visible: root.connected && root.activeContainerSpec !== null && root.capabilities.playlistadd !== false && root.capabilities.find !== false
            width: 40
            height: 24
            tooltipText: "Add to Playlist"
            accessibleName: "Add all tracks in current view to a playlist"
            onClicked: {
              if (root.backend && root.activeContainerSpec) {
                root.openAddToPlaylistPicker(
                  null,
                  root.activeContainerSpec,
                  root.activeContainerSpec.label || "Selection",
                  {
                    kind: "breadcrumb",
                    endpointId: root.backend.endpointId,
                    generation: root.backend.connectionGeneration,
                    contextKey: root.backend.currentLibraryContextKey
                  }
                )
              }
            }

            Text {
              anchors.centerIn: parent
              text: "󰐑 PL"
              textFormat: Text.PlainText
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: 10
              font.bold: true
            }
          }

          // Stored Playlist pagination & context actions (M6)
          PanelActionButton {
            objectName: "playlistPrevPageBtn"
            visible: !root.searchActive && root.inPlaylistDetail && root.connected && root.backend && root.backend.playlistDetailStart > 0
            width: 24
            height: 24
            label: "‹"
            iconSize: 14
            tooltipText: "Previous Page"
            accessibleName: "Previous playlist page"
            onClicked: if (root.backend) root.backend.fetchPlaylistPrevPage()
          }

          PanelActionButton {
            objectName: "playlistNextPageBtn"
            visible: !root.searchActive && root.inPlaylistDetail && root.connected && root.backend && root.backend.playlistDetailHasMore
            width: 24
            height: 24
            label: "›"
            iconSize: 14
            tooltipText: "Next Page"
            accessibleName: "Next playlist page"
            onClicked: if (root.backend) root.backend.fetchPlaylistNextPage()
          }

          PanelActionButton {
            objectName: "playlistPlayAllBtn"
            visible: !root.searchActive && root.inPlaylistDetail && root.connected && root.capabilities.addid !== false && root.capabilities.playid !== false && root.capabilities.listplaylist !== false
            width: 48
            height: 24
            accentStyle: true
            tooltipText: "Play Now"
            accessibleName: "Play stored playlist now"
            onClicked: {
              if (root.backend && root.activePlaylistName !== "") {
                root.playContainerNowWithHandoff(
                  { kind: "playlist", playlistName: root.activePlaylistName },
                  undefined,
                  {
                    kind: "playlist_breadcrumb",
                    endpointId: root.backend.endpointId,
                    generation: root.backend.connectionGeneration,
                    contextKey: root.backend.currentPlaylistDetailContextKey
                  }
                )
              }
            }

            Text {
              anchors.centerIn: parent
              text: "󰐊 All"
              textFormat: Text.PlainText
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: 10
              font.bold: true
            }
          }

          PanelActionButton {
            objectName: "playlistAppendAllBtn"
            visible: !root.searchActive && root.inPlaylistDetail && root.connected && root.capabilities.addid !== false && root.capabilities.listplaylist !== false
            width: 44
            height: 24
            tooltipText: "Append to Queue"
            accessibleName: "Append stored playlist to queue"
            onClicked: {
              if (root.backend && root.activePlaylistName !== "") {
                root.backend.appendPlaylistToQueue(
                  root.activePlaylistName,
                  {
                    kind: "playlist_breadcrumb",
                    endpointId: root.backend.endpointId,
                    generation: root.backend.connectionGeneration,
                    contextKey: root.backend.currentPlaylistDetailContextKey
                  }
                )
              }
            }

            Text {
              anchors.centerIn: parent
              text: "+ All"
              textFormat: Text.PlainText
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: 10
              font.bold: true
            }
          }

          PanelActionButton {
            objectName: "playlistsNewBtn"
            visible: !root.searchActive && root.isPlaylistsTab && !root.inPlaylistDetail && root.canCreatePlaylist
            width: 58
            height: 24
            accentStyle: true
            tooltipText: "New Playlist"
            accessibleName: "Create new stored playlist"
            onClicked: root.openNewPlaylistForm()

            Text {
              anchors.centerIn: parent
              text: "+ New"
              textFormat: Text.PlainText
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: 10
              font.bold: true
            }
          }

          // Albums List/Grid segmented icon toggle honoring music.albumView & music.rememberPosition
          Rectangle {
            id: albumLayoutToggle
            objectName: "musicAlbumLayoutToggle"
            visible: !root.searchActive && root.activeTab === "albums" && root.breadcrumbStack.length === 0
            width: 54
            height: 24
            radius: 7
            color: Qt.alpha(root.foreground, 0.06)
            border.width: 1
            border.color: Qt.alpha(root.foreground, 0.1)

            Row {
              anchors.centerIn: parent
              spacing: 2

              Rectangle {
                id: albumListBtn
                objectName: "musicAlbumListBtn"
                readonly property bool selected: root.albumLayoutMode !== "grid"
                width: 24
                height: 20
                radius: 5
                color: selected
                  ? Qt.alpha(root.accent, albumListMouse.pressed ? 0.44 : 0.3)
                  : albumListMouse.pressed
                    ? Qt.alpha(root.foreground, 0.2)
                    : albumListMouse.containsMouse
                      ? Qt.alpha(root.foreground, 0.12)
                      : "transparent"
                border.width: selected ? 1 : 0
                border.color: root.accent
                Behavior on color { ColorAnimation { duration: Commons.Style.duration(120) } }

                Text {
                  anchors.centerIn: parent
                  text: "󰕲"
                  textFormat: Text.PlainText
                  color: albumListBtn.selected ? root.foreground : Qt.alpha(root.foreground, 0.62)
                  font.family: root.fontFamily
                  font.pixelSize: 13
                }

                MouseArea {
                  id: albumListMouse
                  objectName: "musicAlbumListMouse"
                  anchors.fill: parent
                  hoverEnabled: true
                  cursorShape: Qt.PointingHandCursor
                  onClicked: if (root.backend) root.backend.setSessionAlbumLayout("list")
                }

                Ui.PanelToolTip {
                  objectName: "actionToolTip"
                  visible: albumLayoutToggle.visible && albumListMouse.containsMouse
                  text: "List View"
                  fontFamily: root.fontFamily
                }

                Accessible.role: Accessible.Button
                Accessible.name: "Albums list view"
                Accessible.checked: albumListBtn.selected
              }

              Rectangle {
                id: albumGridBtn
                objectName: "musicAlbumGridBtn"
                readonly property bool selected: root.albumLayoutMode === "grid"
                width: 24
                height: 20
                radius: 5
                color: selected
                  ? Qt.alpha(root.accent, albumGridMouse.pressed ? 0.44 : 0.3)
                  : albumGridMouse.pressed
                    ? Qt.alpha(root.foreground, 0.2)
                    : albumGridMouse.containsMouse
                      ? Qt.alpha(root.foreground, 0.12)
                      : "transparent"
                border.width: selected ? 1 : 0
                border.color: root.accent
                Behavior on color { ColorAnimation { duration: Commons.Style.duration(120) } }

                Text {
                  anchors.centerIn: parent
                  text: "󰕰"
                  textFormat: Text.PlainText
                  color: albumGridBtn.selected ? root.foreground : Qt.alpha(root.foreground, 0.62)
                  font.family: root.fontFamily
                  font.pixelSize: 13
                }

                MouseArea {
                  id: albumGridMouse
                  objectName: "musicAlbumGridMouse"
                  anchors.fill: parent
                  hoverEnabled: true
                  cursorShape: Qt.PointingHandCursor
                  onClicked: if (root.backend) root.backend.setSessionAlbumLayout("grid")
                }

                Ui.PanelToolTip {
                  objectName: "actionToolTip"
                  visible: albumLayoutToggle.visible && albumGridMouse.containsMouse
                  text: "Grid View"
                  fontFamily: root.fontFamily
                }

                Accessible.role: Accessible.Button
                Accessible.name: "Albums grid view"
                Accessible.checked: albumGridBtn.selected
              }
            }
          }
        }
      }

      // ----------------------------------------------- Main Content (flex height)
      Item {
        id: contentArea
        objectName: "musicContentArea"
        width: parent.width
        height: Math.max(
          96,
          layoutCol.height
            - headerRow.height
            - nowPlaying.height
            - tabStrip.height
            - searchBar.height
            - contextBar.height
            - (clearConfirmBar.visible ? clearConfirmBar.height + layoutCol.spacing : 0)
            - (saveQueueBar.visible ? saveQueueBar.height + layoutCol.spacing : 0)
            - (newPlaylistBar.visible ? newPlaylistBar.height + layoutCol.spacing : 0)
            - (renamePlaylistBar.visible ? renamePlaylistBar.height + layoutCol.spacing : 0)
            - (deletePlaylistConfirmBar.visible ? deletePlaylistConfirmBar.height + layoutCol.spacing : 0)
            - (addToPlaylistBar.visible ? addToPlaylistBar.height + layoutCol.spacing : 0)
            - bottomArea.height
            - layoutCol.spacing * 6
        )

        // Disconnected / reconnecting / disabled state
        Column {
          objectName: "musicDisconnectedState"
          anchors.centerIn: parent
          width: Math.min(parent.width - 28, 340)
          spacing: 8
          visible: !root.connected

          Text {
            anchors.horizontalCenter: parent.horizontalCenter
            text: root.reconnecting ? "󰑐" : "󰝛"
            textFormat: Text.PlainText
            font.family: root.fontFamily
            font.pixelSize: 28
            color: Qt.alpha(root.foreground, 0.4)
          }

          Text {
            width: parent.width
            horizontalAlignment: Text.AlignHCenter
            text: !root.enabledMode
              ? "Native MPD integration is turned off"
              : root.reconnecting
                ? "Connecting to local MPD…"
                : "Could not connect to local MPD"
            textFormat: Text.PlainText
            color: root.foreground
            font.family: root.fontFamily
            font.pixelSize: 13
            font.bold: true
          }

          Text {
            width: parent.width
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.WordWrap
            text: !root.enabledMode
              ? "Turn on Native MPD integration in Corner Settings → Music to browse and control MPD."
              : (root.backend && root.backend.lastError ? root.backend.lastError : "Ensure MPD is running on a local Unix socket or loopback TCP port.")
            textFormat: Text.PlainText
            color: Qt.alpha(root.foreground, 0.65)
            font.family: root.fontFamily
            font.pixelSize: 11
          }

          PanelActionButton {
            objectName: "musicRetryConnectBtn"
            visible: root.enabledMode && !root.reconnecting
            anchors.horizontalCenter: parent.horizontalCenter
            width: 88
            height: 28
            accentStyle: true
            accessibleName: "Retry MPD connection"
            onClicked: if (root.backend) root.backend.retryConnect()

            Text {
              anchors.centerIn: parent
              text: "Retry"
              textFormat: Text.PlainText
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: 11
              font.bold: true
            }
          }
        }

        // Virtualized Library & Global Search view (M5)
        LibraryView {
          id: libraryView
          objectName: "musicLibraryView"
          anchors.fill: parent
          backend: root.backend
          visible: root.connected && (root.searchActive || root.isLibraryTab)
          connected: root.connected
          searchActive: root.searchActive
          activeTab: root.activeTab
          viewKind: root.backend ? root.backend.libraryViewKind : ""
          albumLayoutMode: root.albumLayoutMode
          breadcrumbStack: root.breadcrumbStack
          items: root.backend ? root.backend.libraryItems : []
          loading: root.backend ? root.backend.libraryLoading : false
          errorText: root.backend ? root.backend.libraryError : ""
          warningText: root.backend ? root.backend.libraryWarning : ""
          searchQuery: root.searchQuery
          searchExecutedQuery: root.backend ? root.backend.searchExecutedQuery : ""
          searchTracks: root.backend ? root.backend.searchTracks : []
          searchArtists: root.backend ? root.backend.searchArtists : []
          searchAlbums: root.backend ? root.backend.searchAlbums : []
          searchLoading: root.backend ? root.backend.searchLoading : false
          searchError: root.backend ? root.backend.searchError : ""
          searchWarning: root.backend ? root.backend.searchWarning : ""
          searchDebouncePending: root.searchDebouncePending
          resultsCurrent: root.backend ? (root.searchActive ? root.backend.searchResultsCurrent : root.backend.libraryResultsCurrent) : false
          resultContextKey: root.backend ? (root.searchActive ? root.backend.searchResultContextKey : root.backend.libraryResultContextKey) : ""
          resultContext: root.backend ? (root.searchActive ? root.backend.searchResultContext : root.backend.libraryResultContext) : null
          pageStart: root.backend ? (root.searchActive ? root.backend.searchStart : root.backend.libraryStart) : 0
          canPlayNow: root.capabilities.addid !== false && root.capabilities.playid !== false
          canQueue: root.capabilities.addid !== false
          canAddToPlaylist: root.capabilities.playlistadd !== false
          foreground: root.foreground
          accent: root.accent
          urgent: Commons.Color.urgent
          fontFamily: root.fontFamily
          animDuration: Commons.Style.duration(120)
          onOpenItemRequested: function(item) { root.handleOpenLibraryItem(item) }
          onJumpToItemRequested: function(item) { root.handleJumpFromSearch(item) }
          onPlayTrackNowRequested: function(uri, origin) { root.playNowWithHandoff([uri], undefined, origin) }
          onPlayTrackNextRequested: function(uri, origin) { if (root.backend) root.backend.playNext([uri], undefined, origin) }
          onAppendTrackRequested: function(uri, origin) { if (root.backend) root.backend.appendToQueue([uri], origin) }
          onPlayContainerNowRequested: function(spec, origin) { root.playContainerNowWithHandoff(spec, undefined, origin) }
          onPlayContainerNextRequested: function(spec, origin) { if (root.backend) root.backend.playContainerNext(spec, undefined, origin) }
          onAppendContainerRequested: function(spec, origin) { if (root.backend) root.backend.appendContainerToQueue(spec, origin) }
          onAddTrackToPlaylistRequested: function(uri, label, origin) { root.openAddToPlaylistPicker([uri], null, label, origin) }
          onAddContainerToPlaylistRequested: function(spec, label, origin) { root.openAddToPlaylistPicker(null, spec, label, origin) }
          onNavigateUpRequested: { if (root.backend) root.backend.navigateBreadcrumbUp() }
          onScrollPositionChanged: function(offsetY) {
            if (!root.backend) return
            if (root.searchActive) root.backend.setSessionScrollOffset("search", offsetY)
            else if (root.isLibraryTab) root.backend.setSessionScrollOffset(root.activeTab, offsetY)
          }
        }

        // Fully functional virtualized Queue view (M4)
        QueueView {
          id: queueView
          objectName: "musicQueueView"
          anchors.fill: parent
          visible: root.connected && !root.searchActive && root.activeTab === "queue"
          items: root.backend ? root.backend.queueItems : []
          totalLength: root.backend ? root.backend.queueTotalLength : 0
          pageStart: root.backend ? root.backend.queueStart : 0
          pageEnd: root.backend ? root.backend.queueEnd : 0
          hasMore: root.backend ? root.backend.queueHasMore : false
          playlistVersion: root.backend ? root.backend.queuePlaylistVersion : -1
          currentSongId: root.backend && root.backend.currentSong ? root.backend.currentSong.id : -1
          playbackState: root.status.state
          randomActive: root.status.random
          loading: root.backend ? root.backend.queueLoading : false
          connected: root.connected
          canPlayId: root.capabilities.playid !== false
          canDeleteId: root.capabilities.deleteid !== false
          canMoveId: root.capabilities.moveid !== false
          foreground: root.foreground
          accent: root.accent
          urgent: Commons.Color.urgent
          fontFamily: root.fontFamily
          animDuration: Commons.Style.duration(120)
          onPlayItemRequested: function(songId) {
            root.startWithHandoff(function() {
              if (root && !root.destroying && root.backend) root.backend.playQueueItem(songId)
            })
          }
          onRemoveItemRequested: function(songId) {
            if (root.backend) root.backend.removeQueueItem(songId)
          }
          onReorderItemRequested: function(songId, targetPos, expectedPlaylistVersion) {
            if (root.backend) root.backend.reorderQueueItem(songId, targetPos, expectedPlaylistVersion)
          }
          onScrollPositionChanged: function(offsetY) {
            if (root.backend) root.backend.setSessionScrollOffset("queue", offsetY)
          }
        }

        // Virtualized Stored Playlists browser & detail view (M6)
        PlaylistsView {
          id: playlistsView
          objectName: "musicPlaylistsView"
          anchors.fill: parent
          visible: root.connected && !root.searchActive && root.isPlaylistsTab
          connected: root.connected
          activePlaylistName: root.activePlaylistName
          activePlaylistDisplayName: root.activePlaylistDisplayName
          playlistItems: root.backend ? root.backend.playlistItems : []
          listLoading: root.backend ? root.backend.playlistListLoading : false
          listCurrent: root.backend ? root.backend.playlistListCurrent : false
          listContextKey: root.backend ? root.backend.playlistListContextKey : ""
          listError: root.backend ? root.backend.playlistListError : ""
          listWarning: root.backend ? root.backend.playlistListWarning : ""
          trackItems: root.backend ? root.backend.playlistTracks : []
          pageStart: root.backend ? root.backend.playlistDetailStart : 0
          totalLength: root.backend ? root.backend.playlistDetailTotalLength : -1
          detailLoading: root.backend ? root.backend.playlistDetailLoading : false
          detailCurrent: root.backend ? root.backend.playlistDetailCurrent : false
          detailContextKey: root.backend ? root.backend.playlistDetailContextKey : ""
          detailContext: root.backend ? root.backend.playlistDetailContext : null
          detailFingerprint: root.backend ? root.backend.playlistDetailFingerprint : ""
          detailVerifiable: root.backend ? root.backend.playlistDetailVerifiable : false
          detailEditDisabledReason: root.backend ? root.backend.playlistDetailEditDisabledReason : ""
          detailError: root.backend ? root.backend.playlistDetailError : ""
          detailWarning: root.backend ? root.backend.playlistDetailWarning : ""
          canPlayNow: root.capabilities.addid !== false && root.capabilities.playid !== false && root.capabilities.listplaylist !== false
          canQueue: root.capabilities.addid !== false && root.capabilities.listplaylist !== false
          canCreate: root.canCreatePlaylist
          canRename: root.capabilities.rename !== false
          canDelete: root.capabilities.rm !== false
          canDeleteEntry: root.capabilities.playlistdelete !== false && root.capabilities.listplaylist !== false
          canMoveEntry: root.capabilities.playlistmove !== false && root.capabilities.listplaylist !== false
          foreground: root.foreground
          accent: root.accent
          urgent: Commons.Color.urgent
          fontFamily: root.fontFamily
          animDuration: Commons.Style.duration(120)
          onOpenPlaylistRequested: function(exactName, displayName) {
            if (root.backend) root.backend.openPlaylist(exactName, displayName)
          }
          onNewPlaylistRequested: root.openNewPlaylistForm()
          onRenamePlaylistRequested: function(exactName, displayName) { root.openRenamePlaylistForm(exactName, displayName) }
          onDeletePlaylistRequested: function(exactName, displayName) { root.openDeletePlaylistConfirm(exactName, displayName) }
          onPlayPlaylistNowRequested: function(exactName, origin) {
            root.playContainerNowWithHandoff({ kind: "playlist", playlistName: exactName }, undefined, origin)
          }
          onPlayPlaylistNextRequested: function(exactName, origin) {
            if (root.backend) root.backend.playPlaylistNext(exactName, undefined, origin)
          }
          onAppendPlaylistRequested: function(exactName, origin) {
            if (root.backend) root.backend.appendPlaylistToQueue(exactName, origin)
          }
          onPlayTrackNowRequested: function(uri, origin) { root.playNowWithHandoff([uri], undefined, origin) }
          onPlayTrackNextRequested: function(uri, origin) { if (root.backend) root.backend.playNext([uri], undefined, origin) }
          onAppendTrackRequested: function(uri, origin) { if (root.backend) root.backend.appendToQueue([uri], origin) }
          onRemoveEntryRequested: function(exactName, pos, fp, origin) {
            if (root.backend) root.backend.removePlaylistEntry(exactName, pos, fp, origin)
          }
          onMoveEntryRequested: function(exactName, fromPos, toPos, fp, origin) {
            if (root.backend) root.backend.movePlaylistEntry(exactName, fromPos, toPos, fp, origin)
          }
          onNavigateUpRequested: { if (root.backend) root.backend.navigateBreadcrumbUp() }
          onScrollPositionChanged: function(offsetY) {
            if (root.backend && root.isPlaylistsTab) root.backend.setSessionScrollOffset("playlists", offsetY)
          }
        }
      }

      // ----------------------------------- Inline Clear Queue Confirmation Bar
      Rectangle {
        id: clearConfirmBar
        objectName: "clearQueueConfirmBar"
        visible: root.confirmClearOpen
        width: parent.width
        height: visible ? 36 : 0
        radius: 9
        color: Qt.alpha(Commons.Color.urgent, 0.14)
        border.width: 1
        border.color: Qt.alpha(Commons.Color.urgent, 0.5)

        Text {
          anchors.left: parent.left
          anchors.leftMargin: 10
          anchors.right: clearConfirmBtns.left
          anchors.rightMargin: 8
          anchors.verticalCenter: parent.verticalCenter
          text: "Clear all " + (root.backend ? root.backend.queueTotalLength : 0) + " queued tracks?"
          textFormat: Text.PlainText
          elide: Text.ElideRight
          color: root.foreground
          font.family: root.fontFamily
          font.pixelSize: 11
          font.bold: true
        }

        Row {
          id: clearConfirmBtns
          anchors.right: parent.right
          anchors.rightMargin: 6
          anchors.verticalCenter: parent.verticalCenter
          spacing: 6

          PanelActionButton {
            objectName: "clearQueueCancelBtn"
            width: 58
            height: 24
            accessibleName: "Cancel clear queue"
            onClicked: root.confirmClearOpen = false
            Text { anchors.centerIn: parent; text: "Cancel"; textFormat: Text.PlainText; color: root.foreground; font.family: root.fontFamily; font.pixelSize: 11 }
          }

          PanelActionButton {
            objectName: "clearQueueConfirmBtn"
            width: 56
            height: 24
            dangerStyle: true
            accessibleName: "Confirm clear queue"
            onClicked: root.confirmClearQueue()
            Text { anchors.centerIn: parent; text: "Clear"; textFormat: Text.PlainText; color: root.foreground; font.family: root.fontFamily; font.pixelSize: 11; font.bold: true }
          }
        }
      }

      // ---------------------------------- Inline Save Queue as Playlist Bar
      Rectangle {
        id: saveQueueBar
        objectName: "saveQueueBar"
        visible: root.saveQueueOpen
        width: parent.width
        height: visible ? saveQueueCol.implicitHeight + 14 : 0
        radius: 9
        color: Qt.alpha(root.foreground, 0.08)
        border.width: 1
        border.color: Qt.alpha(root.accent, 0.45)

        Column {
          id: saveQueueCol
          anchors.left: parent.left
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          anchors.margins: 8
          spacing: 6

          // Name input row (shown when not in overwrite-confirmation state)
          Item {
            visible: root.saveConflictName === "" || !root.saveConflictCanReplace
            width: parent.width
            height: 26

            Rectangle {
              anchors.left: parent.left
              anchors.right: saveInputBtns.left
              anchors.rightMargin: 6
              height: 26
              radius: 6
              color: Qt.alpha(root.foreground, 0.09)
              border.width: saveNameInput.activeFocus ? 1 : 0
              border.color: root.accent

              TextInput {
                id: saveNameInput
                objectName: "saveQueueNameInput"
                anchors.fill: parent
                anchors.leftMargin: 8
                anchors.rightMargin: 8
                verticalAlignment: Text.AlignVCenter
                text: root.saveQueueDraft
                maximumLength: Model.MAX_PLAYLIST_NAME_LEN
                color: root.foreground
                selectionColor: Qt.alpha(root.accent, 0.4)
                selectedTextColor: root.foreground
                font.family: root.fontFamily
                font.pixelSize: 11
                clip: true
                onTextChanged: {
                  root.saveQueueDraft = text
                  if (root.saveConflictName !== "") {
                    root.saveConflictName = ""
                    root.saveConflictCanReplace = false
                    root.saveConflictMessage = ""
                  }
                }
                onAccepted: if (root.saveNameValidation.valid) root.submitSaveQueue(false)
              }

              Text {
                anchors.fill: parent
                anchors.leftMargin: 8
                verticalAlignment: Text.AlignVCenter
                visible: saveNameInput.text === ""
                text: "Playlist name…"
                textFormat: Text.PlainText
                color: Qt.alpha(root.foreground, 0.45)
                font.family: root.fontFamily
                font.pixelSize: 11
              }
            }

            Row {
              id: saveInputBtns
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              spacing: 5

              PanelActionButton {
                objectName: "saveQueueCancelBtn"
                width: 54
                height: 24
                accessibleName: "Cancel save queue"
                onClicked: {
                  root.closeInlineForms()
                  root.focusPanel()
                }
                Text { anchors.centerIn: parent; text: "Cancel"; textFormat: Text.PlainText; color: root.foreground; font.family: root.fontFamily; font.pixelSize: 11 }
              }

              PanelActionButton {
                objectName: "saveQueueSubmitBtn"
                width: 52
                height: 24
                accentStyle: true
                enabled: root.saveNameValidation.valid
                accessibleName: "Save queue as playlist"
                onClicked: root.submitSaveQueue(false)
                Text { anchors.centerIn: parent; text: "Save"; textFormat: Text.PlainText; color: root.foreground; font.family: root.fontFamily; font.pixelSize: 11; font.bold: true }
              }
            }
          }

          // Inline validation hint when draft is non-empty and invalid
          Text {
            objectName: "saveQueueValidationHint"
            visible: root.saveQueueDraft !== "" && !root.saveNameValidation.valid
            width: parent.width
            text: root.saveNameValidation.error
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: Commons.Color.urgent
            font.family: root.fontFamily
            font.pixelSize: 10
          }

          // Unsupported replace notice (MPD < 0.24): no overwrite button, require different name
          Text {
            objectName: "saveQueueUnsupportedMsg"
            visible: root.saveConflictName !== "" && !root.saveConflictCanReplace
            width: parent.width
            text: root.saveConflictMessage
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: Commons.Color.urgent
            font.family: root.fontFamily
            font.pixelSize: 10
          }

          // Inline overwrite confirmation (ONLY when MPD 0.24+ supports native `save <name> replace`)
          Item {
            objectName: "saveQueueReplaceConfirm"
            visible: root.saveConflictName !== "" && root.saveConflictCanReplace
            width: parent.width
            height: 26

            Text {
              anchors.left: parent.left
              anchors.right: replaceBtns.left
              anchors.rightMargin: 6
              anchors.verticalCenter: parent.verticalCenter
              text: "Replace existing playlist \"" + root.saveConflictName + "\"?"
              textFormat: Text.PlainText
              elide: Text.ElideRight
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: 11
              font.bold: true
            }

            Row {
              id: replaceBtns
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              spacing: 5

              PanelActionButton {
                objectName: "saveQueueReplaceCancelBtn"
                width: 54
                height: 24
                accessibleName: "Cancel playlist replace"
                onClicked: {
                  root.saveConflictName = ""
                  root.saveConflictCanReplace = false
                  root.saveConflictMessage = ""
                }
                Text { anchors.centerIn: parent; text: "Cancel"; textFormat: Text.PlainText; color: root.foreground; font.family: root.fontFamily; font.pixelSize: 11 }
              }

              PanelActionButton {
                objectName: "saveQueueReplaceConfirmBtn"
                width: 64
                height: 24
                dangerStyle: true
                accessibleName: "Confirm replace playlist"
                onClicked: root.submitSaveQueue(true)
                Text { anchors.centerIn: parent; text: "Replace"; textFormat: Text.PlainText; color: root.foreground; font.family: root.fontFamily; font.pixelSize: 11; font.bold: true }
              }
            }
          }
        }
      }

      // --------------------------------------- Inline New Stored Playlist Bar
      Rectangle {
        id: newPlaylistBar
        objectName: "newPlaylistBar"
        visible: root.newPlaylistOpen
        width: parent.width
        height: visible ? newPlaylistCol.implicitHeight + 14 : 0
        radius: 9
        color: Qt.alpha(root.foreground, 0.08)
        border.width: 1
        border.color: Qt.alpha(root.accent, 0.45)

        Column {
          id: newPlaylistCol
          anchors.left: parent.left
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          anchors.margins: 8
          spacing: 5

          Item {
            width: parent.width
            height: 26

            Rectangle {
              anchors.left: parent.left
              anchors.right: newPlBtns.left
              anchors.rightMargin: 6
              height: 26
              radius: 6
              color: Qt.alpha(root.foreground, 0.09)
              border.width: newPlaylistNameInput.activeFocus ? 1 : 0
              border.color: root.accent

              TextInput {
                id: newPlaylistNameInput
                objectName: "newPlaylistNameInput"
                anchors.fill: parent
                anchors.leftMargin: 8
                anchors.rightMargin: 8
                verticalAlignment: Text.AlignVCenter
                text: root.newPlaylistDraft
                maximumLength: Model.MAX_PLAYLIST_NAME_LEN
                color: root.foreground
                selectionColor: Qt.alpha(root.accent, 0.4)
                selectedTextColor: root.foreground
                font.family: root.fontFamily
                font.pixelSize: 11
                clip: true
                onTextChanged: root.newPlaylistDraft = text
                onAccepted: if (root.newPlaylistValidation.valid) root.submitNewPlaylist()
              }

              Text {
                anchors.fill: parent
                anchors.leftMargin: 8
                verticalAlignment: Text.AlignVCenter
                visible: newPlaylistNameInput.text === ""
                text: "New playlist name…"
                textFormat: Text.PlainText
                color: Qt.alpha(root.foreground, 0.45)
                font.family: root.fontFamily
                font.pixelSize: 11
              }
            }

            Row {
              id: newPlBtns
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              spacing: 5

              PanelActionButton {
                objectName: "newPlaylistCancelBtn"
                width: 54
                height: 24
                accessibleName: "Cancel new playlist"
                onClicked: {
                  root.closeInlineForms()
                  root.focusPanel()
                }
                Text { anchors.centerIn: parent; text: "Cancel"; textFormat: Text.PlainText; color: root.foreground; font.family: root.fontFamily; font.pixelSize: 11 }
              }

              PanelActionButton {
                objectName: "newPlaylistSubmitBtn"
                width: 56
                height: 24
                accentStyle: true
                enabled: root.newPlaylistValidation.valid
                accessibleName: "Create playlist"
                onClicked: root.submitNewPlaylist()
                Text { anchors.centerIn: parent; text: "Create"; textFormat: Text.PlainText; color: root.foreground; font.family: root.fontFamily; font.pixelSize: 11; font.bold: true }
              }
            }
          }

          Text {
            objectName: "newPlaylistValidationHint"
            visible: root.newPlaylistDraft !== "" && !root.newPlaylistValidation.valid
            width: parent.width
            text: root.newPlaylistValidation.error
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: Commons.Color.urgent
            font.family: root.fontFamily
            font.pixelSize: 10
          }
        }
      }

      // ------------------------------------ Inline Rename Stored Playlist Bar
      Rectangle {
        id: renamePlaylistBar
        objectName: "renamePlaylistBar"
        visible: root.renamePlaylistOpen
        width: parent.width
        height: visible ? renamePlaylistCol.implicitHeight + 14 : 0
        radius: 9
        color: Qt.alpha(root.foreground, 0.08)
        border.width: 1
        border.color: Qt.alpha(root.accent, 0.45)

        Column {
          id: renamePlaylistCol
          anchors.left: parent.left
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          anchors.margins: 8
          spacing: 5

          Text {
            width: parent.width
            text: "Rename \"" + root.renameSourceDisplay + "\""
            textFormat: Text.PlainText
            elide: Text.ElideRight
            color: Qt.alpha(root.foreground, 0.78)
            font.family: root.fontFamily
            font.pixelSize: 10
            font.bold: true
          }

          Item {
            width: parent.width
            height: 26

            Rectangle {
              anchors.left: parent.left
              anchors.right: renamePlBtns.left
              anchors.rightMargin: 6
              height: 26
              radius: 6
              color: Qt.alpha(root.foreground, 0.09)
              border.width: renamePlaylistNameInput.activeFocus ? 1 : 0
              border.color: root.accent

              TextInput {
                id: renamePlaylistNameInput
                objectName: "renamePlaylistNameInput"
                anchors.fill: parent
                anchors.leftMargin: 8
                anchors.rightMargin: 8
                verticalAlignment: Text.AlignVCenter
                text: root.renameDraft
                maximumLength: Model.MAX_PLAYLIST_NAME_LEN
                color: root.foreground
                selectionColor: Qt.alpha(root.accent, 0.4)
                selectedTextColor: root.foreground
                font.family: root.fontFamily
                font.pixelSize: 11
                clip: true
                onTextChanged: root.renameDraft = text
                onAccepted: if (root.renamePlaylistValidation.valid && !root.renameMatchesSource) root.submitRenamePlaylist()
              }

              Text {
                anchors.fill: parent
                anchors.leftMargin: 8
                verticalAlignment: Text.AlignVCenter
                visible: renamePlaylistNameInput.text === ""
                text: "New name…"
                textFormat: Text.PlainText
                color: Qt.alpha(root.foreground, 0.45)
                font.family: root.fontFamily
                font.pixelSize: 11
              }
            }

            Row {
              id: renamePlBtns
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              spacing: 5

              PanelActionButton {
                objectName: "renamePlaylistCancelBtn"
                width: 54
                height: 24
                accessibleName: "Cancel rename playlist"
                onClicked: {
                  root.closeInlineForms()
                  root.focusPanel()
                }
                Text { anchors.centerIn: parent; text: "Cancel"; textFormat: Text.PlainText; color: root.foreground; font.family: root.fontFamily; font.pixelSize: 11 }
              }

              PanelActionButton {
                objectName: "renamePlaylistSubmitBtn"
                width: 60
                height: 24
                accentStyle: true
                enabled: root.renamePlaylistValidation.valid && !root.renameMatchesSource
                accessibleName: "Confirm rename playlist"
                onClicked: root.submitRenamePlaylist()
                Text { anchors.centerIn: parent; text: "Rename"; textFormat: Text.PlainText; color: root.foreground; font.family: root.fontFamily; font.pixelSize: 11; font.bold: true }
              }
            }
          }

          Text {
            objectName: "renamePlaylistValidationHint"
            visible: (root.renameDraft !== "" && !root.renamePlaylistValidation.valid) || root.renameMatchesSource
            width: parent.width
            text: root.renameMatchesSource ? "Choose a different playlist name" : root.renamePlaylistValidation.error
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: Commons.Color.urgent
            font.family: root.fontFamily
            font.pixelSize: 10
          }
        }
      }

      // ---------------------------- Inline Delete Stored Playlist Confirm Bar
      Rectangle {
        id: deletePlaylistConfirmBar
        objectName: "deletePlaylistConfirmBar"
        visible: root.deletePlaylistConfirmOpen
        width: parent.width
        height: visible ? 36 : 0
        radius: 9
        color: Qt.alpha(Commons.Color.urgent, 0.14)
        border.width: 1
        border.color: Qt.alpha(Commons.Color.urgent, 0.5)

        Text {
          anchors.left: parent.left
          anchors.leftMargin: 10
          anchors.right: deletePlConfirmBtns.left
          anchors.rightMargin: 8
          anchors.verticalCenter: parent.verticalCenter
          text: "Delete playlist \"" + root.deleteTargetDisplay + "\"?"
          textFormat: Text.PlainText
          elide: Text.ElideRight
          color: root.foreground
          font.family: root.fontFamily
          font.pixelSize: 11
          font.bold: true
        }

        Row {
          id: deletePlConfirmBtns
          anchors.right: parent.right
          anchors.rightMargin: 6
          anchors.verticalCenter: parent.verticalCenter
          spacing: 6

          PanelActionButton {
            objectName: "deletePlaylistCancelBtn"
            width: 58
            height: 24
            accessibleName: "Cancel delete playlist"
            onClicked: root.closeInlineForms()
            Text { anchors.centerIn: parent; text: "Cancel"; textFormat: Text.PlainText; color: root.foreground; font.family: root.fontFamily; font.pixelSize: 11 }
          }

          PanelActionButton {
            objectName: "deletePlaylistConfirmBtn"
            width: 58
            height: 24
            dangerStyle: true
            accessibleName: "Confirm delete playlist"
            onClicked: root.confirmDeletePlaylist()
            Text { anchors.centerIn: parent; text: "Delete"; textFormat: Text.PlainText; color: root.foreground; font.family: root.fontFamily; font.pixelSize: 11; font.bold: true }
          }
        }
      }

      // ---------------------------- Inline Add to Playlist Picker (Library/Search)
      Rectangle {
        id: addToPlaylistBar
        objectName: "addToPlaylistBar"
        visible: root.addToPlaylistOpen
        width: parent.width
        height: visible ? addToPlCol.implicitHeight + 14 : 0
        radius: 9
        color: Qt.alpha(root.foreground, 0.08)
        border.width: 1
        border.color: Qt.alpha(root.accent, 0.45)

        Column {
          id: addToPlCol
          anchors.left: parent.left
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          anchors.margins: 8
          spacing: 6

          Item {
            width: parent.width
            height: 20

            Text {
              anchors.left: parent.left
              anchors.right: addToPlCloseBtn.left
              anchors.rightMargin: 6
              anchors.verticalCenter: parent.verticalCenter
              text: "Add \"" + root.addToPlaylistLabel + "\" to playlist"
              textFormat: Text.PlainText
              elide: Text.ElideRight
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: 11
              font.bold: true
            }

            PanelActionButton {
              id: addToPlCloseBtn
              objectName: "addToPlaylistCancelBtn"
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              width: 20
              height: 20
              label: "×"
              iconSize: 13
              tooltipText: "Close"
              accessibleName: "Cancel add to playlist"
              onClicked: {
                root.closeInlineForms()
                root.focusPanel()
              }
            }
          }

          // Existing playlists horizontal chip picker
          Flickable {
            visible: root.backend && root.backend.playlistItems.length > 0
            width: parent.width
            height: visible ? 26 : 0
            contentWidth: pickerChipRow.implicitWidth
            contentHeight: height
            flickableDirection: Flickable.HorizontalFlick
            boundsBehavior: Flickable.StopAtBounds
            clip: true

            Row {
              id: pickerChipRow
              objectName: "addToPlaylistChips"
              spacing: 5
              height: parent.height

              Repeater {
                model: root.backend ? root.backend.playlistItems : []
                delegate: Rectangle {
                  id: pickChip
                  required property var modelData
                  required property int index
                  objectName: "addToPlaylistChip_" + index
                  height: 24
                  width: Math.min(180, pickChipText.implicitWidth + 16)
                  radius: 7
                  color: pickChipMouse.pressed
                    ? Qt.alpha(root.accent, 0.42)
                    : pickChipMouse.containsMouse
                      ? Qt.alpha(root.accent, 0.26)
                      : Qt.alpha(root.foreground, 0.1)
                  border.width: 1
                  border.color: Qt.alpha(root.accent, 0.4)

                  Text {
                    id: pickChipText
                    anchors.centerIn: parent
                    width: Math.min(implicitWidth, 164)
                    text: pickChip.modelData.displayName || pickChip.modelData.name || ""
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    color: root.foreground
                    font.family: root.fontFamily
                    font.pixelSize: 10
                    font.bold: true
                  }

                  MouseArea {
                    id: pickChipMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: root.submitAddToPlaylist(pickChip.modelData.name, false)
                  }

                  Accessible.role: Accessible.Button
                  Accessible.name: "Add to playlist " + (pickChip.modelData.displayName || pickChip.modelData.name || "")
                }
              }
            }
          }

          Text {
            visible: root.backend && root.backend.playlistItems.length === 0
            width: parent.width
            text: root.backend && root.backend.playlistListLoading ? "Loading stored playlists…" : "No existing playlists yet — create one below:"
            textFormat: Text.PlainText
            color: Qt.alpha(root.foreground, 0.6)
            font.family: root.fontFamily
            font.pixelSize: 10
          }

          // Or create a brand-new playlist inline and add immediately
          Item {
            width: parent.width
            height: 26

            Rectangle {
              anchors.left: parent.left
              anchors.right: addNewPlBtn.left
              anchors.rightMargin: 6
              height: 26
              radius: 6
              color: Qt.alpha(root.foreground, 0.09)
              border.width: addToPlaylistNewInput.activeFocus ? 1 : 0
              border.color: root.accent

              TextInput {
                id: addToPlaylistNewInput
                objectName: "addToPlaylistNewInput"
                anchors.fill: parent
                anchors.leftMargin: 8
                anchors.rightMargin: 8
                verticalAlignment: Text.AlignVCenter
                text: root.addToPlaylistNewDraft
                maximumLength: Model.MAX_PLAYLIST_NAME_LEN
                color: root.foreground
                selectionColor: Qt.alpha(root.accent, 0.4)
                selectedTextColor: root.foreground
                font.family: root.fontFamily
                font.pixelSize: 11
                clip: true
                onTextChanged: root.addToPlaylistNewDraft = text
                onAccepted: if (root.addToPlaylistNewValidation.valid) root.submitAddToPlaylist(root.addToPlaylistNewValidation.name, true)
              }

              Text {
                anchors.fill: parent
                anchors.leftMargin: 8
                verticalAlignment: Text.AlignVCenter
                visible: addToPlaylistNewInput.text === ""
                text: "Or new playlist name…"
                textFormat: Text.PlainText
                color: Qt.alpha(root.foreground, 0.45)
                font.family: root.fontFamily
                font.pixelSize: 11
              }
            }

            PanelActionButton {
              id: addNewPlBtn
              objectName: "addToPlaylistCreateBtn"
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              width: 64
              height: 24
              accentStyle: true
              enabled: root.addToPlaylistNewValidation.valid
              accessibleName: "Create playlist and add selection"
              onClicked: root.submitAddToPlaylist(root.addToPlaylistNewValidation.name, true)
              Text { anchors.centerIn: parent; text: "+ Create"; textFormat: Text.PlainText; color: root.foreground; font.family: root.fontFamily; font.pixelSize: 10; font.bold: true }
            }
          }

          Text {
            objectName: "addToPlaylistValidationHint"
            visible: root.addToPlaylistNewDraft !== "" && !root.addToPlaylistNewValidation.valid
            width: parent.width
            text: root.addToPlaylistNewValidation.error
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: Commons.Color.urgent
            font.family: root.fontFamily
            font.pixelSize: 10
          }
        }
      }

      // ----------------------- Compact Footer & Reserved Notification Slot (M8)
      Column {
        id: bottomArea
        objectName: "musicBottomArea"
        width: parent.width
        spacing: 4

      // ------------------------------------------------ Contextual Footer (28px)
      Item {
        id: footerBar
        objectName: "musicFooterBar"
        width: parent.width
        height: 28

        Text {
          id: footerSummary
          objectName: "musicFooterSummary"
          anchors.left: parent.left
          anchors.right: footerActions.visible ? footerActions.left : (playlistFooterActions.visible ? playlistFooterActions.left : parent.right)
          anchors.rightMargin: 8
          anchors.verticalCenter: parent.verticalCenter
          text: {
            if (!root.connected) return root.enabledMode ? "Not connected" : "MPD disabled"
            if (root.backend && root.backend.libraryUpdating) return root.backend.libraryUpdateStatus
            if (root.searchActive && root.backend) {
              if (root.backend.searchLoading && root.backend.searchTracks.length === 0) return "Searching…"
              return Model.formatSearchSummary(
                root.backend.searchTracks,
                root.backend.searchArtists,
                root.backend.searchAlbums,
                root.backend.searchStart,
                root.backend.searchEnd,
                root.backend.searchHasMore
              )
            }
            if (root.isLibraryTab && root.backend) {
              if (root.backend.libraryLoading && root.backend.libraryItems.length === 0) return "Loading…"
              return Model.formatLibrarySummary(
                root.backend.libraryViewKind,
                root.backend.libraryItems,
                root.backend.libraryStart,
                root.backend.libraryEnd,
                root.backend.libraryHasMore,
                root.backend.libraryTruncated
              )
            }
            if (root.isPlaylistsTab && root.backend) {
              if (root.inPlaylistDetail) {
                if (root.backend.playlistDetailLoading && root.backend.playlistTracks.length === 0) return "Loading…"
                return Model.formatPlaylistDetailSummary(
                  root.backend.playlistTracks,
                  root.backend.playlistDetailStart,
                  root.backend.playlistDetailEnd,
                  root.backend.playlistDetailTotalLength,
                  root.backend.playlistDetailHasMore,
                  root.backend.playlistDetailTruncated
                )
              }
              if (root.backend.playlistListLoading && root.backend.playlistItems.length === 0) return "Loading…"
              return Model.formatPlaylistsSummary(
                root.backend.playlistItems,
                root.backend.playlistListTruncated
              )
            }
            return Model.formatQueueSummary(
              root.backend ? root.backend.queueTotalLength : 0,
              root.backend ? root.backend.queueItems : [],
              root.backend ? root.backend.queueStart : 0,
              root.backend ? root.backend.queueEnd : 0
            )
          }
          textFormat: Text.PlainText
          elide: Text.ElideRight
          color: Qt.alpha(root.foreground, 0.68)
          font.family: root.fontFamily
          font.pixelSize: 11
          font.features: ({ "tnum": 1 })
        }

        Row {
          id: playlistFooterActions
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          spacing: 5
          visible: root.connected && root.isPlaylistsTab && !root.searchActive

          PanelActionButton {
            objectName: "footerNewPlaylistBtn"
            visible: !root.inPlaylistDetail && root.canCreatePlaylist
            width: 96
            height: 26
            tooltipText: "New Playlist"
            accessibleName: "Create new playlist"
            onClicked: root.openNewPlaylistForm()
            Text {
              anchors.centerIn: parent
              text: "+ New Playlist"
              textFormat: Text.PlainText
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: 11
            }
          }

          PanelActionButton {
            objectName: "footerPlaylistPlayNextBtn"
            visible: root.inPlaylistDetail && root.capabilities.addid !== false && root.capabilities.listplaylist !== false
            width: 68
            height: 26
            tooltipText: "Play Next"
            accessibleName: "Play playlist next"
            onClicked: {
              if (root.backend && root.activePlaylistName !== "") {
                root.backend.playPlaylistNext(
                  root.activePlaylistName,
                  undefined,
                  {
                    kind: "playlist_breadcrumb",
                    endpointId: root.backend.endpointId,
                    generation: root.backend.connectionGeneration,
                    contextKey: root.backend.currentPlaylistDetailContextKey
                  }
                )
              }
            }
            Text {
              anchors.centerIn: parent
              text: "Play Next"
              textFormat: Text.PlainText
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: 11
            }
          }

          PanelActionButton {
            objectName: "footerRenamePlaylistBtn"
            visible: root.inPlaylistDetail && root.capabilities.rename !== false
            width: 60
            height: 26
            tooltipText: "Rename Playlist"
            accessibleName: "Rename playlist"
            onClicked: root.openRenamePlaylistForm(root.activePlaylistName, root.activePlaylistDisplayName)
            Text {
              anchors.centerIn: parent
              text: "Rename"
              textFormat: Text.PlainText
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: 11
            }
          }

          PanelActionButton {
            objectName: "footerDeletePlaylistBtn"
            visible: root.inPlaylistDetail && root.capabilities.rm !== false
            width: 56
            height: 26
            dangerStyle: true
            tooltipText: "Delete Playlist"
            accessibleName: "Delete playlist"
            onClicked: root.openDeletePlaylistConfirm(root.activePlaylistName, root.activePlaylistDisplayName)
            Text {
              anchors.centerIn: parent
              text: "Delete"
              textFormat: Text.PlainText
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: 11
            }
          }
        }

        Row {
          id: footerActions
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          spacing: 6
          visible: root.connected && root.activeTab === "queue" && !root.searchActive

          PanelActionButton {
            objectName: "footerSaveQueueBtn"
            width: 82
            height: 26
            enabled: root.connected && root.backend && root.backend.queueTotalLength > 0 && root.capabilities.save !== false
            tooltipText: "Save Queue as Playlist"
            accessibleName: "Save queue as playlist"
            onClicked: root.openSaveQueue()
            Text {
              anchors.centerIn: parent
              text: "Save Queue"
              textFormat: Text.PlainText
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: 11
            }
          }

          PanelActionButton {
            objectName: "footerClearQueueBtn"
            width: 54
            height: 26
            enabled: root.connected && root.backend && root.backend.queueTotalLength > 0 && root.capabilities.clear !== false
            tooltipText: "Clear Queue"
            accessibleName: "Clear queue"
            onClicked: root.openClearConfirm()
            Text {
              anchors.centerIn: parent
              text: "Clear"
              textFormat: Text.PlainText
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: 11
            }
          }
        }
      }

      // ------------------------------- Reserved bottom operation notification area
      // Fixed compact height stays reserved whether a notice is active or cleared so
      // appearing/disappearing operation notifications never shift layout.
      Item {
        id: feedbackSlot
        objectName: "musicFeedbackSlot"
        width: parent.width
        height: 24

        Rectangle {
          id: feedbackBanner
          objectName: "musicFeedbackBanner"
          anchors.fill: parent
          visible: root.bannerText !== ""
          radius: 7
          color: root.bannerIsError ? Qt.alpha(Commons.Color.urgent, 0.16) : Qt.alpha(root.accent, 0.14)
          border.width: 1
          border.color: root.bannerIsError ? Qt.alpha(Commons.Color.urgent, 0.5) : Qt.alpha(root.accent, 0.45)

          Text {
            id: feedbackText
            objectName: "musicFeedbackText"
            anchors.left: parent.left
            anchors.leftMargin: 8
            anchors.right: dismissBannerBtn.left
            anchors.rightMargin: 6
            anchors.verticalCenter: parent.verticalCenter
            text: root.bannerText
            textFormat: Text.PlainText
            maximumLineCount: 1
            elide: Text.ElideRight
            color: root.foreground
            font.family: root.fontFamily
            font.pixelSize: 10

            MouseArea {
              id: feedbackTextMouse
              anchors.fill: parent
              hoverEnabled: true
              acceptedButtons: Qt.NoButton
            }

            Ui.PanelToolTip {
              visible: feedbackBanner.visible && feedbackText.truncated && feedbackTextMouse.containsMouse
              text: root.bannerText
              fontFamily: root.fontFamily
            }
          }

          PanelActionButton {
            id: dismissBannerBtn
            objectName: "musicDismissBannerBtn"
            anchors.right: parent.right
            anchors.rightMargin: 3
            anchors.verticalCenter: parent.verticalCenter
            width: 18
            height: 18
            label: "×"
            iconSize: 12
            tooltipText: "Dismiss"
            accessibleName: "Dismiss notice"
            onClicked: root.dismissBanner()
          }
        }
      }
      }
    }
  }

  component PanelActionButton: Rectangle {
    id: btn
    property string label: ""
    property string tooltipText: ""
    property string accessibleName: ""
    property int iconSize: 14
    property bool accentStyle: false
    property bool dangerStyle: false
    signal clicked()

    radius: 7
    color: !enabled
      ? Qt.alpha(root.foreground, 0.04)
      : dangerStyle
        ? Qt.alpha(Commons.Color.urgent, mouse.pressed ? 0.52 : mouse.containsMouse ? 0.38 : 0.25)
        : accentStyle
          ? Qt.alpha(root.accent, mouse.pressed ? 0.52 : mouse.containsMouse ? 0.38 : 0.26)
          : Qt.alpha(root.foreground, mouse.pressed ? 0.22 : mouse.containsMouse ? 0.15 : 0.07)
    border.width: accentStyle || dangerStyle ? 1 : 0
    border.color: dangerStyle ? Commons.Color.urgent : root.accent
    opacity: enabled ? 1 : 0.4
    Behavior on color { ColorAnimation { duration: Commons.Style.duration(120) } }

    Text {
      anchors.centerIn: parent
      visible: btn.label !== ""
      text: btn.label
      textFormat: Text.PlainText
      color: root.foreground
      font.family: root.fontFamily
      font.pixelSize: btn.iconSize
    }

    MouseArea {
      id: mouse
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: btn.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
      onClicked: if (btn.enabled) btn.clicked()
    }

    Ui.PanelToolTip {
      objectName: "actionToolTip"
      visible: btn.visible && btn.enabled && btn.tooltipText !== "" && mouse.containsMouse
      text: btn.tooltipText
      fontFamily: root.fontFamily
    }

    Accessible.role: Accessible.Button
    Accessible.name: btn.accessibleName || btn.label
  }
}
