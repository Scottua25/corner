import QtQuick
import QtQuick.Controls
import qs.Commons as Commons
import "Settings.js" as Settings
import "agents/Model.js" as AgentsModel
import "music/Model.js" as MusicModel

Item {
  id: root
  property var preferences: ({})
  property string version: "1.3.1"
  property date previewTime: new Date()
  property string errorText: ""
  property bool settingsValid: true
  property bool settingsDirty: false
  property bool settingsSaving: false
  property bool settingsConflict: false
  property bool recovering: false
  property var calendarSources: []
  property var calendarAccounts: []
  property var agentsProviders: []
  property bool agentsAvailable: true
  property string agentsPillPreview: ""
  property double agentsNowMs: Date.now()
  property bool musicConnected: false
  property bool musicAvailable: false
  property string musicEndpointLabel: ""
  property string musicError: ""
  property int musicVolume: -1
  property bool musicVolumeSupported: false
  property var musicOutputs: []
  property bool musicOutputsSupported: false
  property bool musicLibraryUpdating: false
  property string musicLibraryUpdateStatus: "Idle"
  property bool musicUpdateSupported: false
  property var musicDetectedFrontends: []
  property string musicFrontendError: ""
  readonly property var musicFrontendOptions: MusicModel.buildFrontendPresetOptions(musicDetectedFrontends, preferences.musicExternalFrontend || "")
  readonly property var agentsProviderOptions: AgentsModel.availableProviderOptions(agentsProviders, preferences.agentsProvider)
  readonly property var agentsWindowOptions: AgentsModel.availableWindowOptions(agentsProviders, preferences.agentsProvider, preferences.agentsWindow, agentsNowMs)
  property bool calendarBusy: false
  property string calendarMessage: ""
  property bool calendarSyncFailed: false
  property bool calendarStatusKnown: false
  property bool calendarSyncing: false
  property int calendarResultSerial: 0
  property string calendarResultAction: ""
  property bool calendarResultSucceeded: false
  readonly property bool accountOperationBusy: calendarBusy || calendarSyncing
  property string accountProvider: "ics"
  property string subscriptionDestination: "google"
  property string destinationTarget: ""
  property string reauthAccount: ""
  property string pendingRemoval: ""
  property bool accountListPending: false
  property string category: "Appearance"
  property bool resetting: false
  property bool slowSaveNotice: false
  readonly property real preferredContentHeight: tabs.implicitHeight + 8 + contents.implicitHeight
  Timer {
    id: slowSaveTimer
    interval: 1500
    running: root.settingsDirty && root.errorText === "" && root.settingsValid && !root.settingsConflict && !root.slowSaveNotice
    onTriggered: root.slowSaveNotice = true
  }
  onSettingsDirtyChanged: if (!settingsDirty) slowSaveNotice = false
  onErrorTextChanged: if (errorText !== "") slowSaveNotice = false
  onSettingsValidChanged: if (!settingsValid) slowSaveNotice = false
  onSettingsConflictChanged: if (settingsConflict) slowSaveNotice = false
  signal change(string group, string key, var value)
  signal resetRequested()
  signal retryRequested()
  signal reloadRequested()
  signal recoverRequested()
  signal accountRequest(string action, var data)
  signal musicVolumeRequested(int volume)
  signal musicOutputToggleRequested(int outputId, bool enabled)
  signal musicUpdateLibraryRequested()
  function loadAccounts() { if (accountListPending && category === "Accounts" && !accountOperationBusy) { accountListPending = false; accountRequest("list", {}) } }
  onCategoryChanged: if (category === "Accounts") { accountListPending = true; loadAccounts() }
  onAccountOperationBusyChanged: loadAccounts()
  onCalendarResultSerialChanged: {
    if (!calendarResultSucceeded) return
    if (["add_local", "add_ics", "add_caldav", "reauth_caldav"].indexOf(calendarResultAction) >= 0) {
      accountName.text = ""; accountUrl.text = ""; accountUser.text = ""; accountPassword.text = ""; addManagementUrl.text = ""; reauthAccount = ""
    }
    if (calendarResultAction === "destination") destinationTarget = ""
  }
  readonly property color ink: Commons.Color.foreground
  readonly property color accent: Commons.Color.accent
  readonly property var controlIds: ["wifi", "bluetooth", "caffeine", "dnd", "battery", "audio", "agents"]
  readonly property var orderedIds: {
    let result = (preferences.controlOrder || []).slice()
    for (let id of controlIds) if (result.indexOf(id) < 0) result.push(id)
    return result
  }
  function controlLabel(id) { return ({wifi:"Wi-Fi", bluetooth:"Bluetooth", caffeine:"Caffeine", dnd:"Do Not Disturb", battery:"Battery", audio:"Audio", agents:"Agents"})[id] || id }
  function controlVisible(id) { return id === "agents" ? root.preferences.showAgents === true : root.preferences.hiddenControls.indexOf(id) < 0 }
  function toggleControl(id) {
    if (id === "agents") {
      let next = !root.preferences.showAgents
      if (next && root.preferences.hiddenControls.indexOf("agents") >= 0) {
        let a = root.preferences.hiddenControls.slice()
        a.splice(a.indexOf("agents"), 1)
        change("controls", "hidden", a)
      }
      change("controls", "showAgents", next)
      return
    }
    let a = (preferences.hiddenControls || []).slice(), i = a.indexOf(id); if (i < 0) a.push(id); else a.splice(i, 1); change("controls", "hidden", a)
  }
  function moveControl(id, delta) { let a = orderedIds.slice(), i = a.indexOf(id), j = i + delta; if (j < 0 || j >= a.length) return; a[i] = a[j]; a[j] = id; change("controls", "order", a) }
  function toggleCalendar(item) {
    let a = (preferences.calendarHidden || []).slice(), legacy = a.indexOf(item.name), i = a.indexOf(item.id)
    if (legacy >= 0) { a.splice(legacy, 1); for (let c of calendarSources) if (c.name === item.name && c.id !== item.id && a.indexOf(c.id) < 0) a.push(c.id) }
    else if (i < 0) a.push(item.id); else a.splice(i, 1)
    change("calendar", "hiddenCalendars", a)
  }
  function renameCalendar(item, name) {
    let hidden = (preferences.calendarHidden || []).slice(), legacy = hidden.indexOf(item.name)
    if (legacy >= 0) { hidden.splice(legacy, 1); for (let c of calendarSources) if (c.name === item.name && hidden.indexOf(c.id) < 0) hidden.push(c.id); change("calendar", "hiddenCalendars", hidden) }
    accountRequest("rename", {id:item.id, name:name})
  }
  function connectionLabel(id) {
    if (!preferences.calendarEnabled) return "Sync disabled"
    if (calendarSyncFailed && !calendarStatusKnown) return "Status unavailable"
    let source = calendarSources.find(function(c) { return c.id === id })
    return source && source.status === "error" ? "Feed failed" : source && source.status === "ok" ? "Feed retrieved" : "Not synced"
  }

  component Label: Text { textFormat: Text.PlainText; color: root.ink; font.pixelSize: 12; elide: Text.ElideRight }
  component Note: Text { width: parent.width; textFormat: Text.PlainText; color: Qt.alpha(root.ink, 0.6); font.pixelSize: 11; wrapMode: Text.WordWrap }
  component Press: Rectangle {
    id: press
    property string label: ""
    property string accessibleLabel: label
    signal clicked()
    implicitWidth: labelText.implicitWidth + 20; implicitHeight: 30; radius: 7
    color: Qt.alpha(root.ink, !enabled ? 0.035 : mouse.pressed ? 0.23 : mouse.containsMouse ? 0.16 : 0.08); opacity: enabled ? 1 : 0.45
    Label { id: labelText; anchors.centerIn: parent; text: press.label }
    MouseArea { id: mouse; anchors.fill: parent; hoverEnabled: true; onClicked: press.clicked() }
    activeFocusOnTab: enabled; Keys.onPressed: function(event) { if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) { press.clicked(); event.accepted = true } }
    border.width: activeFocus ? 1 : 0; border.color: root.accent
    Accessible.role: Accessible.Button; Accessible.name: accessibleLabel
  }
  component Toggle: Row {
    id: toggle
    property string label: ""; property bool checked: false
    signal changed(bool value)
    width: parent.width; height: 34; spacing: 6
    Label { width: parent.width - 64; anchors.verticalCenter: parent.verticalCenter; text: toggle.label }
    Press { width: 58; label: toggle.checked ? "On" : "Off"; accessibleLabel: toggle.label + (toggle.checked ? ", on" : ", off"); onClicked: toggle.changed(!toggle.checked) }
  }
  component Choice: Row {
    id: choice
    property string label: ""; property var values: []; property var labels: []; property var current
    property real maxValueWidth: 90
    signal changed(var value)
    width: parent.width; height: 34; spacing: 6; clip: true
    readonly property real valueWidth: Math.max(36, Math.min(choice.maxValueWidth, width * (choice.maxValueWidth > 90 ? 0.42 : 0.3)))
    Label { width: Math.max(0, parent.width - choice.valueWidth - 74); anchors.verticalCenter: parent.verticalCenter; text: choice.label }
    Press { width: 28; enabled: choice.values.length > 1; label: "‹"; accessibleLabel: "Previous " + choice.label; onClicked: { if (!choice.values.length) return; let i = choice.values.indexOf(choice.current); choice.changed(choice.values[(i < 0 ? 0 : i + choice.values.length - 1) % choice.values.length]) } }
    Label { width: choice.valueWidth; height: 30; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter; text: { let i = choice.values.indexOf(choice.current); return i >= 0 && i < choice.labels.length ? String(choice.labels[i]) : "Custom" } }
    Press { width: 28; enabled: choice.values.length > 1; label: "›"; accessibleLabel: "Next " + choice.label; onClicked: { if (!choice.values.length) return; let i = choice.values.indexOf(choice.current); choice.changed(choice.values[(i + 1) % choice.values.length]) } }
  }
  component Input: Column {
    id: input
    property string label: ""; property string value: ""; property int limit: 120; property bool numeric: false; property bool secret: false; property bool requiredValue: false; property bool dateFormat: false; property bool externalFrontend: false
    property string unitSuffix: ""
    property int minimum: 0; property int maximum: 2147483647; property string error: ""
    property bool suppressBlurCommit: false
    property bool pendingSubmit: false
    property string pendingText: ""
    property alias text: field.text
    readonly property real fieldY: inputLabel.implicitHeight + spacing
    signal submitted(string value)
    function cancelEdit() {
      input.suppressBlurCommit = true
      input.pendingSubmit = false
      input.pendingText = ""
      field.text = input.value
      input.error = ""
      field.focus = false
      input.suppressBlurCommit = false
    }
    function normalizeText(raw) {
      let trimmed = String(raw || "").trim()
      if (input.numeric && input.unitSuffix !== "") {
        let low = trimmed.toLowerCase(), suf = input.unitSuffix.toLowerCase()
        if (low.endsWith(suf)) trimmed = trimmed.slice(0, trimmed.length - suf.length).trim()
      }
      return trimmed
    }
    function commit() {
      let raw = input.numeric ? normalizeText(field.text) : field.text
      if (raw === input.value || (input.pendingSubmit && raw === input.pendingText)) {
        if (!input.pendingSubmit && field.text !== input.value) field.text = input.value
        input.error = ""
        return
      }
      if ((input.dateFormat && !Settings.validDateFormat(raw)) || (input.externalFrontend && !Settings.validExternalFrontend(raw)) || (input.requiredValue && !raw.trim()) || (input.numeric && (!/^\d+$/.test(raw) || Number(raw) < input.minimum || Number(raw) > input.maximum))) {
        input.error = input.numeric ? "Enter a whole number from " + input.minimum + " to " + input.maximum : input.dateFormat ? "Enter a date format with balanced quotes" : input.externalFrontend ? "Enter a valid executable, path, or .desktop ID without spaces or shell characters" : "A value is required"
        input.pendingSubmit = false
        input.pendingText = ""
        field.text = input.value
        return
      }
      input.error = ""
      if (field.text !== raw) field.text = raw
      input.pendingSubmit = true
      input.pendingText = raw
      input.submitted(raw)
    }
    width: parent.width; spacing: 4
    Label { id: inputLabel; width: parent.width; text: input.label }
    Rectangle {
      width: parent.width; height: 32; radius: 6; color: Qt.alpha(root.ink, 0.08); border.width: field.activeFocus ? 1 : 0; border.color: root.accent
      TextInput {
        id: field
        anchors.fill: parent; leftPadding: 7; rightPadding: 7; verticalAlignment: TextInput.AlignVCenter
        color: root.ink; font.pixelSize: 12; text: input.value; selectByMouse: true; activeFocusOnTab: true
        maximumLength: input.limit
        echoMode: input.secret ? TextInput.Password : TextInput.Normal
        inputMethodHints: input.numeric ? Qt.ImhDigitsOnly : input.secret ? Qt.ImhSensitiveData | Qt.ImhNoPredictiveText : Qt.ImhNone
        clip: true; Accessible.name: input.label
        onTextEdited: { input.pendingSubmit = false; input.pendingText = "" }
        onAccepted: { input.suppressBlurCommit = true; input.commit(); field.focus = false; input.suppressBlurCommit = false }
        onActiveFocusChanged: if (!activeFocus && !input.suppressBlurCommit) input.commit()
        Keys.onEscapePressed: function(event) { input.cancelEdit(); event.accepted = true }
      }
    }
    Note { visible: input.error !== ""; text: input.error; color: Commons.Color.urgent }
    onValueChanged: { input.pendingSubmit = false; input.pendingText = ""; input.error = ""; field.text = value }
  }

  Column {
    anchors.fill: parent; spacing: 8
    Flow {
      id: tabs; width: parent.width; spacing: 5
      Repeater { model: ["Appearance", "Workspaces", "Controls", "Agents", "Music", "Weather", "Calendar", "Accounts", "Behavior", "About"]
        Press { required property string modelData; label: modelData; color: root.category === modelData ? Qt.alpha(root.accent, 0.3) : Qt.alpha(root.ink, 0.08); onClicked: { root.category = modelData; settingsScroll.contentY = 0 } }
      }
    }
    Flickable {
      id: settingsScroll
      width: parent.width; height: Math.max(0, parent.height - tabs.height - 8); contentWidth: width; contentHeight: contents.implicitHeight; clip: true; boundsBehavior: Flickable.StopAtBounds
      Column {
        id: contents
        width: settingsScroll.width; spacing: 9
        Note { visible: root.errorText !== ""; text: root.errorText; color: Commons.Color.urgent }
        Note { visible: root.slowSaveNotice && root.settingsDirty && root.errorText === ""; text: root.settingsSaving ? "Saving preferences…" : "Preferences waiting to save…" }
        Row { visible: !root.settingsValid || root.settingsConflict || (root.settingsDirty && (root.errorText !== "" || root.slowSaveNotice)); spacing: 6
          Press { visible: root.settingsDirty && root.settingsValid && !root.settingsConflict; enabled: !root.settingsSaving; label: "Retry save"; onClicked: root.retryRequested() }
          Press { visible: root.settingsDirty || root.settingsConflict; enabled: !root.settingsSaving; label: "Reload saved"; onClicked: root.reloadRequested() }
          Press { visible: !root.settingsValid; label: root.recovering ? "Confirm backup and recovery" : "Recover settings…"; onClicked: { if (root.recovering) { root.recovering = false; root.recoverRequested() } else root.recovering = true } }
        }
        Column {
          width: parent.width; spacing: 8; visible: root.category === "Appearance"
          Label { text: "Screen position"; font.bold: true }
          Grid { columns: 2; spacing: 6
            Repeater { model: ["top-left", "top-right", "bottom-left", "bottom-right"]
              Rectangle {
                required property int index; required property string modelData
                width: 100; height: 54; radius: 7; color: root.preferences.position === modelData ? Qt.alpha(root.accent, 0.3) : Qt.alpha(root.ink, 0.06)
                Rectangle { x: 35; y: 5; width: 30; height: 19; radius: 2; color: "transparent"; border.width: 1; border.color: root.ink
                  Rectangle { width: 5; height: 5; radius: 1; color: root.accent; x: index % 2 === 0 ? 1 : parent.width - width - 1; y: index < 2 ? 1 : parent.height - height - 1 }
                }
                Label { anchors.horizontalCenter: parent.horizontalCenter; anchors.bottom: parent.bottom; anchors.bottomMargin: 6; text: modelData.replace("-", " "); font.pixelSize: 10 }
                MouseArea { anchors.fill: parent; onClicked: root.change("", "position", modelData) }
                activeFocusOnTab: true; Keys.onPressed: function(event) { if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) { root.change("", "position", modelData); event.accepted = true } }
                Accessible.role: Accessible.Button; Accessible.name: modelData + (root.preferences.position === modelData ? ", selected" : "")
              }
            }
          }
          Item { width: parent.width; height: Math.max(quickScaleInput.implicitHeight, quickScaleInput.fieldY + resetQuickScale.height)
            Input { id: quickScaleInput; width: Math.max(0, parent.width - resetQuickScale.width - 6); label: "Quick controls scale (%)"; numeric: true; unitSuffix: "%"; minimum: 25; maximum: 200; value: String(root.preferences.quickControlsScale); onSubmitted: value => root.change("", "quickControlsScale", Number(value)) }
            Press { id: resetQuickScale; anchors.right: parent.right; y: quickScaleInput.fieldY + 1; label: "Reset"; accessibleLabel: "Reset quick controls scale to 100 percent"; onClicked: { quickScaleInput.cancelEdit(); root.change("", "quickControlsScale", 100) } }
          }
          Item { width: parent.width; height: Math.max(idleSizeInput.implicitHeight, idleSizeInput.fieldY + resetIdleSize.height)
            Input { id: idleSizeInput; width: Math.max(0, parent.width - resetIdleSize.width - 6); label: "Idle clock size (px)"; numeric: true; unitSuffix: "px"; minimum: 8; maximum: 32; value: String(root.preferences.idleClockSize); onSubmitted: value => root.change("", "idleClockSize", Number(value)) }
            Press { id: resetIdleSize; anchors.right: parent.right; y: idleSizeInput.fieldY + 1; label: "Reset"; accessibleLabel: "Reset idle clock size to 14 pixels"; onClicked: { idleSizeInput.cancelEdit(); root.change("", "idleClockSize", 14) } }
          }
          Note { text: "Active: hover quick controls " + root.preferences.quickControlsScale + "% · idle clock " + root.preferences.idleClockSize + " px (applies when unpinned)" }
          Choice { label: "Clock"; values: ["h:mm AP", "HH:mm"]; labels: ["12-hour", "24-hour"]; current: root.preferences.clockFormat; onChanged: value => root.change("", "clockFormat", value) }
          Choice { label: "Date preset"; values: ["ddd, MMM d", "dddd, MMMM d", "yyyy-MM-dd", "M/d/yyyy"]; labels: ["Short", "Long", "ISO", "Numeric"]; current: root.preferences.dateFormat; onChanged: value => root.change("", "dateFormat", value) }
          Input { id: dateFormatInput; label: "Custom Qt date format"; dateFormat: true; value: root.preferences.dateFormat; onSubmitted: value => root.change("", "dateFormat", value) }
          Note { text: "Preview: " + Qt.formatTime(root.previewTime, root.preferences.clockFormat) + "  ·  " + (Settings.validDateFormat(dateFormatInput.text) ? Qt.formatDate(root.previewTime, dateFormatInput.text) : "Enter a valid date format") }
        }
        Column {
          width: parent.width; spacing: 8; visible: root.category === "Workspaces"
          Choice { label: "Orientation"; values: ["horizontal", "vertical"]; labels: ["Horizontal", "Vertical"]; current: root.preferences.workspaceOrientation; onChanged: value => root.change("workspace", "orientation", value) }
          Choice { visible: root.preferences.workspaceOrientation === "vertical"; label: "Sidebar side"; values: ["automatic", "left", "right"]; labels: ["Automatic", "Left", "Right"]; current: root.preferences.workspaceSidebarPosition; onChanged: value => root.change("workspace", "sidebarPosition", value) }
          Choice { label: "Display"; values: ["fixed", "dynamic"]; labels: ["Fixed", "Dynamic"]; current: root.preferences.workspaceMode; onChanged: value => root.change("workspace", "mode", value) }
          Choice { visible: root.preferences.workspaceMode === "fixed"; label: "Workspace count"; values: [1,2,3,4,5,6,7,8,9,10]; labels: ["1","2","3","4","5","6","7","8","9","10"]; current: root.preferences.workspaceCount; onChanged: value => root.change("workspace", "count", value) }
          Note { text: "Fixed count applies in fixed mode. Dynamic mode displays up to ten existing workspaces, including the active workspace." }
        }
        Column {
          width: parent.width; spacing: 6; visible: root.category === "Controls"
          Note { text: "Toggle controls or move them with the arrows." }
          Repeater { model: root.orderedIds
            Row { required property string modelData; width: parent.width; spacing: 6
              Label { width: Math.max(80, parent.width - 136); anchors.verticalCenter: parent.verticalCenter; text: root.controlLabel(modelData) }
              Press { width: 58; label: root.controlVisible(modelData) ? "On" : "Off"; accessibleLabel: root.controlLabel(modelData) + ", " + label; onClicked: root.toggleControl(modelData) }
              Press { width: 28; label: "↑"; accessibleLabel: "Move " + root.controlLabel(modelData) + " up"; onClicked: root.moveControl(modelData, -1) }
              Press { width: 28; label: "↓"; accessibleLabel: "Move " + root.controlLabel(modelData) + " down"; onClicked: root.moveControl(modelData, 1) }
            }
          }
          Note { text: "Agents is hidden by default. Disabling Agents also suspends its periodic usage refresh and automatic account switching while Corner is the active bar." }
          Toggle { label: "Weather card"; checked: root.preferences.showWeather; onChanged: value => root.change("controls", "showWeather", value) }
          Toggle { label: "Calendar card"; checked: root.preferences.showCalendar; onChanged: value => root.change("controls", "showCalendar", value) }
          Toggle { label: "Media playback card"; checked: root.preferences.showMedia; onChanged: value => root.change("controls", "showMedia", value) }
          Toggle { label: "Caffeine indicator"; checked: root.preferences.caffeineIndicator; onChanged: value => root.change("indicators", "caffeine", value) }
          Toggle { label: "Do Not Disturb indicator"; checked: root.preferences.dndIndicator; onChanged: value => root.change("indicators", "dnd", value) }
          Toggle { label: "Mute indicator"; checked: root.preferences.muteIndicator; onChanged: value => root.change("indicators", "mute", value) }
          Toggle { label: "External power indicator"; checked: root.preferences.externalPowerIndicator; onChanged: value => root.change("indicators", "charging", value) }
          Toggle { label: "Low-battery warnings"; checked: root.preferences.lowBatteryWarning; onChanged: value => root.change("indicators", "lowBattery", value) }
        }
        Column {
          width: parent.width; spacing: 8; visible: root.category === "Agents"
          Toggle { label: "Show Agents control"; checked: root.preferences.showAgents === true; onChanged: value => { if (value !== (root.preferences.showAgents === true)) root.toggleControl("agents") } }
          Choice {
            label: "Displayed provider"
            maxValueWidth: 185
            values: root.agentsProviderOptions.values
            labels: root.agentsProviderOptions.labels
            current: root.preferences.agentsProvider || "auto"
            onChanged: value => root.change("agents", "provider", value)
          }
          Choice {
            label: "Displayed usage window"
            maxValueWidth: 185
            values: root.agentsWindowOptions.values
            labels: root.agentsWindowOptions.labels
            current: root.preferences.agentsWindow || "auto"
            onChanged: value => root.change("agents", "window", value)
          }
          Note { text: "Pill subtitle preview: " + (root.agentsPillPreview || "Usage") }
          Note { visible: !root.agentsAvailable; text: "Omarchy's Agents CLI tools were not detected on this system." }
          Note { visible: root.agentsAvailable && root.preferences.showAgents !== true; text: "Enable Agents above to detect active CLI subscriptions and populate available providers and usage windows. Disabling Agents also suspends periodic usage refresh and automatic account switching while Corner is the active bar." }
          Note { visible: root.agentsAvailable && root.preferences.showAgents === true; text: "Choices reflect currently detected subscriptions and quota windows. Alarm highlighting continues to monitor all enabled providers and usage windows independently of the selected pill display." }
        }
        Column {
          width: parent.width; spacing: 8; visible: root.category === "Music"
          Label { text: "Integration"; font.bold: true }
          Label {
            width: parent.width
            text: root.preferences.musicMpdMode === "off"
              ? "Disabled"
              : root.musicConnected
                ? ("Connected · " + (root.musicEndpointLabel || "Local MPD"))
                : "MPD unavailable"
          }
          Note {
            visible: root.preferences.musicMpdMode !== "off" && !root.musicConnected
            text: "Install and run a local MPD server to unlock native library browsing, queue and playlist management, album artwork, and MPD output/mixer controls directly in Corner without needing rmpc or mpd-mpris. Corner never installs, configures, or manages MPD."
          }
          Note { visible: root.musicError !== "" && root.preferences.musicMpdMode !== "off"; text: root.musicError; color: Commons.Color.urgent }
          Choice {
            label: "Native MPD integration"
            maxValueWidth: 130
            values: ["auto", "off"]
            labels: ["Automatic", "Off"]
            current: root.preferences.musicMpdMode || "auto"
            onChanged: value => root.change("music", "mpdMode", value)
          }
          Choice {
            label: "Media card activation"
            maxValueWidth: 145
            values: ["panel", "external", "none"]
            labels: ["Music panel", "External frontend", "None"]
            current: root.preferences.musicCardAction || "panel"
            onChanged: value => root.change("music", "cardAction", value)
          }
          Choice {
            label: "External MPD frontend"
            maxValueWidth: 170
            values: root.musicFrontendOptions.values
            labels: root.musicFrontendOptions.labels
            current: root.preferences.musicExternalFrontend || ""
            onChanged: value => root.change("music", "externalFrontend", value)
          }
          Input {
            label: "Custom frontend (executable, path, or .desktop ID)"
            limit: 128
            externalFrontend: true
            value: root.preferences.musicExternalFrontend || ""
            onSubmitted: value => root.change("music", "externalFrontend", value)
          }
          Note { visible: root.musicFrontendError !== ""; text: root.musicFrontendError; color: Commons.Color.urgent }
          Note { text: "External frontend launches directly without a shell. When left blank, Media card activation falls back to the Music panel." }

          Label { text: "Library"; font.bold: true }
          Choice {
            label: "Default album layout"
            values: ["list", "grid"]
            labels: ["List", "Grid"]
            current: root.preferences.musicAlbumView || "list"
            onChanged: value => root.change("music", "albumView", value)
          }
          Toggle {
            label: "Remember browsing position"
            checked: root.preferences.musicRememberPosition !== false
            onChanged: value => root.change("music", "rememberPosition", value)
          }
          Row {
            width: parent.width; spacing: 8
            Press {
              label: root.musicLibraryUpdating ? "Updating…" : "Update MPD library"
              enabled: root.musicConnected && root.musicUpdateSupported && !root.musicLibraryUpdating
              onClicked: root.musicUpdateLibraryRequested()
            }
            Label {
              width: Math.max(0, parent.width - 150)
              anchors.verticalCenter: parent.verticalCenter
              text: root.musicConnected ? root.musicLibraryUpdateStatus : "Disconnected"
            }
          }

          Label { text: "Audio"; font.bold: true }
          Column {
            width: parent.width; spacing: 4
            visible: root.musicConnected && root.musicVolumeSupported
            Row {
              width: parent.width; spacing: 6
              Label { width: parent.width - 44; text: "MPD playback volume" }
              Label { width: 38; horizontalAlignment: Text.AlignRight; text: Math.round(musicVolumeSlider.value) + "%" }
            }
            Slider {
              id: musicVolumeSlider
              width: parent.width
              from: 0; to: 100; stepSize: 1
              value: root.musicVolume >= 0 ? root.musicVolume : 0
              Accessible.name: "MPD playback volume"
              onMoved: root.musicVolumeRequested(Math.round(value))
            }
          }
          Note {
            visible: root.musicConnected && !root.musicVolumeSupported
            text: "MPD mixer is disabled or managed by hardware; playback volume is controlled externally."
          }
          Label { text: "MPD audio outputs"; font.pixelSize: 11; color: Qt.alpha(root.ink, 0.75) }
          Note {
            visible: !root.musicConnected
            text: "Connect to a local MPD instance to view and toggle configured MPD audio outputs."
          }
          Note {
            visible: root.musicConnected && root.musicOutputs.length === 0
            text: root.musicOutputsSupported ? "No MPD audio outputs reported." : "MPD output listing is unavailable."
          }
          Repeater {
            model: root.musicConnected ? root.musicOutputs : []
            Toggle {
              required property var modelData
              label: modelData.name + (modelData.plugin ? " · " + modelData.plugin : "")
              checked: modelData.enabled === true
              onChanged: value => root.musicOutputToggleRequested(modelData.id, value)
            }
          }
          Note { text: "These controls manage MPD's own mixer and configured outputs. System desktop audio is managed separately in Corner's Audio panel." }
        }
        Column {
          width: parent.width; spacing: 8; visible: root.category === "Weather"
          Toggle { label: "Weather updates"; checked: root.preferences.weatherEnabled; onChanged: value => root.change("weather", "enabled", value) }
          Note { text: "When disabled, cached weather remains available; no weather requests are made." }
          Input { label: "Location (blank uses automatic location)"; limit: 160; value: root.preferences.weatherLocation; onSubmitted: value => root.change("weather", "location", value) }
          Choice { label: "Units"; values: ["system", "metric", "imperial"]; labels: ["System", "Metric", "Imperial"]; current: root.preferences.weatherUnits; onChanged: value => root.change("weather", "units", value) }
          Choice { label: "Refresh interval"; values: [5,10,15,30,60,120]; labels: ["5 min","10 min","15 min","30 min","60 min","120 min"]; current: root.preferences.weatherRefreshMinutes; onChanged: value => root.change("weather", "refreshMinutes", value) }
          Input { label: "Custom interval (5–1440 minutes)"; numeric: true; minimum: 5; maximum: 1440; value: String(root.preferences.weatherRefreshMinutes); onSubmitted: value => root.change("weather", "refreshMinutes", Number(value)) }
          Note { text: root.preferences.weatherLocation ? "Manual location" : "Automatic location detection" }
        }
        Column {
          width: parent.width; spacing: 8; visible: root.category === "Calendar"
          Toggle { label: "Calendar synchronization"; checked: root.preferences.calendarEnabled; onChanged: value => root.change("calendar", "enabled", value) }
          Choice { label: "Sync interval"; values: [5,10,15,30,60,120]; labels: ["5 min","10 min","15 min","30 min","60 min","120 min"]; current: root.preferences.calendarSyncMinutes; onChanged: value => root.change("calendar", "syncMinutes", value) }
          Input { label: "Custom interval (5–1440 minutes)"; numeric: true; minimum: 5; maximum: 1440; value: String(root.preferences.calendarSyncMinutes); onSubmitted: value => root.change("calendar", "syncMinutes", Number(value)) }
          Choice { label: "First day"; values: ["locale", "monday", "sunday"]; labels: ["Locale", "Monday", "Sunday"]; current: root.preferences.calendarWeekStart; onChanged: value => root.change("calendar", "weekStart", value) }
          Toggle { label: "Upcoming event on card"; checked: root.preferences.calendarShowUpcoming; onChanged: value => root.change("calendar", "showUpcoming", value) }
          Label { text: "Calendar visibility"; font.bold: true }
          Note { visible: root.calendarSources.length === 0; text: "No synchronized calendar sources available." }
          Repeater { model: root.calendarSources
            Toggle { required property var modelData; label: modelData.name + " · " + String(modelData.provider || "calendar") + " " + String(modelData.id).slice(-4); checked: root.preferences.calendarHidden.indexOf(modelData.id) < 0 && root.preferences.calendarHidden.indexOf(modelData.name) < 0; onChanged: root.toggleCalendar(modelData) }
          }
          Note { text: "Visibility affects the agenda, event markers and card; hidden subscriptions still synchronize." }
        }
        Column {
          width: parent.width; spacing: 8; visible: root.category === "Accounts"
          Label { text: "Accounts"; font.bold: true }
          Note { visible: root.calendarMessage !== ""; text: root.calendarMessage }
          Choice { label: "Add calendar"; values: ["ics", "icloud", "caldav", "local"]; labels: ["iCal feed", "iCloud", "CalDAV", "Local"]; current: root.accountProvider; onChanged: value => { root.accountProvider = value; root.reauthAccount = "" } }
          Note { visible: root.accountProvider === "icloud" || root.accountProvider === "caldav"; text: "iCloud and CalDAV connections are experimental." }
          Note { visible: root.accountProvider === "ics"; text: "Read-only iCalendar subscriptions, including Google Calendar, are supported." }
          Note { visible: root.accountProvider === "ics"; text: "Read-only subscription. In Google Calendar open Settings → your calendar → Integrate calendar, then copy its Secret address in iCal format. Keep the address private; Google controls when the feed updates." }
          Note { visible: !!root.reauthAccount; text: "Enter updated credentials for the selected CalDAV account." }
          Input { id: accountName; visible: root.accountProvider === "ics" || root.accountProvider === "local"; label: "Calendar name"; value: ""; limit: 100 }
          Input { id: accountUrl; visible: root.accountProvider === "ics" || (root.accountProvider === "caldav" && !root.reauthAccount); label: root.accountProvider === "ics" ? "Private subscription URL" : "CalDAV server URL"; value: ""; limit: 4096; secret: true }
          Choice { visible: root.accountProvider === "ics"; label: "Web destination"; values: ["google", "browser", "none"]; labels: ["Google", "Custom URL", "None"]; current: root.subscriptionDestination; onChanged: value => root.subscriptionDestination = value }
          Input { id: addManagementUrl; visible: root.accountProvider === "ics" && root.subscriptionDestination === "browser"; label: "Calendar web app URL (HTTPS)"; value: ""; limit: 4096; secret: true }
          Input { id: accountUser; visible: root.accountProvider === "icloud" || root.accountProvider === "caldav"; label: "Account username"; value: ""; limit: 256; secret: true }
          Input { id: accountPassword; visible: root.accountProvider === "icloud" || root.accountProvider === "caldav"; label: "App-specific password"; value: ""; limit: 1024; secret: true }
          Press {
            label: root.accountOperationBusy ? "Working…" : root.reauthAccount ? "Reauthenticate" : "Add calendar"
            enabled: !root.accountOperationBusy
            onClicked: {
              let data = {name: accountName.text, url: accountUrl.text, username: accountUser.text, password: accountPassword.text, provider: root.accountProvider, accountId: root.reauthAccount, webDestination: root.subscriptionDestination, managementUrl: addManagementUrl.text}
              let action = root.reauthAccount ? "reauth_caldav" : root.accountProvider === "local" ? "add_local" : root.accountProvider === "ics" ? "add_ics" : "add_caldav"
              root.accountRequest(action, data)
            }
          }
          Press { visible: !!root.reauthAccount; label: "Cancel reauthentication"; onClicked: root.reauthAccount = "" }
          Note { visible: root.calendarAccounts.length === 0; text: "No connected calendar accounts." }
          Repeater { model: root.calendarAccounts
            Column {
              id: accountRow
              required property var modelData
              width: parent.width; spacing: 4
              Label { width: parent.width; text: modelData.name + " · " + modelData.provider + (modelData.provider === "ics" ? " · read-only" : "") + " · " + root.connectionLabel(modelData.id) }
              Row { spacing: 5
                Press { label: root.pendingRemoval === modelData.accountId ? "Confirm removal" : "Remove account"; enabled: !root.accountOperationBusy; onClicked: { if (root.pendingRemoval === modelData.accountId) { root.accountRequest("remove", {accountId: modelData.accountId}); root.pendingRemoval = "" } else root.pendingRemoval = modelData.accountId } }
                Rectangle { width: 12; height: 12; radius: 6; color: modelData.color; anchors.verticalCenter: parent.verticalCenter }
              }
              Input { visible: modelData.provider === "ics"; enabled: !root.accountOperationBusy; label: "Subscription name"; limit: 100; requiredValue: true; value: modelData.name; onSubmitted: value => root.renameCalendar(accountRow.modelData, value) }
              Flow { width: parent.width; spacing: 6
                Repeater { model: ["#4A90E2", "#a6e3a1", "#f5c211", "#e01b24", "#6d4aff", "#f38ba8", "#94e2d5", "#fab387"]
                  Rectangle { id: colorOption; required property string modelData; width: 24; height: 24; radius: 12; color: modelData; border.width: accountRow.modelData.color.toLowerCase() === modelData.toLowerCase() ? 2 : 0; border.color: root.ink; opacity: root.accountOperationBusy ? 0.45 : 1
                    MouseArea { anchors.fill: parent; enabled: !root.accountOperationBusy; onClicked: root.accountRequest("color", {id:accountRow.modelData.id, color:colorOption.modelData}) }
                    activeFocusOnTab: !root.accountOperationBusy; Keys.onPressed: function(event) { if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) { root.accountRequest("color", {id:accountRow.modelData.id, color:colorOption.modelData}); event.accepted = true } }
                    Accessible.role: Accessible.Button; Accessible.name: "Set calendar color " + modelData
                  }
                }
              }
              Choice { enabled: !root.accountOperationBusy; label: "Web destination"; values: ["none", "google", "browser"]; labels: ["None", "Google", "Custom URL"]; current: modelData.webDestination || "none"; onChanged: value => { if (value === "browser") root.destinationTarget = modelData.id; else root.accountRequest("destination", {id:modelData.id, destination:value}) } }
              Input { id: savedManagementUrl; visible: root.destinationTarget === modelData.id; label: "Calendar web app URL (HTTPS)"; value: ""; limit: 4096; secret: true }
              Press { visible: root.destinationTarget === modelData.id; label: "Save web destination"; enabled: !root.accountOperationBusy; onClicked: root.accountRequest("destination", {id:modelData.id, destination:"browser", managementUrl:savedManagementUrl.text}) }
              Press { visible: modelData.webDestination && modelData.webDestination !== "none"; label: "Open calendar web app"; enabled: !root.accountOperationBusy; onClicked: root.accountRequest("open", {id:modelData.id}) }
              Press { visible: modelData.provider === "caldav"; label: "Reauthenticate"; enabled: !root.accountOperationBusy; onClicked: { root.accountProvider = "caldav"; root.reauthAccount = modelData.accountId; settingsScroll.contentY = 0 } }
            }
          }
          Note { text: "Feed retrieval does not confirm that recent changes are present. Removal affects all calendars in an account. Private URLs require the system credential store." }
        }
        Column {
          width: parent.width; spacing: 8; visible: root.category === "Behavior"
          Toggle { label: "Hover expansion"; checked: root.preferences.hoverEnabled; onChanged: value => root.change("", "hoverEnabled", value) }
          Toggle { label: "Surface animations"; checked: root.preferences.animations !== "off"; onChanged: value => root.change("", "animations", value ? "system" : "off") }
          Input { label: "Animation duration (0–500 ms)"; numeric: true; maximum: 500; value: String(root.preferences.animationDuration); onSubmitted: value => root.change("", "animationDuration", Number(value)) }
          Input { label: "Hover-exit delay (0–2000 ms)"; numeric: true; maximum: 2000; value: String(root.preferences.hoverExitDelay); onSubmitted: value => root.change("", "hoverExitDelay", Number(value)) }
          Toggle { label: "Confirm logout / restart / shutdown"; checked: root.preferences.confirmPower; onChanged: value => root.change("", "confirmPower", value) }
          Note { text: "Surface morphs respect the system animation setting." }
        }
        Column {
          width: parent.width; spacing: 8; visible: root.category === "About"
          Label { text: "Corner " + root.version; font.bold: true }
          Note { text: "Native Omarchy replacement bar. Derived from Omarchy Island, Omarchy and Chronica. See LICENSE.island, LICENSE.omarchy and THIRD_PARTY.md in the project repository for licenses and attribution." }
          Press { label: root.resetting ? "Cancel reset" : "Reset settings…"; onClicked: root.resetting = !root.resetting }
          Note { visible: root.resetting; text: "Reset preferences only. Calendar accounts, credentials and cached data are kept." }
          Row { visible: root.resetting; spacing: 8
            Label { anchors.verticalCenter: parent.verticalCenter; text: "Reset supported settings?" }
            Press { label: "Confirm"; onClicked: { root.resetting = false; root.resetRequested() } }
          }
        }
      }
    }
  }
}
