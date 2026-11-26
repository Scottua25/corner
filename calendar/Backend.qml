import QtQuick
import Quickshell
import Quickshell.Io

// One coordinator for all screens. Chronica runs only for a sync; cached
// events are read directly and remain available while offline or disabled.
QtObject {
  id: root
  property bool enabled: false
  property int syncMinutes: 15
  property date now: new Date()
  property var eventsByDate: ({})
  property var calendars: []
  property var hiddenCalendars: []
  property double lastSynced: 0
  property bool failed: false
  property int failureCount: 0
  readonly property bool syncing: syncProcess.running
  readonly property string status: !enabled ? "Calendar sync disabled" : syncing ? "Synchronizing…" : failed ? "Sync failed · showing cached events" : lastSynced ? "Synced " + Qt.formatDateTime(new Date(lastSynced), "MMM d, h:mm AP") : "Not synchronized"
  readonly property var upcoming: findUpcoming()
  readonly property string cachePath: (Quickshell.env("XDG_STATE_HOME") || Quickshell.env("HOME") + "/.local/state") + "/omarchy-corner/calendar/calendar-events.json"
  readonly property string scriptPath: decodeURIComponent(String(Qt.resolvedUrl("../calendar_backend/fetch-events.py")).replace(/^file:\/\//, ""))
  property string processOutput: ""

  function dayKey(d) { return Qt.formatDate(d, "yyyy-MM-dd") }
  function eventsForDay(key) { return (eventsByDate[key] || []).filter(function(event) { return root.hiddenCalendars.indexOf(event.calendar) < 0 }) }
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
        events.push({ title: String(e.title || "Untitled event").slice(0, 200), calendar: String(e.calendar || "Calendar").slice(0, 100), color: /^#[0-9a-fA-F]{6}$/.test(String(e.color)) ? e.color : "#4A90E2", allDay: !!e.allDay, startTime: String(e.startTime || "").slice(0, 20), endTime: String(e.endTime || "").slice(0, 20), endIso: String(e.endIso || "").slice(0, 64) })
      }
      if (events.length) result[key] = events
      if (count > 20000) break
    }
    let sources = []
    if (Array.isArray(data.calendars)) for (let c of data.calendars.slice(0, 50)) {
      if (!c || typeof c.name !== "string" || !c.name.length) continue
      let name = c.name.slice(0, 100)
      if (!sources.some(function(item) { return item.name === name })) sources.push({name: name, color: /^#[0-9a-fA-F]{6}$/.test(String(c.color)) ? c.color : "#4A90E2"})
    }
    calendars = sources; eventsByDate = result; lastSynced = Number(data.lastSynced) * 1000
  }
  function refresh() {
    if (!enabled || syncProcess.running) return
    syncTimer.stop(); processOutput = ""; syncProcess.running = true
  }
  function schedule(delay) { if (enabled) { syncTimer.interval = Math.max(1000, delay); syncTimer.restart() } }
  function scheduleFromCache() { schedule(lastSynced ? Math.max(1000, lastSynced + syncMinutes * 60000 - Date.now()) : 1000) }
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
  property Process syncProcess: Process {
    command: ["python3", root.scriptPath]
    onRunningChanged: { if (running) syncDeadline.restart(); else syncDeadline.stop() }
    stdout: StdioCollector { onStreamFinished: root.processOutput = text }
    onExited: function(exitCode) {
      let ok = false
      try { ok = exitCode === 0 && JSON.parse(root.processOutput).status === "success" } catch(e) {}
      root.failed = !ok
      if (ok) { root.failureCount = 0; root.cache.reload(); root.schedule(root.syncMinutes * 60000) }
      else { root.failureCount = Math.min(root.failureCount + 1, 5); root.schedule(Math.min(root.syncMinutes * 60000, 60000 * Math.pow(2, root.failureCount))) }
    }
  }
}
