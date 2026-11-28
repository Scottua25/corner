import QtQuick
import Quickshell
import Quickshell.Io

// One coordinator for all screens. Chronica runs only for a sync; cached
// events are read directly and remain available while offline or disabled.
QtObject {
  id: root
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
  property string accountOutput: ""
  property bool pendingAccountSync: false
  readonly property bool accountBusy: accountProcess.running
  property var hiddenCalendars: []
  property double lastSynced: 0
  property bool failed: false
  property int failureCount: 0
  readonly property bool syncing: syncProcess.running
  readonly property string status: !enabled ? "Calendar sync disabled" : syncing ? "Checking feeds…" : failed ? "Feed retrieval failed · cached events" : lastSynced ? "Feeds retrieved " + Qt.formatDate(new Date(lastSynced), dateFormat) + " " + Qt.formatTime(new Date(lastSynced), clockFormat) : "Feeds not yet retrieved"
  readonly property var upcoming: findUpcoming()
  readonly property string cachePath: (Quickshell.env("XDG_STATE_HOME") || Quickshell.env("HOME") + "/.local/state") + "/omarchy-corner/calendar/calendar-events.json"
  readonly property string scriptPath: decodeURIComponent(String(Qt.resolvedUrl("../calendar_backend/fetch-events.py")).replace(/^file:\/\//, ""))
  property string processOutput: ""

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
  function refresh() {
    if (!enabled || syncProcess.running || accountBusy) return
    syncTimer.stop(); processOutput = ""; syncProcess.running = true
  }
  function schedule(delay) { if (enabled) { syncTimer.interval = Math.max(1000, delay); syncTimer.restart() } }
  function scheduleFromCache() { schedule(lastSynced ? Math.max(1000, lastSynced + syncMinutes * 60000 - Date.now()) : 1000) }
  function accountRequest(action, data) {
    if (accountBusy || syncing) { accountMessage = "A calendar operation is already in progress"; return }
    let request = data || {}; request.action = action
    accountAction = action; accountPayload = JSON.stringify(request) + "\n"; accountOutput = ""; accountMessage = ""
    syncTimer.stop(); accountProcess.running = true
  }
  onEnabledChanged: {
    syncTimer.stop()
    if (enabled) { cache.reload(); scheduleFromCache() }
    else { if (syncing) syncProcess.running = false; eventsByDate = ({}); calendars = []; lastSynced = 0; failed = false; failureCount = 0 }
  }
  onSyncMinutesChanged: { if (enabled && !syncing) scheduleFromCache() }
  Component.onCompleted: if (enabled) scheduleFromCache()

  property FileView cache: FileView {
    path: root.cachePath; blockLoading: true; watchChanges: true; printErrors: false
    onFileChanged: reload()
    onLoaded: { if (root.enabled) { try { root.readCache(text()); if (!root.syncing && !root.failed) root.scheduleFromCache() } catch(e) { console.warn("corner: invalid calendar cache") } } }
  }
  property Timer syncTimer: Timer { onTriggered: root.refresh() }
  property Timer syncDeadline: Timer { interval: 120000; onTriggered: if (root.syncing) syncProcess.running = false }
  property Timer accountDeadline: Timer { interval: 120000; onTriggered: if (root.accountBusy) accountProcess.running = false }
  property Process accountProcess: Process {
    command: ["python3", decodeURIComponent(String(Qt.resolvedUrl("../calendar_backend/accounts.py")).replace(/^file:\/\//, ""))]
    stdinEnabled: true
    onStarted: { write(root.accountPayload); root.accountPayload = ""; accountDeadline.restart() }
    stdout: StdioCollector { onStreamFinished: root.accountOutput = text }
    onExited: function(code) {
      accountDeadline.stop(); root.accountPayload = ""
      let reply = null
      try { reply = JSON.parse(root.accountOutput) } catch(e) {}
      let ok = code === 0 && reply && reply.status === "success"
      root.accountResultAction = root.accountAction; root.accountResultSucceeded = !!ok; root.accountResultSerial++
      if (!ok) root.accountMessage = "Operation failed. Check the account, network and credential store."
      else if (root.accountAction === "open") { root.accountMessage = ""; if (root.enabled) root.scheduleFromCache(); return }
      else {
        if (Array.isArray(reply.calendars)) root.accountItems = reply.calendars
        root.accountMessage = root.accountAction === "list" ? "" : "Calendar account updated"
        if (root.accountAction !== "list") { root.pendingAccountSync = true; Qt.callLater(function() { root.accountRequest("list", {}) }) }
      }
      if (root.enabled && root.accountAction === "list" && root.pendingAccountSync) { root.pendingAccountSync = false; root.schedule(1000) }
      else if (root.enabled && (!ok || root.accountAction === "list")) root.scheduleFromCache()
    }
  }
  property Process syncProcess: Process {
    command: ["python3", root.scriptPath]
    onRunningChanged: { if (running) syncDeadline.restart(); else syncDeadline.stop() }
    stdout: StdioCollector { onStreamFinished: root.processOutput = text }
    onExited: function(exitCode) {
      let ok = false, reply = null
      try { reply = JSON.parse(root.processOutput); ok = exitCode === 0 && reply.status === "success" } catch(e) {}
      root.sourceStatuses = reply && Array.isArray(reply.sourceStatuses) ? reply.sourceStatuses.filter(function(s) { return s && typeof s.id === "string" && (s.status === "ok" || s.status === "error") }) : []
      root.failed = !ok
      if (ok) { root.failureCount = 0; root.cache.reload(); root.schedule(root.syncMinutes * 60000) }
      else { root.failureCount = Math.min(root.failureCount + 1, 5); root.schedule(Math.min(root.syncMinutes * 60000, 60000 * Math.pow(2, root.failureCount))) }
    }
  }
}
