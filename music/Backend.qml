pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Io
import ".." as Corner
import "../MediaModel.js" as MediaModel
import "Model.js" as Model

// Single-instance, visibility-scoped native MPD coordinator.
// Guarantees 0 MPD helper processes, 0 open MPD sockets, and 0 background
// polling once unpinned (after teardownGraceMs).
QtObject {
  id: root

  property bool destroying: false
  property bool enabled: true
  property bool surfacePinned: false
  property string activeView: "dashboard"
  property bool mediaCardVisible: true
  property bool musicSettingsVisible: false
  property bool rememberPosition: true
  property string defaultAlbumView: "list"

  readonly property bool musicPanelOpen: enabled && surfacePinned && activeView === "music"
  readonly property bool watchDemand: enabled && surfacePinned && (
    (activeView === "dashboard" && mediaCardVisible) ||
    activeView === "music" ||
    (activeView === "settings" && musicSettingsVisible)
  )
  function _desiredSubsystems() {
    if (!watchDemand) return []
    if (activeView === "music") return ["player", "mixer", "playlist", "stored_playlist", "database", "update", "output", "options"]
    if (activeView === "settings" && musicSettingsVisible) return ["mixer", "output", "update"]
    return ["player", "mixer", "playlist", "options", "update"]
  }

  readonly property var activeSubsystems: _desiredSubsystems()

  // Overridable paths/timings for isolated automated tests.
  property string clientPath: decodeURIComponent(String(Qt.resolvedUrl("mpd_client.py")).replace(/^file:\/\//, ""))
  property string frontendProbePath: decodeURIComponent(String(Qt.resolvedUrl("frontend_probe.py")).replace(/^file:\/\//, ""))
  property string endpointOverride: ""
  property bool dryRunExternalLaunch: false
  property int teardownGraceMs: Model.TEARDOWN_GRACE_MS
  property var backoffScheduleMs: Model.RECONNECT_BACKOFF_MS
  property int watchKillDelayMs: 1500
  property int actionTimeoutMs: 5000
  property int batchActionTimeoutMs: 10000
  property int queryTimeoutMs: 8000
  property int reconcileTimeoutMs: 5000
  property int maxActionQueue: 16
  property int queuePageSize: Model.QUEUE_PAGE_SIZE
  property int libraryPageSize: Model.LIBRARY_PAGE_SIZE
  property int playlistPageSize: Model.PLAYLIST_PAGE_SIZE
  property int maxNonWindowedItems: Model.MAX_NON_WINDOWED_ITEMS
  property int maxPlaylistVerifyEntries: Model.MAX_NON_WINDOWED_ITEMS
  property int maxQueueConsistencyRetries: 2
  property int maxPlaylistConsistencyRetries: 2
  property int maxPrioScanPages: 20
  property string mpdArtCacheDir: ""
  property string artworkDecoder: "auto"
  property int artworkTimeoutMs: Model.ARTWORK_PROCESS_TIMEOUT_MS
  property real artworkTransferTimeoutSec: Model.ARTWORK_TRANSFER_TIMEOUT_SEC
  property int maxArtworkCacheEntries: Model.ARTWORK_MAX_CACHE_ENTRIES
  property int maxArtworkNegativeEntries: Model.ARTWORK_MAX_NEGATIVE_ENTRIES
  property int maxPendingArtworkRequests: Model.ARTWORK_MAX_PENDING_REQUESTS
  property bool dashboardArtworkVisible: false
  readonly property string effectiveMpdArtCacheDir: {
    if (mpdArtCacheDir !== "") return mpdArtCacheDir
    var base = Quickshell.env("XDG_CACHE_HOME") || (Quickshell.env("HOME") + "/.cache")
    return base + "/omarchy-corner/mpd-art"
  }
  readonly property bool currentArtworkDemand: enabled && surfacePinned && (
    musicPanelOpen ||
    (activeView === "dashboard" && mediaCardVisible && dashboardArtworkVisible)
  )
  readonly property bool artworkSupported: !(capabilities && capabilities.readpicture === false && capabilities.albumart === false)

  // Bounded MPD artwork state (M7; DEC-07, REQ-SEC-05, REQ-SEC-08, REQ-PERF-01).
  property string currentSongArtworkUrl: ""
  property int artworkRevision: 0
  property var _artworkCacheMap: ({})
  property var _artworkCacheOrder: []
  property var _artworkNegativeCache: ({})
  property var _artworkNegativeOrder: []
  property var _artworkImageRetried: ({})
  property string _artworkCacheEndpointId: ""
  property int _artworkGeneration: 0
  property int _artworkNavGeneration: 0
  property var _artSlotMeta: [null, null]
  property var _artPendingQueue: []
  property var _visibleAlbumKeys: ({})
  property string _visibleAlbumContextKey: ""
  property int artworkRequestCount: 0
  property int artworkMaxConcurrentObserved: 0
  property int artworkRejectedStaleCount: 0
  property int artworkRejectedPathCount: 0

  // Reactive connection and playback state.
  property bool available: false
  property bool connected: false
  property string endpointId: ""
  property string endpointLabel: ""
  property string protocolVersion: ""
  property var capabilities: ({})
  property var tagtypes: []
  property var status: Model.emptyStatus()
  property var currentSong: Model.emptySong()
  property var outputs: []
  property int connectionGeneration: 0
  property string lastError: ""
  property int stateRevision: 0
  property int reconnectAttempt: 0
  property double statusSyncedAtMs: 0
  property real interpolatedElapsed: 0
  property bool updateRequestPending: false
  property int pendingUpdateToken: 0
  property bool awaitingUpdateReconcile: false
  property var detectedFrontends: []
  property string frontendLaunchError: ""
  property var lastLaunchedArgv: []
  property var verifiedBridgeMatches: ({})

  // Bounded queue view state (released immediately when Music panel closes).
  property var queueItems: []
  property int queueTotalLength: 0
  property int queueStart: 0
  property int queueEnd: 0
  property bool queueHasMore: false
  property int queuePlaylistVersion: -1
  property bool queueLoading: false
  property int queueRevision: 0
  property int queueConsistencyRejectCount: 0
  property string queueNotice: ""
  property bool queueNoticeIsError: false

  // Bounded library & global search state (M5; released immediately when Music panel closes).
  property var libraryItems: []
  property string libraryViewKind: ""
  property int libraryStart: 0
  property int libraryEnd: 0
  property bool libraryHasMore: false
  property bool libraryTruncated: false
  property string libraryWarning: ""
  property bool libraryWindowed: false
  property bool libraryLoading: false
  property string libraryError: ""
  property int libraryRevision: 0
  property string libraryResultContextKey: ""
  property var libraryResultContext: null

  property var searchTracks: []
  property var searchArtists: []
  property var searchAlbums: []
  property int searchStart: 0
  property int searchEnd: 0
  property bool searchHasMore: false
  property bool searchTruncated: false
  property string searchWarning: ""
  property bool searchLoading: false
  property string searchError: ""
  property int searchRevision: 0
  property string searchExecutedQuery: ""
  property string searchResultContextKey: ""
  property var searchResultContext: null

  // Bounded stored playlist state (M6; released immediately when Music panel closes).
  property var playlistItems: []
  property bool playlistListLoading: false
  property bool playlistListTruncated: false
  property string playlistListWarning: ""
  property string playlistListError: ""
  property int playlistListRevision: 0
  property string playlistListContextKey: ""

  property var playlistTracks: []
  property string playlistDetailName: ""
  property string playlistDetailDisplayName: ""
  property int playlistDetailStart: 0
  property int playlistDetailEnd: 0
  property int playlistDetailTotalLength: -1
  property bool playlistDetailHasMore: false
  property bool playlistDetailTruncated: false
  property string playlistDetailWarning: ""
  property bool playlistDetailWindowed: false
  property string playlistDetailFingerprint: ""
  property bool playlistDetailVerifiable: false
  property string playlistDetailEditDisabledReason: ""
  property bool playlistDetailLoading: false
  property string playlistDetailError: ""
  property int playlistDetailRevision: 0
  property string playlistDetailContextKey: ""
  property var playlistDetailContext: null
  property int playlistConsistencyRejectCount: 0

  // Bounded session navigation state (REQ-UI-07, REQ-PERF-01).
  property string sessionActiveTab: "queue"
  property var sessionBreadcrumbStack: []
  readonly property string activePlaylistName: (sessionActiveTab === "playlists"
    && Array.isArray(sessionBreadcrumbStack)
    && sessionBreadcrumbStack.length > 0
    && sessionBreadcrumbStack[0]
    && sessionBreadcrumbStack[0].kind === "playlist")
    ? String(sessionBreadcrumbStack[0].value || "")
    : ""
  readonly property string activePlaylistDisplayName: (sessionActiveTab === "playlists"
    && Array.isArray(sessionBreadcrumbStack)
    && sessionBreadcrumbStack.length > 0
    && sessionBreadcrumbStack[0]
    && sessionBreadcrumbStack[0].kind === "playlist")
    ? String(sessionBreadcrumbStack[0].label || sessionBreadcrumbStack[0].value || "")
    : ""
  property string sessionAlbumLayoutMode: ""
  readonly property string effectiveAlbumLayoutMode: (sessionAlbumLayoutMode === "grid" || sessionAlbumLayoutMode === "list")
    ? sessionAlbumLayoutMode
    : (defaultAlbumView === "grid" ? "grid" : "list")
  property var sessionScrollOffsets: ({})
  property var sessionPageStarts: ({})
  property string sessionSearchQuery: ""

  readonly property string currentLibraryContextKey: (sessionReady && Model.LIBRARY_TABS.indexOf(sessionActiveTab) >= 0)
    ? Model.libraryContextKey(sessionActiveTab, sessionBreadcrumbStack, sessionPageStartFor(sessionActiveTab), endpointId, connectionGeneration)
    : ""
  readonly property string currentSearchContextKey: (sessionReady && sessionSearchQuery.trim() !== "")
    ? Model.searchContextKey(sessionSearchQuery.trim(), sessionPageStartFor("search"), endpointId, connectionGeneration)
    : ""
  readonly property string currentPlaylistListContextKey: sessionReady
    ? Model.playlistsContextKey([], 0, endpointId, connectionGeneration)
    : ""
  readonly property string currentPlaylistDetailContextKey: (sessionReady && sessionActiveTab === "playlists" && activePlaylistName !== "")
    ? Model.playlistsContextKey(sessionBreadcrumbStack, sessionPageStartFor("playlists"), endpointId, connectionGeneration)
    : ""
  readonly property bool libraryResultsCurrent: sessionReady && !libraryLoading && libraryResultContextKey !== "" && libraryResultContextKey === currentLibraryContextKey
  readonly property bool searchResultsCurrent: sessionReady && !searchLoading && searchResultContextKey !== "" && searchResultContextKey === currentSearchContextKey
  readonly property bool playlistListCurrent: sessionReady && !playlistListLoading && playlistListContextKey !== "" && playlistListContextKey === currentPlaylistListContextKey
  readonly property bool playlistDetailCurrent: sessionReady && !playlistDetailLoading && playlistDetailContextKey !== "" && playlistDetailContextKey === currentPlaylistDetailContextKey && playlistDetailName === activePlaylistName

  // Diagnostic / test-observable properties.
  readonly property bool watching: watchProc.running
  readonly property bool sessionReady: enabled && connected && endpointId !== "" && connectionGeneration > 0 && snapshotGeneration === connectionGeneration
  readonly property bool actionBusy: actionProc.busy || actionAwaitingCompletion || actionQueue.length > 0
  readonly property bool queryBusy: queryProc.busy
  readonly property bool libraryBusy: libraryProc.busy
  readonly property bool playlistBusy: playlistProc.busy
  readonly property bool reconcileBusy: reconcileProc.busy
  readonly property int activeArtworkJobs: (artProc0.busy ? 1 : 0) + (artProc1.busy ? 1 : 0)
  readonly property int pendingArtworkCount: _artPendingQueue.length
  readonly property int artworkCacheCount: _artworkCacheOrder.length
  readonly property int artworkNegativeCacheCount: _artworkNegativeOrder.length
  readonly property bool currentArtworkLoading: !!((_artSlotMeta[0] && _artSlotMeta[0].kind === "current") || (_artSlotMeta[1] && _artSlotMeta[1].kind === "current"))
  readonly property bool currentArtworkRequested: currentSongArtworkUrl !== "" || currentArtworkLoading
  readonly property int queuedActionCount: actionQueue.length
  readonly property bool libraryUpdating: (status && status.updatingDb > 0) || updateRequestPending
  readonly property string libraryUpdateStatus: Model.libraryUpdateStatusText(status, updateRequestPending)
  readonly property var playerAdapter: connected ? mpdAdapterObj : null

  // Internal watch & RPC coordination state.
  property int snapshotGeneration: 0
  property int activeWatchGeneration: 0
  property string activeSubsystemsKey: ""
  property bool watchIntentionalStop: false
  property bool watchTermSent: false
  property bool watchKillSent: false
  property bool watchRestartPending: false
  property bool actionAwaitingCompletion: false
  property var actionQueue: []
  property var activeActionMeta: null
  property var activeReconcileMeta: null
  readonly property int maxBridgeCorrelationRecords: 8
  property int queryGeneration: 0
  property var activeQueryMeta: null
  property int libraryQueryGeneration: 0
  property var activeLibraryQueryMeta: null
  property int playlistQueryGeneration: 0
  property var activePlaylistQueryMeta: null
  property var _activeBridgeTokens: ({})
  property var _probedBridgeKeys: ({})
  property var _pendingBridgeProbes: []
  property var activeBridgeProbeMeta: null
  property int _queueConsistencyRetries: 0
  property int _playlistConsistencyRetries: 0
  property int _lastSongId: -1
  property string _lastSongUri: ""

  signal actionCompleted(bool ok, string outcome, string actionName, string errorText)
  signal queueUpdated(int playlistVersion, int totalLength)
  signal libraryUpdated(string tab, string viewKind, int itemCount)
  signal searchUpdated(string query, int trackCount)
  signal playlistsUpdated(int playlistCount)
  signal playlistDetailUpdated(string playlistName, int trackCount)
  signal playlistMutationCompleted(bool ok, string actionName, string playlistName, string errorText)
  signal storedPlaylistsChanged()
  signal saveQueueCompleted(bool ok, string playlistName, bool replaced, string errorText)
  signal saveQueueConflict(string playlistName, bool canReplace, string message)
  signal externalFrontendLaunched(var argv)
  signal externalFrontendLaunchFailed(string errorText)

  function setQueueNotice(text, isError) {
    queueNotice = Model.sanitizeString(text, 240)
    queueNoticeIsError = !!isError
  }

  function clearQueueNotice() {
    queueNotice = ""
    queueNoticeIsError = false
  }

  function _clearLibraryResults(cancelInFlight) {
    if (cancelInFlight) {
      if (!activeLibraryQueryMeta || activeLibraryQueryMeta.kind === "browse") {
        libraryQueryGeneration += 1
        activeLibraryQueryMeta = null
        libraryLoading = false
        libraryProc.cancel()
      }
    }
    libraryItems = []
    libraryViewKind = ""
    libraryStart = 0
    libraryEnd = 0
    libraryHasMore = false
    libraryTruncated = false
    libraryWarning = ""
    libraryWindowed = false
    libraryError = ""
    libraryResultContextKey = ""
    libraryResultContext = null
  }

  function _clearSearchState(cancelInFlight) {
    if (cancelInFlight && activeLibraryQueryMeta && activeLibraryQueryMeta.kind === "search") {
      libraryQueryGeneration += 1
      activeLibraryQueryMeta = null
      libraryProc.cancel()
    }
    searchTracks = []
    searchArtists = []
    searchAlbums = []
    searchStart = 0
    searchEnd = 0
    searchHasMore = false
    searchTruncated = false
    searchWarning = ""
    searchLoading = false
    searchError = ""
    searchExecutedQuery = ""
    searchResultContextKey = ""
    searchResultContext = null
  }

  function _clearPlaylistListState(cancelInFlight) {
    if (cancelInFlight && activePlaylistQueryMeta && activePlaylistQueryMeta.kind === "playlists") {
      playlistQueryGeneration += 1
      activePlaylistQueryMeta = null
      playlistListLoading = false
      playlistProc.cancel()
    }
    playlistItems = []
    playlistListTruncated = false
    playlistListWarning = ""
    playlistListError = ""
    playlistListContextKey = ""
  }

  function _clearPlaylistDetailState(cancelInFlight) {
    if (cancelInFlight && activePlaylistQueryMeta && activePlaylistQueryMeta.kind === "playlist_tracks") {
      playlistQueryGeneration += 1
      activePlaylistQueryMeta = null
      _playlistConsistencyRetries = 0
      playlistDetailLoading = false
      playlistProc.cancel()
    }
    playlistTracks = []
    playlistDetailName = ""
    playlistDetailDisplayName = ""
    playlistDetailStart = 0
    playlistDetailEnd = 0
    playlistDetailTotalLength = -1
    playlistDetailHasMore = false
    playlistDetailTruncated = false
    playlistDetailWarning = ""
    playlistDetailWindowed = false
    playlistDetailFingerprint = ""
    playlistDetailVerifiable = false
    playlistDetailEditDisabledReason = ""
    playlistDetailError = ""
    playlistDetailContextKey = ""
    playlistDetailContext = null
  }

  function releasePlaylistListIfUnused() {
    if (sessionActiveTab !== "playlists") {
      _clearPlaylistListState(true)
    }
  }

  function releasePanelData() {
    queryGeneration += 1
    activeQueryMeta = null
    _queueConsistencyRetries = 0
    queueLoading = false
    queryProc.cancel()
    queueItems = []
    queueStart = 0
    queueEnd = 0
    queueHasMore = false
    queuePlaylistVersion = -1

    libraryQueryGeneration += 1
    activeLibraryQueryMeta = null
    libraryLoading = false
    searchLoading = false
    libraryProc.cancel()
    _clearLibraryResults(false)
    _clearSearchState(false)

    playlistQueryGeneration += 1
    activePlaylistQueryMeta = null
    _playlistConsistencyRetries = 0
    playlistListLoading = false
    playlistDetailLoading = false
    playlistProc.cancel()
    _clearPlaylistListState(false)
    _clearPlaylistDetailState(false)
    cancelNavigationArtwork()
    if (!currentArtworkDemand) {
      cancelCurrentArtwork()
    }
  }

  function resetSessionNavigation() {
    sessionActiveTab = "queue"
    sessionBreadcrumbStack = []
    sessionAlbumLayoutMode = ""
    sessionScrollOffsets = ({})
    sessionPageStarts = ({})
    sessionSearchQuery = ""
  }

  function sessionPageStartFor(viewKey) {
    if (!sessionPageStarts || typeof sessionPageStarts !== "object") return 0
    let v = sessionPageStarts[viewKey]
    return typeof v === "number" && isFinite(v) && v > 0 ? Math.trunc(v) : 0
  }

  function setSessionPageStart(viewKey, startOffset) {
    if (Model.SESSION_VIEW_KEYS.indexOf(viewKey) < 0) return
    let next = Object.assign({}, sessionPageStarts)
    next[viewKey] = Math.max(0, Model.finiteInt(startOffset, 0))
    let clean = Model.sanitizeSessionState({ pageStarts: next }, defaultAlbumView)
    sessionPageStarts = clean.pageStarts
  }

  function setSessionTab(tab) {
    if (Model.MUSIC_TABS.indexOf(tab) < 0) return
    let changed = sessionActiveTab !== tab
    let prevTab = sessionActiveTab
    let hadBreadcrumbs = Array.isArray(sessionBreadcrumbStack) && sessionBreadcrumbStack.length > 0
    sessionActiveTab = tab
    if (changed) {
      sessionBreadcrumbStack = []
      if (hadBreadcrumbs && (Model.LIBRARY_TABS.indexOf(prevTab) >= 0 || prevTab === "playlists")) {
        setSessionPageStart(prevTab, 0)
        setSessionScrollOffset(prevTab, 0)
      }
      _clearLibraryResults(true)
      cancelNavigationArtwork()
      if (tab !== "playlists") {
        playlistQueryGeneration += 1
        activePlaylistQueryMeta = null
        _playlistConsistencyRetries = 0
        playlistListLoading = false
        playlistDetailLoading = false
        playlistProc.cancel()
        _clearPlaylistListState(false)
        _clearPlaylistDetailState(false)
      }
      if (tab !== "queue") {
        queryGeneration += 1
        activeQueryMeta = null
        _queueConsistencyRetries = 0
        queueLoading = false
        queryProc.cancel()
        queueItems = []
        queueStart = 0
        queueEnd = 0
        queueHasMore = false
        queuePlaylistVersion = -1
      }
      if (musicPanelOpen && sessionReady && sessionSearchQuery.trim() === "") {
        if (tab === "queue") {
          fetchQueue(sessionPageStartFor("queue"))
        } else if (Model.LIBRARY_TABS.indexOf(tab) >= 0) {
          fetchLibraryView(sessionPageStartFor(tab))
        } else if (tab === "playlists") {
          fetchPlaylists()
        }
      }
    }
  }

  function setSessionBreadcrumbs(stack) {
    let clean = Model.sanitizeSessionState({ breadcrumbStack: stack }, defaultAlbumView)
    sessionBreadcrumbStack = clean.breadcrumbStack
  }

  function openPlaylist(rawName, displayLabel) {
    let exactName = Model.validateExistingPlaylistName(String(rawName || ""))
    if (!exactName) return false
    if (sessionActiveTab !== "playlists") {
      setSessionTab("playlists")
    }
    _clearPlaylistDetailState(true)
    setSessionPageStart("playlists", 0)
    setSessionScrollOffset("playlists", 0)
    setSessionBreadcrumbs([{
      kind: "playlist",
      value: exactName,
      label: Model.sanitizeString(displayLabel || exactName, 128) || Model.sanitizeString(exactName, 128)
    }])
    if (musicPanelOpen && sessionReady && sessionSearchQuery.trim() === "") {
      fetchPlaylistTracks(exactName, 0)
    }
    return true
  }

  function navigateBreadcrumbPush(entry) {
    if (Model.LIBRARY_TABS.indexOf(sessionActiveTab) < 0) return false
    if (!entry || typeof entry !== "object") return false
    let cur = Array.isArray(sessionBreadcrumbStack) ? sessionBreadcrumbStack.slice() : []
    if (cur.length >= Model.MAX_BREADCRUMB_DEPTH) return false
    cur.push(entry)
    _clearLibraryResults(true)
    cancelNavigationArtwork()
    setSessionPageStart(sessionActiveTab, 0)
    setSessionScrollOffset(sessionActiveTab, 0)
    setSessionBreadcrumbs(cur)
    if (musicPanelOpen && sessionReady && sessionSearchQuery.trim() === "") {
      fetchLibraryView(0)
    }
    return true
  }

  function navigateBreadcrumbTo(depth) {
    if (sessionActiveTab === "playlists") {
      let curP = Array.isArray(sessionBreadcrumbStack) ? sessionBreadcrumbStack : []
      let targetP = Math.max(0, Math.min(curP.length, Model.finiteInt(depth, 0)))
      if (targetP === 0) {
        if (curP.length === 0 && playlistListCurrent && !playlistListError) return false
        _clearPlaylistDetailState(true)
        setSessionPageStart("playlists", 0)
        setSessionScrollOffset("playlists", 0)
        setSessionBreadcrumbs([])
        if (musicPanelOpen && sessionReady && sessionSearchQuery.trim() === "") {
          fetchPlaylists()
        }
        return true
      }
      return false
    }
    if (Model.LIBRARY_TABS.indexOf(sessionActiveTab) < 0) return false
    let cur = Array.isArray(sessionBreadcrumbStack) ? sessionBreadcrumbStack : []
    let targetDepth = Math.max(0, Math.min(cur.length, Model.finiteInt(depth, 0)))
    if (targetDepth === cur.length && libraryResultsCurrent && libraryItems.length > 0 && !libraryError) return false
    _clearLibraryResults(true)
    cancelNavigationArtwork()
    setSessionPageStart(sessionActiveTab, 0)
    setSessionScrollOffset(sessionActiveTab, 0)
    setSessionBreadcrumbs(cur.slice(0, targetDepth))
    if (musicPanelOpen && sessionReady && sessionSearchQuery.trim() === "") {
      fetchLibraryView(0)
    }
    return true
  }

  function navigateBreadcrumbUp() {
    if (!Array.isArray(sessionBreadcrumbStack) || sessionBreadcrumbStack.length === 0) return false
    return navigateBreadcrumbTo(sessionBreadcrumbStack.length - 1)
  }

  function navigateToFolder(folderUri) {
    if (sessionActiveTab !== "folders") return false
    let crumbs = Model.buildFolderBreadcrumbs(folderUri)
    if (crumbs.length === 0) return false
    _clearLibraryResults(true)
    cancelNavigationArtwork()
    setSessionPageStart("folders", 0)
    setSessionScrollOffset("folders", 0)
    setSessionBreadcrumbs(crumbs)
    if (musicPanelOpen && sessionReady && sessionSearchQuery.trim() === "") {
      fetchLibraryView(0)
    }
    return true
  }

  function jumpToLibraryTarget(tab, stack) {
    if (Model.LIBRARY_TABS.indexOf(tab) < 0) return false
    clearSearchResults()
    sessionSearchQuery = ""
    setSessionPageStart("search", 0)
    setSessionScrollOffset("search", 0)
    if (sessionActiveTab === "queue") {
      queryGeneration += 1
      activeQueryMeta = null
      _queueConsistencyRetries = 0
      queueLoading = false
      queryProc.cancel()
      queueItems = []
      queueStart = 0
      queueEnd = 0
      queueHasMore = false
      queuePlaylistVersion = -1
    }
    sessionActiveTab = tab
    _clearLibraryResults(true)
    cancelNavigationArtwork()
    setSessionPageStart(tab, 0)
    setSessionScrollOffset(tab, 0)
    setSessionBreadcrumbs(Array.isArray(stack) ? stack : [])
    if (musicPanelOpen && sessionReady) {
      fetchLibraryView(0)
    }
    return true
  }

  function setSessionAlbumLayout(mode) {
    if (mode !== "list" && mode !== "grid") return
    sessionAlbumLayoutMode = mode
  }

  function setSessionScrollOffset(viewKey, offsetY) {
    if (Model.SESSION_VIEW_KEYS.indexOf(viewKey) < 0) return
    let next = Object.assign({}, sessionScrollOffsets)
    next[viewKey] = Math.max(0, Model.finiteNumber(offsetY, 0))
    let clean = Model.sanitizeSessionState({ scrollOffsets: next }, defaultAlbumView)
    sessionScrollOffsets = clean.scrollOffsets
  }

  function setSessionSearchQuery(text) {
    let clean = Model.sanitizeSessionState({ searchQuery: String(text || "") }, defaultAlbumView)
    let prevTrimmed = sessionSearchQuery.trim()
    let nextTrimmed = clean.searchQuery.trim()
    if (prevTrimmed !== nextTrimmed) {
      // Immediately invalidate prior search results during debounce & pending queries (Finding 2).
      _clearSearchState(true)
      if (nextTrimmed !== "") cancelNavigationArtwork()
      setSessionPageStart("search", 0)
      setSessionScrollOffset("search", 0)
    }
    sessionSearchQuery = clean.searchQuery
  }

  function _pruneObjectCap(obj, cap) {
    let keys = Object.keys(obj)
    if (keys.length <= cap) return obj
    let trimmed = ({})
    let start = keys.length - cap
    for (let i = start; i < keys.length; i++) {
      trimmed[keys[i]] = obj[keys[i]]
    }
    return trimmed
  }

  function _resetBridgeCorrelation() {
    verifiedBridgeMatches = ({})
    _activeBridgeTokens = ({})
    _probedBridgeKeys = ({})
    _pendingBridgeProbes = []
    activeBridgeProbeMeta = null
    bridgeProbeProc.cancel()
  }

  function invalidateBridgeCorrelation(dbusName) {
    let name = String(dbusName || "").trim()
    if (!name) return
    if (verifiedBridgeMatches && verifiedBridgeMatches[name] !== undefined) {
      let nextMatches = Object.assign({}, verifiedBridgeMatches)
      delete nextMatches[name]
      verifiedBridgeMatches = nextMatches
    }
    if (_activeBridgeTokens && _activeBridgeTokens[name] !== undefined) {
      let nextToks = Object.assign({}, _activeBridgeTokens)
      delete nextToks[name]
      _activeBridgeTokens = nextToks
    }
    let nextProbed = ({})
    let probedKeys = Object.keys(_probedBridgeKeys || ({}))
    let needle = "|" + name + "|"
    for (let i = 0; i < probedKeys.length; i++) {
      let pk = probedKeys[i]
      if (pk.indexOf(needle) < 0) nextProbed[pk] = _probedBridgeKeys[pk]
    }
    _probedBridgeKeys = nextProbed
    if (_pendingBridgeProbes.length > 0) {
      _pendingBridgeProbes = _pendingBridgeProbes.filter(function(item) {
        return item && item.busName !== name
      })
    }
    if (activeBridgeProbeMeta && activeBridgeProbeMeta.busName === name) {
      activeBridgeProbeMeta = null
      bridgeProbeProc.cancel()
    }
  }

  function syncActiveBridgeInstances(activeTokensMap) {
    let incoming = (activeTokensMap && typeof activeTokensMap === "object" && !Array.isArray(activeTokensMap))
      ? activeTokensMap
      : ({})
    let prevKeys = Object.keys(_activeBridgeTokens || ({}))
    let matchKeys = Object.keys(verifiedBridgeMatches || ({}))
    let seen = ({})
    for (let i = 0; i < prevKeys.length; i++) seen[prevKeys[i]] = true
    for (let j = 0; j < matchKeys.length; j++) seen[matchKeys[j]] = true

    let checkKeys = Object.keys(seen)
    for (let k = 0; k < checkKeys.length; k++) {
      let bn = checkKeys[k]
      let nextTok = incoming[bn] !== undefined ? String(incoming[bn] || "") : null
      let prevTok = _activeBridgeTokens[bn] !== undefined ? String(_activeBridgeTokens[bn] || "") : null
      if (nextTok === null || (prevTok !== null && prevTok !== nextTok)) {
        invalidateBridgeCorrelation(bn)
      }
    }

    let bounded = ({})
    let inKeys = Object.keys(incoming)
    let lim = Math.min(inKeys.length, maxBridgeCorrelationRecords)
    for (let m = 0; m < lim; m++) {
      let key = inKeys[m]
      if (key) bounded[key] = String(incoming[key] || "")
    }
    _activeBridgeTokens = bounded
  }

  function requestBridgeCorrelation(dbusName, instanceToken) {
    if (destroying || !sessionReady) return false
    let name = String(dbusName || "").trim()
    if (!/^org\.mpris\.MediaPlayer2\.[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*$/.test(name)) return false
    let tok = String(instanceToken || "")
    let prevTok = _activeBridgeTokens[name] !== undefined ? String(_activeBridgeTokens[name] || "") : null
    if (prevTok !== null && prevTok !== tok) {
      invalidateBridgeCorrelation(name)
    }
    let nextToks = Object.assign({}, _activeBridgeTokens)
    nextToks[name] = tok
    _activeBridgeTokens = _pruneObjectCap(nextToks, maxBridgeCorrelationRecords)

    let probeKey = endpointId + "|" + String(connectionGeneration) + "|" + name + "|" + tok
    if (_probedBridgeKeys[probeKey]) return false
    let nextKeys = Object.assign({}, _probedBridgeKeys)
    nextKeys[probeKey] = true
    _probedBridgeKeys = _pruneObjectCap(nextKeys, maxBridgeCorrelationRecords * 2)

    if (_pendingBridgeProbes.length >= 4) return false
    let nextQueue = _pendingBridgeProbes.filter(function(item) {
      return item && !(item.busName === name && item.instanceToken === tok)
    })
    nextQueue.push({
      busName: name,
      instanceToken: tok,
      endpointId: endpointId,
      generation: connectionGeneration
    })
    _pendingBridgeProbes = nextQueue
    _drainBridgeProbeQueue()
    return true
  }

  function _drainBridgeProbeQueue() {
    if (destroying || !sessionReady || bridgeProbeProc.busy || activeBridgeProbeMeta !== null) return
    while (_pendingBridgeProbes.length > 0) {
      let queue = _pendingBridgeProbes.slice()
      let next = queue.shift()
      _pendingBridgeProbes = queue
      if (!next || next.endpointId !== endpointId || next.generation !== connectionGeneration) continue
      let curTok = _activeBridgeTokens[next.busName]
      if (curTok === undefined || String(curTok) !== String(next.instanceToken || "")) continue
      activeBridgeProbeMeta = next
      bridgeProbeProc.startCommand([
        "python3", "-B",
        clientPath,
        "call",
        "--endpoint", next.endpointId,
        "--generation", String(next.generation),
        "--timeout", "2.0",
        "--bus-name", next.busName,
        "correlate_bridge"
      ], false)
      return
    }
  }

  function _invalidateSession(clearAvailability, errorText) {
    connectionGeneration += 1
    snapshotGeneration = 0
    connected = false
    if (clearAvailability) available = false
    endpointId = ""
    endpointLabel = ""
    protocolVersion = ""
    capabilities = ({})
    tagtypes = []
    outputs = []
    actionQueue = []
    activeActionMeta = null
    activeReconcileMeta = null
    actionAwaitingCompletion = false
    pendingUpdateToken += 1
    updateRequestPending = false
    awaitingUpdateReconcile = false
    actionProc.cancel()
    reconcileProc.cancel()
    _resetBridgeCorrelation()
    cancelAllArtworkRequests()
    currentSongArtworkUrl = ""
    releasePanelData()
    queueTotalLength = 0
    status = Model.normalizeStatus({}, {
      connected: false,
      available: available,
      error: errorText || ""
    })
    currentSong = Model.emptySong()
    interpolatedElapsed = 0
    statusSyncedAtMs = 0
    _lastSongId = -1
    _lastSongUri = ""
    if (errorText !== undefined) lastError = Model.sanitizeString(errorText, 240)
    stateRevision += 1
  }

  function _applyStatusAndSong(rawStatus, rawSong, epId, epLabel, protoVer) {
    var nextStatus = Model.normalizeStatus(rawStatus, {
      connected: true,
      available: true,
      endpointId: epId || endpointId,
      endpointLabel: epLabel || endpointLabel,
      protocolVersion: protoVer || protocolVersion,
      setvolSupported: capabilities.setvol !== false
    })
    var nextSong = Model.normalizeSong(rawSong)
    var prevId = _lastSongId
    var prevUri = _lastSongUri

    status = nextStatus
    currentSong = nextSong
    queueTotalLength = nextStatus.playlistLength
    statusSyncedAtMs = Date.now()
    interpolatedElapsed = nextStatus.elapsed
    _lastSongId = nextSong.id
    _lastSongUri = nextSong.uri
    stateRevision += 1

    if (prevId !== nextSong.id || prevUri !== nextSong.uri) {
      mpdAdapterObj.trackChanged()
      _syncCurrentArtworkForSong(nextSong)
    }
  }

  // --------------------------------------------------- MPD Binary Artwork (M7)

  function _artSlot(idx) {
    return idx === 0 ? artProc0 : artProc1
  }

  function _setArtSlotMeta(idx, val) {
    let next = [_artSlotMeta[0] || null, _artSlotMeta[1] || null]
    next[idx] = val
    _artSlotMeta = next
  }

  function _isArtworkInFlight(artKey) {
    return !!((_artSlotMeta[0] && _artSlotMeta[0].key === artKey) || (_artSlotMeta[1] && _artSlotMeta[1].key === artKey))
  }

  function _isArtworkPending(artKey) {
    for (let i = 0; i < _artPendingQueue.length; i++) {
      if (_artPendingQueue[i] && _artPendingQueue[i].key === artKey) return true
    }
    return false
  }

  function _forgetArtworkCache(artKey) {
    if (!artKey || !_artworkCacheMap[artKey]) return
    let nextMap = Object.assign({}, _artworkCacheMap)
    delete nextMap[artKey]
    _artworkCacheMap = nextMap
    _artworkCacheOrder = _artworkCacheOrder.filter(function(item) { return item !== artKey })
  }

  function _rememberArtworkCache(artKey, fileUrl, expiresAt, epId) {
    if (!artKey || !fileUrl) return
    let now = Date.now()
    let boundedExpiry = (typeof expiresAt === "number" && isFinite(expiresAt) && expiresAt > 0)
      ? Math.min(expiresAt, now + MediaModel.ARTWORK_REMOTE_TTL_MS)
      : 0
    if (boundedExpiry > 0 && boundedExpiry <= now) return
    let cap = Math.max(1, Model.finiteInt(maxArtworkCacheEntries, Model.ARTWORK_MAX_CACHE_ENTRIES))
    let nextMap = Object.assign({}, _artworkCacheMap)
    let nextOrder = _artworkCacheOrder.filter(function(item) { return item !== artKey })
    nextMap[artKey] = {
      fileUrl: fileUrl,
      expiresAt: boundedExpiry,
      endpointId: String(epId || "")
    }
    nextOrder.push(artKey)
    while (nextOrder.length > cap) {
      let oldest = nextOrder.shift()
      delete nextMap[oldest]
    }
    _artworkCacheMap = nextMap
    _artworkCacheOrder = nextOrder
  }

  function _lookupArtworkCache(artKey) {
    if (!artKey) return ""
    let entry = _artworkCacheMap[artKey]
    if (!entry || typeof entry !== "object" || !entry.fileUrl) return ""
    if (endpointId !== "" && entry.endpointId !== "" && entry.endpointId !== endpointId) return ""
    if (typeof entry.expiresAt === "number" && entry.expiresAt > 0 && entry.expiresAt <= Date.now()) {
      _forgetArtworkCache(artKey)
      return ""
    }
    _artworkCacheOrder = _artworkCacheOrder.filter(function(item) { return item !== artKey }).concat([artKey])
    return entry.fileUrl
  }

  // Pure read helper for reactive QML bindings (never mutates state).
  function artworkUrlForKey(artKey, _rev) {
    if (!artKey) return ""
    let entry = _artworkCacheMap[artKey]
    if (!entry || typeof entry !== "object" || !entry.fileUrl) return ""
    if (endpointId !== "" && entry.endpointId !== "" && entry.endpointId !== endpointId) return ""
    if (typeof entry.expiresAt === "number" && entry.expiresAt > 0 && entry.expiresAt <= Date.now()) return ""
    return entry.fileUrl
  }

  function _isNegativelyCached(artKey) {
    return !!(artKey && _artworkNegativeCache && _artworkNegativeCache[artKey] === true)
  }

  function _rememberNegativeArtwork(artKey) {
    if (!artKey) return
    let cap = Math.max(1, Model.finiteInt(maxArtworkNegativeEntries, Model.ARTWORK_MAX_NEGATIVE_ENTRIES))
    let nextMap = Object.assign({}, _artworkNegativeCache)
    let nextOrder = _artworkNegativeOrder.filter(function(item) { return item !== artKey })
    nextMap[artKey] = true
    nextOrder.push(artKey)
    while (nextOrder.length > cap) {
      let oldest = nextOrder.shift()
      delete nextMap[oldest]
    }
    _artworkNegativeCache = nextMap
    _artworkNegativeOrder = nextOrder
  }

  function _clearArtworkCaches() {
    _artworkCacheMap = ({})
    _artworkCacheOrder = []
    _artworkNegativeCache = ({})
    _artworkNegativeOrder = []
    _artworkImageRetried = ({})
    currentSongArtworkUrl = ""
    artworkRevision += 1
  }

  function setDashboardArtworkVisible(isVis) {
    let next = !!isVis
    if (dashboardArtworkVisible === next) return
    dashboardArtworkVisible = next
  }

  function cancelCurrentArtwork() {
    if (_artPendingQueue.length > 0) {
      _artPendingQueue = _artPendingQueue.filter(function(item) { return item && item.kind !== "current" })
    }
    for (let i = 0; i < 2; i++) {
      if (_artSlotMeta[i] && _artSlotMeta[i].kind === "current") {
        _setArtSlotMeta(i, null)
        _artSlot(i).cancel()
      }
    }
  }

  function cancelNavigationArtwork() {
    _artworkNavGeneration += 1
    _visibleAlbumKeys = ({})
    _visibleAlbumContextKey = ""
    if (_artPendingQueue.length > 0) {
      _artPendingQueue = _artPendingQueue.filter(function(item) { return item && item.kind !== "album" })
    }
    for (let i = 0; i < 2; i++) {
      if (_artSlotMeta[i] && _artSlotMeta[i].kind === "album") {
        _setArtSlotMeta(i, null)
        _artSlot(i).cancel()
      }
    }
  }

  function cancelAllArtworkRequests() {
    _artworkGeneration += 1
    _artworkNavGeneration += 1
    _visibleAlbumKeys = ({})
    _visibleAlbumContextKey = ""
    _artPendingQueue = []
    _artSlotMeta = [null, null]
    artProc0.cancel()
    artProc1.cancel()
  }

  function _syncCurrentArtworkForSong(song) {
    let uri = (song && song.id >= 0) ? String(song.uri || "") : ""
    let artKey = uri !== "" ? Model.trackArtworkKey(uri) : ""
    // Cancel any obsolete current-song artwork request immediately.
    if (_artPendingQueue.length > 0) {
      _artPendingQueue = _artPendingQueue.filter(function(item) {
        return item && !(item.kind === "current" && item.key !== artKey)
      })
    }
    for (let i = 0; i < 2; i++) {
      if (_artSlotMeta[i] && _artSlotMeta[i].kind === "current" && _artSlotMeta[i].key !== artKey) {
        _setArtSlotMeta(i, null)
        _artSlot(i).cancel()
      }
    }
    if (!artKey) {
      if (currentSongArtworkUrl !== "") {
        currentSongArtworkUrl = ""
        artworkRevision += 1
      }
      return
    }
    let cached = _lookupArtworkCache(artKey)
    if (cached !== "") {
      if (currentSongArtworkUrl !== cached) {
        currentSongArtworkUrl = cached
        artworkRevision += 1
      }
      return
    }
    if (currentSongArtworkUrl !== "") {
      currentSongArtworkUrl = ""
      artworkRevision += 1
    }
    if (currentArtworkDemand && sessionReady) {
      ensureCurrentArtwork(false)
    }
  }

  function ensureCurrentArtwork(forceRefresh) {
    if (destroying || !sessionReady || !currentArtworkDemand || !artworkSupported) {
      if (!currentArtworkDemand) cancelCurrentArtwork()
      return false
    }
    let uri = (currentSong && currentSong.id >= 0) ? String(currentSong.uri || "") : ""
    let artKey = uri !== "" ? Model.trackArtworkKey(uri) : ""
    if (!artKey) {
      cancelCurrentArtwork()
      if (currentSongArtworkUrl !== "") {
        currentSongArtworkUrl = ""
        artworkRevision += 1
      }
      return false
    }
    // Cancel any obsolete current-track job for a previous URI.
    if (_artPendingQueue.length > 0) {
      _artPendingQueue = _artPendingQueue.filter(function(item) {
        return item && !(item.kind === "current" && item.key !== artKey)
      })
    }
    for (let i = 0; i < 2; i++) {
      if (_artSlotMeta[i] && _artSlotMeta[i].kind === "current" && _artSlotMeta[i].key !== artKey) {
        _setArtSlotMeta(i, null)
        _artSlot(i).cancel()
      }
    }
    if (!forceRefresh) {
      let cached = _lookupArtworkCache(artKey)
      if (cached !== "") {
        if (currentSongArtworkUrl !== cached) {
          currentSongArtworkUrl = cached
          artworkRevision += 1
        }
        return true
      }
      if (_isNegativelyCached(artKey)) {
        if (currentSongArtworkUrl !== "") {
          currentSongArtworkUrl = ""
          artworkRevision += 1
        }
        return false
      }
    }
    if (_isArtworkInFlight(artKey) || _isArtworkPending(artKey)) return true

    let cap = Math.max(1, Model.finiteInt(maxPendingArtworkRequests, Model.ARTWORK_MAX_PENDING_REQUESTS))
    let req = {
      kind: "current",
      priority: 0,
      key: artKey,
      uri: uri,
      endpointId: endpointId,
      generation: connectionGeneration,
      artGen: _artworkGeneration,
      navGen: 0,
      contextKey: "",
      noCache: forceRefresh === true
    }
    // Prioritize current playback artwork at the head of the pending queue.
    let nextQ = [req].concat(_artPendingQueue)
    if (nextQ.length > cap) nextQ = nextQ.slice(0, cap)
    _artPendingQueue = nextQ

    // If both slots are busy with lower-priority album-grid fetches, preempt slot 1
    // and re-queue it right behind the current-track request so playback artwork never stalls.
    if (_artSlotMeta[0] && _artSlotMeta[0].kind === "album" && _artSlotMeta[1] && _artSlotMeta[1].kind === "album") {
      let preempted = _artSlotMeta[1]
      _setArtSlotMeta(1, null)
      _artSlot(1).cancel()
      if (preempted && _visibleAlbumKeys[preempted.key] && preempted.contextKey === _visibleAlbumContextKey && !_isArtworkPending(preempted.key)) {
        let withPreempted = [_artPendingQueue[0], preempted].concat(_artPendingQueue.slice(1))
        if (withPreempted.length > cap) withPreempted = withPreempted.slice(0, cap)
        _artPendingQueue = withPreempted
      }
    }
    _drainArtworkQueue()
    return true
  }

  function _isAlbumsArtworkViewActive() {
    return musicPanelOpen
      && sessionActiveTab === "albums"
      && sessionSearchQuery.trim() === ""
      && (!Array.isArray(sessionBreadcrumbStack) || sessionBreadcrumbStack.length === 0)
  }

  function syncVisibleAlbumArtwork(visibleAlbums, contextKey) {
    if (destroying || !sessionReady || !_isAlbumsArtworkViewActive() || !artworkSupported) {
      cancelNavigationArtwork()
      return false
    }
    let ctx = String(contextKey || "")
    if (!ctx || ctx !== currentLibraryContextKey) {
      cancelNavigationArtwork()
      return false
    }
    if (_visibleAlbumContextKey !== "" && _visibleAlbumContextKey !== ctx) {
      cancelNavigationArtwork()
    }

    let list = Array.isArray(visibleAlbums) ? visibleAlbums : []
    let nextVisible = ({})
    let visibleSpecs = []
    for (let i = 0; i < list.length; i++) {
      let spec = Model.albumArtworkSpec(list[i])
      if (!spec || nextVisible[spec.key]) continue
      nextVisible[spec.key] = true
      visibleSpecs.push(spec)
    }

    _visibleAlbumContextKey = ctx
    _visibleAlbumKeys = nextVisible

    // Drop any queued album jobs that are no longer visible or belong to another context.
    if (_artPendingQueue.length > 0) {
      _artPendingQueue = _artPendingQueue.filter(function(item) {
        if (!item) return false
        if (item.kind === "current") return true
        return item.contextKey === ctx && !!nextVisible[item.key]
      })
    }
    // Cancel any in-flight album jobs that scrolled out of view or belong to a stale context.
    for (let s = 0; s < 2; s++) {
      let sm = _artSlotMeta[s]
      if (sm && sm.kind === "album" && (sm.contextKey !== ctx || !nextVisible[sm.key])) {
        _setArtSlotMeta(s, null)
        _artSlot(s).cancel()
      }
    }

    let cap = Math.max(1, Model.finiteInt(maxPendingArtworkRequests, Model.ARTWORK_MAX_PENDING_REQUESTS))
    let nextQ = _artPendingQueue.slice()
    for (let j = 0; j < visibleSpecs.length; j++) {
      if (nextQ.length >= cap) break
      let sp = visibleSpecs[j]
      if (_lookupArtworkCache(sp.key) !== "") continue
      if (_isNegativelyCached(sp.key)) continue
      if (_isArtworkInFlight(sp.key) || _isArtworkPending(sp.key)) continue
      nextQ.push({
        kind: "album",
        priority: 1,
        key: sp.key,
        album: sp.album,
        albumArtist: sp.albumArtist,
        artistMode: sp.artistMode,
        genre: sp.genre,
        endpointId: endpointId,
        generation: connectionGeneration,
        artGen: _artworkGeneration,
        navGen: _artworkNavGeneration,
        contextKey: ctx,
        noCache: false
      })
    }
    _artPendingQueue = nextQ
    _drainArtworkQueue()
    return true
  }

  function handleArtworkImageError(artKey, isCurrent) {
    if (destroying || !artKey) return
    _forgetArtworkCache(artKey)
    if (isCurrent) {
      currentSongArtworkUrl = ""
    }
    artworkRevision += 1
    if (_artworkImageRetried[artKey]) return
    let nextRetried = Object.assign({}, _artworkImageRetried)
    nextRetried[artKey] = true
    _artworkImageRetried = _pruneObjectCap(nextRetried, Model.ARTWORK_MAX_RETRY_ENTRIES)
    if (isCurrent && currentArtworkDemand && sessionReady) {
      ensureCurrentArtwork(true)
    }
  }

  function _isArtworkItemStillRelevant(item) {
    if (!item || !sessionReady || !artworkSupported) return false
    if (item.artGen !== _artworkGeneration) return false
    if (item.endpointId !== endpointId || item.generation !== connectionGeneration) return false
    if (item.kind === "current") {
      return currentArtworkDemand && currentSong && currentSong.id >= 0 && currentSong.uri === item.uri
    }
    if (item.kind === "album") {
      return _isAlbumsArtworkViewActive()
        && item.navGen === _artworkNavGeneration
        && item.contextKey === currentLibraryContextKey
        && !!_visibleAlbumKeys[item.key]
    }
    return false
  }

  function _drainArtworkQueue() {
    if (destroying || !sessionReady || !artworkSupported) return
    for (let idx = 0; idx < 2; idx++) {
      let proc = _artSlot(idx)
      if (proc.busy || _artSlotMeta[idx] !== null) continue
      while (_artPendingQueue.length > 0) {
        let nextQ = _artPendingQueue.slice()
        let item = nextQ.shift()
        _artPendingQueue = nextQ
        if (!_isArtworkItemStillRelevant(item)) continue
        if (!item.noCache) {
          let cachedUrl = _lookupArtworkCache(item.key)
          if (cachedUrl !== "") {
            if (item.kind === "current" && currentSong && currentSong.id >= 0 && currentSong.uri === item.uri && currentSongArtworkUrl !== cachedUrl) {
              currentSongArtworkUrl = cachedUrl
              artworkRevision += 1
            }
            continue
          }
          if (_isNegativelyCached(item.key)) continue
        }
        if (_isArtworkInFlight(item.key)) continue

        let artArgs = Model.buildMpdArtworkArgs(
          item,
          item.endpointId,
          item.generation,
          effectiveMpdArtCacheDir,
          artworkDecoder,
          artworkTransferTimeoutSec
        )
        let artStdin = Model.buildMpdArtworkStdin(item)
        if (!artArgs || artStdin === null) continue
        if (item.noCache) artArgs.push("--no-cache")

        _setArtSlotMeta(idx, item)
        proc.timeoutMs = artworkTimeoutMs
        let started = proc.startCommand(["python3", "-B", clientPath].concat(artArgs), false, artStdin)
        if (!started) {
          _setArtSlotMeta(idx, null)
          continue
        }
        artworkRequestCount += 1
        let activeNow = activeArtworkJobs
        if (activeNow > artworkMaxConcurrentObserved) {
          artworkMaxConcurrentObserved = activeNow
        }
        break
      }
    }
  }

  function _handleArtworkCompleted(slotIdx, ok, output, exitCode, timedOut) {
    let meta = _artSlotMeta[slotIdx]
    _setArtSlotMeta(slotIdx, null)
    if (!root || root.destroying || !meta) return

    let stillRelevant = _isArtworkItemStillRelevant(meta)
    let parsedMeta = Model.parseMpdArtworkMetadata(output)

    // Strict stale-result rejection across track, endpoint, generation, or navigation changes.
    if (!stillRelevant) {
      artworkRejectedStaleCount += 1
      Qt.callLater(function() { if (root && !root.destroying) root._drainArtworkQueue() })
      return
    }

    // Fail closed unless response carries exact matching endpoint and positive connectionGeneration.
    let bindingValid = Model.hasValidArtworkBinding(parsedMeta, meta.endpointId, meta.generation)

    if (ok && parsedMeta && parsedMeta.ok) {
      if (!bindingValid) {
        artworkRejectedStaleCount += 1
        if (meta.kind === "current" && currentSong && currentSong.uri === meta.uri && currentSongArtworkUrl !== "") {
          currentSongArtworkUrl = ""
          artworkRevision += 1
        }
        Qt.callLater(function() { if (root && !root.destroying) root._drainArtworkQueue() })
        return
      }
      // REQ-SEC-08: Validate every cached thumbnail path strictly via MediaModel.parseArtworkResult().
      let validPath = MediaModel.parseArtworkResult(output, effectiveMpdArtCacheDir, Date.now())
      if (!validPath) {
        artworkRejectedPathCount += 1
        _rememberNegativeArtwork(meta.key)
        if (meta.kind === "current" && currentSong && currentSong.uri === meta.uri) {
          currentSongArtworkUrl = ""
          artworkRevision += 1
        }
      } else {
        let fileUrl = MediaModel.fileUrlFromPath(validPath.path)
        _rememberArtworkCache(meta.key, fileUrl, validPath.expiresAt, meta.endpointId)
        if (meta.kind === "album" && parsedMeta.uri !== "") {
          let trackKey = Model.trackArtworkKey(parsedMeta.uri)
          if (trackKey !== "" && trackKey !== meta.key) {
            _rememberArtworkCache(trackKey, fileUrl, validPath.expiresAt, meta.endpointId)
          }
        }
        if (meta.kind === "current" && currentSong && currentSong.uri === meta.uri) {
          currentSongArtworkUrl = fileUrl
        }
        artworkRevision += 1
      }
    } else {
      let errCode = (bindingValid && parsedMeta) ? parsedMeta.code : ""
      if (!timedOut && bindingValid && Model.isPermanentArtworkFailure(errCode)) {
        _rememberNegativeArtwork(meta.key)
      } else if (parsedMeta && !bindingValid) {
        artworkRejectedStaleCount += 1
      }
      if (meta.kind === "current" && currentSong && currentSong.uri === meta.uri && currentSongArtworkUrl !== "") {
        currentSongArtworkUrl = ""
        artworkRevision += 1
      }
    }

    Qt.callLater(function() { if (root && !root.destroying) root._drainArtworkQueue() })
  }

  function currentElapsed() {
    if (!connected || !status) return 0
    if (status.state !== "play" || statusSyncedAtMs <= 0) return status.elapsed
    let delta = Math.max(0, (Date.now() - statusSyncedAtMs) / 1000)
    let next = status.elapsed + delta
    return status.duration > 0 ? Math.min(status.duration, next) : next
  }

  function _updateInterpolatedElapsed() {
    interpolatedElapsed = currentElapsed()
  }

  function _syncElapsedTimer() {
    let shouldRun = !destroying && connected && watchDemand && !!(status && status.state === "play")
    if (shouldRun) {
      if (!elapsedTimer.running) elapsedTimer.start()
    } else {
      if (elapsedTimer.running) elapsedTimer.stop()
    }
  }

  onConnectedChanged: _syncElapsedTimer()
  onStatusChanged: _syncElapsedTimer()

  function _stopWatchNow() {
    watchIntentionalStop = true
    watchRestartPending = false
    teardownGraceTimer.stop()
    reconnectTimer.stop()
    activeWatchGeneration = 0
    activeSubsystemsKey = ""
    if (watchProc.running) {
      if (!watchTermSent) {
        watchTermSent = true
        watchKillSent = false
        watchProc.signal(15)
        watchKillTimer.restart()
      }
    } else {
      watchKillTimer.stop()
      watchTermSent = false
      watchKillSent = false
    }
  }

  function _restartWatchForSubsystems() {
    if (destroying || !watchDemand) return
    // Invalidate current session readiness immediately so no mutations can be
    // dispatched against stale session state during watcher replacement.
    connectionGeneration += 1
    snapshotGeneration = 0
    connected = false
    actionQueue = []
    activeActionMeta = null
    activeReconcileMeta = null
    actionAwaitingCompletion = false
    pendingUpdateToken += 1
    updateRequestPending = false
    awaitingUpdateReconcile = false
    actionProc.cancel()
    reconcileProc.cancel()
    _resetBridgeCorrelation()
    cancelAllArtworkRequests()
    releasePanelData()
    watchIntentionalStop = true
    watchRestartPending = true
    teardownGraceTimer.stop()
    reconnectTimer.stop()
    activeWatchGeneration = 0
    activeSubsystemsKey = ""
    if (watchProc.running) {
      if (!watchTermSent) {
        watchTermSent = true
        watchKillSent = false
        watchProc.signal(15)
        watchKillTimer.restart()
      }
    } else {
      watchRestartPending = false
      _startWatchNow()
    }
  }

  function _startWatchNow() {
    if (destroying || !watchDemand) return
    let subs = _desiredSubsystems()
    if (!Array.isArray(subs) || subs.length === 0) return
    teardownGraceTimer.stop()
    reconnectTimer.stop()
    if (watchProc.running) {
      if (watchTermSent) {
        watchRestartPending = true
      } else if (activeSubsystemsKey !== subs.join(",")) {
        _restartWatchForSubsystems()
      }
      return
    }
    watchIntentionalStop = false
    watchTermSent = false
    watchKillSent = false
    watchKillTimer.stop()

    // New watcher session always starts a fresh monotonic generation and
    // invalidates any stale queued or in-flight mutations until a validated
    // snapshot is received for this generation.
    connectionGeneration += 1
    snapshotGeneration = 0
    connected = false
    activeWatchGeneration = connectionGeneration
    activeSubsystemsKey = subs.join(",")
    actionQueue = []
    activeActionMeta = null
    activeReconcileMeta = null
    actionAwaitingCompletion = false
    pendingUpdateToken += 1
    updateRequestPending = false
    awaitingUpdateReconcile = false
    actionProc.cancel()
    reconcileProc.cancel()
    _resetBridgeCorrelation()
    cancelAllArtworkRequests()
    releasePanelData()

    let cmd = ["python3", "-B", clientPath, "watch", "--generation", String(activeWatchGeneration)]
    if (endpointOverride !== "") {
      cmd.push("--endpoint", endpointOverride)
    }
    cmd.push("--subsystems")
    for (let i = 0; i < subs.length; i++) cmd.push(subs[i])
    watchProc.command = cmd
    watchProc.running = true
    watchRestartPending = false
  }

  function _scheduleReconnect() {
    if (destroying || !watchDemand) return
    let delay = Model.backoffDelayMs(reconnectAttempt, backoffScheduleMs)
    reconnectAttempt += 1
    reconnectTimer.interval = delay
    reconnectTimer.restart()
  }

  function _handleWatchLine(rawLine) {
    if (destroying || !enabled) return
    var line = String(rawLine || "")
    if (line.length === 0) return
    if (line.length > Model.WATCH_MAX_LINE_BYTES) {
      _stopWatchNow()
      _invalidateSession(false, "MPD event exceeded maximum line size")
      _scheduleReconnect()
      return
    }
    var ev = Model.parseWatchEvent(line)
    if (!ev) {
      _stopWatchNow()
      _invalidateSession(false, "Malformed MPD watcher output")
      _scheduleReconnect()
      return
    }
    // Strictly reject stale generation events.
    if (ev.connectionGeneration !== activeWatchGeneration || activeWatchGeneration !== connectionGeneration) {
      return
    }

    if (ev.type === "snapshot") {
      if (!ev.endpoint || !ev.endpoint.id) {
        _stopWatchNow()
        _invalidateSession(false, "Missing MPD endpoint in snapshot")
        _scheduleReconnect()
        return
      }
      // If resolved endpoint changed mid-session, discard any queued ops and artwork caches.
      if (endpointId !== "" && endpointId !== ev.endpoint.id) {
        actionQueue = []
        activeActionMeta = null
        activeReconcileMeta = null
        actionProc.cancel()
        reconcileProc.cancel()
        _resetBridgeCorrelation()
        cancelAllArtworkRequests()
        _clearArtworkCaches()
      } else if (_artworkCacheEndpointId !== "" && _artworkCacheEndpointId !== ev.endpoint.id) {
        cancelAllArtworkRequests()
        _clearArtworkCaches()
      }
      _artworkCacheEndpointId = ev.endpoint.id
      endpointId = ev.endpoint.id
      endpointLabel = ev.endpoint.label
      protocolVersion = ev.protocolVersion || ""
      capabilities = ev.capabilities || ({})
      tagtypes = ev.tagtypes || []
      outputs = ev.outputs || []
      available = true
      connected = true
      snapshotGeneration = activeWatchGeneration
      reconnectAttempt = 0
      lastError = ""
      _applyStatusAndSong(ev.status || {}, ev.currentSong || {}, endpointId, endpointLabel, protocolVersion)
      _syncCurrentArtworkForSong(currentSong)
      if (musicPanelOpen) {
        _refreshActivePanelView()
      }
      return
    }

    if (ev.type === "changed") {
      if (!sessionReady || !ev.endpoint || ev.endpoint.id !== endpointId) return
      if (ev.outputs !== null) outputs = ev.outputs
      if (ev.subsystems && ev.subsystems.indexOf("update") >= 0) {
        let hasQueuedUpdate = actionQueue.some(function(item) { return item.actionName === "update" })
        let inflightUpdate = actionAwaitingCompletion && activeActionMeta && activeActionMeta.actionName === "update"
        if (!hasQueuedUpdate && !inflightUpdate) {
          updateRequestPending = false
          awaitingUpdateReconcile = false
        }
      }
      if (ev.hasStatus || ev.hasCurrentSong) {
        _applyStatusAndSong(
          ev.hasStatus ? (ev.status || {}) : status,
          ev.hasCurrentSong ? (ev.currentSong || {}) : currentSong,
          endpointId,
          endpointLabel,
          protocolVersion
        )
      } else if (ev.subsystems && ev.subsystems.indexOf("output") >= 0) {
        // Output changes can enable/disable MPD's mixer (volume >= 0 vs -1)
        // without emitting a separate mixer idle event while stopped.
        requestReconcile(endpointId, connectionGeneration)
      }
      if (musicPanelOpen && ev.subsystems && ev.subsystems.indexOf("playlist") >= 0 && sessionActiveTab === "queue" && sessionSearchQuery.trim() === "") {
        _queueConsistencyRetries = 0
        let targetStart = sessionPageStartFor("queue")
        if (status && status.playlistLength === 0) targetStart = 0
        else if (status && targetStart >= status.playlistLength) {
          targetStart = Math.floor((status.playlistLength - 1) / Math.max(1, queuePageSize)) * Math.max(1, queuePageSize)
        }
        setSessionPageStart("queue", targetStart)
        fetchQueue(targetStart)
      }
      if (ev.subsystems && ev.subsystems.indexOf("database") >= 0) {
        cancelAllArtworkRequests()
        _clearArtworkCaches()
        if (currentArtworkDemand && sessionReady) {
          ensureCurrentArtwork(false)
        }
        if (musicPanelOpen) {
          if (sessionSearchQuery.trim() !== "") {
            fetchSearch(sessionSearchQuery, sessionPageStartFor("search"), libraryPageSize)
          } else if (Model.LIBRARY_TABS.indexOf(sessionActiveTab) >= 0) {
            fetchLibraryView(sessionPageStartFor(sessionActiveTab), libraryPageSize)
          }
        }
      }
      if (musicPanelOpen && ev.subsystems && ev.subsystems.indexOf("stored_playlist") >= 0) {
        storedPlaylistsChanged()
        if (sessionActiveTab === "playlists" && sessionSearchQuery.trim() === "") {
          if (activePlaylistName !== "") {
            _playlistConsistencyRetries = 0
            fetchPlaylistTracks(activePlaylistName, sessionPageStartFor("playlists"))
          } else {
            fetchPlaylists()
          }
        } else if (playlistItems.length > 0) {
          // Keep cached picker list fresh if user currently has playlist picker open.
          fetchPlaylists()
        }
      }
      return
    }

    if (ev.type === "disconnected" || ev.type === "error") {
      let clearAvail = ev.code === "remote_rejected" || ev.code === "unavailable"
      _invalidateSession(clearAvail, ev.error || "MPD disconnected")
      return
    }
  }

  // ------------------------------------------------------------------ RPC

  function _enqueueRpc(actionName, callAction, extraCallArgs, tailArgs, extraMeta) {
    if (destroying || !sessionReady) return false
    var act = String(actionName || callAction)
    var plName = extraMeta && extraMeta.playlistName ? String(extraMeta.playlistName) : ""
    // Finding 4: Never silently evict pending user-requested mutations when the
    // bounded action queue is full; reject excess operations explicitly.
    if (actionQueue.length >= maxActionQueue) {
      let satMsg = "Too many pending music commands; wait for current actions to finish."
      lastError = satMsg
      setQueueNotice(satMsg, true)
      if (act === "save_queue") {
        saveQueueCompleted(false, plName, false, satMsg)
      } else if (act.indexOf("playlist_") === 0) {
        playlistMutationCompleted(false, act, plName, satMsg)
      }
      actionCompleted(false, "failed", act, satMsg)
      return false
    }
    var item = {
      actionName: act,
      callAction: String(callAction || "command"),
      extraCallArgs: Array.isArray(extraCallArgs) ? extraCallArgs.slice() : [],
      tailArgs: Array.isArray(tailArgs) ? tailArgs.slice() : [],
      stdinPayload: extraMeta && typeof extraMeta.stdinPayload === "string" ? extraMeta.stdinPayload : "",
      endpointId: endpointId,
      generation: connectionGeneration,
      timeoutMs: extraMeta && extraMeta.timeoutMs > 0 ? extraMeta.timeoutMs : actionTimeoutMs,
      updateToken: extraMeta && extraMeta.updateToken ? extraMeta.updateToken : 0,
      playlistName: plName,
      oldPlaylistName: extraMeta && extraMeta.oldPlaylistName ? String(extraMeta.oldPlaylistName) : "",
      targetPos: extraMeta && extraMeta.targetPos !== undefined ? Model.finiteInt(extraMeta.targetPos, -1) : -1
    }
    var nextQueue = actionQueue.slice()
    nextQueue.push(item)
    actionQueue = nextQueue
    _drainActionQueue()
    return true
  }

  function _enqueueCommand(actionName, mpdArgs, extraMeta) {
    if (!Array.isArray(mpdArgs) || mpdArgs.length === 0) return false
    return _enqueueRpc(actionName || mpdArgs[0], "command", [], mpdArgs, extraMeta)
  }

  function _drainActionQueue() {
    if (destroying || actionProc.busy || actionAwaitingCompletion) return
    while (actionQueue.length > 0) {
      let next = actionQueue[0]
      actionQueue = actionQueue.slice(1)
      // Drop stale queued mutations from prior generations or endpoints.
      if (!sessionReady || next.generation !== connectionGeneration || next.endpointId !== endpointId) {
        if (next.actionName === "update" && next.updateToken === pendingUpdateToken) {
          updateRequestPending = false
          awaitingUpdateReconcile = false
        }
        continue
      }
      // REQ-SET-04: Never dispatch a queued `update` if another MPD client
      // has already started a database update (`status.updatingDb > 0`).
      if (next.actionName === "update" && status && status.updatingDb > 0) {
        if (next.updateToken === pendingUpdateToken) {
          updateRequestPending = false
          awaitingUpdateReconcile = false
        }
        continue
      }
      activeActionMeta = next
      actionAwaitingCompletion = true
      let effTimeoutMs = next.timeoutMs > 0 ? next.timeoutMs : actionTimeoutMs
      let cmd = [
        "python3", "-B", clientPath, "call",
        "--endpoint", next.endpointId,
        "--generation", String(next.generation),
        "--timeout", String(Math.max(1, Math.round(effTimeoutMs / 1000)))
      ]
      if (next.extraCallArgs && next.extraCallArgs.length > 0) {
        cmd = cmd.concat(next.extraCallArgs)
      }
      cmd.push(next.callAction)
      if (next.tailArgs && next.tailArgs.length > 0) {
        cmd.push("--")
        cmd = cmd.concat(next.tailArgs)
      }
      actionProc.timeoutMs = effTimeoutMs
      if (!actionProc.startCommand(cmd, false, next.stdinPayload || "")) {
        activeActionMeta = null
        actionAwaitingCompletion = false
        actionQueue = [next].concat(actionQueue)
      }
      return
    }
  }

  function fetchQueue(startOffset, pageSize, isConsistencyRetry) {
    if (destroying || !sessionReady || !musicPanelOpen) return false
    if (!isConsistencyRetry) {
      _queueConsistencyRetries = 0
    }
    let effStart = Math.max(0, Model.finiteInt(startOffset !== undefined ? startOffset : queueStart, 0))
    let effLimit = Math.max(1, Math.min(Model.QUEUE_PAGE_SIZE, Model.finiteInt(pageSize !== undefined ? pageSize : queuePageSize, Model.QUEUE_PAGE_SIZE)))
    queryGeneration += 1
    let qGen = queryGeneration
    activeQueryMeta = {
      kind: "queue",
      endpointId: endpointId,
      generation: connectionGeneration,
      queryGen: qGen,
      start: effStart,
      limit: effLimit
    }
    queueLoading = true
    let cmd = [
      "python3", "-B", clientPath, "call",
      "--endpoint", endpointId,
      "--generation", String(connectionGeneration),
      "--timeout", String(Math.max(1, Math.round(queryTimeoutMs / 1000))),
      "--max-bytes", String(queryProc.maxBytes),
      "--start", String(effStart),
      "--limit", String(effLimit),
      "queue"
    ]
    queryProc.timeoutMs = queryTimeoutMs
    if (!queryProc.startCommand(cmd, true)) {
      if (activeQueryMeta && activeQueryMeta.queryGen === qGen) {
        activeQueryMeta = null
        queueLoading = false
      }
      return false
    }
    return true
  }

  function fetchQueueNextPage() {
    if (!queueHasMore) return false
    let nextStart = queueEnd
    setSessionPageStart("queue", nextStart)
    setSessionScrollOffset("queue", 0)
    return fetchQueue(nextStart, queuePageSize)
  }

  function fetchQueuePrevPage() {
    if (queueStart <= 0) return false
    let prevStart = Math.max(0, queueStart - queuePageSize)
    setSessionPageStart("queue", prevStart)
    setSessionScrollOffset("queue", 0)
    return fetchQueue(prevStart, queuePageSize)
  }

  function _refreshActivePanelView() {
    if (destroying || !sessionReady || !musicPanelOpen) return false
    if (sessionSearchQuery.trim() !== "") {
      return fetchSearch(sessionSearchQuery, sessionPageStartFor("search"), libraryPageSize)
    }
    if (sessionActiveTab === "queue") {
      return fetchQueue(sessionPageStartFor("queue"))
    }
    if (Model.LIBRARY_TABS.indexOf(sessionActiveTab) >= 0) {
      return fetchLibraryView(sessionPageStartFor(sessionActiveTab), libraryPageSize)
    }
    if (sessionActiveTab === "playlists") {
      if (activePlaylistName !== "") {
        return fetchPlaylistTracks(activePlaylistName, sessionPageStartFor("playlists"))
      }
      return fetchPlaylists()
    }
    return false
  }

  function _browseCommandRequired(tab, stack) {
    if (tab === "folders") return "lsinfo"
    let s = Array.isArray(stack) ? stack : []
    for (let i = 0; i < s.length; i++) {
      if (s[i] && (s[i].kind === "album" || s[i].kind === "all_tracks")) return "find"
    }
    return "list"
  }

  function _cloneBreadcrumbs(stack) {
    let arr = Array.isArray(stack) ? stack : []
    let out = []
    for (let i = 0; i < arr.length; i++) {
      let e = arr[i]
      if (e && typeof e === "object") out.push(Object.assign({}, e))
    }
    return out
  }

  function _stampItemsWithContext(items, contextKey, epId, gen, breadcrumbSnap) {
    let arr = Array.isArray(items) ? items : []
    let pArtist = ""
    let pArtistMode = "albumartist"
    let pGenre = ""
    let b = Array.isArray(breadcrumbSnap) ? breadcrumbSnap : []
    for (let i = 0; i < b.length; i++) {
      if (b[i] && b[i].kind === "artist") {
        pArtist = String(b[i].value || "")
        if (b[i].artistMode) pArtistMode = Model.normalizeArtistMode(b[i].artistMode)
      } else if (b[i] && b[i].kind === "genre") {
        pGenre = String(b[i].value || "")
      }
    }
    let out = []
    for (let j = 0; j < arr.length; j++) {
      let copy = Object.assign({}, arr[j])
      copy._contextKey = contextKey
      copy._endpointId = epId
      copy._generation = gen
      copy._parentArtist = pArtist
      copy._parentArtistMode = pArtistMode
      copy._parentGenre = pGenre
      out.push(copy)
    }
    return out
  }

  function fetchLibraryView(startOffset, limitCount) {
    if (destroying || !sessionReady || !musicPanelOpen) return false
    if (Model.LIBRARY_TABS.indexOf(sessionActiveTab) < 0) return false
    let effStart = Math.max(0, Model.finiteInt(startOffset !== undefined ? startOffset : sessionPageStartFor(sessionActiveTab), 0))
    let effLimit = Math.max(1, Math.min(Model.MAX_BATCH_URIS, Model.finiteInt(limitCount !== undefined ? limitCount : libraryPageSize, Model.LIBRARY_PAGE_SIZE)))
    setSessionPageStart(sessionActiveTab, effStart)
    let ctxKey = Model.libraryContextKey(sessionActiveTab, sessionBreadcrumbStack, effStart, endpointId, connectionGeneration)
    let sameContextRefresh = (libraryResultContextKey !== "" && libraryResultContextKey === ctxKey)
    if (!sameContextRefresh) {
      _clearLibraryResults(false)
    }
    let reqCmd = _browseCommandRequired(sessionActiveTab, sessionBreadcrumbStack)
    if (capabilities && capabilities[reqCmd] === false) {
      libraryError = "MPD server does not allow '" + reqCmd + "'"
      return false
    }
    let browseArgs = Model.buildBrowseArgs(sessionActiveTab, sessionBreadcrumbStack, effStart, effLimit)
    if (!browseArgs) return false

    libraryQueryGeneration += 1
    let qGen = libraryQueryGeneration
    activeLibraryQueryMeta = {
      kind: "browse",
      endpointId: endpointId,
      generation: connectionGeneration,
      queryGen: qGen,
      contextKey: ctxKey,
      tab: sessionActiveTab,
      breadcrumbSnapshot: _cloneBreadcrumbs(sessionBreadcrumbStack),
      start: effStart,
      limit: effLimit
    }
    libraryLoading = true
    libraryError = ""
    let cmd = [
      "python3", "-B", clientPath, "call",
      "--endpoint", endpointId,
      "--generation", String(connectionGeneration),
      "--timeout", String(Math.max(1, Math.round(queryTimeoutMs / 1000))),
      "--max-bytes", String(libraryProc.maxBytes),
      "--max-items", String(Math.max(1, Math.min(Model.MAX_NON_WINDOWED_ITEMS, maxNonWindowedItems)))
    ].concat(browseArgs).concat(["browse"])
    libraryProc.timeoutMs = queryTimeoutMs
    if (!libraryProc.startCommand(cmd, true)) {
      if (activeLibraryQueryMeta && activeLibraryQueryMeta.queryGen === qGen) {
        activeLibraryQueryMeta = null
        libraryLoading = false
      }
      return false
    }
    return true
  }

  function fetchLibraryNextPage() {
    if (!libraryHasMore) return false
    let nextStart = libraryEnd
    _clearLibraryResults(true)
    setSessionPageStart(sessionActiveTab, nextStart)
    setSessionScrollOffset(sessionActiveTab, 0)
    return fetchLibraryView(nextStart, libraryPageSize)
  }

  function fetchLibraryPrevPage() {
    if (libraryStart <= 0) return false
    let prevStart = Math.max(0, libraryStart - libraryPageSize)
    _clearLibraryResults(true)
    setSessionPageStart(sessionActiveTab, prevStart)
    setSessionScrollOffset(sessionActiveTab, 0)
    return fetchLibraryView(prevStart, libraryPageSize)
  }

  function clearSearchResults() {
    _clearSearchState(true)
  }

  function fetchSearch(rawQuery, startOffset, limitCount) {
    let cleanQ = String(rawQuery !== undefined ? rawQuery : sessionSearchQuery).trim()
    if (!cleanQ) {
      clearSearchResults()
      return false
    }
    if (destroying || !sessionReady || !musicPanelOpen) return false
    let effStart = Math.max(0, Model.finiteInt(startOffset !== undefined ? startOffset : sessionPageStartFor("search"), 0))
    let effLimit = Math.max(1, Math.min(Model.MAX_BATCH_URIS, Model.finiteInt(limitCount !== undefined ? limitCount : libraryPageSize, Model.LIBRARY_PAGE_SIZE)))
    setSessionPageStart("search", effStart)
    let ctxKey = Model.searchContextKey(cleanQ, effStart, endpointId, connectionGeneration)
    let sameContextRefresh = (searchResultContextKey !== "" && searchResultContextKey === ctxKey)
    if (!sameContextRefresh) {
      _clearSearchState(false)
    }
    if (capabilities && capabilities.search === false) {
      searchError = "MPD server does not allow library search"
      return false
    }

    libraryQueryGeneration += 1
    let qGen = libraryQueryGeneration
    activeLibraryQueryMeta = {
      kind: "search",
      endpointId: endpointId,
      generation: connectionGeneration,
      queryGen: qGen,
      contextKey: ctxKey,
      query: cleanQ,
      start: effStart,
      limit: effLimit
    }
    searchLoading = true
    searchError = ""
    let cmd = [
      "python3", "-B", clientPath, "call",
      "--endpoint", endpointId,
      "--generation", String(connectionGeneration),
      "--timeout", String(Math.max(1, Math.round(queryTimeoutMs / 1000))),
      "--max-bytes", String(libraryProc.maxBytes),
      "--query", cleanQ,
      "--start", String(effStart),
      "--limit", String(effLimit),
      "search"
    ]
    libraryProc.timeoutMs = queryTimeoutMs
    if (!libraryProc.startCommand(cmd, true)) {
      if (activeLibraryQueryMeta && activeLibraryQueryMeta.queryGen === qGen) {
        activeLibraryQueryMeta = null
        searchLoading = false
      }
      return false
    }
    return true
  }

  function fetchSearchNextPage() {
    if (!searchHasMore || sessionSearchQuery.trim() === "") return false
    let nextStart = searchEnd
    _clearSearchState(true)
    setSessionPageStart("search", nextStart)
    setSessionScrollOffset("search", 0)
    return fetchSearch(sessionSearchQuery, nextStart, libraryPageSize)
  }

  function fetchSearchPrevPage() {
    if (searchStart <= 0 || sessionSearchQuery.trim() === "") return false
    let prevStart = Math.max(0, searchStart - libraryPageSize)
    _clearSearchState(true)
    setSessionPageStart("search", prevStart)
    setSessionScrollOffset("search", 0)
    return fetchSearch(sessionSearchQuery, prevStart, libraryPageSize)
  }

  // M6 stored playlist queries (dedicated BoundedProcess so picker fetches never cancel library queries).
  function fetchPlaylists() {
    if (destroying || !sessionReady || !musicPanelOpen) return false
    let ctxKey = currentPlaylistListContextKey
    let sameContextRefresh = (playlistListContextKey !== "" && playlistListContextKey === ctxKey)
    if (!sameContextRefresh) {
      _clearPlaylistListState(false)
    }
    if (capabilities && capabilities.listplaylists === false) {
      playlistListError = "MPD server does not allow listing stored playlists"
      return false
    }
    playlistQueryGeneration += 1
    let qGen = playlistQueryGeneration
    activePlaylistQueryMeta = {
      kind: "playlists",
      endpointId: endpointId,
      generation: connectionGeneration,
      queryGen: qGen,
      contextKey: ctxKey
    }
    playlistListLoading = true
    playlistListError = ""
    let cmd = [
      "python3", "-B", clientPath, "call",
      "--endpoint", endpointId,
      "--generation", String(connectionGeneration),
      "--timeout", String(Math.max(1, Math.round(queryTimeoutMs / 1000))),
      "--max-bytes", String(playlistProc.maxBytes),
      "--max-items", String(Math.max(1, Math.min(Model.MAX_NON_WINDOWED_ITEMS, maxNonWindowedItems))),
      "playlists"
    ]
    playlistProc.timeoutMs = queryTimeoutMs
    if (!playlistProc.startCommand(cmd, true)) {
      if (activePlaylistQueryMeta && activePlaylistQueryMeta.queryGen === qGen) {
        activePlaylistQueryMeta = null
        playlistListLoading = false
      }
      return false
    }
    return true
  }

  function fetchPlaylistTracks(rawName, startOffset, limitCount, isConsistencyRetry) {
    if (destroying || !sessionReady || !musicPanelOpen) return false
    let exactName = Model.validateExistingPlaylistName(String(rawName !== undefined ? rawName : activePlaylistName))
    if (!exactName) return false
    if (!isConsistencyRetry) {
      _playlistConsistencyRetries = 0
    }
    let effStart = Math.max(0, Model.finiteInt(startOffset !== undefined ? startOffset : sessionPageStartFor("playlists"), 0))
    let effLimit = Math.max(1, Math.min(Model.MAX_BATCH_URIS, Model.finiteInt(limitCount !== undefined ? limitCount : playlistPageSize, Model.PLAYLIST_PAGE_SIZE)))
    setSessionPageStart("playlists", effStart)
    let ctxKey = Model.playlistsContextKey([{ kind: "playlist", value: exactName }], effStart, endpointId, connectionGeneration)
    let sameContextRefresh = (playlistDetailContextKey !== "" && playlistDetailContextKey === ctxKey)
    if (!sameContextRefresh) {
      _clearPlaylistDetailState(false)
    }
    if (capabilities && capabilities.listplaylistinfo === false) {
      playlistDetailError = "MPD server does not allow inspecting stored playlists"
      return false
    }
    playlistQueryGeneration += 1
    let qGen = playlistQueryGeneration
    activePlaylistQueryMeta = {
      kind: "playlist_tracks",
      endpointId: endpointId,
      generation: connectionGeneration,
      queryGen: qGen,
      contextKey: ctxKey,
      playlistName: exactName,
      start: effStart,
      limit: effLimit
    }
    playlistDetailLoading = true
    playlistDetailError = ""
    let cmd = [
      "python3", "-B", clientPath, "call",
      "--endpoint", endpointId,
      "--generation", String(connectionGeneration),
      "--timeout", String(Math.max(1, Math.round(queryTimeoutMs / 1000))),
      "--max-bytes", String(playlistProc.maxBytes),
      "--max-items", String(Math.max(1, Math.min(Model.MAX_NON_WINDOWED_ITEMS, maxPlaylistVerifyEntries))),
      "--playlist-name", exactName,
      "--start", String(effStart),
      "--limit", String(effLimit),
      "playlist_tracks"
    ]
    playlistProc.timeoutMs = queryTimeoutMs
    if (!playlistProc.startCommand(cmd, true)) {
      if (activePlaylistQueryMeta && activePlaylistQueryMeta.queryGen === qGen) {
        activePlaylistQueryMeta = null
        playlistDetailLoading = false
      }
      return false
    }
    return true
  }

  function fetchPlaylistNextPage() {
    if (!playlistDetailHasMore || activePlaylistName === "") return false
    let nextStart = playlistDetailEnd
    _clearPlaylistDetailState(true)
    setSessionPageStart("playlists", nextStart)
    setSessionScrollOffset("playlists", 0)
    return fetchPlaylistTracks(activePlaylistName, nextStart, playlistPageSize)
  }

  function fetchPlaylistPrevPage() {
    if (playlistDetailStart <= 0 || activePlaylistName === "") return false
    let prevStart = Math.max(0, playlistDetailStart - playlistPageSize)
    _clearPlaylistDetailState(true)
    setSessionPageStart("playlists", prevStart)
    setSessionScrollOffset("playlists", 0)
    return fetchPlaylistTracks(activePlaylistName, prevStart, playlistPageSize)
  }

  function requestReconcile(targetEndpointId, targetGeneration, updateToken) {
    if (destroying || !sessionReady) return false
    var ep = targetEndpointId || endpointId
    var gen = targetGeneration !== undefined ? targetGeneration : connectionGeneration
    if (!ep || gen <= 0 || gen !== connectionGeneration || ep !== endpointId) return false
    activeReconcileMeta = {
      endpointId: ep,
      generation: gen,
      updateToken: updateToken !== undefined ? updateToken : 0
    }
    var cmd = [
      "python3", clientPath, "call",
      "--endpoint", ep,
      "--generation", String(gen),
      "--timeout", String(Math.max(1, Math.round(reconcileTimeoutMs / 1000))),
      "status"
    ]
    reconcileProc.timeoutMs = reconcileTimeoutMs
    return reconcileProc.startCommand(cmd, true)
  }

  // Public playback control methods (M2).
  function play() {
    var cmd = Model.mpdPlayCommand(status)
    if (!cmd) return false
    return _enqueueCommand("play", cmd)
  }

  function pause() {
    if (!connected || status.state !== "play") return false
    return _enqueueCommand("pause", ["pause", "1"])
  }

  function togglePlaying() {
    if (!connected) return false
    if (status.state === "play") return pause()
    return play()
  }

  function stop() {
    if (!connected) return false
    return _enqueueCommand("stop", ["stop"])
  }

  function previous() {
    if (!connected || status.playlistLength <= 0) return false
    return _enqueueCommand("previous", ["previous"])
  }

  function next() {
    if (!connected || status.playlistLength <= 0) return false
    return _enqueueCommand("next", ["next"])
  }

  function seek(seconds) {
    if (!connected || currentSong.id < 0 || status.duration <= 0) return false
    if (capabilities.seekcur === false) return false
    var formatted = Model.formatSeekSeconds(seconds, status.duration)
    if (formatted === null) return false
    return _enqueueCommand("seek", ["seekcur", formatted])
  }

  // M3 settings RPC actions: native MPD mixer volume, outputs, library update, and DEC-04 external frontend.
  function setVolume(percent) {
    if (destroying || !sessionReady || !status.volumeSupported || capabilities.setvol === false) return false
    let n = Model.finiteNumber(percent, NaN)
    if (!isFinite(n)) return false
    let target = Math.max(0, Math.min(100, Math.round(n)))
    // Coalesce queued setvol updates so slider drags never flood MPD.
    if (actionQueue.length > 0) {
      let updated = actionQueue.slice()
      for (let i = updated.length - 1; i >= 0; i--) {
        if (updated[i].actionName === "setvol" && updated[i].generation === connectionGeneration && updated[i].endpointId === endpointId) {
          updated[i] = {
            actionName: "setvol",
            callAction: "command",
            extraCallArgs: [],
            tailArgs: ["setvol", String(target)],
            endpointId: endpointId,
            generation: connectionGeneration,
            timeoutMs: actionTimeoutMs,
            updateToken: 0,
            playlistName: ""
          }
          actionQueue = updated
          return true
        }
      }
    }
    return _enqueueCommand("setvol", ["setvol", String(target)])
  }

  function setOutputEnabled(outputId, enable) {
    if (destroying || !sessionReady) return false
    let id = Model.finiteInt(outputId, -1)
    if (id < 0) return false
    let on = !!enable
    if (on && capabilities.enableoutput === false) return false
    if (!on && capabilities.disableoutput === false) return false
    let cmdName = on ? "enableoutput" : "disableoutput"
    return _enqueueCommand(cmdName, [cmdName, String(id)])
  }

  function updateLibrary() {
    if (destroying || !sessionReady || capabilities.update === false || libraryUpdating) return false
    pendingUpdateToken += 1
    let tok = pendingUpdateToken
    updateRequestPending = true
    awaitingUpdateReconcile = false
    if (!_enqueueCommand("update", ["update"], { updateToken: tok })) {
      if (pendingUpdateToken === tok) {
        updateRequestPending = false
        awaitingUpdateReconcile = false
      }
      return false
    }
    return true
  }

  function probeFrontends() {
    if (destroying) return false
    return frontendProbeProc.startCommand(["python3", "-B", frontendProbePath, "list"], true)
  }

  function launchExternalFrontend(rawValue) {
    if (destroying) return false
    let spec = Model.classifyExternalFrontend(String(rawValue || ""))
    if (!spec.valid || spec.kind === "none") {
      frontendLaunchError = spec.kind === "none" ? "No external frontend configured" : "Invalid external frontend identifier"
      externalFrontendLaunchFailed(frontendLaunchError)
      return false
    }
    frontendLaunchError = ""
    return frontendLaunchProc.startCommand(["python3", "-B", frontendProbePath, "resolve", "--", spec.value], true)
  }

  // M4 queue & playback mode operations (Sections 8.1-8.4).
  function setRandom(enable) {
    if (destroying || !sessionReady) return false
    return _enqueueCommand("random", ["random", enable ? "1" : "0"])
  }

  function toggleRandom() {
    if (destroying || !sessionReady) return false
    return setRandom(!(status && status.random))
  }

  function setRepeat(enable) {
    if (destroying || !sessionReady) return false
    return _enqueueCommand("repeat", ["repeat", enable ? "1" : "0"])
  }

  function toggleRepeat() {
    if (destroying || !sessionReady) return false
    return setRepeat(!(status && status.repeat))
  }

  function playQueueItem(songId) {
    if (destroying || !sessionReady || capabilities.playid === false) return false
    let id = Model.finiteInt(songId, -1)
    if (id < 0) return false
    return _enqueueCommand("playid", ["playid", String(id)])
  }

  function removeQueueItem(songId) {
    if (destroying || !sessionReady || capabilities.deleteid === false) return false
    let id = Model.finiteInt(songId, -1)
    if (id < 0) return false
    return _enqueueCommand("deleteid", ["deleteid", String(id)])
  }

  function reorderQueueItem(songId, targetPos, expectedPlaylistVersion) {
    if (destroying || !sessionReady || capabilities.moveid === false) return false
    let id = Model.finiteInt(songId, -1)
    let pos = Model.finiteInt(targetPos, -1)
    let expVer = expectedPlaylistVersion !== undefined
      ? Model.finiteInt(expectedPlaylistVersion, -1)
      : (queuePlaylistVersion >= 0 ? queuePlaylistVersion : (status ? status.playlistVersion : -1))
    if (id < 0 || pos < 0 || expVer < 0) return false
    return _enqueueRpc(
      "reorder",
      "reorder",
      [
        "--song-id", String(id),
        "--target-pos", String(pos),
        "--expected-playlist", String(expVer)
      ],
      [],
      { targetPos: pos }
    )
  }

  function clearQueue() {
    if (destroying || !sessionReady || capabilities.clear === false) return false
    return _enqueueCommand("clear", ["clear"])
  }

  function _preflightInsertionArgs(expectedOverride) {
    let args = []
    let expVer = expectedOverride && expectedOverride.playlistVersion !== undefined
      ? Model.finiteInt(expectedOverride.playlistVersion, -1)
      : (sessionActiveTab === "queue" && queuePlaylistVersion >= 0
          ? queuePlaylistVersion
          : (status ? status.playlistVersion : -1))
    let expSongId = expectedOverride && expectedOverride.songId !== undefined
      ? Model.finiteInt(expectedOverride.songId, -1)
      : (status ? status.songId : -1)
    let expState = expectedOverride && expectedOverride.state !== undefined
      ? String(expectedOverride.state)
      : (status ? status.state : "stop")
    if (expVer >= 0) {
      args.push("--expected-playlist", String(expVer))
    }
    args.push("--expected-song-id", String(expSongId))
    if (expState === "play" || expState === "pause" || expState === "stop") {
      args.push("--expected-state", expState)
    }
    return args
  }

  function _validateActionOrigin(originContext) {
    if (!originContext || typeof originContext !== "object") return true
    if (originContext.endpointId && originContext.endpointId !== endpointId) return false
    if (originContext.generation !== undefined && originContext.generation > 0 && originContext.generation !== connectionGeneration) return false
    if (originContext.kind === "search") {
      return searchResultsCurrent && originContext.contextKey !== "" && originContext.contextKey === searchResultContextKey && originContext.contextKey === currentSearchContextKey
    }
    if (originContext.kind === "library") {
      return sessionSearchQuery.trim() === "" && libraryResultsCurrent && originContext.contextKey !== "" && originContext.contextKey === libraryResultContextKey && originContext.contextKey === currentLibraryContextKey
    }
    if (originContext.kind === "breadcrumb") {
      return sessionSearchQuery.trim() === "" && originContext.contextKey !== "" && originContext.contextKey === currentLibraryContextKey
    }
    if (originContext.kind === "playlist_list") {
      return sessionSearchQuery.trim() === "" && playlistListCurrent && originContext.contextKey !== "" && originContext.contextKey === playlistListContextKey && originContext.contextKey === currentPlaylistListContextKey
    }
    if (originContext.kind === "playlist_detail") {
      if (sessionSearchQuery.trim() !== "" || !playlistDetailCurrent || !originContext.contextKey) return false
      if (originContext.contextKey !== playlistDetailContextKey || originContext.contextKey !== currentPlaylistDetailContextKey) return false
      if (originContext.playlistName && originContext.playlistName !== playlistDetailName) return false
      if (originContext.fingerprint && originContext.fingerprint !== playlistDetailFingerprint) return false
      return true
    }
    if (originContext.kind === "playlist_breadcrumb") {
      return sessionSearchQuery.trim() === "" && originContext.contextKey !== "" && originContext.contextKey === currentPlaylistDetailContextKey
    }
    return true
  }

  function playNow(uris, expectedOverride, originContext) {
    if (destroying || !sessionReady || capabilities.addid === false || capabilities.playid === false) return false
    if (!_validateActionOrigin(originContext)) return false
    let check = Model.validateUriBatch(uris)
    if (!check.valid) {
      setQueueNotice(check.error, true)
      lastError = check.error
      actionCompleted(false, "failed", "play_now", check.error)
      return false
    }
    let extra = _preflightInsertionArgs(expectedOverride)
    extra.push("--uris-stdin")
    return _enqueueRpc(
      "play_now",
      "play_now",
      extra,
      [],
      {
        timeoutMs: check.uris.length > 1 ? batchActionTimeoutMs : actionTimeoutMs,
        stdinPayload: JSON.stringify({ uris: check.uris }) + "\n"
      }
    )
  }

  function playNext(uris, expectedOverride, originContext) {
    if (destroying || !sessionReady || capabilities.addid === false) return false
    if (!_validateActionOrigin(originContext)) return false
    let check = Model.validateUriBatch(uris)
    if (!check.valid) {
      setQueueNotice(check.error, true)
      lastError = check.error
      actionCompleted(false, "failed", "play_next", check.error)
      return false
    }
    let extra = _preflightInsertionArgs(expectedOverride)
    extra.push("--max-prio-scan-pages", String(Math.max(1, Math.min(20, maxPrioScanPages))))
    extra.push("--uris-stdin")
    return _enqueueRpc(
      "play_next",
      "play_next",
      extra,
      [],
      {
        timeoutMs: check.uris.length > 1 ? batchActionTimeoutMs : actionTimeoutMs,
        stdinPayload: JSON.stringify({ uris: check.uris }) + "\n"
      }
    )
  }

  function appendToQueue(uris, originContext) {
    if (destroying || !sessionReady || capabilities.addid === false) return false
    if (!_validateActionOrigin(originContext)) return false
    let check = Model.validateUriBatch(uris)
    if (!check.valid) {
      setQueueNotice(check.error, true)
      lastError = check.error
      actionCompleted(false, "failed", "append", check.error)
      return false
    }
    return _enqueueRpc(
      "append",
      "append",
      ["--uris-stdin"],
      [],
      {
        timeoutMs: check.uris.length > 1 ? batchActionTimeoutMs : actionTimeoutMs,
        stdinPayload: JSON.stringify({ uris: check.uris }) + "\n"
      }
    )
  }

  // M5/M6 multi-track container actions (reusing M4 play_now/play_next/append + 500-URI cap).
  function _containerReadAllowed(containerSpec) {
    if (containerSpec && containerSpec.kind === "playlist") {
      return capabilities.listplaylist !== false
    }
    return capabilities.find !== false
  }

  function playContainerNow(containerSpec, expectedOverride, originContext) {
    if (destroying || !sessionReady || capabilities.addid === false || capabilities.playid === false || !_containerReadAllowed(containerSpec)) return false
    if (!_validateActionOrigin(originContext)) return false
    let cArgs = Model.buildContainerActionArgs(containerSpec)
    if (!cArgs) {
      let msg = "Invalid library selection."
      setQueueNotice(msg, true)
      actionCompleted(false, "failed", "play_now", msg)
      return false
    }
    return _enqueueRpc(
      "play_now",
      "play_now",
      cArgs.concat(_preflightInsertionArgs(expectedOverride)),
      [],
      { timeoutMs: batchActionTimeoutMs }
    )
  }

  function playContainerNext(containerSpec, expectedOverride, originContext) {
    if (destroying || !sessionReady || capabilities.addid === false || !_containerReadAllowed(containerSpec)) return false
    if (!_validateActionOrigin(originContext)) return false
    let cArgs = Model.buildContainerActionArgs(containerSpec)
    if (!cArgs) {
      let msg = "Invalid library selection."
      setQueueNotice(msg, true)
      actionCompleted(false, "failed", "play_next", msg)
      return false
    }
    let extra = cArgs.concat(_preflightInsertionArgs(expectedOverride))
    extra.push("--max-prio-scan-pages", String(Math.max(1, Math.min(20, maxPrioScanPages))))
    return _enqueueRpc(
      "play_next",
      "play_next",
      extra,
      [],
      { timeoutMs: batchActionTimeoutMs }
    )
  }

  function appendContainerToQueue(containerSpec, originContext) {
    if (destroying || !sessionReady || capabilities.addid === false || !_containerReadAllowed(containerSpec)) return false
    if (!_validateActionOrigin(originContext)) return false
    let cArgs = Model.buildContainerActionArgs(containerSpec)
    if (!cArgs) {
      let msg = "Invalid library selection."
      setQueueNotice(msg, true)
      actionCompleted(false, "failed", "append", msg)
      return false
    }
    return _enqueueRpc(
      "append",
      "append",
      cArgs,
      [],
      { timeoutMs: batchActionTimeoutMs }
    )
  }

  // M6 stored playlist mutations (REQ-PL-02..06, Sections 8.4 & 13.1).
  function playPlaylistNow(exactName, expectedOverride, originContext) {
    let valid = Model.validateExistingPlaylistName(String(exactName || ""))
    if (!valid) return false
    return playContainerNow({ kind: "playlist", playlistName: valid }, expectedOverride, originContext)
  }

  function playPlaylistNext(exactName, expectedOverride, originContext) {
    let valid = Model.validateExistingPlaylistName(String(exactName || ""))
    if (!valid) return false
    return playContainerNext({ kind: "playlist", playlistName: valid }, expectedOverride, originContext)
  }

  function appendPlaylistToQueue(exactName, originContext) {
    let valid = Model.validateExistingPlaylistName(String(exactName || ""))
    if (!valid) return false
    return appendContainerToQueue({ kind: "playlist", playlistName: valid }, originContext)
  }

  function createPlaylist(rawName) {
    if (destroying || !sessionReady) return false
    let check = Model.validatePlaylistName(String(rawName || ""))
    if (!check.valid) {
      setQueueNotice(check.error, true)
      playlistMutationCompleted(false, "playlist_create", "", check.error)
      actionCompleted(false, "failed", "playlist_create", check.error)
      return false
    }
    return _enqueueRpc(
      "playlist_create",
      "playlist_create",
      ["--playlist-name", check.name],
      [],
      { playlistName: check.name }
    )
  }

  function renamePlaylist(rawOldName, rawNewName) {
    if (destroying || !sessionReady || capabilities.rename === false) return false
    let oldName = Model.validateExistingPlaylistName(String(rawOldName || ""))
    if (!oldName) {
      let oldErr = "Invalid source playlist name."
      setQueueNotice(oldErr, true)
      playlistMutationCompleted(false, "playlist_rename", "", oldErr)
      actionCompleted(false, "failed", "playlist_rename", oldErr)
      return false
    }
    let check = Model.validatePlaylistName(String(rawNewName || ""))
    if (!check.valid) {
      setQueueNotice(check.error, true)
      playlistMutationCompleted(false, "playlist_rename", oldName, check.error)
      actionCompleted(false, "failed", "playlist_rename", check.error)
      return false
    }
    if (oldName === check.name) {
      let sameErr = "New playlist name must be different."
      setQueueNotice(sameErr, true)
      playlistMutationCompleted(false, "playlist_rename", oldName, sameErr)
      actionCompleted(false, "failed", "playlist_rename", sameErr)
      return false
    }
    return _enqueueRpc(
      "playlist_rename",
      "playlist_rename",
      ["--playlist-name", oldName, "--new-name", check.name],
      [],
      { playlistName: check.name, oldPlaylistName: oldName }
    )
  }

  function deletePlaylist(rawName) {
    if (destroying || !sessionReady || capabilities.rm === false) return false
    let exactName = Model.validateExistingPlaylistName(String(rawName || ""))
    if (!exactName) return false
    return _enqueueRpc(
      "playlist_delete",
      "playlist_delete",
      ["--playlist-name", exactName],
      [],
      { playlistName: exactName }
    )
  }

  function addTracksToPlaylist(rawPlaylistName, uris, createNew, originContext) {
    if (destroying || !sessionReady || capabilities.playlistadd === false) return false
    if (!_validateActionOrigin(originContext)) return false
    let targetName = ""
    if (createNew === true) {
      let nameCheck = Model.validatePlaylistName(String(rawPlaylistName || ""))
      if (!nameCheck.valid) {
        setQueueNotice(nameCheck.error, true)
        playlistMutationCompleted(false, "playlist_add", "", nameCheck.error)
        actionCompleted(false, "failed", "playlist_add", nameCheck.error)
        return false
      }
      targetName = nameCheck.name
    } else {
      targetName = Model.validateExistingPlaylistName(String(rawPlaylistName || "")) || ""
      if (!targetName) {
        let badName = "Invalid playlist name."
        setQueueNotice(badName, true)
        playlistMutationCompleted(false, "playlist_add", "", badName)
        actionCompleted(false, "failed", "playlist_add", badName)
        return false
      }
    }
    let check = Model.validateUriBatch(uris)
    if (!check.valid) {
      setQueueNotice(check.error, true)
      lastError = check.error
      playlistMutationCompleted(false, "playlist_add", targetName, check.error)
      actionCompleted(false, "failed", "playlist_add", check.error)
      return false
    }
    let extra = ["--playlist-name", targetName]
    if (createNew === true) extra.push("--create-new")
    extra.push("--uris-stdin")
    return _enqueueRpc(
      "playlist_add",
      "playlist_add",
      extra,
      [],
      {
        playlistName: targetName,
        timeoutMs: check.uris.length > 1 ? batchActionTimeoutMs : actionTimeoutMs,
        stdinPayload: JSON.stringify({ uris: check.uris }) + "\n"
      }
    )
  }

  function addContainerToPlaylist(rawPlaylistName, containerSpec, createNew, originContext) {
    if (destroying || !sessionReady || capabilities.playlistadd === false || capabilities.find === false) return false
    if (!_validateActionOrigin(originContext)) return false
    if (!containerSpec || containerSpec.kind === "playlist") return false
    let targetName = ""
    if (createNew === true) {
      let nameCheck = Model.validatePlaylistName(String(rawPlaylistName || ""))
      if (!nameCheck.valid) {
        setQueueNotice(nameCheck.error, true)
        playlistMutationCompleted(false, "playlist_add", "", nameCheck.error)
        actionCompleted(false, "failed", "playlist_add", nameCheck.error)
        return false
      }
      targetName = nameCheck.name
    } else {
      targetName = Model.validateExistingPlaylistName(String(rawPlaylistName || "")) || ""
      if (!targetName) {
        let badName = "Invalid playlist name."
        setQueueNotice(badName, true)
        playlistMutationCompleted(false, "playlist_add", "", badName)
        actionCompleted(false, "failed", "playlist_add", badName)
        return false
      }
    }
    let cArgs = Model.buildContainerActionArgs(containerSpec)
    if (!cArgs) {
      let msg = "Invalid library selection."
      setQueueNotice(msg, true)
      playlistMutationCompleted(false, "playlist_add", targetName, msg)
      actionCompleted(false, "failed", "playlist_add", msg)
      return false
    }
    let extra = ["--playlist-name", targetName]
    if (createNew === true) extra.push("--create-new")
    extra = extra.concat(cArgs)
    return _enqueueRpc(
      "playlist_add",
      "playlist_add",
      extra,
      [],
      { playlistName: targetName, timeoutMs: batchActionTimeoutMs }
    )
  }

  function removePlaylistEntry(rawPlaylistName, pos, expectedFingerprint, originContext) {
    if (destroying || !sessionReady || capabilities.playlistdelete === false || capabilities.listplaylist === false) return false
    if (!_validateActionOrigin(originContext)) return false
    let exactName = Model.validateExistingPlaylistName(String(rawPlaylistName || ""))
    let p = Model.finiteInt(pos, -1)
    let fp = Model.validatePlaylistFingerprint(String(expectedFingerprint || ""))
    if (!exactName || p < 0 || !fp) {
      let msg = "Playlist snapshot cannot be verified; refresh before editing."
      setQueueNotice(msg, true)
      playlistMutationCompleted(false, "playlist_remove_entry", exactName || "", msg)
      actionCompleted(false, "failed", "playlist_remove_entry", msg)
      return false
    }
    return _enqueueRpc(
      "playlist_remove_entry",
      "playlist_remove_entry",
      [
        "--playlist-name", exactName,
        "--source-pos", String(p),
        "--expected-fingerprint", fp,
        "--max-items", String(Math.max(1, Math.min(Model.MAX_NON_WINDOWED_ITEMS, maxPlaylistVerifyEntries)))
      ],
      [],
      { playlistName: exactName }
    )
  }

  function movePlaylistEntry(rawPlaylistName, fromPos, toPos, expectedFingerprint, originContext) {
    if (destroying || !sessionReady || capabilities.playlistmove === false || capabilities.listplaylist === false) return false
    if (!_validateActionOrigin(originContext)) return false
    let exactName = Model.validateExistingPlaylistName(String(rawPlaylistName || ""))
    let fromP = Model.finiteInt(fromPos, -1)
    let toP = Model.finiteInt(toPos, -1)
    let fp = Model.validatePlaylistFingerprint(String(expectedFingerprint || ""))
    if (!exactName || fromP < 0 || toP < 0 || fromP === toP || !fp) {
      let msg = "Playlist snapshot cannot be verified; refresh before reordering."
      setQueueNotice(msg, true)
      playlistMutationCompleted(false, "playlist_move_entry", exactName || "", msg)
      actionCompleted(false, "failed", "playlist_move_entry", msg)
      return false
    }
    return _enqueueRpc(
      "playlist_move_entry",
      "playlist_move_entry",
      [
        "--playlist-name", exactName,
        "--source-pos", String(fromP),
        "--target-pos", String(toP),
        "--expected-fingerprint", fp,
        "--max-items", String(Math.max(1, Math.min(Model.MAX_NON_WINDOWED_ITEMS, maxPlaylistVerifyEntries)))
      ],
      [],
      { playlistName: exactName, targetPos: toP }
    )
  }

  function saveQueueAsPlaylist(rawName, replaceExisting) {
    if (destroying || !sessionReady || capabilities.save === false) return false
    let check = Model.validatePlaylistName(String(rawName || ""))
    if (!check.valid) {
      setQueueNotice(check.error, true)
      saveQueueCompleted(false, "", false, check.error)
      actionCompleted(false, "failed", "save_queue", check.error)
      return false
    }
    let extra = replaceExisting === true ? ["--replace"] : []
    return _enqueueRpc("save_queue", "save_queue", extra, [check.name], { playlistName: check.name })
  }

  function retryConnect() {
    if (destroying || !watchDemand) return
    reconnectAttempt = 0
    reconnectTimer.stop()
    if (!watchProc.running) _startWatchNow()
  }

  // ----------------------------------------------------------- lifecycle

  onEnabledChanged: {
    if (destroying) return
    if (enabled) {
      reconnectAttempt = 0
      if (watchDemand) _startWatchNow()
    } else {
      _stopWatchNow()
      _invalidateSession(true, "")
      _clearArtworkCaches()
      _artworkCacheEndpointId = ""
    }
  }

  onSurfacePinnedChanged: {
    if (destroying) return
    if (!surfacePinned) {
      cancelAllArtworkRequests()
    } else if (currentArtworkDemand && sessionReady) {
      ensureCurrentArtwork(false)
    }
  }

  onCurrentArtworkDemandChanged: {
    if (destroying) return
    if (currentArtworkDemand) {
      if (sessionReady) ensureCurrentArtwork(false)
    } else {
      cancelCurrentArtwork()
    }
  }

  onWatchDemandChanged: {
    if (destroying) return
    _syncElapsedTimer()
    if (watchDemand) {
      teardownGraceTimer.stop()
      reconnectAttempt = 0
      reconnectTimer.stop()
      if (!watchProc.running) {
        _startWatchNow()
      } else if (watchTermSent) {
        watchRestartPending = true
      } else if (activeSubsystemsKey !== _desiredSubsystems().join(",")) {
        _restartWatchForSubsystems()
      }
    } else {
      reconnectTimer.stop()
      cancelAllArtworkRequests()
      if (watchProc.running) {
        teardownGraceTimer.interval = Math.max(0, teardownGraceMs)
        teardownGraceTimer.restart()
      }
    }
  }

  onActiveSubsystemsChanged: {
    if (destroying || !watchDemand) return
    let nextKey = _desiredSubsystems().join(",")
    if (nextKey !== "" && watchProc.running && !watchTermSent && activeSubsystemsKey !== nextKey) {
      _restartWatchForSubsystems()
    }
  }

  onMusicPanelOpenChanged: {
    if (destroying) return
    if (musicPanelOpen) {
      if (sessionReady) {
        _refreshActivePanelView()
      }
    } else {
      releasePanelData()
      clearQueueNotice()
      frontendLaunchError = ""
      if (!rememberPosition) {
        resetSessionNavigation()
      }
    }
  }

  onRememberPositionChanged: {
    if (!destroying && !rememberPosition && !musicPanelOpen) {
      resetSessionNavigation()
    }
  }

  onMusicSettingsVisibleChanged: {
    if (!destroying && musicSettingsVisible) {
      probeFrontends()
    }
  }

  Component.onCompleted: {
    if (watchDemand) {
      _startWatchNow()
    }
    if (musicSettingsVisible) {
      probeFrontends()
    }
  }

  Component.onDestruction: {
    destroying = true
    teardownGraceTimer.stop()
    reconnectTimer.stop()
    elapsedTimer.stop()
    watchKillTimer.stop()
    snapshotGeneration = 0
    actionQueue = []
    activeActionMeta = null
    activeReconcileMeta = null
    actionAwaitingCompletion = false
    pendingUpdateToken += 1
    updateRequestPending = false
    awaitingUpdateReconcile = false
    actionProc.cancel()
    reconcileProc.cancel()
    _resetBridgeCorrelation()
    cancelAllArtworkRequests()
    releasePanelData()
    frontendProbeProc.cancel()
    frontendLaunchProc.cancel()
    activeWatchGeneration = 0
    if (watchProc.running && !watchTermSent) {
      watchTermSent = true
      watchProc.signal(15)
    }
  }

  // -------------------------------------------------------------- timers

  property Timer teardownGraceTimer: Timer {
    interval: Math.max(0, root.teardownGraceMs)
    repeat: false
    onTriggered: {
      if (root.destroying || root.watchDemand) return
      root._stopWatchNow()
      root._invalidateSession(false, "")
    }
  }

  property Timer reconnectTimer: Timer {
    interval: 1000
    repeat: false
    onTriggered: {
      if (root.destroying || !root.watchDemand) return
      root._startWatchNow()
    }
  }

  property Timer watchKillTimer: Timer {
    interval: Math.max(100, root.watchKillDelayMs)
    repeat: false
    onTriggered: {
      if (root.watchProc.running && root.watchTermSent && !root.watchKillSent) {
        root.watchKillSent = true
        root.watchProc.signal(9)
      }
    }
  }

  property Timer elapsedTimer: Timer {
    interval: 1000
    repeat: true
    running: false
    onTriggered: root._updateInterpolatedElapsed()
  }

  // ----------------------------------------------------------- processes

  property Process watchProc: Process {
    running: false

    stdout: SplitParser {
      splitMarker: "\n"
      onRead: function(data) {
        root._handleWatchLine(data)
      }
    }

    onRunningChanged: {
      if (!running) {
        root.watchKillTimer.stop()
        let wasIntentionalStop = root.watchIntentionalStop || root.watchTermSent
        let exitedGen = root.activeWatchGeneration
        root.watchIntentionalStop = false
        root.watchTermSent = false
        root.watchKillSent = false
        root.activeWatchGeneration = 0
        root.activeSubsystemsKey = ""

        if (root.destroying) return

        if (root.watchRestartPending && root.watchDemand) {
          Qt.callLater(function() {
            if (!root || root.destroying) return
            if (root.watchDemand) root._startWatchNow()
            else root.watchRestartPending = false
          })
          return
        }
        root.watchRestartPending = false

        if (!wasIntentionalStop && exitedGen > 0) {
          if (root.connected || exitedGen === root.connectionGeneration) {
            root._invalidateSession(false, root.lastError || "MPD connection lost")
          }
          if (root.watchDemand) {
            root._scheduleReconnect()
          }
        }
      }
    }
  }

  property Corner.BoundedProcess actionProc: Corner.BoundedProcess {
    maxBytes: 65536
    emitOutputOnFailure: true
    timeoutMs: root.actionTimeoutMs
    onRunningChanged: {
      if (!running && root && !root.destroying && !root.actionAwaitingCompletion && root.actionQueue.length > 0) {
        Qt.callLater(function() { if (root && !root.destroying) root._drainActionQueue() })
      }
    }
    onCompleted: function(ok, output, exitCode, timedOut) {
      var meta = root.activeActionMeta
      root.activeActionMeta = null
      root.actionAwaitingCompletion = false
      if (!root || root.destroying) return
      if (!meta) {
        Qt.callLater(function() { if (root && !root.destroying) root._drainActionQueue() })
        return
      }
      // Drop stale response if generation or endpoint changed while in flight.
      if (!root.sessionReady || meta.generation !== root.connectionGeneration || meta.endpointId !== root.endpointId) {
        Qt.callLater(function() { if (root && !root.destroying) root._drainActionQueue() })
        return
      }

      var res = Model.parseRpcResult(output)
      if (res && res.connectionGeneration > 0 && res.connectionGeneration !== meta.generation) {
        Qt.callLater(function() { if (root && !root.destroying) root._drainActionQueue() })
        return
      }
      if (res && res.endpoint && res.endpoint.id !== meta.endpointId) {
        Qt.callLater(function() { if (root && !root.destroying) root._drainActionQueue() })
        return
      }

      if (ok && res && res.ok) {
        root.lastError = ""
        if (meta.actionName === "play_next") {
          if (res.warning !== "") {
            root.setQueueNotice(res.warning, false)
          } else if (res.priorityCeilingReached) {
            root.setQueueNotice("Added to Play Next (shuffle priority ceiling 255 reached; strict ordering among priority-255 tracks cannot be guaranteed).", false)
          }
        } else if (meta.actionName === "save_queue") {
          let plName = res.playlistName || meta.playlistName
          root.setQueueNotice(res.replaced ? ("Replaced playlist \"" + plName + "\".") : ("Saved playlist \"" + plName + "\"."), false)
          root.saveQueueCompleted(true, plName, res.replaced, "")
        } else if (meta.actionName === "playlist_create") {
          let createdName = res.playlistName || meta.playlistName
          root.setQueueNotice("Created playlist \"" + createdName + "\".", false)
          root.playlistMutationCompleted(true, "playlist_create", createdName, "")
          if (root.musicPanelOpen && root.sessionActiveTab === "playlists" && root.activePlaylistName === "") {
            root.fetchPlaylists()
          }
        } else if (meta.actionName === "playlist_rename") {
          let newName = res.playlistName || meta.playlistName
          let oldName = res.oldName || meta.oldPlaylistName
          root.setQueueNotice("Renamed playlist to \"" + newName + "\".", false)
          root.playlistMutationCompleted(true, "playlist_rename", newName, "")
          if (root.sessionActiveTab === "playlists" && root.activePlaylistName !== "" && root.activePlaylistName === oldName) {
            root.setSessionBreadcrumbs([{ kind: "playlist", value: newName, label: Model.sanitizeString(newName, 128) }])
            if (root.musicPanelOpen) root.fetchPlaylistTracks(newName, root.sessionPageStartFor("playlists"))
          } else if (root.musicPanelOpen && root.sessionActiveTab === "playlists" && root.activePlaylistName === "") {
            root.fetchPlaylists()
          }
        } else if (meta.actionName === "playlist_delete") {
          let delName = res.playlistName || meta.playlistName
          root.setQueueNotice("Deleted playlist \"" + delName + "\".", false)
          root.playlistMutationCompleted(true, "playlist_delete", delName, "")
          if (root.sessionActiveTab === "playlists" && root.activePlaylistName === delName) {
            root._clearPlaylistDetailState(true)
            root.setSessionPageStart("playlists", 0)
            root.setSessionScrollOffset("playlists", 0)
            root.setSessionBreadcrumbs([])
            if (root.musicPanelOpen) root.fetchPlaylists()
          } else if (root.musicPanelOpen && root.sessionActiveTab === "playlists" && root.activePlaylistName === "") {
            root.fetchPlaylists()
          }
        } else if (meta.actionName === "playlist_add") {
          let addPlName = res.playlistName || meta.playlistName
          let addCount = res.addedCount > 0 ? res.addedCount : Math.max(1, res.completedCount)
          root.setQueueNotice("Added " + addCount + (addCount === 1 ? " track" : " tracks") + " to \"" + addPlName + "\".", false)
          root.playlistMutationCompleted(true, "playlist_add", addPlName, "")
          if (root.musicPanelOpen && root.sessionActiveTab === "playlists") {
            if (root.activePlaylistName === addPlName) {
              root.fetchPlaylistTracks(addPlName, root.sessionPageStartFor("playlists"))
            } else if (root.activePlaylistName === "") {
              root.fetchPlaylists()
            }
          }
        } else if (meta.actionName === "playlist_remove_entry") {
          let remPlName = res.playlistName || meta.playlistName
          root.playlistMutationCompleted(true, "playlist_remove_entry", remPlName, "")
          if (root.musicPanelOpen && root.sessionActiveTab === "playlists" && root.activePlaylistName === remPlName) {
            root.fetchPlaylistTracks(remPlName, root.sessionPageStartFor("playlists"))
          }
        } else if (meta.actionName === "playlist_move_entry") {
          let mvPlName = res.playlistName || meta.playlistName
          root.playlistMutationCompleted(true, "playlist_move_entry", mvPlName, "")
          if (root.musicPanelOpen && root.sessionActiveTab === "playlists" && root.activePlaylistName === mvPlName) {
            let targetStart = root.sessionPageStartFor("playlists")
            if (meta.targetPos >= 0) {
              let pStep = Math.max(1, root.playlistPageSize)
              targetStart = Math.floor(meta.targetPos / pStep) * pStep
              root.setSessionPageStart("playlists", targetStart)
            }
            root.fetchPlaylistTracks(mvPlName, targetStart)
          }
        } else if (meta.actionName === "reorder" && root.musicPanelOpen && meta.targetPos >= 0) {
          let pageStep = Math.max(1, root.queuePageSize)
          let targetPageStart = Math.floor(meta.targetPos / pageStep) * pageStep
          if (targetPageStart !== root.queueStart) {
            root.queueStart = targetPageStart
            root.fetchQueue(targetPageStart)
          }
        }
        root.actionCompleted(true, "ok", meta.actionName, "")
        if (meta.actionName === "update" && meta.updateToken === root.pendingUpdateToken && root.updateRequestPending) {
          if (root.status && root.status.updatingDb > 0) {
            root.updateRequestPending = false
            root.awaitingUpdateReconcile = false
          } else {
            root.awaitingUpdateReconcile = true
            if (!root.requestReconcile(meta.endpointId, meta.generation, meta.updateToken)) {
              root.updateRequestPending = false
              root.awaitingUpdateReconcile = false
            }
          }
        }
      } else if (res && res.code === "stale_queue") {
        let staleMsg = res.error || "Queue changed externally; refreshed."
        root.setQueueNotice(staleMsg, false)
        root.actionCompleted(false, "failed", meta.actionName, staleMsg)
        root.requestReconcile(meta.endpointId, meta.generation)
        if (root.musicPanelOpen && root.sessionActiveTab === "queue" && root.sessionSearchQuery.trim() === "") root.fetchQueue(root.queueStart)
      } else if (res && (res.code === "no_such_song" || (res.ackCode === 50 && (meta.actionName === "playid" || meta.actionName === "deleteid" || meta.actionName === "reorder")))) {
        let missingMsg = "Track is no longer in the queue; refreshed."
        root.setQueueNotice(missingMsg, false)
        root.actionCompleted(false, "failed", meta.actionName, res.error || missingMsg)
        root.requestReconcile(meta.endpointId, meta.generation)
        if (root.musicPanelOpen && root.sessionActiveTab === "queue" && root.sessionSearchQuery.trim() === "") root.fetchQueue(root.queueStart)
      } else if (res && res.code === "stale_playlist") {
        let stalePlMsg = res.error || "Playlist changed externally; refreshed."
        root.setQueueNotice(stalePlMsg, false)
        root.playlistMutationCompleted(false, meta.actionName, meta.playlistName || "", stalePlMsg)
        root.actionCompleted(false, "failed", meta.actionName, stalePlMsg)
        if (root.musicPanelOpen && root.sessionActiveTab === "playlists" && root.activePlaylistName !== "") {
          root.fetchPlaylistTracks(root.activePlaylistName, root.sessionPageStartFor("playlists"))
        }
      } else if (res && res.code === "playlist_unverifiable") {
        let unverMsg = res.error || "Playlist exceeds bounded verification limits; positional edit refused."
        root.setQueueNotice(unverMsg, true)
        root.playlistMutationCompleted(false, meta.actionName, meta.playlistName || "", unverMsg)
        root.actionCompleted(false, "failed", meta.actionName, unverMsg)
        if (root.musicPanelOpen && root.sessionActiveTab === "playlists" && root.activePlaylistName !== "") {
          root.fetchPlaylistTracks(root.activePlaylistName, root.sessionPageStartFor("playlists"))
        }
      } else if (res && res.code === "no_such_playlist") {
        let missPlMsg = res.error || "Playlist no longer exists."
        root.setQueueNotice(missPlMsg, true)
        if (meta.actionName.indexOf("playlist_") === 0) {
          root.playlistMutationCompleted(false, meta.actionName, meta.playlistName || "", missPlMsg)
        }
        root.actionCompleted(false, "failed", meta.actionName, missPlMsg)
        if (root.musicPanelOpen) {
          if (root.sessionActiveTab === "playlists") {
            if (root.activePlaylistName !== "" && (root.activePlaylistName === meta.playlistName || root.activePlaylistName === meta.oldPlaylistName)) {
              root._clearPlaylistDetailState(true)
              root.setSessionPageStart("playlists", 0)
              root.setSessionScrollOffset("playlists", 0)
              root.setSessionBreadcrumbs([])
            }
            root.fetchPlaylists()
          } else if (root.playlistItems.length > 0) {
            // Refresh open Add-to-Playlist picker when a deleted destination was rejected.
            root.fetchPlaylists()
          }
        }
      } else if (res && (res.code === "playlist_exists" || res.code === "replace_unsupported")) {
        let plName = res.playlistName || meta.playlistName
        let plMsg = res.error || ("Playlist '" + plName + "' already exists.")
        if (meta.actionName === "save_queue") {
          if (!res.canReplace) root.setQueueNotice(plMsg, true)
          root.saveQueueConflict(plName, res.canReplace, plMsg)
        } else {
          root.setQueueNotice(plMsg, true)
          if (meta.actionName.indexOf("playlist_") === 0) {
            root.playlistMutationCompleted(false, meta.actionName, plName, plMsg)
          }
        }
        root.actionCompleted(false, "failed", meta.actionName, plMsg)
      } else if (timedOut || !res || res.outcome === "unknown" || res.outcome === "partial") {
        // Never blindly retry uncertain/partial mutations; reconcile authoritative state.
        let outcome = res ? res.outcome : "unknown"
        let baseErr = res && res.error ? res.error : (timedOut ? "MPD command timed out" : "MPD command outcome unknown")
        let errMsg = outcome === "partial" && res && res.completedCount > 0
          ? ("Partially completed (" + res.completedCount + " applied): " + baseErr)
          : baseErr
        root.lastError = errMsg
        root.setQueueNotice(errMsg, true)
        if (meta.actionName === "update" && meta.updateToken === root.pendingUpdateToken) {
          root.updateRequestPending = false
          root.awaitingUpdateReconcile = false
        }
        if (meta.actionName === "save_queue") {
          root.saveQueueCompleted(false, meta.playlistName || "", false, errMsg)
        } else if (meta.actionName.indexOf("playlist_") === 0) {
          root.playlistMutationCompleted(false, meta.actionName, meta.playlistName || "", errMsg)
        }
        root.actionCompleted(false, outcome, meta.actionName, errMsg)
        root.requestReconcile(meta.endpointId, meta.generation)
        if (root.musicPanelOpen && root.sessionActiveTab === "queue" && root.sessionSearchQuery.trim() === "") root.fetchQueue(root.queueStart)
        if (root.musicPanelOpen && root.sessionActiveTab === "playlists" && root.sessionSearchQuery.trim() === "") {
          if (root.activePlaylistName !== "") root.fetchPlaylistTracks(root.activePlaylistName, root.sessionPageStartFor("playlists"))
          else root.fetchPlaylists()
        }
      } else {
        let failMsg = res.error || "MPD command failed"
        root.lastError = failMsg
        root.setQueueNotice(failMsg, true)
        if (meta.actionName === "update" && meta.updateToken === root.pendingUpdateToken) {
          root.updateRequestPending = false
          root.awaitingUpdateReconcile = false
        }
        if (meta.actionName === "save_queue") {
          root.saveQueueCompleted(false, meta.playlistName || "", false, failMsg)
        } else if (meta.actionName.indexOf("playlist_") === 0) {
          root.playlistMutationCompleted(false, meta.actionName, meta.playlistName || "", failMsg)
        }
        root.actionCompleted(false, "failed", meta.actionName, failMsg)
      }

      Qt.callLater(function() { if (root && !root.destroying) root._drainActionQueue() })
    }
  }

  property Corner.BoundedProcess queryProc: Corner.BoundedProcess {
    maxBytes: 1048576
    emitOutputOnFailure: true
    timeoutMs: root.queryTimeoutMs
    onCompleted: function(ok, output, exitCode, timedOut) {
      var meta = root.activeQueryMeta
      if (!root || root.destroying || !meta) {
        if (root) root.queueLoading = false
        return
      }
      if (meta.queryGen !== root.queryGeneration) {
        // Superseded by a newer query or panel close; drop silently.
        return
      }
      root.activeQueryMeta = null
      root.queueLoading = false
      if (!root.musicPanelOpen || !root.sessionReady || meta.generation !== root.connectionGeneration || meta.endpointId !== root.endpointId) {
        return
      }
      var res = Model.parseRpcResult(output)
      if (res && res.code === "inconsistent_queue_snapshot") {
        // Finding 1: Reject inconsistent snapshots and perform bounded reconciliation
        // without periodic polling or unbounded retry loops.
        root.queueConsistencyRejectCount += 1
        if (root._queueConsistencyRetries < root.maxQueueConsistencyRetries) {
          root._queueConsistencyRetries += 1
          let retryStart = meta.start
          let retryLimit = meta.limit
          let expectedQueryGen = meta.queryGen
          let expectedConnGen = meta.generation
          let expectedEndpointId = meta.endpointId
          Qt.callLater(function() {
            if (root && !root.destroying && root.musicPanelOpen && root.sessionReady &&
                root.queryGeneration === expectedQueryGen &&
                root.connectionGeneration === expectedConnGen &&
                root.endpointId === expectedEndpointId) {
              root.fetchQueue(retryStart, retryLimit, true)
            }
          })
        } else {
          root.setQueueNotice("Queue changed repeatedly during refresh; waiting for queue to settle.", false)
        }
        return
      }
      if (!ok || !res || !res.ok || !res.queue) {
        // Preserve last-known-good queue state on transient query failure (REQ-REL-04).
        let qErr = (res && res.error) ? res.error : (timedOut ? "Queue refresh timed out" : "Failed to load queue")
        root.setQueueNotice(qErr, true)
        return
      }
      if (res.connectionGeneration > 0 && res.connectionGeneration !== meta.generation) return
      if (res.endpoint && res.endpoint.id !== meta.endpointId) return
      // Reject stale queue revisions so an older snapshot can never replace newer queue state.
      if (res.queue.playlistVersion >= 0 && root.queuePlaylistVersion >= 0 && res.queue.playlistVersion < root.queuePlaylistVersion) {
        return
      }
      if (res.queue.playlistVersion >= 0 && root.status && root.status.playlistVersion >= 0 && res.queue.playlistVersion < root.status.playlistVersion) {
        if (root._queueConsistencyRetries < root.maxQueueConsistencyRetries) {
          root._queueConsistencyRetries += 1
          let staleStart = meta.start
          let staleLimit = meta.limit
          let expectedQueryGen = meta.queryGen
          let expectedConnGen = meta.generation
          let expectedEndpointId = meta.endpointId
          Qt.callLater(function() {
            if (root && !root.destroying && root.musicPanelOpen && root.sessionReady &&
                root.queryGeneration === expectedQueryGen &&
                root.connectionGeneration === expectedConnGen &&
                root.endpointId === expectedEndpointId) {
              root.fetchQueue(staleStart, staleLimit, true)
            }
          })
        }
        return
      }
      // If a remembered queue page offset is now beyond the shrunk queue length,
      // clamp cleanly to the last valid page and clear the stale scroll offset.
      if (res.queue.totalLength > 0 && res.queue.start >= res.queue.totalLength && res.queue.items.length === 0) {
        let clampedStart = Math.floor((res.queue.totalLength - 1) / Math.max(1, root.queuePageSize)) * Math.max(1, root.queuePageSize)
        if (clampedStart !== res.queue.start) {
          root.setSessionPageStart("queue", clampedStart)
          root.setSessionScrollOffset("queue", 0)
          let expectedQueryGen = meta.queryGen
          let expectedConnGen = meta.generation
          let expectedEndpointId = meta.endpointId
          Qt.callLater(function() {
            if (root && !root.destroying && root.musicPanelOpen && root.sessionReady &&
                root.queryGeneration === expectedQueryGen &&
                root.connectionGeneration === expectedConnGen &&
                root.endpointId === expectedEndpointId) {
              root.fetchQueue(clampedStart, meta.limit)
            }
          })
          return
        }
      }
      // Finding 1: Queue queries update ONLY queue state and never overwrite
      // real-time playback status/currentSong maintained by the idle watcher.
      root._queueConsistencyRetries = 0
      root.queueItems = res.queue.items
      root.queueTotalLength = res.queue.totalLength
      root.queueStart = res.queue.start
      root.queueEnd = res.queue.end
      root.queueHasMore = res.queue.hasMore
      root.queuePlaylistVersion = res.queue.playlistVersion
      root.setSessionPageStart("queue", res.queue.start)
      root.queueRevision += 1
      root.queueUpdated(root.queuePlaylistVersion, root.queueTotalLength)
    }
  }

  property Corner.BoundedProcess libraryProc: Corner.BoundedProcess {
    maxBytes: 1048576
    emitOutputOnFailure: true
    timeoutMs: root.queryTimeoutMs
    onCompleted: function(ok, output, exitCode, timedOut) {
      var meta = root.activeLibraryQueryMeta
      if (!root || root.destroying || !meta) {
        if (root) {
          root.libraryLoading = false
          root.searchLoading = false
        }
        return
      }
      if (meta.queryGen !== root.libraryQueryGeneration) {
        // Superseded by a newer navigation, search, or panel close; drop silently.
        return
      }
      root.activeLibraryQueryMeta = null
      if (meta.kind === "search") root.searchLoading = false
      else root.libraryLoading = false

      if (!root.musicPanelOpen || !root.sessionReady || meta.generation !== root.connectionGeneration || meta.endpointId !== root.endpointId) {
        return
      }

      var expectedCtxKey = meta.kind === "search" ? root.currentSearchContextKey : root.currentLibraryContextKey
      if (!meta.contextKey || meta.contextKey !== expectedCtxKey) {
        // Navigation or search context changed before response arrived; reject stale result (Finding 2).
        return
      }

      var res = Model.parseRpcResult(output)
      if (res && res.connectionGeneration > 0 && res.connectionGeneration !== meta.generation) return
      if (res && res.endpoint && res.endpoint.id !== meta.endpointId) return

      if (meta.kind === "search") {
        if (!ok || !res || !res.ok || !res.search) {
          // Preserve LKG results ONLY when refreshing the exact same search context (REQ-REL-04 + Finding 2).
          if (root.searchResultContextKey !== meta.contextKey) {
            root._clearSearchState(false)
          }
          root.searchError = (res && res.error) ? res.error : (timedOut ? "Library search timed out" : "Library search failed")
          return
        }
        if (meta.start > 0 && res.search.tracks.length === 0 && !res.search.truncated && res.search.warning === "") {
          // Remembered search page is beyond current result count; fall back cleanly to page 0.
          root.setSessionPageStart("search", 0)
          root.setSessionScrollOffset("search", 0)
          root.fetchSearch(meta.query, 0, meta.limit)
          return
        }
        root.searchError = ""
        root.searchExecutedQuery = res.search.query
        root.searchTracks = root._stampItemsWithContext(res.search.tracks, meta.contextKey, meta.endpointId, meta.generation, [])
        root.searchArtists = root._stampItemsWithContext(res.search.artists, meta.contextKey, meta.endpointId, meta.generation, [])
        root.searchAlbums = root._stampItemsWithContext(res.search.albums, meta.contextKey, meta.endpointId, meta.generation, [])
        root.searchStart = res.search.start
        root.searchEnd = res.search.end
        root.searchHasMore = res.search.hasMore
        root.searchTruncated = res.search.truncated
        root.searchWarning = res.search.warning
        root.searchResultContextKey = meta.contextKey
        root.searchResultContext = {
          kind: "search",
          endpointId: meta.endpointId,
          generation: meta.generation,
          contextKey: meta.contextKey,
          query: res.search.query,
          start: res.search.start
        }
        root.setSessionPageStart("search", res.search.start)
        root.searchRevision += 1
        root.searchUpdated(root.searchExecutedQuery, root.searchTracks.length)
        return
      }

      if (!ok || !res || !res.ok || !res.browse) {
        // Preserve LKG library view ONLY when refreshing the exact same navigation context (REQ-REL-04 + Finding 2).
        if (root.libraryResultContextKey !== meta.contextKey) {
          root._clearLibraryResults(false)
        }
        root.libraryError = (res && res.error) ? res.error : (timedOut ? "Library load timed out" : "Failed to load library")
        return
      }
      if (meta.start > 0 && res.browse.items.length === 0 && !res.browse.truncated && res.browse.overflowReason === "" && res.browse.warning === "") {
        // Remembered library page is beyond current item count; fall back cleanly to page 0.
        root.setSessionPageStart(meta.tab, 0)
        root.setSessionScrollOffset(meta.tab, 0)
        root.fetchLibraryView(0, meta.limit)
        return
      }
      root.libraryError = ""
      root.libraryViewKind = res.browse.viewKind
      root.libraryItems = root._stampItemsWithContext(res.browse.items, meta.contextKey, meta.endpointId, meta.generation, meta.breadcrumbSnapshot)
      root.libraryStart = res.browse.start
      root.libraryEnd = res.browse.end
      root.libraryHasMore = res.browse.hasMore
      root.libraryTruncated = res.browse.truncated
      root.libraryWarning = res.browse.warning
      root.libraryWindowed = res.browse.windowed
      root.libraryResultContextKey = meta.contextKey
      root.libraryResultContext = {
        kind: "library",
        endpointId: meta.endpointId,
        generation: meta.generation,
        contextKey: meta.contextKey,
        tab: res.browse.tab,
        breadcrumbStack: meta.breadcrumbSnapshot,
        start: res.browse.start
      }
      root.setSessionPageStart(res.browse.tab, res.browse.start)
      root.libraryRevision += 1
      root.libraryUpdated(res.browse.tab, root.libraryViewKind, root.libraryItems.length)
    }
  }

  property Corner.BoundedProcess playlistProc: Corner.BoundedProcess {
    maxBytes: 1048576
    emitOutputOnFailure: true
    timeoutMs: root.queryTimeoutMs
    onCompleted: function(ok, output, exitCode, timedOut) {
      var meta = root.activePlaylistQueryMeta
      if (!root || root.destroying || !meta) {
        if (root) {
          root.playlistListLoading = false
          root.playlistDetailLoading = false
        }
        return
      }
      if (meta.queryGen !== root.playlistQueryGeneration) {
        return
      }
      root.activePlaylistQueryMeta = null
      if (meta.kind === "playlists") root.playlistListLoading = false
      else root.playlistDetailLoading = false

      if (!root.musicPanelOpen || !root.sessionReady || meta.generation !== root.connectionGeneration || meta.endpointId !== root.endpointId) {
        return
      }

      var res = Model.parseRpcResult(output)
      if (res && res.connectionGeneration > 0 && res.connectionGeneration !== meta.generation) return
      if (res && res.endpoint && res.endpoint.id !== meta.endpointId) return

      if (meta.kind === "playlists") {
        if (meta.contextKey !== root.currentPlaylistListContextKey) return
        if (!ok || !res || !res.ok || !res.playlists) {
          if (root.playlistListContextKey !== meta.contextKey) {
            root._clearPlaylistListState(false)
          }
          root.playlistListError = (res && res.error) ? res.error : (timedOut ? "Playlist list timed out" : "Failed to load stored playlists")
          return
        }
        let stampedPls = []
        for (let i = 0; i < res.playlists.items.length; i++) {
          let cp = Object.assign({}, res.playlists.items[i])
          cp._contextKey = meta.contextKey
          cp._endpointId = meta.endpointId
          cp._generation = meta.generation
          stampedPls.push(cp)
        }
        root.playlistListError = ""
        root.playlistItems = stampedPls
        root.playlistListTruncated = res.playlists.truncated
        root.playlistListWarning = res.playlists.warning
        root.playlistListContextKey = meta.contextKey
        root.playlistListRevision += 1
        root.playlistsUpdated(root.playlistItems.length)
        return
      }

      // playlist_tracks detail response
      if (!meta.contextKey || meta.contextKey !== root.currentPlaylistDetailContextKey) {
        return
      }
      if (res && res.code === "inconsistent_playlist_snapshot") {
        root.playlistConsistencyRejectCount += 1
        if (root._playlistConsistencyRetries < root.maxPlaylistConsistencyRetries) {
          root._playlistConsistencyRetries += 1
          let retryName = meta.playlistName
          let retryStart = meta.start
          let retryLimit = meta.limit
          let expectedQueryGen = meta.queryGen
          let expectedConnGen = meta.generation
          let expectedEndpointId = meta.endpointId
          let expectedCtxKey = meta.contextKey
          Qt.callLater(function() {
            if (root && !root.destroying && root.musicPanelOpen && root.sessionReady &&
                root.playlistQueryGeneration === expectedQueryGen &&
                root.connectionGeneration === expectedConnGen &&
                root.endpointId === expectedEndpointId &&
                root.currentPlaylistDetailContextKey === expectedCtxKey) {
              root.fetchPlaylistTracks(retryName, retryStart, retryLimit, true)
            }
          })
        } else {
          root.setQueueNotice("Playlist changed repeatedly during refresh; waiting for edits to settle.", false)
        }
        return
      }
      if (res && res.code === "no_such_playlist") {
        let missingMsg = res.error || ("Playlist \"" + meta.playlistName + "\" no longer exists.")
        root.setQueueNotice(missingMsg, true)
        root._clearPlaylistDetailState(false)
        root.setSessionPageStart("playlists", 0)
        root.setSessionScrollOffset("playlists", 0)
        root.setSessionBreadcrumbs([])
        root.fetchPlaylists()
        return
      }
      if (!ok || !res || !res.ok || !res.playlistDetail) {
        if (root.playlistDetailContextKey !== meta.contextKey) {
          root._clearPlaylistDetailState(false)
        }
        root.playlistDetailError = (res && res.error) ? res.error : (timedOut ? "Playlist load timed out" : "Failed to load playlist tracks")
        return
      }
      if (meta.start > 0 && res.playlistDetail.items.length === 0 && !res.playlistDetail.truncated && res.playlistDetail.overflowReason === "" && res.playlistDetail.warning === "") {
        let clampedPlStart = (res.playlistDetail.totalLength > 0)
          ? Math.floor((res.playlistDetail.totalLength - 1) / Math.max(1, root.playlistPageSize)) * Math.max(1, root.playlistPageSize)
          : 0
        if (clampedPlStart !== meta.start) {
          root.setSessionPageStart("playlists", clampedPlStart)
          root.setSessionScrollOffset("playlists", 0)
          let expectedQueryGen = meta.queryGen
          let expectedConnGen = meta.generation
          let expectedEndpointId = meta.endpointId
          let clampName = meta.playlistName
          let clampLimit = meta.limit
          Qt.callLater(function() {
            if (root && !root.destroying && root.musicPanelOpen && root.sessionReady &&
                root.playlistQueryGeneration === expectedQueryGen &&
                root.connectionGeneration === expectedConnGen &&
                root.endpointId === expectedEndpointId &&
                root.activePlaylistName === clampName) {
              root.fetchPlaylistTracks(clampName, clampedPlStart, clampLimit)
            }
          })
          return
        }
      }

      root._playlistConsistencyRetries = 0
      let det = res.playlistDetail
      let stampedTracks = []
      for (let j = 0; j < det.items.length; j++) {
        let tc = Object.assign({}, det.items[j])
        tc._contextKey = meta.contextKey
        tc._endpointId = meta.endpointId
        tc._generation = meta.generation
        tc._playlistName = det.name
        tc._fingerprint = det.fingerprint
        stampedTracks.push(tc)
      }
      root.playlistDetailError = ""
      root.playlistDetailName = det.name
      root.playlistDetailDisplayName = det.displayName
      root.playlistTracks = stampedTracks
      root.playlistDetailStart = det.start
      root.playlistDetailEnd = det.end
      root.playlistDetailTotalLength = det.totalLength
      root.playlistDetailHasMore = det.hasMore
      root.playlistDetailTruncated = det.truncated
      root.playlistDetailWarning = det.warning
      root.playlistDetailWindowed = det.windowed
      root.playlistDetailFingerprint = det.fingerprint
      root.playlistDetailVerifiable = det.verifiable
      root.playlistDetailEditDisabledReason = det.editDisabledReason
      root.playlistDetailContextKey = meta.contextKey
      root.playlistDetailContext = {
        kind: "playlist_detail",
        endpointId: meta.endpointId,
        generation: meta.generation,
        contextKey: meta.contextKey,
        playlistName: det.name,
        fingerprint: det.fingerprint,
        start: det.start
      }
      root.setSessionPageStart("playlists", det.start)
      root.playlistDetailRevision += 1
      root.playlistDetailUpdated(det.name, root.playlistTracks.length)
    }
  }

  property Corner.BoundedProcess reconcileProc: Corner.BoundedProcess {
    maxBytes: 131072
    timeoutMs: root.reconcileTimeoutMs
    onCompleted: function(ok, output) {
      var meta = root.activeReconcileMeta
      root.activeReconcileMeta = null
      if (!root || root.destroying || !meta) return
      let isForPendingUpdate = meta.updateToken > 0 && meta.updateToken === root.pendingUpdateToken && root.awaitingUpdateReconcile
      if (!ok) {
        if (isForPendingUpdate) {
          root.updateRequestPending = false
          root.awaitingUpdateReconcile = false
        }
        return
      }
      if (!root.sessionReady || meta.generation !== root.connectionGeneration || meta.endpointId !== root.endpointId) return
      var res = Model.parseRpcResult(output)
      if (!res || !res.ok) {
        if (isForPendingUpdate) {
          root.updateRequestPending = false
          root.awaitingUpdateReconcile = false
        }
        return
      }
      if (res.connectionGeneration > 0 && res.connectionGeneration !== meta.generation) return
      if (res.endpoint && res.endpoint.id !== meta.endpointId) return
      if (res.hasStatus || res.hasCurrentSong) {
        if (isForPendingUpdate) {
          root.updateRequestPending = false
          root.awaitingUpdateReconcile = false
        }
        root._applyStatusAndSong(
          res.hasStatus ? (res.status || {}) : root.status,
          res.hasCurrentSong ? (res.currentSong || {}) : root.currentSong,
          root.endpointId,
          root.endpointLabel,
          root.protocolVersion
        )
      }
    }
  }

  property Corner.BoundedProcess bridgeProbeProc: Corner.BoundedProcess {
    maxBytes: 4096
    emitOutputOnFailure: true
    timeoutMs: 2500
    onRunningChanged: {
      if (!running && root && !root.destroying && root.activeBridgeProbeMeta === null && root._pendingBridgeProbes.length > 0) {
        Qt.callLater(function() { if (root && !root.destroying) root._drainBridgeProbeQueue() })
      }
    }
    onCompleted: function(ok, output) {
      var meta = root.activeBridgeProbeMeta
      root.activeBridgeProbeMeta = null
      if (!root || root.destroying || !meta) return
      let curTok = root._activeBridgeTokens[meta.busName]
      let ownerStillCurrent = curTok !== undefined && String(curTok) === String(meta.instanceToken || "")
      if (root.sessionReady && ownerStillCurrent && meta.generation === root.connectionGeneration && meta.endpointId === root.endpointId && ok) {
        let res = Model.parseRpcResult(output)
        if (res && res.ok &&
            (res.connectionGeneration <= 0 || res.connectionGeneration === meta.generation) &&
            (!res.endpoint || res.endpoint.id === meta.endpointId) &&
            res.busName === meta.busName &&
            (res.bridgeMatch === "same_process" || res.bridgeMatch === "exact_endpoint" || res.bridgeMatch === "mismatch" || res.bridgeMatch === "ambiguous")) {
          let next = Object.assign({}, root.verifiedBridgeMatches)
          next[meta.busName] = {
            match: res.bridgeMatch,
            instanceToken: String(meta.instanceToken || ""),
            bridgeOwner: res.bridgeOwner || "",
            endpointId: meta.endpointId,
            generation: meta.generation
          }
          root.verifiedBridgeMatches = root._pruneObjectCap(next, root.maxBridgeCorrelationRecords)
        }
      }
      Qt.callLater(function() { if (root && !root.destroying) root._drainBridgeProbeQueue() })
    }
  }

  property Corner.BoundedProcess frontendProbeProc: Corner.BoundedProcess {
    maxBytes: 16384
    timeoutMs: 3000
    onCompleted: function(ok, output) {
      if (!root || root.destroying || !ok) return
      let parsed = Model.parseFrontendProbeResult(output)
      if (parsed && parsed.ok) {
        root.detectedFrontends = parsed.presets
      }
    }
  }

  property Corner.BoundedProcess frontendLaunchProc: Corner.BoundedProcess {
    maxBytes: 16384
    timeoutMs: 3000
    onCompleted: function(ok, output) {
      if (!root || root.destroying) return
      let parsed = ok ? Model.parseFrontendProbeResult(output) : null
      let argv = parsed && parsed.resolved ? Model.buildExternalFrontendLaunchArgv(parsed.resolved) : null
      if (argv && argv.length > 0) {
        root.frontendLaunchError = ""
        root.lastLaunchedArgv = argv
        if (!root.dryRunExternalLaunch) {
          Quickshell.execDetached(argv)
        }
        root.externalFrontendLaunched(argv)
      } else {
        let err = (parsed && parsed.resolved && parsed.resolved.error) ? parsed.resolved.error : "Configured external frontend is not available"
        root.frontendLaunchError = err
        root.externalFrontendLaunchFailed(err)
      }
    }
  }

  property Corner.BoundedProcess artProc0: Corner.BoundedProcess {
    maxBytes: Model.ARTWORK_MAX_REPLY_BYTES
    emitOutputOnFailure: true
    timeoutMs: root.artworkTimeoutMs
    onRunningChanged: {
      if (!running && root && !root.destroying && root._artSlotMeta[0] === null && root._artPendingQueue.length > 0) {
        Qt.callLater(function() { if (root && !root.destroying) root._drainArtworkQueue() })
      }
    }
    onCompleted: function(ok, output, exitCode, timedOut) {
      root._handleArtworkCompleted(0, ok, output, exitCode, timedOut)
    }
  }

  property Corner.BoundedProcess artProc1: Corner.BoundedProcess {
    maxBytes: Model.ARTWORK_MAX_REPLY_BYTES
    emitOutputOnFailure: true
    timeoutMs: root.artworkTimeoutMs
    onRunningChanged: {
      if (!running && root && !root.destroying && root._artSlotMeta[1] === null && root._artPendingQueue.length > 0) {
        Qt.callLater(function() { if (root && !root.destroying) root._drainArtworkQueue() })
      }
    }
    onCompleted: function(ok, output, exitCode, timedOut) {
      root._handleArtworkCompleted(1, ok, output, exitCode, timedOut)
    }
  }

  // ------------------------------------------------ MediaCard adapter

  component MpdAdapter: QtObject {
    readonly property bool isNativeMpd: true
    readonly property string uniqueId: Model.NATIVE_MPD_UNIQUE_ID
    readonly property string dbusName: Model.NATIVE_MPD_KEY
    readonly property string identity: "MPD"
    readonly property string desktopEntry: "mpd"
    readonly property bool isPlaying: root.connected && root.status.state === "play"
    readonly property int playbackState: Model.mpdPlaybackState(root.status.state)
    readonly property string trackTitle: Model.mpdDisplayTitle(root.status, root.currentSong)
    readonly property string trackArtist: Model.mpdDisplayArtist(root.status, root.currentSong)
    readonly property string trackAlbum: root.currentSong.album
    readonly property string trackArtUrl: ""
    readonly property bool canControl: root.connected
    readonly property bool canPlay: root.connected && root.status.playlistLength > 0
    readonly property bool canPause: root.connected && root.status.state === "play"
    readonly property bool canTogglePlaying: canPlay || canPause
    readonly property bool canGoPrevious: root.connected && root.status.playlistLength > 0
    readonly property bool canGoNext: root.connected && root.status.playlistLength > 0
    readonly property bool canSeek: root.connected && root.currentSong.id >= 0 && root.status.duration > 0 && root.capabilities.seekcur !== false
    readonly property bool positionSupported: root.connected && root.currentSong.id >= 0
    readonly property bool lengthSupported: root.connected && root.currentSong.id >= 0 && root.status.duration > 0
    readonly property real length: root.status.duration
    readonly property real position: root.interpolatedElapsed
    readonly property bool canRaise: false

    signal trackChanged()

    function play() { root.play() }
    function pause() { root.pause() }
    function togglePlaying() { root.togglePlaying() }
    function previous() { root.previous() }
    function next() { root.next() }
    function seekTo(seconds) { root.seek(seconds) }
  }

  property MpdAdapter mpdAdapterObj: MpdAdapter {}
}
