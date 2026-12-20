pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import qs.Ui as Ui
import "Model.js" as Model

// Virtualized Library & Global Search view (M5; Section 4.2, 6.3, 8.1, 13.1).
// Supports Artists, Albums (List & 3-column Grid), Folders, Genres, and
// server-side debounced global search with explicit overflow disclosure.
Item {
  id: root

  property bool destroying: false
  property var backend: null
  property bool connected: false
  property bool searchActive: false
  property string activeTab: "artists"
  property string viewKind: ""
  property string albumLayoutMode: "list"
  property var breadcrumbStack: []
  property var items: []
  property bool loading: false
  property string errorText: ""
  property string warningText: ""

  property string searchQuery: ""
  property string searchExecutedQuery: ""
  property var searchTracks: []
  property var searchArtists: []
  property var searchAlbums: []
  property bool searchLoading: false
  property string searchError: ""
  property string searchWarning: ""
  property bool searchDebouncePending: false

  property bool resultsCurrent: false
  property string resultContextKey: ""
  property var resultContext: null
  property int pageStart: 0

  property bool canPlayNow: true
  property bool canQueue: true
  property bool canAddToPlaylist: true
  property color foreground: "white"
  property color accent: "white"
  property color urgent: "#ff4545"
  property string fontFamily: "sans"
  property int animDuration: 120

  property string searchFilter: "all"
  property int selectedIndex: -1
  property real initialScrollY: 0
  property int expectedScrollPageStart: -1
  property bool pendingScrollRestore: false
  property string _scrollRestoreContextKey: ""
  property bool _artworkSyncScheduled: false

  readonly property bool isTopLevelAlbumsView: !searchActive
    && activeTab === "albums"
    && viewKind === "albums"
    && (!Array.isArray(breadcrumbStack) || breadcrumbStack.length === 0)
  readonly property bool useAlbumGrid: isTopLevelAlbumsView && albumLayoutMode === "grid"
  readonly property bool useAlbumList: isTopLevelAlbumsView && albumLayoutMode !== "grid"

  readonly property var effectiveItems: !resultsCurrent
    ? []
    : (searchActive
        ? Model.filterSearchEntries(searchArtists, searchAlbums, searchTracks, searchFilter)
        : (Array.isArray(items) ? items : []))

  readonly property bool activeLoading: searchActive ? (searchLoading || searchDebouncePending) : loading
  readonly property string activeError: searchActive ? searchError : errorText
  readonly property string activeWarning: resultsCurrent ? (searchActive ? searchWarning : warningText) : ""
  readonly property real listContentY: useAlbumGrid ? albumGrid.contentY : libraryList.contentY
  readonly property int listCount: effectiveItems.length

  readonly property var searchFilterSpecs: [
    { id: "all", label: "All" },
    { id: "tracks", label: "Tracks" },
    { id: "albums", label: "Albums" },
    { id: "artists", label: "Artists" }
  ]

  signal openItemRequested(var item)
  signal jumpToItemRequested(var item)
  signal playTrackNowRequested(string uri, var originContext)
  signal playTrackNextRequested(string uri, var originContext)
  signal appendTrackRequested(string uri, var originContext)
  signal playContainerNowRequested(var spec, var originContext)
  signal playContainerNextRequested(var spec, var originContext)
  signal appendContainerRequested(var spec, var originContext)
  signal addTrackToPlaylistRequested(string uri, string displayLabel, var originContext)
  signal addContainerToPlaylistRequested(var spec, string displayLabel, var originContext)
  signal navigateUpRequested()
  signal scrollPositionChanged(real contentY)

  function _originContextForItem(item) {
    if (!item || typeof item !== "object") return null
    let ctxKey = item._contextKey || resultContextKey || ""
    let epId = item._endpointId || (resultContext && resultContext.endpointId) || ""
    let gen = item._generation !== undefined ? item._generation : ((resultContext && resultContext.generation) || 0)
    return {
      kind: searchActive ? "search" : "library",
      endpointId: epId,
      generation: gen,
      contextKey: ctxKey
    }
  }

  function itemIsActionable(item) {
    if (!connected || !resultsCurrent || !item || typeof item !== "object" || item.kind === "section") return false
    if (resultContextKey !== "" && item._contextKey && item._contextKey !== resultContextKey) return false
    return true
  }

  function _originParentContext(item) {
    // Derive parent context STRICTLY from the item's frozen originating snapshot
    // (never from live mutable breadcrumbStack) so stale items can never inherit a newer parent (Finding 2).
    if (searchActive) return { artist: "", artistMode: "albumartist", genre: "" }
    if (item && (item._parentArtist !== undefined || item._parentGenre !== undefined)) {
      return {
        artist: String(item._parentArtist || ""),
        artistMode: Model.normalizeArtistMode(item._parentArtistMode),
        genre: String(item._parentGenre || "")
      }
    }
    let artist = ""
    let artistMode = "albumartist"
    let genre = ""
    let stack = (resultContext && Array.isArray(resultContext.breadcrumbStack)) ? resultContext.breadcrumbStack : []
    for (let i = 0; i < stack.length; i++) {
      let e = stack[i]
      if (!e || typeof e !== "object") continue
      if (e.kind === "artist") {
        artist = String(e.value || "")
        if (e.artistMode) artistMode = Model.normalizeArtistMode(e.artistMode)
      } else if (e.kind === "genre") {
        genre = String(e.value || "")
      }
    }
    return { artist: artist, artistMode: artistMode, genre: genre }
  }

  function containerSpecForItem(item) {
    if (!itemIsActionable(item)) return null
    let ctx = _originParentContext(item)
    // Use ONLY exact operational identifiers (`value`, `artist`, `albumArtist`, `album`, `genre`, `uri`);
    // never construct MPD filters from truncated display text (Finding 3).
    if (item.kind === "artist") {
      let exactArtist = String(item.value || item.artist || "")
      if (!exactArtist) return null
      return {
        kind: "artist",
        artist: exactArtist,
        artistMode: Model.normalizeArtistMode(item.artistMode),
        label: String(item.displayName || item.name || exactArtist)
      }
    }
    if (item.kind === "album") {
      let exactAlbum = String(item.value || item.album || "")
      if (!exactAlbum) return null
      let effMode = item.artistMode ? Model.normalizeArtistMode(item.artistMode) : ctx.artistMode
      let exactAlbumArtist = effMode === "untagged" ? "" : String(item.albumArtist || item.artist || ctx.artist || "")
      return {
        kind: "album",
        album: exactAlbum,
        albumArtist: exactAlbumArtist,
        artistMode: effMode,
        genre: String(item.genre || ctx.genre || ""),
        label: String(item.displayName || item.name || exactAlbum)
      }
    }
    if (item.kind === "genre") {
      let exactGenre = String(item.value || item.genre || "")
      if (!exactGenre) return null
      return {
        kind: "genre",
        genre: exactGenre,
        label: String(item.displayName || item.name || exactGenre)
      }
    }
    if (item.kind === "folder") {
      let exactFolder = String(item.uri || item.value || "")
      if (!exactFolder) return null
      return {
        kind: "folder",
        folder: exactFolder,
        label: String(item.displayName || item.name || exactFolder)
      }
    }
    return null
  }

  function _iconForKind(kind) {
    if (kind === "artist") return "󰠃"
    if (kind === "album") return "󰀥"
    if (kind === "genre") return "󰓹"
    if (kind === "folder") return "󰉋"
    if (kind === "all_tracks") return "󰲸"
    return "󰝚"
  }

  function _subtitleForItem(item) {
    if (!item || typeof item !== "object") return ""
    if (item.kind === "track") {
      let parts = []
      let ar = item.displayArtist || item.displayAlbumArtist || item.artist || item.albumArtist
      let alb = item.displayAlbum || item.album
      if (ar) parts.push(ar)
      if (alb) parts.push(alb)
      return parts.join(" · ")
    }
    if (item.kind === "album") {
      return item.displayAlbumArtist || item.displayArtist || item.albumArtist || item.artist || ""
    }
    if (item.kind === "all_tracks") {
      return "Browse all tracks"
    }
    return ""
  }

  function _searchFilterCount(filterId) {
    let tLen = Array.isArray(searchTracks) ? searchTracks.length : 0
    let aLen = Array.isArray(searchArtists) ? searchArtists.length : 0
    let alLen = Array.isArray(searchAlbums) ? searchAlbums.length : 0
    if (filterId === "tracks") return tLen
    if (filterId === "albums") return alLen
    if (filterId === "artists") return aLen
    return tLen + aLen + alLen
  }

  function _isSelectableIndex(idx) {
    if (idx < 0 || idx >= effectiveItems.length) return false
    let item = effectiveItems[idx]
    return !!(item && item.kind !== "section")
  }

  function moveSelection(delta) {
    let count = effectiveItems.length
    if (count === 0) {
      selectedIndex = -1
      return false
    }
    let step = delta >= 0 ? 1 : -1
    let idx = selectedIndex < 0 ? (step > 0 ? 0 : count - 1) : (selectedIndex + delta)
    idx = Math.max(0, Math.min(count - 1, idx))
    while (idx >= 0 && idx < count && !_isSelectableIndex(idx)) {
      idx += step
    }
    if (!_isSelectableIndex(idx)) return false
    selectedIndex = idx
    if (useAlbumGrid) {
      albumGrid.positionViewAtIndex(idx, GridView.Contain)
    } else {
      libraryList.positionViewAtIndex(idx, ListView.Contain)
    }
    return true
  }

  function activateItem(item) {
    if (!itemIsActionable(item)) return false
    if (item.kind === "track") {
      if (canPlayNow && item.uri) {
        playTrackNowRequested(item.uri, _originContextForItem(item))
        return true
      }
      return false
    }
    if (searchActive) {
      jumpToItemRequested(item)
      return true
    }
    openItemRequested(item)
    return true
  }

  function activateSelected() {
    if (!_isSelectableIndex(selectedIndex)) return false
    return activateItem(effectiveItems[selectedIndex])
  }

  function handleKeyEvent(event) {
    if (!event || !connected) return false
    if (event.key === Qt.Key_Up || event.key === Qt.Key_K) {
      moveSelection(useAlbumGrid ? -3 : -1)
      event.accepted = true
      return true
    }
    if (event.key === Qt.Key_Down || event.key === Qt.Key_J) {
      moveSelection(useAlbumGrid ? 3 : 1)
      event.accepted = true
      return true
    }
    if (useAlbumGrid && (event.key === Qt.Key_Left || event.key === Qt.Key_H)) {
      moveSelection(-1)
      event.accepted = true
      return true
    }
    if (useAlbumGrid && (event.key === Qt.Key_Right || event.key === Qt.Key_L)) {
      moveSelection(1)
      event.accepted = true
      return true
    }
    if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
      if (activateSelected()) {
        event.accepted = true
        return true
      }
    }
    if (!searchActive && (event.key === Qt.Key_Backspace || (!useAlbumGrid && event.key === Qt.Key_Left))) {
      if (Array.isArray(breadcrumbStack) && breadcrumbStack.length > 0) {
        navigateUpRequested()
        event.accepted = true
        return true
      }
    }
    return false
  }

  function _currentRestoreContextKey() {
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

  function cancelScrollRestore() {
    let hadPending = pendingScrollRestore
    if (!hadPending && expectedScrollPageStart < 0 && initialScrollY === 0 && _scrollRestoreContextKey === "") return
    pendingScrollRestore = false
    expectedScrollPageStart = -1
    initialScrollY = 0
    _scrollRestoreContextKey = ""
    if (hadPending) {
      scheduleVisibleAlbumArtworkSync()
    }
  }

  function requestScrollRestore(offsetY, targetPageStart, targetContextKey) {
    let targetY = Math.max(0, Model.finiteNumber(offsetY, 0))
    if (targetY <= 0) {
      cancelScrollRestore()
      return
    }
    initialScrollY = targetY
    expectedScrollPageStart = (targetPageStart !== undefined && targetPageStart !== null)
      ? Math.max(0, Model.finiteInt(targetPageStart, 0))
      : -1
    _scrollRestoreContextKey = (targetContextKey !== undefined && targetContextKey !== null && String(targetContextKey) !== "")
      ? String(targetContextKey)
      : _currentRestoreContextKey()
    pendingScrollRestore = true
    if (resultsCurrent) {
      _applyPendingScrollRestore()
    }
  }

  function _applyPendingScrollRestore() {
    if (destroying || !pendingScrollRestore) return
    if (_scrollRestoreContextKey !== "" && _scrollRestoreContextKey !== _currentRestoreContextKey()) {
      cancelScrollRestore()
      return
    }
    if (!resultsCurrent) return
    let expectedKey = _scrollRestoreContextKey
    Qt.callLater(function() {
      if (!root || root.destroying || !root.pendingScrollRestore) return
      if (expectedKey !== "" && root._currentRestoreContextKey() !== expectedKey) {
        root.cancelScrollRestore()
        return
      }
      if (!root.resultsCurrent) return
      if (root.expectedScrollPageStart >= 0 && root.pageStart !== root.expectedScrollPageStart) {
        if (!root.activeLoading) root.cancelScrollRestore()
        return
      }
      if (root.effectiveItems.length === 0) {
        if (!root.activeLoading) root.cancelScrollRestore()
        return
      }
      if (root.useAlbumGrid) {
        let maxGridY = Math.max(0, albumGrid.contentHeight - albumGrid.height)
        albumGrid.contentY = albumGrid.originY + Math.max(0, Math.min(maxGridY, root.initialScrollY))
      } else {
        let maxListY = Math.max(0, libraryList.contentHeight - libraryList.height)
        libraryList.contentY = libraryList.originY + Math.max(0, Math.min(maxListY, root.initialScrollY))
      }
      root.pendingScrollRestore = false
      root.expectedScrollPageStart = -1
      root._scrollRestoreContextKey = ""
      root.scheduleVisibleAlbumArtworkSync()
    })
  }

  function scheduleVisibleAlbumArtworkSync() {
    if (destroying || !backend) return
    if (!visible || !connected || !resultsCurrent || effectiveItems.length === 0 || (!useAlbumGrid && !useAlbumList)) {
      if (typeof backend.cancelNavigationArtwork === "function") {
        backend.cancelNavigationArtwork()
      }
      return
    }
    if (pendingScrollRestore) return
    if (_artworkSyncScheduled) return
    _artworkSyncScheduled = true
    Qt.callLater(function() {
      if (!root) return
      root._artworkSyncScheduled = false
      if (root.destroying) return
      root.syncVisibleAlbumArtwork()
    })
  }

  function _collectVisibleListAlbums() {
    let rawChildren = (libraryList && libraryList.contentItem && libraryList.contentItem.children)
      ? libraryList.contentItem.children
      : []
    let candidates = []
    let instantiatedCount = 0
    for (let i = 0; i < rawChildren.length; i++) {
      let child = rawChildren[i]
      if (!child || child.isLibraryRowDelegate !== true) continue
      instantiatedCount += 1
      if (!child.visible || !child.showAlbumThumb) continue
      candidates.push({
        visible: child.visible,
        index: child.index,
        y: child.y,
        height: child.height,
        item: child.modelData
      })
    }
    if (instantiatedCount === 0) {
      return { ready: false, items: [] }
    }
    return {
      ready: true,
      items: Model.selectVisibleListDelegates(
        candidates,
        libraryList.contentY,
        libraryList.height,
        effectiveItems.length,
        resultContextKey
      )
    }
  }

  function syncVisibleAlbumArtwork() {
    if (destroying || !backend) return
    if (!visible || !connected || !resultsCurrent || effectiveItems.length === 0 || (!useAlbumGrid && !useAlbumList)) {
      if (typeof backend.cancelNavigationArtwork === "function") {
        backend.cancelNavigationArtwork()
      }
      return
    }
    if (pendingScrollRestore) return
    if (typeof backend.syncVisibleAlbumArtwork !== "function") return
    let visibleAlbums = []
    if (useAlbumGrid) {
      if (albumGrid.height <= 0) {
        if (typeof backend.cancelNavigationArtwork === "function") backend.cancelNavigationArtwork()
        return
      }
      let range = Model.computeVisibleGridRange(
        albumGrid.contentY - albumGrid.originY,
        albumGrid.height,
        albumGrid.width,
        albumGrid.cellWidth,
        albumGrid.cellHeight,
        effectiveItems.length
      )
      for (let i = range.firstIndex; i <= range.lastIndex; i++) {
        let item = effectiveItems[i]
        if (item && item.kind === "album") visibleAlbums.push(item)
      }
    } else {
      if (libraryList.height <= 0) {
        if (typeof backend.cancelNavigationArtwork === "function") backend.cancelNavigationArtwork()
        return
      }
      let collected = _collectVisibleListAlbums()
      if (!collected.ready) return
      visibleAlbums = collected.items
    }
    backend.syncVisibleAlbumArtwork(visibleAlbums, resultContextKey)
  }

  onResultsCurrentChanged: {
    if (pendingScrollRestore && resultsCurrent) {
      _applyPendingScrollRestore()
    }
    scheduleVisibleAlbumArtworkSync()
  }

  onPageStartChanged: {
    if (pendingScrollRestore && resultsCurrent) {
      _applyPendingScrollRestore()
    }
    scheduleVisibleAlbumArtworkSync()
  }

  onActiveLoadingChanged: {
    if (pendingScrollRestore && !activeLoading && resultsCurrent) {
      _applyPendingScrollRestore()
    }
  }

  onEffectiveItemsChanged: {
    if (selectedIndex >= effectiveItems.length) {
      selectedIndex = -1
    }
    if (pendingScrollRestore && resultsCurrent) {
      _applyPendingScrollRestore()
    }
    scheduleVisibleAlbumArtworkSync()
  }

  onUseAlbumGridChanged: scheduleVisibleAlbumArtworkSync()
  onUseAlbumListChanged: scheduleVisibleAlbumArtworkSync()
  onVisibleChanged: {
    if (!visible) cancelScrollRestore()
    scheduleVisibleAlbumArtworkSync()
  }
  onConnectedChanged: {
    if (!connected) cancelScrollRestore()
    scheduleVisibleAlbumArtworkSync()
  }
  onBackendChanged: scheduleVisibleAlbumArtworkSync()

  onSearchActiveChanged: {
    selectedIndex = -1
    if (!searchActive) {
      searchFilter = "all"
    }
    if (pendingScrollRestore && _scrollRestoreContextKey !== "" && _scrollRestoreContextKey !== _currentRestoreContextKey()) {
      cancelScrollRestore()
    }
    scheduleVisibleAlbumArtworkSync()
  }

  onActiveTabChanged: {
    selectedIndex = -1
    if (pendingScrollRestore && _scrollRestoreContextKey !== "" && _scrollRestoreContextKey !== _currentRestoreContextKey()) {
      cancelScrollRestore()
    }
  }

  onBreadcrumbStackChanged: {
    if (pendingScrollRestore && _scrollRestoreContextKey !== "" && _scrollRestoreContextKey !== _currentRestoreContextKey()) {
      cancelScrollRestore()
    }
  }

  onViewKindChanged: selectedIndex = -1

  Component.onDestruction: {
    destroying = true
    if (backend && typeof backend.cancelNavigationArtwork === "function") {
      backend.cancelNavigationArtwork()
    }
  }

  Column {
    id: outerCol
    anchors.fill: parent
    spacing: 6

    // Search filter chips: All | Tracks | Albums | Artists
    Row {
      id: searchFilterRow
      objectName: "searchFilterRow"
      visible: root.connected && root.searchActive
      width: parent.width
      height: visible ? 26 : 0
      spacing: 5

      Repeater {
        model: root.searchFilterSpecs
        delegate: Rectangle {
          id: chip
          required property var modelData
          readonly property bool selected: root.searchFilter === modelData.id
          readonly property int itemCount: root._searchFilterCount(modelData.id)
          objectName: "searchFilter_" + modelData.id
          height: 24
          width: chipLabel.implicitWidth + 14
          radius: 7
          color: selected
            ? Qt.alpha(root.accent, 0.28)
            : chipMouse.containsMouse
              ? Qt.alpha(root.foreground, 0.14)
              : Qt.alpha(root.foreground, 0.06)
          border.width: selected ? 1 : 0
          border.color: root.accent

          Text {
            id: chipLabel
            anchors.centerIn: parent
            text: chip.itemCount > 0 ? (chip.modelData.label + " (" + chip.itemCount + ")") : chip.modelData.label
            textFormat: Text.PlainText
            color: chip.selected ? root.foreground : Qt.alpha(root.foreground, 0.78)
            font.family: root.fontFamily
            font.pixelSize: 10
            font.bold: chip.selected
          }

          MouseArea {
            id: chipMouse
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: {
              root.searchFilter = chip.modelData.id
              root.selectedIndex = -1
            }
          }

          Accessible.role: Accessible.Button
          Accessible.name: "Filter search results: " + chip.modelData.label
        }
      }
    }

    // Explicit overflow / truncation / pagination disclosure banner (Section 13.1)
    Rectangle {
      id: overflowBanner
      objectName: "libraryOverflowBanner"
      visible: root.connected && root.activeWarning !== ""
      width: parent.width
      height: visible ? Math.max(24, overflowText.implicitHeight + 8) : 0
      radius: 7
      color: Qt.alpha(root.accent, 0.12)
      border.width: 1
      border.color: Qt.alpha(root.accent, 0.4)

      Text {
        id: overflowText
        objectName: "libraryOverflowText"
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.margins: 8
        anchors.verticalCenter: parent.verticalCenter
        text: root.activeWarning
        textFormat: Text.PlainText
        wrapMode: Text.WordWrap
        maximumLineCount: 2
        elide: Text.ElideRight
        color: Qt.alpha(root.foreground, 0.88)
        font.family: root.fontFamily
        font.pixelSize: 10
      }
    }

    // Inline error banner (preserves last-known-good items underneath; REQ-REL-04)
    Rectangle {
      id: errorBanner
      objectName: "libraryErrorBanner"
      visible: root.connected && root.activeError !== ""
      width: parent.width
      height: visible ? Math.max(24, errorBannerText.implicitHeight + 8) : 0
      radius: 7
      color: Qt.alpha(root.urgent, 0.15)
      border.width: 1
      border.color: Qt.alpha(root.urgent, 0.45)

      Text {
        id: errorBannerText
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.margins: 8
        anchors.verticalCenter: parent.verticalCenter
        text: root.activeError
        textFormat: Text.PlainText
        wrapMode: Text.WordWrap
        maximumLineCount: 2
        elide: Text.ElideRight
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: 10
      }
    }

    // Main virtualized content container
    Item {
      id: viewport
      width: parent.width
      height: Math.max(
        48,
        outerCol.height
          - (searchFilterRow.visible ? searchFilterRow.height + outerCol.spacing : 0)
          - (overflowBanner.visible ? overflowBanner.height + outerCol.spacing : 0)
          - (errorBanner.visible ? errorBanner.height + outerCol.spacing : 0)
      )

      // Loading indicator when list is currently empty
      Text {
        objectName: "libraryLoadingText"
        anchors.centerIn: parent
        visible: root.connected && root.activeLoading && root.effectiveItems.length === 0
        text: root.searchActive ? "Searching library…" : "Loading library…"
        textFormat: Text.PlainText
        color: Qt.alpha(root.foreground, 0.65)
        font.family: root.fontFamily
        font.pixelSize: 12
      }

      // Empty state
      Column {
        objectName: "libraryEmptyState"
        anchors.centerIn: parent
        width: Math.min(parent.width - 28, 320)
        spacing: 6
        visible: root.connected && !root.activeLoading && root.resultsCurrent && root.effectiveItems.length === 0

        Text {
          anchors.horizontalCenter: parent.horizontalCenter
          text: root.searchActive ? "󰍉" : root._iconForKind(root.activeTab === "folders" ? "folder" : root.activeTab.slice(0, -1))
          textFormat: Text.PlainText
          font.family: root.fontFamily
          font.pixelSize: 26
          color: Qt.alpha(root.foreground, 0.35)
        }

        Text {
          width: parent.width
          horizontalAlignment: Text.AlignHCenter
          text: root.searchActive
            ? ("No matches for \"" + (root.searchExecutedQuery || root.searchQuery) + "\"")
            : "Nothing here"
          textFormat: Text.PlainText
          elide: Text.ElideRight
          color: root.foreground
          font.family: root.fontFamily
          font.pixelSize: 13
          font.bold: true
        }

        Text {
          width: parent.width
          horizontalAlignment: Text.AlignHCenter
          wrapMode: Text.WordWrap
          text: root.searchActive
            ? "Try a broader artist, album, or title query."
            : "This MPD library view returned no items."
          textFormat: Text.PlainText
          color: Qt.alpha(root.foreground, 0.62)
          font.family: root.fontFamily
          font.pixelSize: 11
        }
      }

      // Virtualized ListView for Artists, Albums (List), Folders, Genres, Tracks, and Search
      ListView {
        id: libraryList
        objectName: "musicLibraryList"
        anchors.fill: parent
        visible: root.connected && root.resultsCurrent && !root.useAlbumGrid && root.effectiveItems.length > 0
        clip: true
        spacing: 2
        boundsBehavior: Flickable.StopAtBounds
        cacheBuffer: Math.min(Math.max(height * 2, 160), 720)
        model: (root.resultsCurrent && !root.useAlbumGrid) ? root.effectiveItems : []
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        onContentYChanged: {
          if (!root.destroying && !root.pendingScrollRestore && root.visible && root.resultsCurrent && !root.useAlbumGrid && root.effectiveItems.length > 0) {
            root.scrollPositionChanged(Math.max(0, contentY - originY))
          }
          if (root.useAlbumList) root.scheduleVisibleAlbumArtworkSync()
        }
        onOriginYChanged: if (root.useAlbumList) root.scheduleVisibleAlbumArtworkSync()
        onHeightChanged: if (root.useAlbumList) root.scheduleVisibleAlbumArtworkSync()
        onContentHeightChanged: if (root.useAlbumList) root.scheduleVisibleAlbumArtworkSync()
        onCountChanged: if (root.useAlbumList) root.scheduleVisibleAlbumArtworkSync()

        delegate: Rectangle {
          id: row
          required property var modelData
          required property int index

          readonly property bool isLibraryRowDelegate: true
          readonly property bool isSection: modelData.kind === "section"
          readonly property bool isTrack: modelData.kind === "track"
          readonly property bool isContainer: modelData.kind === "artist" || modelData.kind === "album" || modelData.kind === "genre" || modelData.kind === "folder"
          readonly property bool isAllTracks: modelData.kind === "all_tracks"
          readonly property bool isSelected: !isSection && root.selectedIndex === index
          readonly property string subtitleText: root._subtitleForItem(modelData)
          readonly property bool showAlbumThumb: root.useAlbumList && modelData.kind === "album"
          readonly property string artKey: showAlbumThumb ? Model.albumArtworkKey(row.modelData) : ""
          readonly property bool inViewport: root.visible
            && showAlbumThumb
            && root.resultsCurrent
            && libraryList.height > 0
            && (row.y + row.height > libraryList.contentY)
            && (row.y < libraryList.contentY + libraryList.height)
          readonly property string artUrl: (root.backend && row.inViewport && artKey !== "")
            ? root.backend.artworkUrlForKey(artKey, root.backend.artworkRevision)
            : ""

          Component.onCompleted: if (showAlbumThumb && root.useAlbumList) root.scheduleVisibleAlbumArtworkSync()
          onYChanged: if (showAlbumThumb && root.useAlbumList) root.scheduleVisibleAlbumArtworkSync()
          onHeightChanged: if (showAlbumThumb && root.useAlbumList) root.scheduleVisibleAlbumArtworkSync()
          onShowAlbumThumbChanged: if (showAlbumThumb && root.useAlbumList) root.scheduleVisibleAlbumArtworkSync()

          width: libraryList.width
          height: isSection ? 22 : (subtitleText !== "" ? 40 : 34)
          radius: isSection ? 0 : 8
          color: isSection
            ? "transparent"
            : isSelected
              ? Qt.alpha(root.foreground, rowMouse.containsMouse ? 0.16 : 0.12)
              : rowMouse.containsMouse
                ? Qt.alpha(root.foreground, 0.09)
                : "transparent"
          border.width: isSelected ? 1 : 0
          border.color: Qt.alpha(root.accent, 0.65)

          // Section header (Search "All" grouping)
          Text {
            visible: row.isSection
            anchors.left: parent.left
            anchors.leftMargin: 6
            anchors.verticalCenter: parent.verticalCenter
            text: row.modelData.name || ""
            textFormat: Text.PlainText
            color: Qt.alpha(root.foreground, 0.55)
            font.family: root.fontFamily
            font.pixelSize: 10
            font.bold: true
          }

          MouseArea {
            id: rowMouse
            visible: !row.isSection
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: {
              root.selectedIndex = row.index
              root.activateItem(row.modelData)
            }
          }

          // Compact lazy album artwork thumbnail for Albums list view (M8; fits inside 34px/40px row without increasing row height)
          Rectangle {
            id: listArtBox
            objectName: "albumListArtBox"
            visible: row.showAlbumThumb
            anchors.left: parent.left
            anchors.leftMargin: 6
            anchors.verticalCenter: parent.verticalCenter
            width: 28
            height: 28
            radius: 5
            color: Qt.alpha(root.foreground, 0.08)
            clip: true

            Image {
              id: listCover
              objectName: "albumListArtworkImage"
              anchors.fill: parent
              fillMode: Image.PreserveAspectCrop
              asynchronous: true
              cache: false
              sourceSize.width: 64
              sourceSize.height: 64
              source: row.artUrl
              onStatusChanged: {
                if (status === Image.Error && row.artUrl !== "" && root.backend && typeof root.backend.handleArtworkImageError === "function") {
                  root.backend.handleArtworkImageError(row.artKey, false)
                }
              }
            }

            Text {
              anchors.centerIn: parent
              visible: listCover.status !== Image.Ready
              text: "󰀥"
              textFormat: Text.PlainText
              font.family: root.fontFamily
              font.pixelSize: 13
              color: Qt.alpha(root.foreground, 0.55)
            }
          }

          // Leading icon or track number
          Text {
            id: leadIcon
            visible: !row.isSection && !row.showAlbumThumb
            anchors.left: parent.left
            anchors.leftMargin: 8
            anchors.verticalCenter: parent.verticalCenter
            width: 20
            horizontalAlignment: Text.AlignHCenter
            text: (row.isTrack && row.modelData.track) ? row.modelData.track : root._iconForKind(row.modelData.kind)
            textFormat: Text.PlainText
            elide: Text.ElideRight
            color: row.isAllTracks ? root.accent : Qt.alpha(root.foreground, 0.6)
            font.family: root.fontFamily
            font.pixelSize: (row.isTrack && row.modelData.track) ? 10 : 13
            font.features: ({ "tnum": 1 })
          }

          // Primary & secondary text
          Column {
            visible: !row.isSection
            anchors.left: row.showAlbumThumb ? listArtBox.right : leadIcon.right
            anchors.leftMargin: 8
            anchors.right: rowRight.left
            anchors.rightMargin: 6
            anchors.verticalCenter: parent.verticalCenter
            spacing: 1

            Text {
              width: parent.width
              text: row.modelData.name || row.modelData.title || Model.fallbackTitleFromUri(row.modelData.uri) || "Unknown"
              textFormat: Text.PlainText
              elide: Text.ElideRight
              color: row.isAllTracks ? root.accent : root.foreground
              font.family: root.fontFamily
              font.pixelSize: 12
              font.bold: row.isAllTracks
            }

            Text {
              width: parent.width
              visible: row.subtitleText !== ""
              text: row.subtitleText
              textFormat: Text.PlainText
              elide: Text.ElideRight
              color: Qt.alpha(root.foreground, 0.58)
              font.family: root.fontFamily
              font.pixelSize: 10
            }
          }

          // Right-side duration + Play Now / Play Next / Append controls
          Row {
            id: rowRight
            visible: !row.isSection
            anchors.right: parent.right
            anchors.rightMargin: 6
            anchors.verticalCenter: parent.verticalCenter
            spacing: 4
            z: 2

            Text {
              visible: row.isTrack && row.modelData.duration > 0
              anchors.verticalCenter: parent.verticalCenter
              text: Model.formatDuration(row.modelData.duration)
              textFormat: Text.PlainText
              color: Qt.alpha(root.foreground, 0.55)
              font.family: root.fontFamily
              font.pixelSize: 10
              font.features: ({ "tnum": 1 })
            }

            RowActionButton {
              objectName: "libraryItemPlayNow"
              visible: (row.isTrack || row.isContainer) && root.canPlayNow
              width: 22
              height: 22
              label: "󰐊"
              iconSize: 12
              tooltipText: "Play Now"
              accessibleName: "Play now: " + (row.modelData.displayName || row.modelData.name || row.modelData.title || "")
              onClicked: {
                if (!root.itemIsActionable(row.modelData)) return
                let origin = root._originContextForItem(row.modelData)
                if (row.isTrack && row.modelData.uri) {
                  root.playTrackNowRequested(row.modelData.uri, origin)
                } else {
                  let spec = root.containerSpecForItem(row.modelData)
                  if (spec) root.playContainerNowRequested(spec, origin)
                }
              }
            }

            RowActionButton {
              objectName: "libraryItemPlayNext"
              visible: (row.isTrack || row.isContainer) && root.canQueue
              width: 24
              height: 22
              label: "+1"
              iconSize: 9
              tooltipText: "Play Next"
              accessibleName: "Play next: " + (row.modelData.displayName || row.modelData.name || row.modelData.title || "")
              onClicked: {
                if (!root.itemIsActionable(row.modelData)) return
                let origin = root._originContextForItem(row.modelData)
                if (row.isTrack && row.modelData.uri) {
                  root.playTrackNextRequested(row.modelData.uri, origin)
                } else {
                  let spec = root.containerSpecForItem(row.modelData)
                  if (spec) root.playContainerNextRequested(spec, origin)
                }
              }
            }

            RowActionButton {
              objectName: "libraryItemAppend"
              visible: (row.isTrack || row.isContainer) && root.canQueue
              width: 22
              height: 22
              label: "+"
              iconSize: 13
              tooltipText: "Append to Queue"
              accessibleName: "Append to queue: " + (row.modelData.displayName || row.modelData.name || row.modelData.title || "")
              onClicked: {
                if (!root.itemIsActionable(row.modelData)) return
                let origin = root._originContextForItem(row.modelData)
                if (row.isTrack && row.modelData.uri) {
                  root.appendTrackRequested(row.modelData.uri, origin)
                } else {
                  let spec = root.containerSpecForItem(row.modelData)
                  if (spec) root.appendContainerRequested(spec, origin)
                }
              }
            }

            RowActionButton {
              objectName: "libraryItemAddPlaylist"
              visible: (row.isTrack || row.isContainer) && root.canAddToPlaylist
              width: 22
              height: 22
              label: "󰐑"
              iconSize: 12
              tooltipText: "Add to Playlist"
              accessibleName: "Add to playlist: " + (row.modelData.displayName || row.modelData.name || row.modelData.title || "")
              onClicked: {
                if (!root.itemIsActionable(row.modelData)) return
                let origin = root._originContextForItem(row.modelData)
                let lbl = String(row.modelData.displayName || row.modelData.name || row.modelData.title || "")
                if (row.isTrack && row.modelData.uri) {
                  root.addTrackToPlaylistRequested(row.modelData.uri, lbl, origin)
                } else {
                  let spec = root.containerSpecForItem(row.modelData)
                  if (spec) root.addContainerToPlaylistRequested(spec, lbl, origin)
                }
              }
            }

            Text {
              visible: row.isContainer || row.isAllTracks
              anchors.verticalCenter: parent.verticalCenter
              text: "›"
              textFormat: Text.PlainText
              color: Qt.alpha(root.foreground, 0.45)
              font.family: root.fontFamily
              font.pixelSize: 14
            }
          }

          Accessible.role: Accessible.ListItem
          Accessible.name: row.modelData.name || row.modelData.title || ""
        }
      }

      // Virtualized 3-column GridView for Albums grid layout (~140 px tiles; Section 4.2)
      GridView {
        id: albumGrid
        objectName: "musicAlbumGrid"
        anchors.fill: parent
        visible: root.connected && root.resultsCurrent && root.useAlbumGrid && root.effectiveItems.length > 0
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        cellWidth: Math.max(120, Math.floor(width / 3))
        cellHeight: 148
        cacheBuffer: Math.min(Math.max(height * 2, 160), 720)
        model: (root.resultsCurrent && root.useAlbumGrid) ? root.effectiveItems : []
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        onContentYChanged: {
          if (!root.destroying && !root.pendingScrollRestore && root.visible && root.resultsCurrent && root.useAlbumGrid && root.effectiveItems.length > 0) {
            root.scrollPositionChanged(Math.max(0, contentY - originY))
          }
          root.scheduleVisibleAlbumArtworkSync()
        }
        onOriginYChanged: root.scheduleVisibleAlbumArtworkSync()
        onHeightChanged: root.scheduleVisibleAlbumArtworkSync()
        onWidthChanged: root.scheduleVisibleAlbumArtworkSync()

        delegate: Item {
          id: tileWrap
          required property var modelData
          required property int index

          width: albumGrid.cellWidth
          height: albumGrid.cellHeight

          readonly property bool isSelected: root.selectedIndex === index
          readonly property string artKey: Model.albumArtworkKey(tileWrap.modelData)
          readonly property bool inViewport: root.visible
            && root.useAlbumGrid
            && root.resultsCurrent
            && albumGrid.height > 0
            && (tileWrap.y + tileWrap.height > albumGrid.contentY)
            && (tileWrap.y < albumGrid.contentY + albumGrid.height)
          readonly property string artUrl: (root.backend && tileWrap.inViewport && artKey !== "")
            ? root.backend.artworkUrlForKey(artKey, root.backend.artworkRevision)
            : ""
          readonly property bool artworkReady: tileCover.status === Image.Ready

          Rectangle {
            id: tileCard
            anchors.fill: parent
            anchors.margins: 3
            radius: 9
            color: tileWrap.isSelected
              ? Qt.alpha(root.accent, 0.2)
              : tileMouse.containsMouse
                ? Qt.alpha(root.foreground, 0.11)
                : Qt.alpha(root.foreground, 0.05)
            border.width: tileWrap.isSelected ? 1 : 0
            border.color: root.accent

            MouseArea {
              id: tileMouse
              anchors.fill: parent
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onClicked: {
                root.selectedIndex = tileWrap.index
                root.activateItem(tileWrap.modelData)
              }
            }

            // Lazy binary cover art (M7; visible tiles only, validated cached PNG thumbnails)
            Rectangle {
              id: artBox
              anchors.top: parent.top
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.margins: 6
              height: 82
              radius: 7
              color: Qt.alpha(root.foreground, 0.08)
              clip: true

              Image {
                id: tileCover
                objectName: "albumGridArtworkImage"
                anchors.fill: parent
                fillMode: Image.PreserveAspectCrop
                asynchronous: true
                cache: false
                sourceSize.width: 128
                sourceSize.height: 128
                source: tileWrap.artUrl
                onStatusChanged: {
                  if (status === Image.Error && tileWrap.artUrl !== "" && root.backend && typeof root.backend.handleArtworkImageError === "function") {
                    root.backend.handleArtworkImageError(tileWrap.artKey, false)
                  }
                }
              }

              Text {
                anchors.centerIn: parent
                visible: tileCover.status !== Image.Ready
                text: "󰝚"
                textFormat: Text.PlainText
                font.family: root.fontFamily
                font.pixelSize: 28
                color: Qt.alpha(root.foreground, 0.35)
              }

              // Quick Play Now / Play Next / Append controls on tile
              Row {
                anchors.right: parent.right
                anchors.bottom: parent.bottom
                anchors.margins: 4
                spacing: 3
                z: 2

                RowActionButton {
                  objectName: "albumGridPlayNow"
                  visible: root.canPlayNow
                  width: 22
                  height: 20
                  label: "󰐊"
                  iconSize: 11
                  tooltipText: "Play Now"
                  accessibleName: "Play album now: " + (tileWrap.modelData.displayName || tileWrap.modelData.name || "")
                  onClicked: {
                    if (!root.itemIsActionable(tileWrap.modelData)) return
                    let spec = root.containerSpecForItem(tileWrap.modelData)
                    if (spec) root.playContainerNowRequested(spec, root._originContextForItem(tileWrap.modelData))
                  }
                }

                RowActionButton {
                  objectName: "albumGridPlayNext"
                  visible: root.canQueue
                  width: 22
                  height: 20
                  label: "+1"
                  iconSize: 8
                  tooltipText: "Play Next"
                  accessibleName: "Play album next: " + (tileWrap.modelData.displayName || tileWrap.modelData.name || "")
                  onClicked: {
                    if (!root.itemIsActionable(tileWrap.modelData)) return
                    let spec = root.containerSpecForItem(tileWrap.modelData)
                    if (spec) root.playContainerNextRequested(spec, root._originContextForItem(tileWrap.modelData))
                  }
                }

                RowActionButton {
                  objectName: "albumGridAppend"
                  visible: root.canQueue
                  width: 20
                  height: 20
                  label: "+"
                  iconSize: 12
                  tooltipText: "Append to Queue"
                  accessibleName: "Append album: " + (tileWrap.modelData.displayName || tileWrap.modelData.name || "")
                  onClicked: {
                    if (!root.itemIsActionable(tileWrap.modelData)) return
                    let spec = root.containerSpecForItem(tileWrap.modelData)
                    if (spec) root.appendContainerRequested(spec, root._originContextForItem(tileWrap.modelData))
                  }
                }

                RowActionButton {
                  objectName: "albumGridAddPlaylist"
                  visible: root.canAddToPlaylist
                  width: 20
                  height: 20
                  label: "󰐑"
                  iconSize: 11
                  tooltipText: "Add to Playlist"
                  accessibleName: "Add album to playlist: " + (tileWrap.modelData.displayName || tileWrap.modelData.name || "")
                  onClicked: {
                    if (!root.itemIsActionable(tileWrap.modelData)) return
                    let spec = root.containerSpecForItem(tileWrap.modelData)
                    if (spec) {
                      let lbl = String(tileWrap.modelData.displayName || tileWrap.modelData.name || "")
                      root.addContainerToPlaylistRequested(spec, lbl, root._originContextForItem(tileWrap.modelData))
                    }
                  }
                }
              }
            }

            Column {
              anchors.top: artBox.bottom
              anchors.topMargin: 5
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.leftMargin: 7
              anchors.rightMargin: 7
              spacing: 1

              Text {
                width: parent.width
                text: tileWrap.modelData.displayName || tileWrap.modelData.name || "Unknown album"
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: root.foreground
                font.family: root.fontFamily
                font.pixelSize: 11
                font.bold: true
              }

              Text {
                width: parent.width
                text: tileWrap.modelData.displayAlbumArtist || tileWrap.modelData.displayArtist || tileWrap.modelData.albumArtist || tileWrap.modelData.artist || ""
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: Qt.alpha(root.foreground, 0.58)
                font.family: root.fontFamily
                font.pixelSize: 9
              }
            }

            Accessible.role: Accessible.ListItem
            Accessible.name: (tileWrap.modelData.name || "Album") + (tileWrap.modelData.artist ? ", " + tileWrap.modelData.artist : "")
          }
        }
      }
    }
  }

  component RowActionButton: Rectangle {
    id: rbtn
    property string label: ""
    property string tooltipText: ""
    property string accessibleName: ""
    property int iconSize: 11
    signal clicked()

    radius: 5
    color: rmouse.pressed
      ? Qt.alpha(root.accent, 0.42)
      : rmouse.containsMouse
        ? Qt.alpha(root.accent, 0.25)
        : Qt.alpha(root.foreground, 0.08)
    Behavior on color { ColorAnimation { duration: root.animDuration } }

    Text {
      anchors.centerIn: parent
      text: rbtn.label
      textFormat: Text.PlainText
      color: root.foreground
      font.family: root.fontFamily
      font.pixelSize: rbtn.iconSize
      font.bold: true
    }

    MouseArea {
      id: rmouse
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onClicked: rbtn.clicked()
    }

    Ui.PanelToolTip {
      objectName: "actionToolTip"
      visible: rbtn.visible && rbtn.enabled && rbtn.tooltipText !== "" && rmouse.containsMouse
      text: rbtn.tooltipText
      fontFamily: root.fontFamily
    }

    Accessible.role: Accessible.Button
    Accessible.name: rbtn.accessibleName || rbtn.label
  }
}
