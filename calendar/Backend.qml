import QtQuick
import Quickshell
import Quickshell.Io
import ".." as Corner

// One coordinator for all screens. Chronica runs only for a sync; cached
// events are read directly and remain available while offline or disabled.
QtObject {
  id: root
  property bool destroying: false
  property bool enabled: false
  property int syncMinutes: 15
  property string clockFormat: "h:mm AP"
  property string dateFormat: "ddd, MMM d"
  property date now: new Date()
  property var eventsByDate: ({})
  property var calendars: []
  property var accountItems: []
  readonly property var availableCalendars: {
    let merged = accountItems.map(function(c) { return Object.assign({}, c) })
    for (let item of calendars) { let found = merged.find(function(c) { return c.id === item.id }); if (found) found.status = item.status; else merged.push(item) }
    for (let result of sourceStatuses) { let found = merged.find(function(c) { return c.id === result.id }); if (found) found.status = result.status }
    return merged
  }
  property var sourceStatuses: []
  property int accountResultSerial: 0
  property string accountResultAction: ""
  property bool accountResultSucceeded: false
  property string accountMessage: ""
  property string accountPayload: ""
  property string accountAction: ""
  property bool pendingAccountSync: false
  readonly property bool accountBusy: accountProcess.running || !accountSettled
  property var hiddenCalendars: []
  property double lastSynced: 0
  property bool failed: false
  property int failureCount: 0
  readonly property bool syncing: syncProcess.running || !syncSettled
  readonly property string status: !enabled ? "Calendar sync disabled" : syncing ? "Checking feeds…" : failed ? "Feed retrieval failed · cached events" : lastSynced ? "Feeds retrieved " + Qt.formatDate(new Date(lastSynced), dateFormat) + " " + Qt.formatTime(new Date(lastSynced), clockFormat) : "Feeds not yet retrieved"
  readonly property var upcoming: findUpcoming()
  property string cachePath: (Quickshell.env("XDG_STATE_HOME") || Quickshell.env("HOME") + "/.local/state") + "/omarchy-corner/calendar/calendar-events.json"
  property string pythonBinary: "python3"
  property string scriptPath: decodeURIComponent(String(Qt.resolvedUrl("../calendar_backend/fetch-events.py")).replace(/^file:\/\//, ""))
  property string accountsScriptPath: decodeURIComponent(String(Qt.resolvedUrl("../calendar_backend/accounts.py")).replace(/^file:\/\//, ""))
  property int maxReplyBytes: 65536
  property int syncTimeoutMs: 120000
  property int accountTimeoutMs: 120000
  property int killDelayMs: 2000

  // Sync process lifecycle state.
  property int syncRunId: 0
  property int syncActiveRunId: 0
  property bool syncStarted: false
  property bool syncExited: false
  property bool syncStreamDone: false
  property bool syncSettled: true
  property int syncExitCode: -1
  property int syncExitStatus: -1
  property string syncCollectedText: ""
  property int syncCollectedBytes: 0
  property bool syncTermSent: false
  property bool syncKillSent: false
  property bool pendingSyncRefresh: false

  // Account process lifecycle state.
  property int accountRunId: 0
  property int accountActiveRunId: 0
  property bool accountStarted: false
  property bool accountExited: false
  property bool accountStreamDone: false
  property bool accountSettled: true
  property int accountExitCode: -1
  property int accountExitStatus: -1
  property string accountCollectedText: ""
  property int accountCollectedBytes: 0
  property bool accountTermSent: false
  property bool accountKillSent: false

  function isNormalExit(code, status) {
    return code === 0 && (status === undefined || status === null || status === 0)
  }

  function utf8ByteLength(str) {
    let text = String(str || "")
    let bytes = 0
    for (let i = 0; i < text.length; i++) {
      let code = text.charCodeAt(i)
      if (code < 0x80) bytes += 1
      else if (code < 0x800) bytes += 2
      else if (code >= 0xd800 && code <= 0xdbff && i + 1 < text.length) {
        bytes += 4
        i += 1
      } else bytes += 3
    }
    return bytes
  }

  function dayKey(d) { return Qt.formatDate(d, "yyyy-MM-dd") }
  function eventsForDay(key) { return (eventsByDate[key] || []).filter(function(event) { return root.hiddenCalendars.indexOf(event.calendarId) < 0 && root.hiddenCalendars.indexOf(event.calendar) < 0 }) }
  function findUpcoming() {
    let keys = Object.keys(eventsByDate).sort(), today = dayKey(now), nowMs = now.getTime()
    for (let key of keys) {
      if (key < today) continue
      for (let event of eventsForDay(key)) {
        let end = Date.parse(event.endIso)
        if (key === today && !event.allDay && Number.isFinite(end) && end < nowMs) continue
        return { date: key, event: event }
      }
    }
    return null
  }
  function readCache(raw) {
    if (raw.length > 26214400) throw new Error("cache too large")
    let data = JSON.parse(raw), source = data.eventsByDate
    if (!source || typeof source !== "object" || Array.isArray(source) || !Number.isFinite(Number(data.lastSynced))) throw new Error("invalid cache")
    let result = {}, count = 0
    for (let key of Object.keys(source).sort()) {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(key) || !Array.isArray(source[key])) continue
      let events = []
      for (let e of source[key]) {
        if (!e || typeof e !== "object" || ++count > 20000) break
        let eventUrl = String(e.eventUrl || "")
        if (!/^https:\/\/(calendar\.google\.com|www\.google\.com)\/calendar\/event\?eid=[A-Za-z0-9_=-]{1,512}$/.test(eventUrl)) eventUrl = ""
        events.push({ title: String(e.title || "Untitled event").slice(0, 200), calendar: String(e.calendar || "Calendar").slice(0, 100), calendarId: String(e.calendarId || "").slice(0, 128), eventUrl: eventUrl, color: /^#[0-9a-fA-F]{6}$/.test(String(e.color)) ? e.color : "#4A90E2", allDay: !!e.allDay, startTime: String(e.startTime || "").slice(0, 20), endTime: String(e.endTime || "").slice(0, 20), endIso: String(e.endIso || "").slice(0, 64) })
      }
      if (events.length) result[key] = events
      if (count > 20000) break
    }
    let sources = []
    if (Array.isArray(data.calendars)) for (let c of data.calendars.slice(0, 50)) {
      if (!c || typeof c.name !== "string" || !c.name.length) continue
      let name = c.name.slice(0, 100)
      let id = String(c.id || name).slice(0, 128)
      if (!sources.some(function(item) { return item.id === id })) sources.push({id: id, name: name, provider: String(c.type || "calendar").slice(0, 30), status: c.status === "ok" ? "ok" : "error", color: /^#[0-9a-fA-F]{6}$/.test(String(c.color)) ? c.color : "#4A90E2"})
    }
    calendars = sources; eventsByDate = result; lastSynced = Number(data.lastSynced) * 1000
  }

  function terminateSyncProcess() {
    if (!syncProcess.running) {
      syncKillTimer.stop()
      return
    }
    if (!syncTermSent) {
      syncTermSent = true
      syncProcess.signal(15)
      if (killDelayMs > 0) syncKillTimer.restart()
    }
  }

  function terminateAccountProcess() {
    if (!accountProcess.running) {
      accountKillTimer.stop()
      return
    }
    if (!accountTermSent) {
      accountTermSent = true
      accountProcess.signal(15)
      if (killDelayMs > 0) accountKillTimer.restart()
    }
  }

  function cancelSync() {
    pendingSyncRefresh = false
    syncRunId += 1
    syncActiveRunId = 0
    syncStarted = false
    syncExited = false
    syncStreamDone = false
    syncSettled = true
    syncExitCode = -1
    syncExitStatus = -1
    syncCollectedText = ""
    syncCollectedBytes = 0
    syncDeadline.stop()
    if (syncProcess.running) terminateSyncProcess()
    else syncKillTimer.stop()
  }

  function cancelAccount() {
    accountPayload = ""
    accountRunId += 1
    accountActiveRunId = 0
    accountStarted = false
    accountExited = false
    accountStreamDone = false
    accountSettled = true
    accountExitCode = -1
    accountExitStatus = -1
    accountCollectedText = ""
    accountCollectedBytes = 0
    accountDeadline.stop()
    if (accountProcess.running) terminateAccountProcess()
    else accountKillTimer.stop()
  }

  function applySyncFailure() {
    sourceStatuses = []
    failed = true
    failureCount = Math.min(failureCount + 1, 5)
    if (enabled) schedule(Math.min(syncMinutes * 60000, 60000 * Math.pow(2, failureCount)))
  }

  function maybeCompleteSync(expectedRunId) {
    if (syncSettled || expectedRunId === 0 || expectedRunId !== syncActiveRunId) return
    if (!syncExited) return
    if (!isNormalExit(syncExitCode, syncExitStatus)) {
      syncSettled = true
      syncActiveRunId = 0
      syncCollectedText = ""
      syncCollectedBytes = 0
      syncDeadline.stop()
      applySyncFailure()
      return
    }
    if (!syncStreamDone) return
    syncSettled = true
    syncActiveRunId = 0
    syncDeadline.stop()
    let raw = syncCollectedBytes <= maxReplyBytes ? syncCollectedText : ""
    let overLimit = syncCollectedBytes > maxReplyBytes
    syncCollectedText = ""
    syncCollectedBytes = 0
    let ok = false, reply = null
    if (!overLimit && raw !== "") {
      try {
        reply = JSON.parse(raw)
        ok = !!(reply && typeof reply === "object" && !Array.isArray(reply) && reply.status === "success")
      } catch (e) {}
    }
    sourceStatuses = reply && Array.isArray(reply.sourceStatuses)
      ? reply.sourceStatuses.filter(function(s) { return s && typeof s.id === "string" && (s.status === "ok" || s.status === "error") })
      : []
    failed = !ok
    if (ok) {
      failureCount = 0
      if (enabled) {
        loadCache()
        schedule(syncMinutes * 60000)
      }
    } else {
      failureCount = Math.min(failureCount + 1, 5)
      if (enabled) schedule(Math.min(syncMinutes * 60000, 60000 * Math.pow(2, failureCount)))
    }
  }

  function applyAccountFailure() {
    accountPayload = ""
    accountResultAction = accountAction
    accountResultSucceeded = false
    accountResultSerial++
    accountMessage = "Operation failed. Check the account, network and credential store."
    if (enabled) scheduleFromCache()
  }

  function maybeCompleteAccount(expectedRunId) {
    if (accountSettled || expectedRunId === 0 || expectedRunId !== accountActiveRunId) return
    if (!accountExited) return
    if (!isNormalExit(accountExitCode, accountExitStatus)) {
      accountSettled = true
      accountActiveRunId = 0
      accountCollectedText = ""
      accountCollectedBytes = 0
      accountDeadline.stop()
      applyAccountFailure()
      return
    }
    if (!accountStreamDone) return
    accountSettled = true
    accountActiveRunId = 0
    accountDeadline.stop()
    accountPayload = ""
    let raw = accountCollectedBytes <= maxReplyBytes ? accountCollectedText : ""
    let overLimit = accountCollectedBytes > maxReplyBytes
    accountCollectedText = ""
    accountCollectedBytes = 0
    let reply = null
    if (!overLimit && raw !== "") {
      try { reply = JSON.parse(raw) } catch (e) {}
    }
    let ok = !!(reply && typeof reply === "object" && !Array.isArray(reply) && reply.status === "success")
    accountResultAction = accountAction
    accountResultSucceeded = ok
    accountResultSerial++
    if (!ok) {
      accountMessage = "Operation failed. Check the account, network and credential store."
    } else if (accountAction === "open") {
      accountMessage = ""
      if (enabled) scheduleFromCache()
      return
    } else {
      if (Array.isArray(reply.calendars)) accountItems = reply.calendars
      accountMessage = accountAction === "list" ? "" : "Calendar account updated"
      if (accountAction !== "list") {
        pendingAccountSync = true
        Qt.callLater(function() { if (root && !root.destroying) root.accountRequest("list", {}) })
      }
    }
    if (enabled && accountAction === "list" && pendingAccountSync) {
      pendingAccountSync = false
      schedule(1000)
    } else if (enabled && (!ok || accountAction === "list")) {
      scheduleFromCache()
    }
  }

  function drainPendingSync() {
    if (pendingSyncRefresh && enabled && !accountBusy && !syncProcess.running && syncSettled) {
      pendingSyncRefresh = false
      Qt.callLater(function() { if (root && !root.destroying) root.refresh() })
    }
  }

  function refresh() {
    if (!enabled || accountBusy) return
    if (!syncSettled) return
    if (syncProcess.running) {
      // A previously cancelled sync is still exiting; run once it finishes.
      pendingSyncRefresh = true
      return
    }
    pendingSyncRefresh = false
    syncTimer.stop()
    syncRunId += 1
    syncActiveRunId = syncRunId
    syncStarted = false
    syncExited = false
    syncStreamDone = false
    syncSettled = false
    syncExitCode = -1
    syncExitStatus = -1
    syncCollectedText = ""
    syncCollectedBytes = 0
    syncTermSent = false
    syncKillSent = false
    syncKillTimer.stop()
    syncDeadline.restart()
    syncProcess.command = [pythonBinary, scriptPath]
    syncProcess.running = true
  }
  function schedule(delay) { if (enabled) { syncTimer.interval = Math.max(1000, delay); syncTimer.restart() } }
  function scheduleFromCache() { schedule(lastSynced ? Math.max(1000, lastSynced + syncMinutes * 60000 - Date.now()) : 1000) }
  function accountRequest(action, data) {
    if (accountBusy || syncing) { accountMessage = "A calendar operation is already in progress"; return }
    let request = Object.assign({}, data || {})
    request.action = action
    accountAction = action
    accountPayload = JSON.stringify(request) + "\n"
    accountMessage = ""
    syncTimer.stop()
    accountRunId += 1
    accountActiveRunId = accountRunId
    accountStarted = false
    accountExited = false
    accountStreamDone = false
    accountSettled = false
    accountExitCode = -1
    accountExitStatus = -1
    accountCollectedText = ""
    accountCollectedBytes = 0
    accountTermSent = false
    accountKillSent = false
    accountKillTimer.stop()
    accountDeadline.restart()
    accountProcess.command = [pythonBinary, accountsScriptPath]
    accountProcess.running = true
  }
  function loadCache() {
    if (destroying || !enabled || cachePath === "") return
    cacheReadProc.startCommand([
      "sh", "-c",
      "[ -f \"$1\" ] && [ ! -L \"$1\" ] && cat -- \"$1\"",
      "corner-cal-cache", cachePath
    ], true)
  }
  onEnabledChanged: {
    syncTimer.stop()
    if (enabled) { loadCache(); scheduleFromCache() }
    else {
      cacheReadProc.cancel()
      cancelSync()
      eventsByDate = ({}); calendars = []; sourceStatuses = []; lastSynced = 0; failed = false; failureCount = 0
    }
  }
  onSyncMinutesChanged: { if (enabled && !syncing) scheduleFromCache() }
  Component.onCompleted: if (enabled) { loadCache(); scheduleFromCache() }
  Component.onDestruction: {
    destroying = true
    syncTimer.stop()
    cacheReadProc.cancel()
    cancelSync()
    cancelAccount()
    syncDeadline.stop()
    syncKillTimer.stop()
    accountDeadline.stop()
    accountKillTimer.stop()
  }

  property Corner.BoundedProcess cacheReadProc: Corner.BoundedProcess {
    maxBytes: 26214400
    timeoutMs: 8000
    killDelayMs: root.killDelayMs
    onCompleted: function(ok, output) {
      if (!root || root.destroying || !root.enabled || !ok || output === "") return
      try {
        root.readCache(output)
        if (!root.syncing && !root.failed) root.scheduleFromCache()
      } catch (e) {
        console.warn("corner: invalid calendar cache")
      }
    }
  }
  property FileView cache: FileView {
    path: root.enabled ? root.cachePath : ""
    preload: false
    blockLoading: false
    watchChanges: root.enabled
    printErrors: false
    onFileChanged: if (root.enabled && !root.destroying) root.loadCache()
  }
  property Timer syncTimer: Timer { onTriggered: root.refresh() }
  property Timer syncDeadline: Timer {
    interval: Math.max(100, root.syncTimeoutMs)
    repeat: false
    onTriggered: {
      if (root.syncSettled || root.syncActiveRunId === 0) return
      root.syncSettled = true
      root.syncActiveRunId = 0
      root.syncCollectedText = ""
      root.syncCollectedBytes = 0
      root.terminateSyncProcess()
      root.applySyncFailure()
    }
  }
  property Timer syncKillTimer: Timer {
    interval: Math.max(100, root.killDelayMs)
    repeat: false
    onTriggered: {
      if (root.syncProcess.running && root.syncActiveRunId !== root.syncRunId && !root.syncKillSent) {
        root.syncKillSent = true
        root.syncProcess.signal(9)
      }
    }
  }
  property Timer accountDeadline: Timer {
    interval: Math.max(100, root.accountTimeoutMs)
    repeat: false
    onTriggered: {
      if (root.accountSettled || root.accountActiveRunId === 0) return
      root.accountSettled = true
      root.accountActiveRunId = 0
      root.accountCollectedText = ""
      root.accountCollectedBytes = 0
      root.accountPayload = ""
      root.terminateAccountProcess()
      root.applyAccountFailure()
    }
  }
  property Timer accountKillTimer: Timer {
    interval: Math.max(100, root.killDelayMs)
    repeat: false
    onTriggered: {
      if (root.accountProcess.running && root.accountActiveRunId !== root.accountRunId && !root.accountKillSent) {
        root.accountKillSent = true
        root.accountProcess.signal(9)
      }
    }
  }
  property Process accountProcess: Process {
    running: false
    stdinEnabled: true
    onStarted: {
      let payload = root.accountPayload
      root.accountPayload = ""
      if (!root.accountSettled && root.accountActiveRunId !== 0) {
        root.accountStarted = true
        if (payload !== "") write(payload)
      }
    }
    onExited: function(code, status) {
      let expectedId = root.accountActiveRunId
      if (root.accountSettled || expectedId === 0 || !root.accountStarted) return
      root.accountExited = true
      root.accountExitCode = code
      root.accountExitStatus = status
      root.maybeCompleteAccount(expectedId)
    }
    onRunningChanged: {
      if (!running) {
        root.accountPayload = ""
        root.accountDeadline.stop()
        root.accountKillTimer.stop()
        root.accountTermSent = false
        root.accountKillSent = false
        if (!root.accountSettled && root.accountActiveRunId !== 0 && !root.accountStarted) {
          let failedId = root.accountActiveRunId
          Qt.callLater(function() {
            if (!root || root.destroying || root.accountSettled || root.accountActiveRunId !== failedId || root.accountProcess.running || root.accountStarted) return
            root.accountSettled = true
            root.accountActiveRunId = 0
            root.accountCollectedText = ""
            root.accountCollectedBytes = 0
            root.applyAccountFailure()
          })
        }
      }
    }
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        let expectedId = root.accountActiveRunId
        if (root.accountSettled || expectedId === 0 || !root.accountStarted) return
        root.accountStreamDone = true
        let hasBytes = data !== undefined && data !== null && typeof data.byteLength === "number"
        let byteCount = hasBytes ? data.byteLength : root.utf8ByteLength(text)
        root.accountCollectedBytes = byteCount
        root.accountCollectedText = byteCount <= root.maxReplyBytes ? String(text || "") : ""
        root.maybeCompleteAccount(expectedId)
      }
    }
  }
  property Process syncProcess: Process {
    running: false
    onStarted: {
      if (!root.syncSettled && root.syncActiveRunId !== 0) root.syncStarted = true
    }
    onExited: function(exitCode, exitStatus) {
      let expectedId = root.syncActiveRunId
      if (root.syncSettled || expectedId === 0 || !root.syncStarted) return
      root.syncExited = true
      root.syncExitCode = exitCode
      root.syncExitStatus = exitStatus
      root.maybeCompleteSync(expectedId)
    }
    onRunningChanged: {
      if (!running) {
        root.syncDeadline.stop()
        root.syncKillTimer.stop()
        root.syncTermSent = false
        root.syncKillSent = false
        if (!root.syncSettled && root.syncActiveRunId !== 0 && !root.syncStarted) {
          let failedId = root.syncActiveRunId
          Qt.callLater(function() {
            if (!root || root.destroying || root.syncSettled || root.syncActiveRunId !== failedId || root.syncProcess.running || root.syncStarted) return
            root.syncSettled = true
            root.syncActiveRunId = 0
            root.syncCollectedText = ""
            root.syncCollectedBytes = 0
            root.applySyncFailure()
          })
        } else {
          root.drainPendingSync()
        }
      }
    }
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        let expectedId = root.syncActiveRunId
        if (root.syncSettled || expectedId === 0 || !root.syncStarted) return
        root.syncStreamDone = true
        let hasBytes = data !== undefined && data !== null && typeof data.byteLength === "number"
        let byteCount = hasBytes ? data.byteLength : root.utf8ByteLength(text)
        root.syncCollectedBytes = byteCount
        root.syncCollectedText = byteCount <= root.maxReplyBytes ? String(text || "") : ""
        root.maybeCompleteSync(expectedId)
      }
    }
  }
}
