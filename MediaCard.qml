// Compact playback card adapted from Island's MediaView.qml (MIT).
import QtQuick
import QtQuick.Controls
import Quickshell
import Quickshell.Io
import Quickshell.Widgets
import Quickshell.Hyprland
import Quickshell.Services.Mpris
import qs.Commons as Commons
import qs.Ui as Ui
import "MediaModel.js" as Model
import "music/Model.js" as MusicModel

Rectangle {
  id: card
  property bool active: false
  property bool showMedia: true
  property var mediaService: null
  property var musicBackend: null
  property string musicCardAction: "panel"
  property string musicExternalFrontend: ""
  property color foreground: "white"
  property color accent: "white"
  property string fontFamily: "sans"
  property string selectedKey: ""
  signal dismissRequested()
  signal openMusicRequested()
  signal openExternalMusicRequested()
  property var handoff: null
  property double handoffDeadline: 0
  property string handoffMessage: ""
  property var playersOverride: null
  property var mprisCorrelationLatch: null
  property string suppressedMprisKey: ""
  property string mprisCorrelationState: "disabled"
  property var ambiguousMprisKeys: []
  property var _mpdBridgeInstances: ({})
  property int _mpdBridgeTokenSeq: 0
  property bool _refreshingCorrelation: false
  readonly property var rawMprisPlayers: playersOverride !== null ? playersOverride : (Mpris.players ? Mpris.players.values : [])
  readonly property var mpdMprisCandidates: {
    var out = []
    var raw = rawMprisPlayers || []
    for (var i = 0; i < raw.length; i++) {
      if (MusicModel.isMpdMprisCandidate(raw[i])) out.push(raw[i])
    }
    return out
  }
  readonly property var players: {
    var out = []
    var raw = rawMprisPlayers || []
    for (var i = 0; i < raw.length; i++) {
      var p = raw[i]
      if (!p) continue
      if (suppressedMprisKey !== "" && Model.key(p) === suppressedMprisKey) continue
      out.push(p)
    }
    if (musicBackend && musicBackend.enabled && musicBackend.connected && musicBackend.playerAdapter) {
      out.push(musicBackend.playerAdapter)
    }
    return out
  }
  readonly property var sources: Model.candidates(players)
  readonly property var sourceRows: Model.rows(players)
  readonly property var player: Model.choose(players, selectedKey, mediaService ? mediaService.activePlayer : null)
  readonly property bool isNativeMpdSelected: !!player && player.isNativeMpd === true
  readonly property bool useExternalMpdAction: isNativeMpdSelected && musicCardAction === "external" && musicExternalFrontend !== ""
  readonly property bool canActivateMpdCard: isNativeMpdSelected && (musicCardAction === "panel" || musicCardAction === "external")
  readonly property bool canOpenPlayer: !isNativeMpdSelected && !!Model.openMethod(player, players, Hyprland.toplevels.values)
  readonly property bool canActivateArtwork: isNativeMpdSelected ? canActivateMpdCard : canOpenPlayer
  readonly property bool playing: !!player && player.isPlaying
  readonly property bool progressActive: progressTimer.running
  property string artworkHelperPath: decodeURIComponent(String(Qt.resolvedUrl("media_artwork.py")).replace(/^file:\/\//, ""))
  property string artworkCacheDir: ""
  property string artworkCurlBinary: "curl"
  property string artworkDecoder: "auto"
  property bool artworkAllowLoopbackHttp: false
  readonly property string effectiveArtworkCacheDir: {
    if (artworkCacheDir !== "") return artworkCacheDir
    var base = Quickshell.env("XDG_CACHE_HOME") || (Quickshell.env("HOME") + "/.cache")
    return base + "/omarchy-corner/media-art"
  }
  readonly property string rawArtUrl: card.active && card.visible && card.player && !card.isNativeMpdSelected ? Model.artUrl(card.player.trackArtUrl, card.artworkAllowLoopbackHttp) : ""
  readonly property string artworkKey: Model.artworkRequestKey(rawArtUrl, card.player)
  readonly property bool nativeMpdArtworkActive: card.active && card.visible && card.isNativeMpdSelected && !!card.musicBackend
  readonly property string nativeMpdArtUrl: card.nativeMpdArtworkActive ? String(card.musicBackend.currentSongArtworkUrl || "") : ""
  property string resolvedArtUrl: ""
  readonly property string displayedArtUrl: card.isNativeMpdSelected ? card.nativeMpdArtUrl : card.resolvedArtUrl
  property string retriedArtKey: ""
  property var artworkMemCache: ({})
  property var artworkMemOrder: []
  readonly property bool artworkRequested: card.isNativeMpdSelected
    ? (card.nativeMpdArtUrl !== "" || !!(card.musicBackend && card.musicBackend.currentArtworkRequested))
    : (rawArtUrl !== "" || String(cover.url) !== "")
  readonly property bool artworkReady: cover.status === Image.Ready
  readonly property bool artworkLoading: card.isNativeMpdSelected
    ? !!(card.musicBackend && card.musicBackend.currentArtworkLoading)
    : artProc.busy
  readonly property bool canSeek: !!player && player.canControl && player.canSeek && player.positionSupported && player.lengthSupported && isFinite(player.length) && player.length > 0
  readonly property real trackLength: player && player.lengthSupported && isFinite(player.length) && player.length > 0 ? player.length : 0
  property real sampledPosition: -1
  readonly property real shownPosition: seekArea.pressed ? seekArea.fraction * trackLength : sampledPosition
  visible: showMedia && !!player
  implicitHeight: 120
  height: implicitHeight
  radius: 16
  color: Qt.alpha(foreground, cardBodyMouse.containsMouse && card.canActivateMpdCard ? 0.12 : 0.08)

  function selectNativeMpd() {
    if (musicBackend && musicBackend.enabled) {
      selectedKey = MusicModel.NATIVE_MPD_KEY
    }
  }

  function _bridgeCandidateFingerprint(cand) {
    // Only use production player-instance identity properties from Quickshell MprisPlayer;
    // do NOT include `uniqueId` (which is a per-track counter in Quickshell 0.3.2).
    return {
      identity: String(cand && cand.identity || ""),
      desktopEntry: String(cand && cand.desktopEntry || "")
    }
  }

  function _syncMpdBridgeInstances() {
    var prevMap = _mpdBridgeInstances || ({})
    var nextMap = ({})
    var activeTokens = ({})
    var cands = mpdMprisCandidates || []
    var lim = Math.min(cands.length, 8)
    var invalidatedKeys = []

    for (var i = 0; i < lim; i++) {
      var cand = cands[i]
      var candKey = MusicModel.playerKey(cand)
      if (!candKey) continue
      var fp = _bridgeCandidateFingerprint(cand)
      var prev = prevMap[candKey]
      // Quickshell 0.3.2 destroys and recreates the MprisPlayer QObject when a D-Bus
      // bridge unregisters and re-registers (`prev.ref !== cand`).
      var unchanged = !!(
        prev &&
        prev.ref === cand &&
        prev.identity === fp.identity &&
        prev.desktopEntry === fp.desktopEntry
      )
      if (unchanged) {
        nextMap[candKey] = prev
        activeTokens[candKey] = prev.token
      } else {
        _mpdBridgeTokenSeq += 1
        var tok = "b" + String(_mpdBridgeTokenSeq)
        nextMap[candKey] = {
          ref: cand,
          identity: fp.identity,
          desktopEntry: fp.desktopEntry,
          token: tok
        }
        activeTokens[candKey] = tok
        if (prev) invalidatedKeys.push(candKey)
      }
    }

    var prevKeys = Object.keys(prevMap)
    for (var j = 0; j < prevKeys.length; j++) {
      if (!nextMap[prevKeys[j]]) invalidatedKeys.push(prevKeys[j])
    }

    _mpdBridgeInstances = nextMap

    if (invalidatedKeys.length > 0) {
      if (mprisCorrelationLatch && invalidatedKeys.indexOf(mprisCorrelationLatch.dbusName) >= 0) {
        mprisCorrelationLatch = null
      }
    }

    if (musicBackend && typeof musicBackend.syncActiveBridgeInstances === "function") {
      musicBackend.syncActiveBridgeInstances(activeTokens)
    }
    return activeTokens
  }

  function refreshMprisCorrelation() {
    if (_refreshingCorrelation) return
    _refreshingCorrelation = true
    try {
      var activeTokens = _syncMpdBridgeInstances()
      var effectiveElapsed = musicBackend && typeof musicBackend.currentElapsed === "function"
        ? musicBackend.currentElapsed()
        : (musicBackend && typeof musicBackend.interpolatedElapsed === "number" ? musicBackend.interpolatedElapsed : -1)
      var res = MusicModel.evaluateMpdMprisCorrelation(
        rawMprisPlayers,
        musicBackend ? musicBackend.status : null,
        musicBackend ? musicBackend.currentSong : null,
        musicBackend ? musicBackend.endpointId : "",
        musicBackend ? musicBackend.connectionGeneration : 0,
        !!(musicBackend && musicBackend.enabled),
        mprisCorrelationLatch,
        effectiveElapsed,
        musicBackend ? musicBackend.verifiedBridgeMatches : null,
        activeTokens
      )
      mprisCorrelationLatch = res.latch
      suppressedMprisKey = res.suppressedKey
      mprisCorrelationState = res.state
      ambiguousMprisKeys = res.ambiguousKeys
      if (res.suppressedKey !== "" && selectedKey === res.suppressedKey && musicBackend && musicBackend.enabled) {
        selectedKey = MusicModel.NATIVE_MPD_KEY
      }
      if (mpdMprisCandidates.length === 1 && musicBackend && musicBackend.sessionReady && typeof musicBackend.requestBridgeCorrelation === "function") {
        var cand = mpdMprisCandidates[0]
        var candKey = MusicModel.playerKey(cand)
        var candTok = activeTokens[candKey] || ""
        var epMatch = MusicModel.compareEndpointIdentity(cand.identity, musicBackend.endpointId)
        if (candKey !== "" && (epMatch === "unknown" || epMatch === "ambiguous_loopback")) {
          musicBackend.requestBridgeCorrelation(candKey, candTok)
        }
      }
    } finally {
      _refreshingCorrelation = false
    }
  }

  function _syncNativeMpdArtworkDemand() {
    if (card.musicBackend && typeof card.musicBackend.setDashboardArtworkVisible === "function") {
      card.musicBackend.setDashboardArtworkVisible(card.nativeMpdArtworkActive)
    }
  }
  onNativeMpdArtworkActiveChanged: _syncNativeMpdArtworkDemand()
  onRawMprisPlayersChanged: refreshMprisCorrelation()
  onMusicBackendChanged: {
    refreshMprisCorrelation()
    _syncNativeMpdArtworkDemand()
  }

  function activateMpdCard() {
    if (!canActivateMpdCard) return
    if (useExternalMpdAction) openExternalMusicRequested()
    else openMusicRequested()
  }

  function activateArtwork() {
    if (isNativeMpdSelected) {
      activateMpdCard()
      return
    }
    openSelectedPlayer()
  }

  function openSelectedPlayer() {
    if (!canOpenPlayer || !player) return
    const id = Model.key(player)
    if (!id) return
    dismissRequested()
    Qt.callLater(function() {
      const target = Model.find(card.players, id)
      if (target) Model.openPlayer(target, card.players, Hyprland.toplevels.values)
    })
  }
  function _updateSampledPosition() {
    if (!active || !visible || !player || !player.positionSupported) { sampledPosition = -1; return }
    var p = Number(player.position)
    sampledPosition = isFinite(p) && p >= 0 ? p : -1
  }
  function samplePosition() {
    if (musicBackend && musicBackend.connected) refreshMprisCorrelation()
    _updateSampledPosition()
  }
  function _shouldPreserveNativeMpdSelection() {
    if (selectedKey !== MusicModel.NATIVE_MPD_KEY) return false
    if (!musicBackend || !musicBackend.enabled) return false
    return !card.active || !!musicBackend.watchRestartPending || !!musicBackend.watching
  }
  onPlayersChanged: {
    if (selectedKey && !Model.contains(players, selectedKey) && !_shouldPreserveNativeMpdSelection()) selectedKey = ""
    if (handoff && !Model.contains(players, handoff.selected)) handoff = null
  }
  onSelectedKeyChanged: if (handoff && selectedKey !== handoff.selected) handoff = null
  function togglePlayback() {
    handoffMessage = ""
    if (handoff) {
      handoff = null
      if (player && player.isPlaying) Model.perform(player, "playPause")
      return
    }
    if (!player) return
    if (player.isPlaying) { Model.perform(player, "playPause"); return }
    var target = player
    if (!Model.canAct(target, "playPause")) return
    selectedKey = Model.key(target)
    handoff = Model.beginHandoff(players, target)
    if (!handoff) return
    handoffDeadline = Date.now() + 1500
    advanceHandoff()
  }
  function advanceHandoff() {
    if (!handoff) return
    var result = Model.handoffStatus(players, handoff, Date.now() >= handoffDeadline)
    if (result === "waiting") return
    var target = Model.find(players, handoff.selected)
    handoff = null
    if (result === "ready") {
      try { if (!Model.playSelected(target)) handoffMessage = "Player cannot start" }
      catch (e) { handoffMessage = "Player could not start" }
    } else if (result === "timeout") handoffMessage = "Could not pause other player"
    if (handoffMessage) handoffMessageTimer.restart()
  }
  function rememberArtwork(remoteUrl, fileUrl, expiresAt) {
    if (!remoteUrl || !fileUrl) return
    var now = Date.now()
    var boundedExpiry = (typeof expiresAt === "number" && isFinite(expiresAt) && expiresAt > 0)
      ? Math.min(expiresAt, now + Model.ARTWORK_REMOTE_TTL_MS)
      : now + Model.ARTWORK_REMOTE_TTL_MS
    if (boundedExpiry <= now) return
    var cache = Object.assign({}, artworkMemCache)
    var order = artworkMemOrder.filter(function(item) { return item !== remoteUrl })
    cache[remoteUrl] = { fileUrl: fileUrl, expiresAt: boundedExpiry }
    order.push(remoteUrl)
    while (order.length > 16) {
      let oldest = order.shift()
      delete cache[oldest]
    }
    artworkMemCache = cache
    artworkMemOrder = order
  }
  function lookupFreshArtwork(remoteUrl) {
    if (!remoteUrl) return ""
    var entry = artworkMemCache[remoteUrl]
    if (!entry || typeof entry !== "object") return ""
    if (!entry.fileUrl || typeof entry.expiresAt !== "number" || entry.expiresAt <= Date.now()) {
      forgetArtwork(remoteUrl)
      return ""
    }
    // Update LRU recency without extending entry.expiresAt.
    artworkMemOrder = artworkMemOrder.filter(function(item) { return item !== remoteUrl }).concat([remoteUrl])
    return entry.fileUrl
  }
  function forgetArtwork(remoteUrl) {
    if (!remoteUrl || !artworkMemCache[remoteUrl]) return
    var cache = Object.assign({}, artworkMemCache)
    delete cache[remoteUrl]
    artworkMemCache = cache
    artworkMemOrder = artworkMemOrder.filter(function(item) { return item !== remoteUrl })
  }
  function cancelArtwork() {
    artProc.cancel()
  }
  function requestArtwork(forceLocalRefresh) {
    var targetUrl = card.rawArtUrl
    var targetKey = card.artworkKey
    if (!card.active || !card.visible || targetUrl === "" || targetKey === "") {
      cancelArtwork()
      resolvedArtUrl = ""
      retriedArtKey = ""
      return
    }
    var isLocal = Model.isLocalArtUrl(targetUrl)
    if (!isLocal && !forceLocalRefresh) {
      let cachedUrl = lookupFreshArtwork(targetUrl)
      if (cachedUrl !== "") {
        cancelArtwork()
        resolvedArtUrl = cachedUrl
        return
      }
    }
    resolvedArtUrl = ""
    var cmd = ["python3", card.artworkHelperPath, "fetch", "--cache-dir", card.effectiveArtworkCacheDir]
    if (card.artworkCurlBinary !== "" && card.artworkCurlBinary !== "curl") {
      cmd.push("--curl-binary", card.artworkCurlBinary)
    }
    if (card.artworkDecoder !== "" && card.artworkDecoder !== "auto") {
      cmd.push("--decoder", card.artworkDecoder)
    }
    if (card.artworkAllowLoopbackHttp) {
      cmd.push("--allow-loopback-http")
    }
    cmd.push("--url-stdin")
    artProc.startSpec({ url: targetUrl, key: targetKey, cmd: cmd })
  }
  onArtworkKeyChanged: {
    retriedArtKey = ""
    requestArtwork(false)
  }
  onPlayerChanged: samplePosition()
  onActiveChanged: {
    if (active) samplePosition()
    else { cancelArtwork(); resolvedArtUrl = "" }
  }
  onVisibleChanged: {
    if (visible && active) samplePosition()
    else if (!visible) { cancelArtwork(); resolvedArtUrl = "" }
  }
  Component.onCompleted: {
    refreshMprisCorrelation()
    _syncNativeMpdArtworkDemand()
    if (artworkKey !== "" && !artProc.busy && resolvedArtUrl === "") requestArtwork(false)
  }
  Component.onDestruction: {
    if (card.musicBackend && typeof card.musicBackend.setDashboardArtworkVisible === "function") {
      card.musicBackend.setDashboardArtworkVisible(false)
    }
    artKillTimer.stop()
    cancelArtwork()
  }
  Connections {
    target: card.musicBackend
    ignoreUnknownSignals: true
    function onStateRevisionChanged() {
      card.refreshMprisCorrelation()
      if (card.active && card.isNativeMpdSelected) card._updateSampledPosition()
    }
    function onConnectedChanged() {
      card.refreshMprisCorrelation()
      if (card.active && card.isNativeMpdSelected) card._updateSampledPosition()
      if (card.selectedKey && !Model.contains(card.players, card.selectedKey) && !card._shouldPreserveNativeMpdSelection()) {
        card.selectedKey = ""
      }
    }
    function onEnabledChanged() {
      card.refreshMprisCorrelation()
      if (card.selectedKey === MusicModel.NATIVE_MPD_KEY && (!card.musicBackend || !card.musicBackend.enabled)) {
        card.selectedKey = ""
      }
    }
    function onConnectionGenerationChanged() { card.refreshMprisCorrelation() }
    function onEndpointIdChanged() { card.refreshMprisCorrelation() }
    function onVerifiedBridgeMatchesChanged() { card.refreshMprisCorrelation() }
    function onWatchingChanged() {
      if (card.selectedKey && !Model.contains(card.players, card.selectedKey) && !card._shouldPreserveNativeMpdSelection()) {
        card.selectedKey = ""
      }
    }
    function onInterpolatedElapsedChanged() {
      card.refreshMprisCorrelation()
      if (card.active && card.isNativeMpdSelected) card._updateSampledPosition()
    }
    function onExternalFrontendLaunchFailed(errorText) {
      if (card.active && card.isNativeMpdSelected) {
        card.handoffMessage = String(errorText || "External frontend unavailable")
        handoffMessageTimer.restart()
      }
    }
  }
  Repeater {
    model: card.mpdMprisCandidates
    delegate: Item {
      required property var modelData
      visible: false
      Component.onDestruction: { if (card) card.refreshMprisCorrelation() }
      Connections {
        target: modelData
        ignoreUnknownSignals: true
        function onIsPlayingChanged() { card.refreshMprisCorrelation() }
        function onPlaybackStateChanged() { card.refreshMprisCorrelation() }
        function onTrackChanged() { card.refreshMprisCorrelation() }
        function onTrackTitleChanged() { card.refreshMprisCorrelation() }
        function onTrackArtistChanged() { card.refreshMprisCorrelation() }
        function onTrackAlbumChanged() { card.refreshMprisCorrelation() }
        function onPositionChanged() { card.refreshMprisCorrelation() }
        function onLengthChanged() { card.refreshMprisCorrelation() }
        function onMetadataChanged() { card.refreshMprisCorrelation() }
        function onIdentityChanged() { card.refreshMprisCorrelation() }
        function onDesktopEntryChanged() { card.refreshMprisCorrelation() }
      }
    }
  }
  Connections {
    target: card.player
    ignoreUnknownSignals: true
    function onPositionChanged() { if (card.active) card.samplePosition() }
    function onTrackChanged() {
      if (card.active) {
        card.samplePosition()
        if (Model.isLocalArtUrl(card.rawArtUrl)) card.requestArtwork(true)
      }
    }
    function onIsPlayingChanged() { if (card.active) card.samplePosition() }
  }
  Timer {
    id: artKillTimer
    interval: 2000
    repeat: false
    onTriggered: {
      if (artProc.running && artProc.activeRunId !== artProc.runId)
        artProc.signal(9)
    }
  }
  Process {
    id: artProc
    running: false
    stdinEnabled: true
    property int runId: 0
    property int activeRunId: 0
    property bool hasStarted: false
    property bool hasExited: false
    property bool hasStreamFinished: false
    property bool settled: true
    property int lastExitCode: -1
    property int lastExitStatus: -1
    property string collectedText: ""
    property int collectedBytes: 0
    property string activeUrl: ""
    property string activeKey: ""
    property string pendingStdinPayload: ""
    property var pendingSpec: null
    readonly property bool busy: running || pendingSpec !== null

    function launchSpec(spec, token) {
      activeRunId = token
      hasStarted = false
      hasExited = false
      hasStreamFinished = false
      settled = false
      lastExitCode = -1
      lastExitStatus = -1
      collectedText = ""
      collectedBytes = 0
      activeUrl = spec.url
      activeKey = spec.key
      pendingStdinPayload = String(spec.url || "") + "\n"
      pendingSpec = null
      artKillTimer.stop()
      command = spec.cmd
      running = true
    }

    function startSpec(spec) {
      runId += 1
      var token = runId
      if (running) {
        settled = true
        activeRunId = 0
        collectedText = ""
        collectedBytes = 0
        pendingStdinPayload = ""
        pendingSpec = { token: token, spec: spec }
        signal(15)
        artKillTimer.restart()
        return
      }
      launchSpec(spec, token)
    }

    function cancel() {
      pendingSpec = null
      pendingStdinPayload = ""
      runId += 1
      activeRunId = 0
      hasStarted = false
      hasExited = false
      hasStreamFinished = false
      settled = true
      lastExitCode = -1
      lastExitStatus = -1
      collectedText = ""
      collectedBytes = 0
      activeUrl = ""
      activeKey = ""
      if (running) {
        signal(15)
        artKillTimer.restart()
      } else {
        artKillTimer.stop()
      }
    }

    function maybeDrainPending() {
      if (running || !pendingSpec) return
      var next = pendingSpec
      pendingSpec = null
      if (next.token !== runId || !card.active || !card.visible) return
      Qt.callLater(function() {
        if (!artProc || artProc.running || artProc.runId !== next.token || !card || !card.active || !card.visible) return
        artProc.launchSpec(next.spec, next.token)
      })
    }

    function maybeComplete(expectedRunId) {
      if (settled || expectedRunId === 0 || expectedRunId !== activeRunId) return
      if (!hasExited) return
      var normalExit = lastExitCode === 0 && (lastExitStatus === undefined || lastExitStatus === null || lastExitStatus === 0 || lastExitStatus === Process.NormalExit)
      if (!normalExit) {
        settled = true
        activeRunId = 0
        collectedText = ""
        collectedBytes = 0
        if (card && card.artworkKey === activeKey) card.resolvedArtUrl = ""
        maybeDrainPending()
        return
      }
      if (!hasStreamFinished) return
      settled = true
      activeRunId = 0
      var raw = collectedBytes <= Model.ARTWORK_MAX_REPLY_BYTES ? collectedText : ""
      var url = activeUrl
      var key = activeKey
      collectedText = ""
      collectedBytes = 0
      var reply = Model.parseArtworkResult(raw, card.effectiveArtworkCacheDir, Date.now())
      if (reply && card && card.active && card.visible && card.artworkKey === key) {
        let fileUrl = Model.fileUrlFromPath(reply.path)
        if (!Model.isLocalArtUrl(url)) card.rememberArtwork(url, fileUrl, reply.expiresAt)
        card.resolvedArtUrl = fileUrl
      } else if (card && card.artworkKey === key) {
        card.resolvedArtUrl = ""
      }
      maybeDrainPending()
    }

    onStarted: {
      let payload = pendingStdinPayload
      pendingStdinPayload = ""
      if (!settled && activeRunId !== 0) {
        hasStarted = true
        if (payload !== "") write(payload)
      }
    }
    onExited: function(exitCode, exitStatus) {
      var expectedId = activeRunId
      if (!settled && expectedId !== 0 && hasStarted) {
        hasExited = true
        lastExitCode = exitCode
        lastExitStatus = exitStatus
        maybeComplete(expectedId)
      }
    }
    onRunningChanged: {
      if (!running) {
        pendingStdinPayload = ""
        artKillTimer.stop()
        if (!settled && activeRunId !== 0 && !hasStarted) {
          let failedId = activeRunId
          Qt.callLater(function() {
            if (!artProc || artProc.settled || artProc.activeRunId !== failedId || artProc.running || artProc.hasStarted) return
            artProc.hasExited = true
            artProc.hasStreamFinished = true
            artProc.lastExitCode = -1
            artProc.lastExitStatus = -1
            artProc.maybeComplete(failedId)
          })
        } else {
          maybeDrainPending()
        }
      }
    }
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        var expectedId = artProc.activeRunId
        if (artProc.settled || expectedId === 0 || !artProc.hasStarted) return
        artProc.hasStreamFinished = true
        var hasBytes = data !== undefined && data !== null && typeof data.byteLength === "number"
        var byteCount = hasBytes ? data.byteLength : String(text || "").length
        artProc.collectedBytes = byteCount
        artProc.collectedText = byteCount <= Model.ARTWORK_MAX_REPLY_BYTES ? String(text || "") : ""
        artProc.maybeComplete(expectedId)
      }
    }
  }
  Timer {
    id: progressTimer
    interval: 1000; repeat: true
    running: card.active && card.visible && card.playing && !!card.player && card.player.positionSupported
    onTriggered: card.samplePosition()
  }
  Timer { interval: 75; repeat: true; running: !!card.handoff; onTriggered: card.advanceHandoff() }
  Timer { id: handoffMessageTimer; interval: 4000; onTriggered: card.handoffMessage = "" }

  MouseArea {
    id: cardBodyMouse
    objectName: "mediaCardBodyMouse"
    anchors.fill: parent
    enabled: card.canActivateMpdCard
    hoverEnabled: true
    cursorShape: Qt.PointingHandCursor
    onClicked: card.activateMpdCard()
  }
  Rectangle {
    id: artwork
    x: 10; y: 10; width: 56; height: 56; radius: 10
    color: Qt.alpha(card.foreground, 0.09); clip: true
    Ui.SizedImage {
      id: cover; anchors.fill: parent; crop: true
      cache: !card.isNativeMpdSelected
      url: card.active && card.visible ? card.displayedArtUrl : ""
      onStatusChanged: {
        if (card.isNativeMpdSelected) {
          if (status === Image.Error && card.nativeMpdArtUrl !== "" && card.musicBackend && typeof card.musicBackend.handleArtworkImageError === "function") {
            let curUri = card.musicBackend.currentSong ? String(card.musicBackend.currentSong.uri || "") : ""
            if (curUri !== "") card.musicBackend.handleArtworkImageError(MusicModel.trackArtworkKey(curUri), true)
          }
          return
        }
        if (status === Image.Error && card.resolvedArtUrl !== "" && card.rawArtUrl !== "") {
          card.forgetArtwork(card.rawArtUrl)
          card.resolvedArtUrl = ""
          if (card.retriedArtKey !== card.artworkKey) {
            card.retriedArtKey = card.artworkKey
            Qt.callLater(function() { if (card) card.requestArtwork(true) })
          }
        }
      }
    }
    Text { anchors.centerIn: parent; visible: cover.status !== Image.Ready; text: "󰝚"; textFormat: Text.PlainText; font.family: card.fontFamily; font.pixelSize: 23; color: card.accent }
    Rectangle { anchors.fill: parent; radius: artwork.radius; color: Qt.alpha(card.foreground, artworkMouse.pressed ? 0.22 : 0.12); visible: artworkMouse.containsMouse && card.canActivateArtwork }
    MouseArea { id: artworkMouse; objectName: "mediaArtworkMouse"; anchors.fill: parent; enabled: card.canActivateArtwork; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: card.activateArtwork() }
    Accessible.role: card.canActivateArtwork ? Accessible.Button : Accessible.NoRole
    Accessible.name: card.isNativeMpdSelected ? (card.canActivateMpdCard ? "Open Music" : "Album artwork") : (card.canOpenPlayer ? "Open " + Model.playerName(card.player) : "Album artwork")
    activeFocusOnTab: card.canActivateArtwork
    Keys.onReturnPressed: card.activateArtwork()
    Keys.onEnterPressed: card.activateArtwork()
    Keys.onSpacePressed: card.activateArtwork()
  }
  Ui.PanelToolTip { visible: artworkMouse.containsMouse && card.active && card.canActivateArtwork; text: card.isNativeMpdSelected ? "Open Music" : "Open " + Model.playerName(card.player); x: artwork.x; y: artwork.y + artwork.height + 4 }
  Column {
    x: 76; y: 9; width: Math.max(0, parent.width - 86 - (playerStrip.visible ? playerStrip.width + 6 : 0)); spacing: 2
    Text { width: parent.width; text: card.player && card.player.trackTitle ? card.player.trackTitle : "Unknown track"; textFormat: Text.PlainText; elide: Text.ElideRight; color: card.foreground; font.family: card.fontFamily; font.pixelSize: 13; font.bold: true }
    Text { width: parent.width; text: card.player && card.player.trackArtist ? card.player.trackArtist : "Unknown artist"; textFormat: Text.PlainText; elide: Text.ElideRight; color: Qt.alpha(card.foreground, 0.72); font.family: card.fontFamily; font.pixelSize: 11 }
    Text { width: parent.width; text: card.player ? (card.isNativeMpdSelected ? ("MPD · " + Model.state(card.player)) : (card.player.identity || card.player.desktopEntry || "Media player")) : ""; textFormat: Text.PlainText; elide: Text.ElideRight; color: Qt.alpha(card.foreground, 0.55); font.family: card.fontFamily; font.pixelSize: 10 }
  }
  Flickable {
    id: playerStrip
    anchors.right: parent.right; anchors.rightMargin: 9; y: 10
    width: Math.min(playerRow.implicitWidth, Math.max(0, Math.min(150, card.width - 90)))
    height: 34; contentWidth: playerRow.implicitWidth; contentHeight: height
    visible: card.sourceRows.length > 1 && width > 0
    flickableDirection: Flickable.HorizontalFlick; boundsBehavior: Flickable.StopAtBounds
    clip: true
    ScrollBar.horizontal: ScrollBar { policy: ScrollBar.AsNeeded }
    Row {
      id: playerRow; spacing: 3
      Repeater {
        model: card.sourceRows
        delegate: Rectangle {
          id: playerIcon
          required property var modelData
          readonly property bool selected: !!card.player && Model.key(card.player) === modelData.key
          readonly property string description: modelData.name + " · " + modelData.state
          readonly property var desktop: DesktopEntries.heuristicLookup(modelData.desktopEntry || modelData.name)
          readonly property var iconSpec: Model.playerIconSpec(desktop && desktop.icon ? desktop.icon : "", modelData.desktopEntry || modelData.name)
          width: 28; height: 28; radius: 7
          color: selected ? Qt.alpha(card.accent, 0.3) : iconMouse.containsMouse ? Qt.alpha(card.foreground, 0.14) : Qt.alpha(card.foreground, 0.06)
          border.width: selected ? 1 : 0; border.color: card.accent
          activeFocusOnTab: true
          Keys.onReturnPressed: card.selectedKey = modelData.key
          Keys.onEnterPressed: card.selectedKey = modelData.key
          Keys.onSpacePressed: card.selectedKey = modelData.key
          IconImage {
            id: appIcon
            objectName: "mprisAppIcon"
            anchors.centerIn: parent
            width: 19; height: 19
            source: playerIcon.iconSpec.kind === "url" ? playerIcon.iconSpec.value
              : playerIcon.iconSpec.kind === "path" ? Commons.Util.fileUrl(playerIcon.iconSpec.value)
              : playerIcon.iconSpec.kind === "theme" ? Quickshell.iconPath(playerIcon.iconSpec.value, true)
              : ""
          }
          Text { anchors.centerIn: parent; visible: appIcon.status !== Image.Ready; text: "󰝚"; textFormat: Text.PlainText; color: card.foreground; font.family: card.fontFamily; font.pixelSize: 15 }
          Rectangle { width: 6; height: 6; radius: 3; anchors.right: parent.right; anchors.bottom: parent.bottom; anchors.margins: 1; color: modelData.state === "Playing" ? "#30d158" : modelData.state === "Paused" ? "#ffb340" : Qt.alpha(card.foreground, 0.4) }
          MouseArea { id: iconMouse; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: card.selectedKey = modelData.key }
          Ui.PanelToolTip { visible: iconMouse.containsMouse && card.active; text: playerIcon.description; x: Math.round((playerIcon.width - width) / 2); y: -height - 4 }
          Accessible.role: Accessible.Button; Accessible.name: playerIcon.description
        }
      }
    }
  }
  Row {
    x: 76; y: 65; spacing: 8
    ControlButton { objectName: "mediaPrevBtn"; label: "󰒮"; accessibleName: "Previous track"; actionEnabled: Model.canAct(card.player, "previous"); onClicked: Model.perform(card.player, "previous") }
    ControlButton { objectName: "mediaPlayPauseBtn"; label: card.playing || card.handoff ? "󰏤" : "󰐊"; accessibleName: card.handoff ? "Cancel playback handoff" : card.playing ? "Pause" : "Play"; actionEnabled: !!card.handoff || Model.canAct(card.player, "playPause"); onClicked: card.togglePlayback() }
    ControlButton { objectName: "mediaNextBtn"; label: "󰒭"; accessibleName: "Next track"; actionEnabled: Model.canAct(card.player, "next"); onClicked: Model.perform(card.player, "next") }
  }
  Text { x: 190; y: 72; width: Math.max(0, parent.width - x - 8); visible: card.handoffMessage !== ""; text: card.handoffMessage; textFormat: Text.PlainText; elide: Text.ElideRight; color: Commons.Color.urgent; font.family: card.fontFamily; font.pixelSize: 10 }
  Row {
    x: 10; y: 98; width: parent.width - 20; height: 16; spacing: 7
    Text { id: elapsed; width: Math.max(36, implicitWidth); anchors.verticalCenter: parent.verticalCenter; text: Model.time(card.shownPosition); textFormat: Text.PlainText; color: Qt.alpha(card.foreground, 0.65); font.family: card.fontFamily; font.pixelSize: 10 }
    Item {
      id: progress; width: Math.max(0, parent.width - elapsed.width - duration.width - parent.spacing * 2); height: parent.height
      Rectangle { anchors.verticalCenter: parent.verticalCenter; width: parent.width; height: 4; radius: 2; color: Qt.alpha(card.foreground, 0.16)
        Rectangle { height: parent.height; radius: 2; width: parent.width * (card.trackLength > 0 && card.shownPosition >= 0 ? Math.max(0, Math.min(1, card.shownPosition / card.trackLength)) : 0); color: card.accent }
      }
      MouseArea {
        id: seekArea; objectName: "mediaSeekArea"; anchors.fill: parent; enabled: progress.width > 0
        cursorShape: card.canSeek ? Qt.PointingHandCursor : Qt.ArrowCursor
        property real fraction: 0
        function update(x) { fraction = Math.max(0, Math.min(1, x / progress.width)) }
        onPressed: function(mouse) { if (!card.canSeek) return; update(mouse.x) }
        onPositionChanged: function(mouse) { if (pressed && card.canSeek) update(mouse.x) }
        onReleased: { if (!card.canSeek) return; if (Model.seek(card.player, fraction)) card.sampledPosition = fraction * card.trackLength }
      }
      Accessible.role: Accessible.Slider; Accessible.name: "Seek playback"
    }
    Text { id: duration; width: Math.max(36, implicitWidth); anchors.verticalCenter: parent.verticalCenter; horizontalAlignment: Text.AlignRight; text: Model.time(card.trackLength > 0 ? card.trackLength : -1); textFormat: Text.PlainText; color: Qt.alpha(card.foreground, 0.65); font.family: card.fontFamily; font.pixelSize: 10 }
  }
  component ControlButton: Rectangle {
    id: button
    property string label: ""
    property string accessibleName: ""
    property bool actionEnabled: true
    signal clicked()
    width: 28; height: 28; radius: 14
    color: Qt.alpha(card.foreground, actionEnabled && mouse.pressed ? 0.2 : actionEnabled && mouse.containsMouse ? 0.14 : 0.06)
    opacity: actionEnabled ? 1 : 0.35
    Text { anchors.centerIn: parent; text: button.label; textFormat: Text.PlainText; color: card.foreground; font.family: card.fontFamily; font.pixelSize: 15 }
    MouseArea { id: mouse; anchors.fill: parent; hoverEnabled: true; cursorShape: button.actionEnabled ? Qt.PointingHandCursor : Qt.ArrowCursor; onClicked: if (button.actionEnabled) button.clicked() }
    Accessible.role: Accessible.Button; Accessible.name: button.accessibleName
  }
}
