import QtQuick
import QtQuick.Controls
import Quickshell
import Quickshell.Io
import Quickshell.Hyprland
import Quickshell.Wayland
import Quickshell.Widgets
import Quickshell.Networking
import Quickshell.Bluetooth
import Quickshell.Services.Pipewire
import Quickshell.Services.UPower
import Quickshell.Services.SystemTray
import qs.Commons as Commons
import qs.Ui as Ui
import "island" as Island
import "network" as Network
import "bluetooth" as BluetoothPanel
import "power" as PowerPanel
import "audio" as AudioPanel
import "weather" as WeatherPanel
import "calendar" as CalendarPanel
import "agents" as AgentsPanel
import "music" as MusicPanel
import "Settings.js" as Settings
import "WorkspaceApps.js" as WorkspaceApps
import "BatteryWarning.js" as BatteryWarning

Item {
  id: root
  property bool destroying: false
  property var barConfig: ({})
  property var shell: null
  property var manifest: null
  property var barWidgetRegistry: null
  property var pluginRegistry: null
  property string omarchyPath: Quickshell.env("OMARCHY_PATH") || ""
  property bool barHidden: false
  property var preferences: Settings.normalize({})
  property var rawSettings: ({})
  property bool settingsLoaded: false
  property bool settingsValid: true
  property string settingsError: ""
  property bool settingsDirty: false
  property bool settingsSaving: false
  property bool settingsConflict: false
  property string settingsDiskText: ""
  property bool settingsDiskExists: false
  property string settingsWriteText: ""
  property var settingsWriterInstance: null
  readonly property string settingsDirectory: (Quickshell.env("XDG_CONFIG_HOME") || Quickshell.env("HOME") + "/.config") + "/omarchy-corner"
  readonly property string settingsPath: settingsDirectory + "/settings.json"
  readonly property int settingsMaxBytes: 262144
  function utf8ByteLength(str) {
    let text = String(str || ""), bytes = 0
    for (let i = 0; i < text.length; i++) {
      let code = text.charCodeAt(i)
      if (code < 0x80) bytes += 1
      else if (code < 0x800) bytes += 2
      else if (code >= 0xd800 && code <= 0xdbff && i + 1 < text.length) { bytes += 4; i += 1 }
      else bytes += 3
    }
    return bytes
  }
  function rearmSettingsWatch() {
    if (destroying) return
    settingsFile.watchChanges = false
    settingsFile.path = ""
    if (settingsDiskExists) {
      Qt.callLater(function() {
        if (!root || root.destroying || !root.settingsDiskExists) return
        settingsFile.path = root.settingsPath
        settingsFile.watchChanges = true
      })
    }
  }
  function loadSettings() {
    if (destroying) return
    settingsReadProc.startCommand([
      "sh", "-c",
      "if [ ! -e \"$1\" ] && [ ! -L \"$1\" ]; then exit 44; fi; [ -f \"$1\" ] && [ ! -L \"$1\" ] || exit 45; cat -- \"$1\"",
      "corner-settings-read", settingsPath
    ], true)
  }
  function updateSetting(group, key, value) {
    if (!settingsLoaded) { settingsError = "Settings are still loading; try again"; return }
    if (!settingsValid) { settingsError = "Fix the invalid settings file before saving"; return }
    value = Settings.inputValue(group, key, value)
    if (!Settings.valid(group, key, value)) { settingsError = "Invalid setting value"; return }
    let next = JSON.parse(JSON.stringify(rawSettings))
    if (group) { if (!next[group] || typeof next[group] !== "object" || Array.isArray(next[group])) next[group] = {}; next[group][key] = value }
    else next[key] = value
    if (JSON.stringify(next) === JSON.stringify(rawSettings)) return
    rawSettings = next; preferences = Settings.normalize(next); settingsError = settingsConflict ? "Settings changed externally; reload to discard unsaved edits" : ""; settingsDirty = true; if (!settingsConflict) settingsSave.restart()
  }
  function resetSettings() {
    if (!settingsLoaded || !settingsValid) return
    let next = JSON.parse(JSON.stringify(rawSettings))
    for (let key of ["position", "clockFormat", "dateFormat", "quickControlsScale", "idleClockSize", "animations", "animationDuration", "hoverEnabled", "hoverExitDelay", "confirmPower"]) delete next[key]
    let keys = { workspace: ["count", "orientation", "mode", "sidebarPosition"], controls: ["order", "hidden", "showWeather", "showCalendar", "showMedia", "showAgents"], agents: ["provider", "window"], music: ["mpdMode", "cardAction", "externalFrontend", "albumView", "rememberPosition"], calendar: ["enabled", "syncMinutes", "weekStart", "showUpcoming", "hiddenCalendars"], weather: ["enabled", "location", "units", "refreshMinutes"], indicators: ["persistent", "contextual", "caffeine", "dnd", "mute", "charging", "lowBattery"] }
    for (let group in keys) if (next[group] && typeof next[group] === "object" && !Array.isArray(next[group])) for (let key of keys[group]) delete next[group][key]
    if (JSON.stringify(next) === JSON.stringify(rawSettings)) return
    rawSettings = next; preferences = Settings.normalize(next); settingsDirty = true; if (!settingsConflict) settingsSave.restart()
  }
  function retrySettings() { if (settingsLoaded && settingsValid && settingsDirty && !settingsSaving && !settingsConflict) settingsSave.restart() }
  function reloadSettings() { settingsSave.stop(); settingsLoaded = false; settingsDirty = false; settingsConflict = false; settingsError = ""; loadSettings() }
  function recoverSettings() {
    if (settingsLoaded && !settingsValid && !settingsBackup.busy) {
      settingsBackup.startCommand([
        "sh", "-c",
        "[ -f \"$1\" ] && [ ! -L \"$1\" ] && cp -p -- \"$1\" \"$2\"",
        "corner-settings-backup", settingsPath, settingsDirectory + "/settings.invalid." + Date.now() + ".json"
      ], false)
    }
  }
  Timer {
    id: settingsSave; interval: 200
    onTriggered: {
      if (!root.destroying && root.settingsLoaded && root.settingsValid && !root.settingsSaving && !root.settingsConflict && !settingsMkdir.busy) {
        settingsMkdir.startCommand([
          "sh", "-c",
          "mkdir -p -- \"$1\" && { [ ! -e \"$2\" ] && [ ! -L \"$2\" ] || { [ -f \"$2\" ] && [ ! -L \"$2\" ]; }; }",
          "corner-settings-dir", root.settingsDirectory, root.settingsPath
        ], false)
      }
    }
  }
  BoundedProcess {
    id: settingsBackup
    maxBytes: 1024; timeoutMs: 4000
    onCompleted: function(ok) {
      if (!root || root.destroying) return
      if (ok) { root.settingsValid = true; root.settingsConflict = false; root.settingsDirty = true; root.settingsError = "Invalid file backed up; saving last valid preferences"; settingsSave.restart() }
      else root.settingsError = "Could not back up the invalid file; preferences were not replaced"
    }
  }
  BoundedProcess {
    id: settingsMkdir
    maxBytes: 1024; timeoutMs: 4000
    onCompleted: function(ok) {
      if (!root || root.destroying) return
      if (!ok) { root.settingsError = "Could not create settings directory; changes are not saved"; return }
      if (!root.settingsLoaded || !root.settingsValid || root.settingsConflict || root.settingsSaving) return
      let nextText = JSON.stringify(root.rawSettings, null, 2) + "\n"
      if (root.utf8ByteLength(nextText) > root.settingsMaxBytes) { root.settingsError = "Settings exceed maximum size; changes are not saved"; return }
      let writer = settingsWriter.createObject(root)
      if (!writer) { root.settingsDirty = true; root.settingsError = "Could not save settings; changes are not saved"; return }
      root.settingsWriteText = nextText
      root.settingsSaving = true
      root.settingsWriterInstance = writer
      writer.setText(nextText)
    }
  }
  Component {
    id: settingsWriter
    FileView {
      id: writerView
      path: root.settingsPath; preload: false; blockLoading: false; atomicWrites: true; printErrors: false
      onSaved: {
        if (root && !root.destroying) {
          root.settingsSaving = false; root.settingsDiskText = root.settingsWriteText; root.settingsDiskExists = true
          root.rearmSettingsWatch()
          if (!root.settingsConflict && JSON.stringify(root.rawSettings, null, 2) + "\n" === root.settingsWriteText) { root.settingsDirty = false; root.settingsError = "" }
          else if (!root.settingsConflict && root.settingsValid) settingsSave.restart()
        }
        if (root && root.settingsWriterInstance === writerView) root.settingsWriterInstance = null
        Qt.callLater(function() { if (writerView) writerView.destroy() })
      }
      onSaveFailed: {
        if (root && !root.destroying) { root.settingsSaving = false; root.settingsDirty = true; root.settingsError = "Could not save settings; changes are not saved" }
        if (root && root.settingsWriterInstance === writerView) root.settingsWriterInstance = null
        Qt.callLater(function() { if (writerView) writerView.destroy() })
      }
    }
  }
  BoundedProcess {
    id: settingsReadProc
    maxBytes: root.settingsMaxBytes; timeoutMs: 4000
    onCompleted: function(ok, output, exitCode) {
      if (!root || root.destroying) return
      root.settingsLoaded = true
      if (!ok && exitCode === 44) {
        if (root.settingsDirty && root.settingsDiskExists) { root.settingsConflict = true; settingsSave.stop(); root.settingsError = "Settings file was removed externally; reload to discard unsaved edits" }
        else if (!root.settingsDirty) { root.settingsDiskText = ""; root.settingsDiskExists = false; root.rawSettings = ({}); root.preferences = Settings.normalize({}); root.settingsValid = true; root.settingsError = "" }
        return
      }
      if (!ok) {
        settingsSave.stop(); root.settingsValid = false
        root.settingsError = exitCode === 45 ? "Invalid settings file; back it up before recovery" : "Could not read settings file"
        console.warn("corner: invalid settings; retaining last valid values")
        return
      }
      try {
        let obj = JSON.parse(output)
        if (!obj || typeof obj !== "object" || Array.isArray(obj)) throw new Error("not an object")
        if (root.settingsDirty && output !== root.settingsDiskText && output !== root.settingsWriteText) { root.settingsConflict = true; settingsSave.stop(); root.settingsError = "Settings changed externally; reload to discard unsaved edits"; return }
        if (root.settingsDirty) return
        root.settingsDiskText = output; root.settingsDiskExists = true; root.rawSettings = obj; root.preferences = Settings.normalize(obj); root.settingsValid = true; root.settingsError = ""
        root.rearmSettingsWatch()
      } catch (e) {
        settingsSave.stop(); root.settingsValid = false; root.settingsError = "Invalid settings file; back it up before recovery"; console.warn("corner: invalid settings; retaining last valid values")
      }
    }
  }
  FileView {
    id: settingsFile
    path: ""
    preload: false; blockLoading: false; watchChanges: false; printErrors: false; atomicWrites: true
    onFileChanged: if (!root.destroying) root.loadSettings()
  }
  readonly property string position: "bottom"
  readonly property string effectiveCorner: preferences.position
  readonly property bool sidebarLeft: preferences.workspaceSidebarPosition === "left" || (preferences.workspaceSidebarPosition === "automatic" && effectiveCorner.endsWith("-left"))
  readonly property bool vertical: false
  readonly property int barSize: 0
  readonly property var idle: shell ? shell.firstPartyServiceFor("omarchy.idle") : null
  readonly property var notifications: shell ? shell.firstPartyServiceFor("omarchy.notifications") : null
  readonly property var mediaService: shell ? shell.firstPartyServiceFor("omarchy.media") : null
  readonly property var sink: Pipewire.defaultAudioSink
  readonly property var battery: UPower.displayDevice
  readonly property var adapter: Bluetooth.defaultAdapter
  readonly property color ink: Commons.Color.foreground
  readonly property color bg: Qt.rgba(Commons.Color.background.r, Commons.Color.background.g, Commons.Color.background.b, 1)
  property real borderWidth: 1
  property var borderColors: ["#ff777777"]
  property real borderAngle: 0
  property real brightness: 0.5
  function menu() { if (shell) shell.toggle("omarchy.menu", JSON.stringify({menu:"root"})) }
  function calendarDate(key) { let m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(key)); return m ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]), 12).toLocaleDateString(Qt.locale(Commons.I18n.formatLocale), preferences.dateFormat) : "" }
  function calendarTime(value) { let m = /^(\d{1,2}):(\d{2})/.exec(String(value)); return m ? Qt.formatTime(new Date(2000, 0, 1, Number(m[1]), Number(m[2])), preferences.clockFormat) : "" }
  function openCalendarWeb() { Quickshell.execDetached(["python3", decodeURIComponent(String(Qt.resolvedUrl("calendar_backend/web_calendar.py")).replace(/^file:\/\//, ""))]) }
  function readBrightness() { if (!destroying && !brightnessRead.busy) brightnessRead.startCommand(["brightnessctl", "-m"], false) }
  function setBrightness(v) {
    let clamped = Math.max(0.01, Math.min(1, Number(v) || 0.01))
    brightness = clamped
    pendingBrightness = Math.max(1, Math.min(100, Math.round(clamped * 100)))
    if (!brightnessSet.busy) flushBrightness()
  }
  property int pendingBrightness: -1
  function flushBrightness() {
    if (destroying || pendingBrightness < 0 || brightnessSet.busy) return
    let target = pendingBrightness
    pendingBrightness = -1
    brightnessSet.startCommand(["omarchy-brightness-display", "--no-osd", target + "%"], false)
  }
  function probeBorder() {
    if (destroying || borderProbe.busy) return
    borderProbe.startCommand(["bash", "-c", "{ hyprctl -j getoption general:border_size; hyprctl -j getoption general:col.active_border; } | jq -s ."], false)
  }
  BoundedProcess {
    id: brightnessRead
    maxBytes: 4096; timeoutMs: 4000
    onCompleted: function(ok, output) {
      if (!root || root.destroying || !ok) return
      let m = output.match(/,(\d+)%/)
      if (m && root.pendingBrightness < 0 && !brightnessSet.busy) root.brightness = Math.max(0.01, Math.min(1, Number(m[1]) / 100))
    }
  }
  BoundedProcess {
    id: brightnessSet
    maxBytes: 1024; timeoutMs: 8000
    onCompleted: { if (root && !root.destroying && root.pendingBrightness >= 0) Qt.callLater(root.flushBrightness) }
    onRunningChanged: { if (!running && root && !root.destroying && root.pendingBrightness >= 0) Qt.callLater(root.flushBrightness) }
  }
  BoundedProcess {
    id: borderProbe
    maxBytes: 16384; timeoutMs: 5000
    onCompleted: function(ok, output) {
      if (!root || root.destroying || !ok) return
      try {
        let a = JSON.parse(output)
        if (!Array.isArray(a) || a.length < 2 || !a[0] || !a[1]) return
        root.borderWidth = Math.max(0, Number(a[0].int) || 0)
        let parts = String(a[1].gradient || "").trim().split(/\s+/), colors = []
        for (let p of parts) {
          if (/^[0-9a-fA-F]{8}$/.test(p)) colors.push("#" + p)
          else if (/^-?\d+(\.\d+)?deg$/.test(p)) root.borderAngle = parseFloat(p)
        }
        if (colors.length) root.borderColors = colors
      } catch (e) { console.warn("corner: border settings unavailable", e) }
    }
  }
  Connections { target: Hyprland; function onRawEvent(event) { if (event && event.name === "configreloaded") root.probeBorder() } }
  Component.onCompleted: { loadSettings(); probeBorder() }
  Component.onDestruction: {
    destroying = true
    settingsSave.stop()
    settingsReadProc.cancel()
    settingsMkdir.cancel()
    settingsBackup.cancel()
    brightnessRead.cancel()
    brightnessSet.cancel()
    borderProbe.cancel()
    if (settingsWriterInstance) { settingsWriterInstance.destroy(); settingsWriterInstance = null }
  }
  property var scopes: []
  onPreferencesChanged: if (!preferences.hoverEnabled) for (let s of scopes) s.hover = false
  IpcHandler {
    target: "corner.bar"
    function open(): void { if (root.scopes.length) { root.scopes[0].pinned = true; root.readBrightness() } }
    function refreshWeather(): void { if (root.scopes.length) root.scopes[0].weather.refresh() }
    function refreshCalendar(): void { calendarBackend.refresh() }
    function refreshAgents(): void { agentsBackend.refresh() }
    function agents(): void { if (root.scopes.length) { root.scopes[0].pinned = true; root.scopes[0].view = "agents" } }
    function music(): void { if (root.scopes.length) { root.scopes[0].pinned = true; root.scopes[0].view = "music" } }
    function calendar(): void { if (root.scopes.length) { root.scopes[0].pinned = true; root.scopes[0].view = "calendar" } }
    function weather(): void { if (root.scopes.length) { root.scopes[0].pinned = true; root.scopes[0].view = "weather" } }
    function audio(): void { if (root.scopes.length) { root.scopes[0].pinned = true; root.scopes[0].view = "audio" } }
    function power(): void { if (root.scopes.length) { root.scopes[0].pinned = true; root.scopes[0].view = "power" } }
    function bluetooth(): void { if (root.scopes.length) { root.scopes[0].pinned = true; root.scopes[0].view = "bluetooth" } }
    function network(): void { if (root.scopes.length) { root.scopes[0].pinned = true; root.scopes[0].view = "network" } }
    function session(): void { if (root.scopes.length) { root.scopes[0].pinned = true; root.scopes[0].openSession() } }
    function settings(): void { if (root.scopes.length) { root.scopes[0].pinned = true; root.scopes[0].view = "settings" } }
    function close(): void { for (let s of root.scopes) { s.closeAll() } }
    function status(): string { return JSON.stringify({ build: root.manifest ? (root.manifest.cornerBuild || "") : "", screens: root.scopes.length, open: root.scopes.length ? root.scopes[0].pinned : false, quickControlsScale: root.preferences.quickControlsScale, idleClockSize: root.preferences.idleClockSize, quickFactor: root.scopes.length ? root.scopes[0].quickFactor : 0, idleHeight: root.scopes.length ? root.scopes[0].idleHeight : 0, settingsDirty: root.settingsDirty, settingsError: root.settingsError, weatherEnabled: root.preferences.weatherEnabled, weatherUpdated: root.scopes.length ? root.scopes[0].weather.updatedAt : 0, weatherFetching: root.scopes.length ? root.scopes[0].weather.fetching : false, view: root.scopes.length ? root.scopes[0].view : "", calendarEnabled: calendarBackend.enabled, calendarSyncing: calendarBackend.syncing, calendarLastSynced: calendarBackend.lastSynced, calendarDays: Object.keys(calendarBackend.eventsByDate).length, calendarUpcoming: !!calendarBackend.upcoming, calendarFailed: calendarBackend.failed, agentsEnabled: root.preferences.showAgents, agentsAvailable: agentsBackend.available, agentsAlarming: agentsBackend.alarming, agentsProviders: agentsBackend.subscribedProviders.length, agentsRefreshing: agentsBackend.refreshing, wifi: Networking.wifiEnabled, wifiConnected: root.scopes.length ? root.scopes[0].network.connectedWifiSsid !== "" : false, idleAvailable: !!root.idle, notificationsAvailable: !!root.notifications, sinkAvailable: !!root.sink, batteryAvailable: !!root.battery, externalPowerIndicator: root.scopes.length ? root.scopes[0].externalPowerIndicator : false, indicatorCharging: root.scopes.length ? root.scopes[0].indicatorCharging : false, batteryIndicatorVisible: root.scopes.length ? root.scopes[0].batteryIndicator.visible : false, batteryIndicatorMode: root.scopes.length ? root.scopes[0].batteryIndicator.mode : "hidden", batteryIndicatorColor: root.scopes.length ? root.scopes[0].batteryIndicator.color : "", batteryState: root.scopes.length ? root.scopes[0].power.powerState : "unavailable", batteryHealth: root.scopes.length ? root.scopes[0].power.batteryInfo.health : null, batteryChargeLimit: root.scopes.length ? root.scopes[0].power.batteryInfo.limit : null, mediaVisible: root.scopes.length ? root.scopes[0].media.visible : false, mediaPlaying: root.scopes.length ? root.scopes[0].media.playing : false, mediaSessions: root.scopes.length ? root.scopes[0].media.sources.length : 0, mediaProgressActive: root.scopes.length ? root.scopes[0].media.progressActive : false, mediaArtworkRequested: root.scopes.length ? root.scopes[0].media.artworkRequested : false, mediaArtworkReady: root.scopes.length ? root.scopes[0].media.artworkReady : false, mpdAvailable: mpdBackend.available, mpdConnected: mpdBackend.connected, mpdState: mpdBackend.connected ? mpdBackend.status.state : "disconnected" }) }
  }
  readonly property bool agentsViewOpen: {
    for (let i = 0; i < scopes.length; i++) if (scopes[i] && scopes[i].pinned && scopes[i].view === "agents") return true
    return false
  }
  readonly property bool anyScopePinned: {
    for (let i = 0; i < scopes.length; i++) if (scopes[i] && scopes[i].pinned) return true
    return false
  }
  readonly property string activePinnedView: {
    for (let i = 0; i < scopes.length; i++) if (scopes[i] && scopes[i].pinned) return scopes[i].view
    return "dashboard"
  }
  readonly property bool musicSettingsOpen: {
    for (let i = 0; i < scopes.length; i++) if (scopes[i] && scopes[i].pinned && scopes[i].view === "settings" && scopes[i].settingsCategory === "Music") return true
    return false
  }
  CalendarPanel.WallClock { id: clock; step: 60000 }
  CalendarPanel.Backend { id: calendarBackend; enabled: root.preferences.calendarEnabled; syncMinutes: root.preferences.calendarSyncMinutes; hiddenCalendars: root.preferences.calendarHidden; clockFormat: root.preferences.clockFormat; dateFormat: root.preferences.dateFormat; now: clock.date }
  AgentsPanel.Backend { id: agentsBackend; enabled: root.preferences.showAgents || root.agentsViewOpen; panelVisible: root.agentsViewOpen; pillProvider: root.preferences.agentsProvider; pillWindow: root.preferences.agentsWindow; barConfig: root.barConfig; barWidgetRegistry: root.barWidgetRegistry; omarchyPath: root.omarchyPath }
  MusicPanel.Backend { id: mpdBackend; enabled: root.preferences.musicMpdMode !== "off"; surfacePinned: root.anyScopePinned; activeView: root.activePinnedView; mediaCardVisible: root.preferences.showMedia; musicSettingsVisible: root.musicSettingsOpen; rememberPosition: root.preferences.musicRememberPosition; defaultAlbumView: root.preferences.musicAlbumView }
  PwObjectTracker { objects: [root.sink] }
  Variants {
    model: Quickshell.screens
    delegate: Scope {
      id: scope
      property bool destroying: false
      required property var modelData
      readonly property bool leftEdge: root.effectiveCorner.endsWith("-left")
      readonly property bool topEdge: root.effectiveCorner.startsWith("top-")
      readonly property var weather: weatherView
      readonly property var power: powerView
      readonly property var network: networkView
      readonly property var media: mediaCard
      readonly property var music: musicViewLoader.item
      readonly property var musicBackend: mpdBackend
      readonly property string settingsCategory: settingsView.category
      property bool pinned: false
      property bool hover: false
      property int previewWorkspace: -1
      readonly property int displayedWorkspace: previewWorkspace > 0 ? previewWorkspace : (Hyprland.focusedWorkspace ? Hyprland.focusedWorkspace.id : -1)
      readonly property var workspaceApps: pinned && view === "dashboard" ? WorkspaceApps.forWorkspace(Hyprland.toplevels.values, displayedWorkspace) : []
      function workspaceHover(id, hovered) { if (hovered) { workspacePreviewExit.stop(); previewWorkspace = id } else if (previewWorkspace === id) workspacePreviewExit.restart() }
      Timer { id: workspacePreviewExit; interval: 75; onTriggered: scope.previewWorkspace = -1 }
      onViewChanged: { if (view !== "dashboard") { workspacePreviewExit.stop(); previewWorkspace = -1 } else if (pinned) Qt.callLater(function() { if (scope && !scope.destroying && scope.pinned && keyFocus) keyFocus.forceActiveFocus() }) }
      property bool focusPrimed: false
      property var focusBaseline: null
      readonly property var workspaceIds: {
        if (root.preferences.workspaceMode !== "dynamic") return Array.from({length: root.preferences.workspaceCount}, function(_, i) { return i + 1 })
        let ids = Hyprland.workspaces.values.map(function(w) { return w.id }).filter(function(id) { return id > 0 }).sort(function(a, b) { return a - b })
        let active = Hyprland.focusedWorkspace ? Hyprland.focusedWorkspace.id : 1
        if (active > 0 && ids.indexOf(active) < 0) ids.push(active)
        ids.sort(function(a, b) { return a - b })
        if (ids.length > 10) { let cut = ids.slice(0, 10); if (cut.indexOf(active) < 0) cut[9] = active; ids = cut }
        return ids.length ? ids : [1]
      }
      readonly property bool awakeIndicator: root.preferences.caffeineIndicator && !!root.idle && root.idle.stayAwake
      readonly property bool dndIndicator: root.preferences.dndIndicator && !!root.notifications && root.notifications.doNotDisturb
      readonly property bool muteIndicator: root.preferences.muteIndicator && !!root.sink && !!root.sink.audio && root.sink.audio.muted
      readonly property bool batteryReady: !!root.battery && root.battery.ready && root.battery.isPresent && root.battery.isLaptopBattery
      readonly property bool batteryCharging: batteryReady && !UPower.onBattery && root.battery.state === UPowerDeviceState.Charging
      readonly property var batteryIndicator: BatteryWarning.describe(batteryReady, UPower.onBattery, batteryCharging, root.battery ? root.battery.percentage : NaN, root.preferences.externalPowerIndicator, root.preferences.lowBatteryWarning)
      readonly property bool externalPowerIndicator: batteryIndicator.mode === "charging" || batteryIndicator.mode === "external"
      readonly property bool indicatorCharging: batteryIndicator.mode === "charging"
      readonly property int indicatorCount: (awakeIndicator ? 1 : 0) + (dndIndicator ? 1 : 0) + (muteIndicator ? 1 : 0) + (batteryIndicator.visible ? 1 : 0)
      property bool canSuspend: false
      property bool canHibernate: false
      property string pendingSessionAction: ""
      function openSession() {
        pendingSessionAction = ""; view = "session"
        if (!destroying && !sleepCapabilities.busy) {
          sleepCapabilities.startCommand(["bash", "-c", "if ! omarchy-sleep-disabled; then if ! omarchy-toggle-enabled suspend-off; then echo suspend; fi; if omarchy-hibernation-available; then echo hibernate; fi; fi"], false)
        }
      }
      function sessionAction(action) {
        if (action === "logout" || action === "reboot" || action === "shutdown") { pendingSessionAction = action; if (!root.preferences.confirmPower) confirmSessionAction(); return }
        let command = action === "lock" ? ["omarchy-system-lock"] : action === "suspend" && canSuspend ? ["systemctl", "suspend"] : action === "hibernate" && canHibernate ? ["systemctl", "hibernate"] : []
        if (command.length) { closeAll(); Quickshell.execDetached(command) }
      }
      function confirmSessionAction() {
        let action = pendingSessionAction
        if (["logout", "reboot", "shutdown"].indexOf(action) < 0) return
        pendingSessionAction = ""; closeAll(); Quickshell.execDetached(["omarchy-system", action])
      }
      BoundedProcess {
        id: sleepCapabilities
        maxBytes: 1024; timeoutMs: 5000
        onCompleted: function(ok, output) {
          if (!scope || scope.destroying || !ok) return
          let tokens = output.split(/\s+/)
          scope.canSuspend = tokens.indexOf("suspend") >= 0
          scope.canHibernate = tokens.indexOf("hibernate") >= 0
        }
      }
      readonly property real quickFactor: Math.min(root.preferences.quickControlsScale / 100, win.width / (quickActions.implicitWidth + 24 + (muteIndicator ? 40 : 0)), win.height / 60)
      readonly property real idleHeight: Math.max(26, Math.ceil(heroClock.implicitHeight * ((scope.pinned ? 14 : root.preferences.idleClockSize) / 30)) + 8)
      readonly property real idleWidth: Math.ceil(heroClock.implicitWidth * ((scope.pinned ? 14 : root.preferences.idleClockSize) / 30)) + 24
      readonly property real musicPreferredHeight: Math.max(384, Math.round(Math.min(win.height, Math.max(460, Math.round(win.height * 0.72)))) - 76 - (scope.topEdge ? 36 : 0))
      readonly property real toolHeight: view === "settings" ? settingsView.preferredContentHeight : view === "network" ? networkView.preferredContentHeight : view === "bluetooth" ? bluetoothView.preferredContentHeight : view === "power" ? powerView.preferredContentHeight : view === "weather" ? weatherView.preferredContentHeight : view === "calendar" ? calendarView.preferredContentHeight : view === "agents" ? agentsView.preferredContentHeight : view === "music" ? (musicViewLoader.item ? musicViewLoader.item.preferredContentHeight : musicPreferredHeight) : audioView.preferredContentHeight
      property string view: "dashboard"
      function closeAll() { pinned = false; view = "dashboard"; resetMenu() }
      Component.onCompleted: if (root) root.scopes = root.scopes.concat([scope])
      Component.onDestruction: {
        destroying = true
        workspacePreviewExit.stop()
        hoverTransfer.stop()
        focusPrime.stop()
        sleepCapabilities.cancel()
        resetMenu()
        if (root) root.scopes = root.scopes.filter(s => s !== scope)
      }
      property var trayItem: null
      property var trayMenu: null
      property var submenuStack: []
      function resetMenu() { let old = submenuStack; submenuStack = []; for (let i = old.length - 1; i >= 0; --i) old[i].destroy(); trayMenu = null }
      function enterMenu(entry) { let opener = submenuComponent.createObject(scope, {menu: entry}); if (opener) submenuStack = submenuStack.concat([opener]) }
      function backMenu() { if (!submenuStack.length) { resetMenu(); return } let stack = submenuStack.slice(); let opener = stack.pop(); submenuStack = stack; opener.destroy() }
      Component { id: submenuComponent; QsMenuOpener {} }
      QsMenuOpener { id: menuOpener; menu: scope.trayMenu }
      Timer { id: hoverTransfer; interval: root.preferences.hoverExitDelay; onTriggered: if (!pillHover.hovered && !clockHit.containsMouse) scope.hover = false }
      // Match Omarchy KeyboardPanel: acquire focus on an already-mapped
      // surface, then release the exclusive grab so Hyprland handles binds.
      Timer { id: focusPrime; interval: 75; onTriggered: if (scope.pinned) scope.focusPrimed = true }
      Connections {
        target: mpdBackend
        function onExternalFrontendLaunched() {
          if (scope && !scope.destroying && scope.pinned) scope.closeAll()
        }
      }
      Connections {
        target: Hyprland
        function onActiveToplevelChanged() {
          if (scope.pinned && scope.focusPrimed && Hyprland.activeToplevel && Hyprland.activeToplevel !== scope.focusBaseline) scope.closeAll()
        }
        function onRawEvent(event) {
          if (scope.pinned && scope.focusPrimed && ["workspacev2", "focusedmonv2", "movewindowv2", "openwindow", "closewindow", "changefloatingmode", "fullscreen"].indexOf(event.name) >= 0) scope.closeAll()
        }
      }
      PanelWindow {
        id: win
        screen: scope.modelData
        anchors { top: true; bottom: true; left: true; right: true }
        exclusionMode: ExclusionMode.Ignore
        color: "transparent"
        WlrLayershell.namespace: "corner-bar"
        WlrLayershell.layer: WlrLayer.Top
        WlrLayershell.keyboardFocus: scope.pinned ? (scope.focusPrimed ? WlrKeyboardFocus.OnDemand : WlrKeyboardFocus.Exclusive) : WlrKeyboardFocus.None
        mask: scope.pinned ? fullRegion : pillRegion
        Region { id: fullRegion; width: win.width; height: win.height }
        Region { id: pillRegion; item: surface }
        MouseArea { anchors.fill: parent; enabled: scope.pinned; onClicked: { scope.closeAll() } }
        Rectangle {
          id: surface
          x: scope.leftEdge ? 0 : parent.width - width
          y: scope.topEdge ? 0 : parent.height - height
          width: Math.min(win.width, scope.pinned ? (scope.view !== "dashboard" ? 480 : 440) : scope.hover ? (quickActions.implicitWidth + 24 + (scope.muteIndicator ? 40 : 0)) * scope.quickFactor : scope.idleWidth + scope.indicatorCount * 26)
          height: Math.min(win.height, scope.pinned ? (scope.view === "session" ? sessionContent.implicitHeight + 68 + (scope.topEdge ? 36 : 0) : scope.view !== "dashboard" ? Math.max(160, scope.toolHeight + 76 + (scope.topEdge ? 36 : 0)) : dashboardContents.implicitHeight + 70) : scope.hover ? 60 * scope.quickFactor : scope.idleHeight)
          topLeftRadius: !scope.leftEdge && !scope.topEdge ? Math.min(Commons.Style.cornerRadius, height / 2) : 0
          topRightRadius: scope.leftEdge && !scope.topEdge ? Math.min(Commons.Style.cornerRadius, height / 2) : 0
          bottomLeftRadius: !scope.leftEdge && scope.topEdge ? Math.min(Commons.Style.cornerRadius, height / 2) : 0
          bottomRightRadius: scope.leftEdge && scope.topEdge ? Math.min(Commons.Style.cornerRadius, height / 2) : 0
          color: root.bg; clip: true
          Behavior on width { NumberAnimation { duration: root.preferences.animations === "off" ? 0 : Commons.Style.duration(root.preferences.animationDuration); easing.type: Easing.OutCubic } }
          Behavior on height { NumberAnimation { duration: root.preferences.animations === "off" ? 0 : Commons.Style.duration(root.preferences.animationDuration); easing.type: Easing.OutCubic } }
          IslandBorder { position: root.effectiveCorner; borderWidth: root.borderWidth; rounding: Commons.Style.cornerRadius; colors: root.borderColors; angle: root.borderAngle }
          MouseArea { anchors.fill: parent; enabled: scope.pinned }
          // The whole capsule retains hover once expanded, but cannot start it.
          HoverHandler { id: pillHover; enabled: scope.hover && !scope.pinned; onHoveredChanged: { if (hovered) hoverTransfer.stop(); else if (scope.hover && !scope.pinned) hoverTransfer.restart() } }
          Row {
            z: 1 // Indicators keep their own targets as the clock hit area contracts.
            x: scope.leftEdge ? scope.idleWidth : parent.width - scope.idleWidth - width
            y: scope.topEdge ? (scope.idleHeight - height) / 2 : parent.height - (scope.idleHeight + height) / 2
            spacing: 2
            opacity: scope.hover || scope.pinned ? 0 : 1
            visible: opacity > 0; enabled: !scope.hover && !scope.pinned
            Behavior on opacity { NumberAnimation { duration: Commons.Style.duration(120) } }
            BatteryIndicator {
              visible: scope.batteryIndicator.visible
              width: visible ? 24 : 0
              active: !scope.hover && !scope.pinned
              level: scope.batteryIndicator.level
              percentText: scope.batteryIndicator.percentText
              indicatorColor: scope.batteryIndicator.color || Commons.Color.accent
              symbol: scope.batteryIndicator.symbol
              chargingSweep: scope.batteryIndicator.sweep
              criticalFlash: scope.batteryIndicator.flash
              animationsEnabled: root.preferences.animations !== "off" && Commons.Style.duration(1000) > 0
              hoverDuration: Commons.Style.duration(110)
              transitionDuration: Commons.Style.duration(180)
              sweepPauseDuration: Commons.Style.duration(1400)
              sweepDuration: Commons.Style.duration(900)
              flashDuration: Commons.Style.duration(1000)
              textFont: Commons.Style.font.family
              glyphFont: Commons.Style.font.family
              Accessible.role: Accessible.Button
              Accessible.name: scope.batteryIndicator.accessibleName
              onClicked: { scope.pinned = true; scope.view = "power" }
            }
            Island.BarGlyph { visible: scope.awakeIndicator; width: visible ? 24 : 0; glyph: "󰅶"; color: Commons.Color.accent; glyphFont: Commons.Style.font.family; Accessible.role: Accessible.Button; Accessible.name: "Disable stay awake"; onClicked: if (root.idle) root.idle.setIdleEnabled(true) }
            Island.BarGlyph { visible: scope.dndIndicator; width: visible ? 24 : 0; glyph: "󰂛"; color: Commons.Color.accent; glyphFont: Commons.Style.font.family; Accessible.role: Accessible.Button; Accessible.name: "Disable do not disturb"; onClicked: if (root.notifications) root.notifications.setDoNotDisturb(false) }
            Island.BarGlyph { visible: scope.muteIndicator; width: visible ? 24 : 0; glyph: "󰖁"; color: Commons.Color.accent; glyphFont: Commons.Style.font.family; Accessible.role: Accessible.Button; Accessible.name: "Unmute audio"; onClicked: if (root.sink && root.sink.audio) root.sink.audio.muted = false }
          }
          Island.BarGlyph {
            x: scope.leftEdge ? parent.width - width - 8 * scope.quickFactor : 8 * scope.quickFactor
            y: scope.topEdge ? 18 * scope.quickFactor : parent.height - height - 18 * scope.quickFactor
            width: 24 * scope.quickFactor; height: 24 * scope.quickFactor; size: Math.max(1, Math.round(14 * scope.quickFactor)); visible: scope.hover && !scope.pinned && scope.muteIndicator && quickActions.opacity > 0.95
            glyph: "󰖁"; color: Commons.Color.accent; glyphFont: Commons.Style.font.family
            Accessible.role: Accessible.Button; Accessible.name: "Unmute audio"
            onClicked: if (root.sink && root.sink.audio) root.sink.audio.muted = false
          }
          Island.QuickActions {
            id: quickActions
            x: scope.leftEdge ? 12 * scope.quickFactor : parent.width - (width + 12) * scope.quickFactor
            y: scope.topEdge ? 8 * scope.quickFactor : parent.height - (height + 8) * scope.quickFactor
            transformOrigin: Item.TopLeft; scale: scope.quickFactor
            cornerPosition: root.effectiveCorner; clockHidden: true; timeText: Qt.formatTime(clock.date, root.preferences.clockFormat)
            clockHovered: clockHit.containsMouse
            pct: root.battery ? root.battery.percentage : 0; hasBattery: !!root.battery && root.battery.ready
            charging: !!root.battery && root.battery.state === UPowerDeviceState.Charging && !UPower.onBattery; stayAwake: !!root.idle && root.idle.stayAwake; dnd: !!root.notifications && root.notifications.doNotDisturb
            accent: Commons.Color.accent; textColor: root.ink; green: "#30d158"; red: Commons.Color.urgent
            textFont: Commons.Style.font.family; displayFont: Commons.Style.font.family; glyphFont: Commons.Style.font.family
            opacity: !scope.pinned ? heroClock.progress : 0
            visible: opacity > 0; enabled: !scope.pinned && opacity > 0.95
            onBattery: { scope.pinned = true; scope.view = "power" }
            onCaffeine: if (root.idle) root.idle.setIdleEnabled(root.idle.stayAwake)
            onDndToggle: if (root.notifications) root.notifications.setDoNotDisturb(!root.notifications.doNotDisturb)
          }
          Flickable {
            anchors.fill: parent; anchors.margins: 16; anchors.topMargin: scope.topEdge ? 52 : 16; anchors.bottomMargin: !scope.topEdge ? 52 : 16
            contentWidth: width; contentHeight: dashboardContents.implicitHeight; clip: true; boundsBehavior: Flickable.StopAtBounds
            opacity: scope.pinned && scope.view === "dashboard" ? Math.max(0, Math.min(1, (surface.height - 120) / 120)) : 0
            visible: opacity > 0; enabled: scope.pinned && opacity > 0.95
            Column {
              id: dashboardContents
              width: parent.width; spacing: 8
            Item {
              visible: root.preferences.workspaceOrientation === "horizontal"
              width: parent.width; height: Math.max(28, Math.min(160, workspaceGrid.implicitHeight))
              LayoutMirroring.enabled: scope.leftEdge
              LayoutMirroring.childrenInherit: true
              Flickable {
                anchors.left: parent.left; width: Math.min(parent.width - 34, workspaceGrid.implicitWidth); height: parent.height
                contentWidth: workspaceGrid.implicitWidth; contentHeight: workspaceGrid.implicitHeight; clip: true; boundsBehavior: Flickable.StopAtBounds
                Grid {
                  id: workspaceGrid
                  columns: root.preferences.workspaceOrientation === "vertical" ? 1 : scope.workspaceIds.length + 1; rowSpacing: 6; columnSpacing: 6
                  MiniButton { label: "󰀻"; tip: "Omarchy menu"; onClicked: { scope.pinned = false; root.menu() } }
                  Repeater { model: scope.workspaceIds; MiniButton { required property int modelData; label: String(modelData); onHoverChanged: function(hovered) { scope.workspaceHover(modelData, hovered) } active: Hyprland.focusedMonitor && Hyprland.focusedMonitor.activeWorkspace && Hyprland.focusedMonitor.activeWorkspace.id === modelData; onClicked: { Hyprland.dispatch("hl.dsp.focus({ workspace = \"" + modelData + "\" })"); scope.pinned = false } } }
                }
              }
              MiniButton { anchors.right: parent.right; label: "󰐥"; tip: "Session power"; onClicked: scope.openSession() }
            }
            Item {
              width: parent.width; height: Math.max(dashboardMain.implicitHeight, root.preferences.workspaceOrientation === "vertical" ? 100 : 0)
              Column {
                id: dashboardMain
                x: root.preferences.workspaceOrientation === "vertical" && root.sidebarLeft ? 38 : 0
                width: parent.width - (root.preferences.workspaceOrientation === "vertical" ? 38 : 0); spacing: 8
            Island.ControlCenter {
              width: parent.width; active: scope.pinned
              wifiOn: Networking.wifiEnabled; wifiName: networkView.connectedWifiSsid; btOn: !!root.adapter && root.adapter.enabled
              stayAwake: !!root.idle && root.idle.stayAwake; dnd: !!root.notifications && root.notifications.doNotDisturb
              brightness: root.brightness; volume: root.sink && root.sink.audio ? root.sink.audio.volume : 0; muted: root.sink && root.sink.audio ? root.sink.audio.muted : false
              accent: Commons.Color.accent; textColor: root.ink; subColor: Qt.alpha(root.ink, 0.6); red: Commons.Color.urgent
              textFont: Commons.Style.font.family; glyphFont: Commons.Style.font.family
              audioAvailable: !!root.sink && !!root.sink.audio; wifiAvailable: Networking.backend === NetworkBackendType.NetworkManager; btAvailable: !!root.adapter; idleAvailable: !!root.idle; dndAvailable: !!root.notifications
              controlOrder: root.preferences.controlOrder; hiddenControls: root.preferences.hiddenControls
              agentsVisible: root.preferences.showAgents; agentsAvailable: agentsBackend.available; agentsAlarming: agentsBackend.alarming; agentsSub: agentsBackend.pillSubtitle; agentsProviderLabel: agentsBackend.pillProviderText; agentsUsageLabel: agentsBackend.pillUsageText
              batteryAvailable: !!root.battery && root.battery.ready && root.battery.isLaptopBattery
              batteryState: root.battery ? Math.round(root.battery.percentage * 100) + "% · " + (UPower.onBattery ? "On battery" : root.battery.state === UPowerDeviceState.Charging ? "Charging" : root.battery.state === UPowerDeviceState.FullyCharged && root.battery.percentage >= 0.995 ? "Charged" : "Plugged in · not charging") : ""
              powerProfile: powerView.activeProfile; bgForAccent: root.bg
              onManageWifi: scope.view = "network"
              onManageBt: scope.view = "bluetooth"
              onManagePower: scope.view = "power"
              onManageAudio: scope.view = "audio"
              onManageAgents: scope.view = "agents"
              onToggleMute: if (root.sink && root.sink.audio) root.sink.audio.muted = !root.sink.audio.muted
              onToggleWifi: Networking.wifiEnabled = !Networking.wifiEnabled
              onToggleBt: if (root.adapter) Quickshell.execDetached(["omarchy-bluetooth-power", root.adapter.enabled ? "off" : "on"])
              onToggleCaffeine: if (root.idle) root.idle.setIdleEnabled(root.idle.stayAwake)
              onToggleDnd: if (root.notifications) root.notifications.setDoNotDisturb(!root.notifications.doNotDisturb)
              onOpenPanel: function(id) { if (id === "omarchy.audio") scope.view = "audio" }
              onSetBrightness: function(v) { root.setBrightness(v) }
              onSetVolume: function(v) { if (root.sink && root.sink.audio) { root.sink.audio.muted = false; root.sink.audio.volume = v } }
            }
            Row {
              width: parent.width; spacing: 8; visible: root.preferences.showWeather || root.preferences.showCalendar
              Rectangle {
                visible: root.preferences.showCalendar
                width: root.preferences.showWeather ? (parent.width - parent.spacing) / 2 : parent.width; height: 96; radius: 16
                color: Qt.alpha(root.ink, calendarHover.containsMouse ? 0.15 : 0.08)
                MouseArea { id: calendarHover; anchors.fill: parent; hoverEnabled: true; onClicked: scope.view = "calendar" }
                Rectangle { x: 12; y: 13; width: 40; height: 44; radius: 7; color: Qt.alpha(root.ink, 0.12)
                  Rectangle { width: parent.width; height: 11; radius: 5; color: Commons.Color.accent }
                  Text { anchors.centerIn: parent; anchors.verticalCenterOffset: 4; text: clock.date.toLocaleDateString(Qt.locale(Commons.I18n.formatLocale), "d"); textFormat: Text.PlainText; color: root.ink; font.bold: true; font.pixelSize: 17 }
                }
                Column { anchors.left: parent.left; anchors.leftMargin: 60; anchors.right: parent.right; anchors.rightMargin: 8; anchors.verticalCenter: parent.verticalCenter; spacing: 4
                  Text { width: parent.width; text: clock.date.toLocaleDateString(Qt.locale(Commons.I18n.formatLocale), root.preferences.dateFormat); textFormat: Text.PlainText; color: root.ink; font.pixelSize: 13; font.bold: true; elide: Text.ElideRight }
                  Text { width: parent.width; text: !root.preferences.calendarShowUpcoming ? "Calendar" : calendarBackend.upcoming ? calendarBackend.upcoming.event.title : calendarBackend.enabled ? "No upcoming events" : "Calendar sync off"; textFormat: Text.PlainText; color: Qt.alpha(root.ink, 0.65); font.pixelSize: 10; elide: Text.ElideRight }
                  Text { width: parent.width; visible: root.preferences.calendarShowUpcoming && !!calendarBackend.upcoming; text: calendarBackend.upcoming ? root.calendarDate(calendarBackend.upcoming.date) + " · " + (calendarBackend.upcoming.event.allDay ? "All day" : root.calendarTime(calendarBackend.upcoming.event.startTime)) : ""; textFormat: Text.PlainText; color: Qt.alpha(root.ink, 0.55); font.pixelSize: 9; elide: Text.ElideRight }
                }
                Accessible.role: Accessible.Button; Accessible.name: "Open calendar"
              }
              Rectangle {
                id: weatherCard
                visible: root.preferences.showWeather
                width: root.preferences.showCalendar ? (parent.width - parent.spacing) / 2 : parent.width; height: 96; radius: 16
                color: Qt.alpha(root.ink, weatherHover.containsMouse ? 0.15 : 0.08)
                MouseArea { id: weatherHover; anchors.fill: parent; hoverEnabled: true; onClicked: scope.view = "weather" }
                Text { x: 12; y: 14; text: weatherView.label || "󰖐"; textFormat: Text.PlainText; color: Commons.Color.accent; font.family: Commons.Style.font.family; font.pixelSize: 25 }
                Column { anchors.left: parent.left; anchors.leftMargin: 48; anchors.right: parent.right; anchors.rightMargin: 30; anchors.top: parent.top; anchors.topMargin: 12; spacing: 2
                  Text { width: parent.width; text: weatherView.reportTempNum ? weatherView.reportTempNum + weatherView.tempUnit : "—"; textFormat: Text.PlainText; color: root.ink; font.pixelSize: 17; font.bold: true; elide: Text.ElideRight }
                  Text { width: parent.width; text: weatherView.condition; textFormat: Text.PlainText; color: root.ink; font.pixelSize: 10; elide: Text.ElideRight }
                  Text { width: parent.width; text: weatherView.todayRange; textFormat: Text.PlainText; color: Qt.alpha(root.ink, 0.7); font.pixelSize: 10; elide: Text.ElideRight }
                }
                Text { anchors.left: parent.left; anchors.leftMargin: 12; anchors.bottom: parent.bottom; anchors.bottomMargin: 6; text: weatherView.updatedLabel; textFormat: Text.PlainText; color: Qt.alpha(root.ink, 0.55); font.pixelSize: 9 }
                Text { id: refreshIcon; visible: root.preferences.weatherEnabled; anchors.right: parent.right; anchors.rightMargin: 10; anchors.top: parent.top; anchors.topMargin: 7; text: "󰑐"; textFormat: Text.PlainText; color: root.ink; font.family: Commons.Style.font.family; font.pixelSize: 15
                  RotationAnimation on rotation { running: weatherView.fetching && Commons.Style.duration(1000) > 0; loops: Animation.Infinite; from: 0; to: 360; duration: 1000 }
                  MouseArea { anchors.fill: parent; anchors.margins: -5; onClicked: weatherView.refresh() }
                  Accessible.role: Accessible.Button; Accessible.name: "Refresh weather"
                }
                Accessible.role: Accessible.Button; Accessible.name: "Open weather"
              }
            }
            MediaCard {
              id: mediaCard
              width: parent.width; active: scope.pinned && scope.view === "dashboard"
              showMedia: root.preferences.showMedia; mediaService: root.mediaService
              musicBackend: mpdBackend
              musicCardAction: root.preferences.musicCardAction
              musicExternalFrontend: root.preferences.musicExternalFrontend
              foreground: root.ink; accent: Commons.Color.accent; fontFamily: Commons.Style.font.family
              onDismissRequested: scope.closeAll()
              onOpenMusicRequested: { mediaCard.selectNativeMpd(); scope.view = "music" }
              onOpenExternalMusicRequested: mpdBackend.launchExternalFrontend(root.preferences.musicExternalFrontend)
            }
            Item {
              width: parent.width; height: 24
              Flickable {
                id: workspaceIconRegion
                anchors.left: parent.left
                width: Math.max(0, Math.min(120, (parent.width - 8) / 2)); height: 24; clip: true
                contentWidth: workspaceIcons.implicitWidth; contentHeight: 24; boundsBehavior: Flickable.StopAtBounds
                Row {
                  id: workspaceIcons; spacing: 4
                  Repeater {
                    model: scope.workspaceApps
                    delegate: Item {
                      required property string modelData
                      width: 24; height: 24
                      readonly property var entry: DesktopEntries.heuristicLookup(modelData)
                      IconImage { id: workspaceIcon; anchors.centerIn: parent; width: 18; height: 18; source: Quickshell.iconPath(parent.entry && parent.entry.icon ? parent.entry.icon : parent.modelData, true) }
                      Text { anchors.centerIn: parent; visible: workspaceIcon.status !== Image.Ready; text: "󰣆"; color: root.ink; font.family: Commons.Style.font.family; font.pixelSize: 15 }
                      Accessible.role: Accessible.StaticText; Accessible.name: modelData
                    }
                  }
                }
              }
              Flickable {
                anchors.right: parent.right
                width: Math.min(trayIcons.implicitWidth, Math.max(0, parent.width - workspaceIconRegion.width - 8)); height: 24; clip: true
                contentWidth: trayIcons.implicitWidth; contentHeight: 24; boundsBehavior: Flickable.StopAtBounds
                Row {
                  id: trayIcons; spacing: 8
                  Repeater { model: SystemTray.items; delegate: Item { required property var modelData; width: 24; height: 24; IconImage { anchors.centerIn: parent; width: 18; height: 18; source: modelData.icon } MouseArea { anchors.fill: parent; acceptedButtons: Qt.LeftButton | Qt.RightButton; onClicked: function(mouse) { if (modelData.menu && (mouse.button === Qt.RightButton || modelData.onlyMenu)) { scope.resetMenu(); scope.trayItem = modelData; scope.trayMenu = modelData.menu } else modelData.activate() } } } }
                }
              }
            }
            ListView { visible: !!scope.trayMenu; width: parent.width; height: 100; clip: true; model: scope.submenuStack.length ? scope.submenuStack[scope.submenuStack.length - 1].children : menuOpener.children; delegate: Text { required property var modelData; width: ListView.view.width; height: 22; text: String(modelData.text || ""); textFormat: Text.PlainText; color: root.ink; font.pixelSize: 12; elide: Text.ElideRight; MouseArea { anchors.fill: parent; enabled: modelData.enabled && !modelData.isSeparator; onClicked: { if (modelData.hasChildren) scope.enterMenu(modelData); else { modelData.triggered(); scope.resetMenu(); scope.pinned = false } } } } }
              }
              Item {
                x: root.sidebarLeft ? 0 : parent.width - width; width: 28; height: parent.height
                visible: root.preferences.workspaceOrientation === "vertical"
                MiniButton { id: sidebarLauncher; anchors.top: parent.top; label: "󰀻"; tip: "Omarchy menu"; onClicked: { scope.pinned = false; root.menu() } }
                Flickable {
                  anchors.top: sidebarLauncher.bottom; anchors.topMargin: 6; anchors.bottom: sidebarPower.top; anchors.bottomMargin: 6
                  width: 28; clip: true; contentWidth: width; contentHeight: sidebarWorkspaces.implicitHeight; boundsBehavior: Flickable.StopAtBounds
                  Column {
                    id: sidebarWorkspaces; spacing: 6
                    Repeater { model: scope.workspaceIds; MiniButton { required property int modelData; label: String(modelData); onHoverChanged: function(hovered) { scope.workspaceHover(modelData, hovered) } active: Hyprland.focusedMonitor && Hyprland.focusedMonitor.activeWorkspace && Hyprland.focusedMonitor.activeWorkspace.id === modelData; onClicked: { Hyprland.dispatch("hl.dsp.focus({ workspace = \"" + modelData + "\" })"); scope.pinned = false } } }
                  }
                }
                MiniButton { id: sidebarPower; anchors.bottom: parent.bottom; label: "󰐥"; tip: "Session power"; onClicked: scope.openSession() }
              }
            }
            }
          }
          Column {
            anchors.fill: parent; anchors.margins: 16; anchors.topMargin: scope.topEdge ? 52 : 16; spacing: 8
            visible: scope.pinned && scope.view === "network"
            MiniButton { label: "‹"; tip: "Back to dashboard"; onClicked: scope.view = "dashboard" }
            Network.Panel {
              id: networkView
              width: parent.width; height: parent.height - 44
              viewActive: scope.pinned && scope.view === "network"
              bar: networkBar
              onBackRequested: scope.closeAll()
            }
          }
          Column {
            anchors.fill: parent; anchors.margins: 16; anchors.topMargin: scope.topEdge ? 52 : 16; spacing: 8
            visible: scope.pinned && scope.view === "session"
            Row {
              spacing: 10
              MiniButton { label: "‹"; tip: "Back to dashboard"; onClicked: { scope.pendingSessionAction = ""; scope.view = "dashboard" } }
              Text { anchors.verticalCenter: parent.verticalCenter; text: "Session"; textFormat: Text.PlainText; color: root.ink; font.pixelSize: 15; font.bold: true }
            }
            Flickable {
              width: parent.width; height: Math.max(0, parent.height - 36)
              contentHeight: sessionContent.implicitHeight; clip: true
              Column {
                id: sessionContent
                width: parent.width; spacing: 8
                Grid {
                  width: parent.width; columns: 2; columnSpacing: 8; rowSpacing: 8
                  Repeater {
                    model: [
                      { label: "Lock", glyph: "", action: "lock", available: true },
                      { label: "Suspend", glyph: "󰒲", action: "suspend", available: scope.canSuspend },
                      { label: "Hibernate", glyph: "󰤁", action: "hibernate", available: scope.canHibernate },
                      { label: "Log out", glyph: "󰍃", action: "logout", available: true },
                      { label: "Restart", glyph: "󰜉", action: "reboot", available: true },
                      { label: "Shut down", glyph: "󰐥", action: "shutdown", available: true }
                    ].filter(function(item) { return item.action !== "hibernate" || item.available })
                    Rectangle {
                      required property var modelData
                      width: (sessionContent.width - 8) / 2; height: 38; radius: 9
                      enabled: modelData.available
                      color: Qt.alpha(root.ink, !enabled ? 0.035 : sessionMouse.pressed ? 0.23 : sessionMouse.containsMouse ? 0.16 : 0.08)
                      opacity: enabled ? 1 : 0.45
                      Text { anchors.left: parent.left; anchors.leftMargin: 12; anchors.verticalCenter: parent.verticalCenter; text: modelData.glyph + "  " + modelData.label; textFormat: Text.PlainText; color: root.ink; font.family: Commons.Style.font.family; font.pixelSize: 13 }
                      MouseArea { id: sessionMouse; anchors.fill: parent; hoverEnabled: true; onClicked: scope.sessionAction(modelData.action) }
                      Accessible.role: Accessible.Button; Accessible.name: modelData.label
                    }
                  }
                }
                Row {
                  visible: scope.pendingSessionAction !== ""; spacing: 8
                  Text { anchors.verticalCenter: parent.verticalCenter; text: scope.pendingSessionAction === "logout" ? "Log out?" : scope.pendingSessionAction === "reboot" ? "Restart?" : "Shut down?"; textFormat: Text.PlainText; color: root.ink; font.pixelSize: 13 }
                  MiniButton { width: 68; label: "Cancel"; tip: "Cancel"; onClicked: scope.pendingSessionAction = "" }
                  MiniButton { width: 72; label: "Confirm"; tip: "Confirm session action"; active: true; onClicked: scope.confirmSessionAction() }
                }
              }
            }
          }
          Column {
            anchors.fill: parent; anchors.margins: 16; anchors.topMargin: scope.topEdge ? 52 : 16; spacing: 8
            visible: scope.pinned && scope.view === "bluetooth"
            MiniButton { label: "‹"; tip: "Back to dashboard"; onClicked: scope.view = "dashboard" }
            BluetoothPanel.Panel { id: bluetoothView; width: parent.width; height: parent.height - 44; viewActive: scope.pinned && scope.view === "bluetooth"; bar: networkBar; onBackRequested: scope.closeAll() }
          }
          Column {
            anchors.fill: parent; anchors.margins: 16; anchors.topMargin: scope.topEdge ? 52 : 16; spacing: 8
            visible: scope.pinned && scope.view === "power"
            MiniButton { label: "‹"; tip: "Back to dashboard"; onClicked: scope.view = "dashboard" }
            PowerPanel.Panel { id: powerView; width: parent.width; height: parent.height - 44; viewActive: scope.pinned && scope.view === "power"; bar: networkBar; onBackRequested: scope.closeAll() }
          }
          Column {
            anchors.fill: parent; anchors.margins: 16; anchors.topMargin: scope.topEdge ? 52 : 16; spacing: 8
            visible: scope.pinned && scope.view === "audio"
            MiniButton { label: "‹"; tip: "Back to dashboard"; onClicked: scope.view = "dashboard" }
            AudioPanel.Panel { id: audioView; width: parent.width; height: parent.height - 44; viewActive: scope.pinned && scope.view === "audio"; bar: networkBar; onBackRequested: scope.closeAll() }
          }
          Column {
            anchors.fill: parent; anchors.margins: 16; anchors.topMargin: scope.topEdge ? 52 : 16; spacing: 8
            visible: scope.pinned && scope.view === "agents"
            MiniButton { label: "‹"; tip: "Back to dashboard"; onClicked: scope.view = "dashboard" }
            AgentsPanel.Panel { id: agentsView; width: parent.width; height: parent.height - 44; backend: agentsBackend; viewActive: scope.pinned && scope.view === "agents"; bar: networkBar; onBackRequested: scope.closeAll(); onCloseRequested: scope.closeAll() }
          }
          Loader {
            id: musicViewLoader
            anchors.fill: parent; anchors.margins: 16; anchors.topMargin: scope.topEdge ? 52 : 16; anchors.bottomMargin: !scope.topEdge ? 44 : 16
            active: scope.pinned && scope.view === "music"
            visible: active
            source: "music/Panel.qml"
            onLoaded: {
              if (!item) return
              item.backend = mpdBackend
              item.viewActive = Qt.binding(function() { return scope.pinned && scope.view === "music" })
              item.externalFrontend = Qt.binding(function() { return root.preferences.musicExternalFrontend })
              item.maxPanelHeight = Qt.binding(function() { return Math.min(win.height, Math.max(460, Math.round(win.height * 0.72))) })
              item.topEdge = Qt.binding(function() { return scope.topEdge })
              item.foreground = Qt.binding(function() { return root.ink })
              item.accent = Qt.binding(function() { return Commons.Color.accent })
              item.fontFamily = Qt.binding(function() { return Commons.Style.font.family })
              item.backToDashboardRequested.connect(function() { mediaCard.selectNativeMpd(); scope.view = "dashboard" })
              item.closeRequested.connect(function() { scope.closeAll() })
              if (scope.pinned && scope.view === "music") item.focusPanel()
            }
          }
          Column {
            anchors.fill: parent; anchors.margins: 16; anchors.topMargin: scope.topEdge ? 52 : 16; spacing: 8
            visible: scope.pinned && scope.view === "weather"
            MiniButton { label: "‹"; tip: "Back to dashboard"; onClicked: scope.view = "dashboard" }
            WeatherPanel.Panel {
              id: weatherView; width: parent.width; height: parent.height - 44; bar: networkBar
              weatherEnabled: root.preferences.weatherEnabled
              displayActive: scope.pinned && (scope.view === "weather" || (scope.view === "dashboard" && root.preferences.showWeather))
              viewActive: scope.pinned && scope.view === "weather"
              cornerLocation: root.preferences.weatherLocation
              onCornerLocationRequested: value => root.updateSetting("weather", "location", value)
              cornerClockFormat: root.preferences.clockFormat
              cornerProvider: root.preferences.weatherProvider
              settings: ({ unit: root.preferences.weatherUnits === "system" ? "" : root.preferences.weatherUnits, refreshMinutes: root.preferences.weatherRefreshMinutes })
              onBackRequested: scope.closeAll()
              readonly property string condition: {
                let c = current; if (c && c.weatherDesc && c.weatherDesc[0]) return String(c.weatherDesc[0].value || "Current conditions");
                if (!c || c.openMeteoWeatherCode === undefined) return "Current conditions";
                let n = Number(c.openMeteoWeatherCode);
                if (n === 0) return "Clear"; if (n <= 3) return "Cloudy"; if (n <= 48) return "Fog"; if (n <= 67) return "Rain"; if (n <= 77) return "Snow"; if (n <= 82) return "Showers"; if (n <= 86) return "Snow showers"; return "Thunderstorms";
              }
              readonly property string todayRange: {
                let daily = dailyForecastReport && dailyForecastReport.daily;
                if (daily && daily.temperature_2m_max && daily.temperature_2m_min) {
                  let hi = daily.temperature_2m_max[0], lo = daily.temperature_2m_min[0];
                  if (hi !== undefined && lo !== undefined) return "H " + formatTemp(useImperial ? celsiusToFahrenheit(hi) : hi) + "  L " + formatTemp(useImperial ? celsiusToFahrenheit(lo) : lo);
                }
                let day = report && report.weather && report.weather[0];
                return day ? "H " + bareTempForDay(day, "max") + "  L " + bareTempForDay(day, "min") : "";
              }
            }
          }
          Column {
            anchors.fill: parent; anchors.margins: 16; anchors.topMargin: scope.topEdge ? 52 : 16; spacing: 8
            visible: scope.pinned && scope.view === "calendar"
            MiniButton { label: "‹"; tip: "Back to dashboard"; onClicked: scope.view = "dashboard" }
            CalendarPanel.Panel { id: calendarView; width: parent.width; height: parent.height - 44; bar: networkBar; calendarData: calendarBackend; cornerWeekStart: root.preferences.calendarWeekStart; cornerClockFormat: root.preferences.clockFormat; cornerDateFormat: root.preferences.dateFormat; viewActive: scope.pinned && scope.view === "calendar"; onBackRequested: scope.closeAll(); onOpenCalendarRequested: root.openCalendarWeb(); onWeekStartRequested: value => root.updateSetting("calendar", "weekStart", value) }
          }
          Column {
            anchors.fill: parent; anchors.margins: 16; anchors.topMargin: scope.topEdge ? 52 : 16; spacing: 8
            visible: scope.pinned && scope.view === "settings"
            Row { spacing: 8
              MiniButton { label: "‹"; tip: "Back to dashboard"; onClicked: scope.view = "dashboard" }
              Text { anchors.verticalCenter: parent.verticalCenter; text: "Settings"; textFormat: Text.PlainText; color: root.ink; font.pixelSize: 15; font.bold: true }
            }
            SettingsPanel { id: settingsView; width: parent.width; height: Math.max(0, parent.height - 44); preferences: root.preferences; calendarSources: calendarBackend.availableCalendars; calendarAccounts: calendarBackend.accountItems; agentsProviders: agentsBackend.subscribedProviders; agentsAvailable: agentsBackend.available; agentsPillPreview: agentsBackend.pillSubtitle; agentsNowMs: agentsBackend.nowMs; musicConnected: mpdBackend.connected; musicAvailable: mpdBackend.available; musicEndpointLabel: mpdBackend.endpointLabel; musicError: mpdBackend.lastError; musicVolume: mpdBackend.status.volume; musicVolumeSupported: mpdBackend.connected && mpdBackend.status.volumeSupported && mpdBackend.capabilities.setvol !== false; musicOutputs: mpdBackend.outputs; musicOutputsSupported: mpdBackend.connected && mpdBackend.capabilities.outputs !== false; musicLibraryUpdating: mpdBackend.libraryUpdating; musicLibraryUpdateStatus: mpdBackend.libraryUpdateStatus; musicUpdateSupported: mpdBackend.connected && mpdBackend.capabilities.update !== false; musicDetectedFrontends: mpdBackend.detectedFrontends; musicFrontendError: mpdBackend.frontendLaunchError; calendarBusy: calendarBackend.accountBusy; calendarSyncing: calendarBackend.syncing; calendarResultSerial: calendarBackend.accountResultSerial; calendarResultAction: calendarBackend.accountResultAction; calendarResultSucceeded: calendarBackend.accountResultSucceeded; calendarMessage: calendarBackend.accountMessage; calendarSyncFailed: calendarBackend.failed; calendarStatusKnown: calendarBackend.sourceStatuses.length > 0; previewTime: clock.date; version: root.manifest && root.manifest.version ? root.manifest.version : "1.3.0"; errorText: root.settingsError; settingsValid: root.settingsValid; settingsDirty: root.settingsDirty; settingsSaving: root.settingsSaving; settingsConflict: root.settingsConflict; onChange: (group, key, value) => root.updateSetting(group, key, value); onResetRequested: root.resetSettings(); onRetryRequested: root.retrySettings(); onReloadRequested: root.reloadSettings(); onRecoverRequested: root.recoverSettings(); onAccountRequest: (action, data) => calendarBackend.accountRequest(action, data); onMusicVolumeRequested: value => mpdBackend.setVolume(value); onMusicOutputToggleRequested: (id, enabled) => mpdBackend.setOutputEnabled(id, enabled); onMusicUpdateLibraryRequested: mpdBackend.updateLibrary() }
          }
          QtObject {
            id: networkBar
            property color foreground: root.ink
            property color barForeground: root.ink
            property color background: root.bg
            property color urgent: Commons.Color.urgent
            property string fontFamily: Commons.Style.font.family
            property var shell: root.shell
            function run(command) { Quickshell.execDetached(["bash", "-c", command]) }
          }
          Text {
            id: heroClock
            text: Qt.formatTime(clock.date, root.preferences.clockFormat); textFormat: Text.PlainText
            color: root.ink; font.family: Commons.Style.font.family
            font.pixelSize: 30; font.weight: Font.Bold; font.features: { "tnum": 1 }
            transformOrigin: Item.TopLeft
            // Endpoints are measured from the selected screen edge, independently
            // of the animated surface; the selected corner stays fixed.
            property real progress: scope.hover && !scope.pinned ? 1 : 0
            Behavior on progress { NumberAnimation { duration: root.preferences.animations === "off" ? 0 : Commons.Style.duration(root.preferences.animationDuration); easing.type: Easing.OutCubic } }
            readonly property real idleScale: (scope.pinned ? 14 : root.preferences.idleClockSize) / 30
            readonly property real quickScale: 20 / 30 * scope.quickFactor
            readonly property real idleRight: 14
            readonly property real quickRight: (12 + quickActions.implicitWidth - quickActions.clockX - quickActions.clockW) * scope.quickFactor
            readonly property real quickLeft: (12 + quickActions.clockX) * scope.quickFactor
            readonly property real idleBottom: (scope.idleHeight - height * idleScale) / 2
            readonly property real quickBottom: (8 + (44 - height * (20 / 30)) / 2) * scope.quickFactor
            readonly property real factor: idleScale + (quickScale - idleScale) * progress
            readonly property real rightOffset: idleRight + (quickRight - idleRight) * progress
            readonly property real bottomOffset: idleBottom + (quickBottom - idleBottom) * progress
            scale: factor
            x: scope.leftEdge ? idleRight + (quickLeft - idleRight) * progress : surface.width - rightOffset - width * factor
            y: scope.topEdge ? bottomOffset : surface.height - bottomOffset - height * factor
          }
          Text {
            id: dashboardDate
            x: scope.leftEdge ? 14 + heroClock.implicitWidth * (14 / 30) + 24 : parent.width - 14 - heroClock.implicitWidth * (14 / 30) - 24 - width
            y: heroClock.y + heroClock.baselineOffset * heroClock.factor - baselineOffset
            text: clock.date.toLocaleDateString(Qt.locale(Commons.I18n.formatLocale), root.preferences.dateFormat)
            textFormat: Text.PlainText; color: root.ink; font.family: Commons.Style.font.family; font.pixelSize: 14; font.weight: Font.Bold; font.features: { "tnum": 1 }
            width: Math.min(implicitWidth, Math.max(0, surface.width - (Math.ceil(heroClock.implicitWidth * (14 / 30)) + 24) - 88)); elide: scope.leftEdge ? Text.ElideRight : Text.ElideLeft; horizontalAlignment: scope.leftEdge ? Text.AlignLeft : Text.AlignRight
            visible: scope.pinned && scope.view === "dashboard"
            MouseArea { anchors.fill: parent; onClicked: scope.view = "calendar" }
            Accessible.role: Accessible.Button; Accessible.name: "Open calendar, " + text
          }
          MiniButton { x: scope.leftEdge ? parent.width - width - 16 : 16; y: scope.topEdge ? 6 : parent.height - height - 6; visible: scope.pinned && scope.view === "dashboard"; label: "⚙"; tip: "Settings"; onClicked: scope.view = "settings" }
          MouseArea {
            id: clockHit
            width: scope.idleWidth + (quickActions.clockBoxWidth * scope.quickFactor - scope.idleWidth) * heroClock.progress
            height: scope.idleHeight + (44 * scope.quickFactor - scope.idleHeight) * heroClock.progress
            x: scope.leftEdge ? heroClock.progress * (12 + quickActions.controlX("clock")) * scope.quickFactor : parent.width - width - heroClock.progress * (12 + quickActions.clockBoxRight) * scope.quickFactor
            y: scope.topEdge ? heroClock.progress * 8 * scope.quickFactor : parent.height - height - heroClock.progress * 8 * scope.quickFactor
            enabled: !scope.pinned
            hoverEnabled: true; cursorShape: Qt.PointingHandCursor
            onEntered: { if (root.preferences.hoverEnabled) { hoverTransfer.stop(); scope.hover = true } }
            onExited: if (scope.hover) hoverTransfer.restart()
            onClicked: { scope.pinned = true; root.readBrightness(); Qt.callLater(function() { if (scope && !scope.destroying && scope.pinned && keyFocus) keyFocus.forceActiveFocus() }) }
          }
        }
        Item { id: keyFocus; focus: true; Keys.onEscapePressed: { if (scope.trayMenu) scope.backMenu(); else scope.closeAll() } }
        Connections { target: scope; function onPinnedChanged() { scope.focusPrimed = false; focusPrime.stop(); if (scope.pinned) { scope.focusBaseline = Hyprland.activeToplevel; focusPrime.restart(); Qt.callLater(function() { if (scope && !scope.destroying && scope.pinned) { if (scope.view === "music" && musicViewLoader.item) musicViewLoader.item.focusPanel(); else if (keyFocus) keyFocus.forceActiveFocus() } }) } else { scope.focusBaseline = null; workspacePreviewExit.stop(); scope.previewWorkspace = -1 } } }
      }
    }
  }
  component MiniButton: Rectangle {
    id: btn
    property string label: ""
    property string tip: ""
    property bool active: false
    signal clicked()
    signal hoverChanged(bool hovered)
    width: 28; height: 28; radius: 4
    color: !enabled ? Qt.alpha(root.ink, 0.04) : m.pressed ? Qt.alpha(Commons.Color.accent, 0.55) : active ? Qt.alpha(Commons.Color.accent, m.containsMouse ? 0.45 : 0.3) : (m.containsMouse ? Qt.alpha(root.ink, 0.16) : Qt.alpha(root.ink, 0.06))
    opacity: enabled ? 1 : 0.4
    border.width: active ? 1 : 0
    border.color: Commons.Color.accent
    Text { anchors.centerIn: parent; text: btn.label; textFormat: Text.PlainText; color: root.ink; font.pixelSize: 15; font.family: Commons.Style.font.family }
    MouseArea { id: m; anchors.fill: parent; hoverEnabled: true; onEntered: btn.hoverChanged(true); onExited: btn.hoverChanged(false); onClicked: btn.clicked() }
    Accessible.role: Accessible.Button
    Accessible.name: tip || label
  }
  component CompactSlider: Slider {
    id: slider
    implicitHeight: 28
    Accessible.name: from > 0 ? "Brightness" : "Volume"
    background: Rectangle {
      x: slider.leftPadding; y: slider.height / 2 - 2
      width: slider.availableWidth - 38; height: 4; radius: 2
      color: Qt.alpha(root.ink, 0.2)
      Rectangle { width: parent.width * slider.visualPosition; height: parent.height; radius: 2; color: Commons.Color.accent }
    }
    handle: Rectangle {
      x: slider.leftPadding + (slider.availableWidth - 38 - width) * slider.visualPosition
      y: slider.height / 2 - height / 2
      width: 10; height: 10; radius: 5; color: Commons.Color.accent
    }
    Text { anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; text: Math.round(slider.value * 100) + "%"; textFormat: Text.PlainText; color: root.ink; font.pixelSize: 11 }
  }

}
