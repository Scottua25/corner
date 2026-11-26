import QtQuick
import QtQuick.Controls
import qs.Commons as Commons

Item {
  id: root
  property var preferences: ({})
  property string version: "0.1.0"
  property date previewTime: new Date()
  property string errorText: ""
  property var calendarSources: []
  property string category: "Appearance"
  property bool resetting: false
  readonly property real preferredContentHeight: tabs.implicitHeight + 8 + contents.implicitHeight
  signal change(string group, string key, var value)
  signal resetRequested()
  readonly property color ink: Commons.Color.foreground
  readonly property color accent: Commons.Color.accent
  readonly property var controlIds: ["wifi", "bluetooth", "caffeine", "dnd", "battery", "audio"]
  readonly property var orderedIds: {
    let result = (preferences.controlOrder || []).slice()
    for (let id of controlIds) if (result.indexOf(id) < 0) result.push(id)
    return result
  }
  function controlLabel(id) { return ({wifi:"Wi-Fi", bluetooth:"Bluetooth", caffeine:"Caffeine", dnd:"Do Not Disturb", battery:"Battery", audio:"Audio"})[id] || id }
  function toggleControl(id) { let a = (preferences.hiddenControls || []).slice(), i = a.indexOf(id); if (i < 0) a.push(id); else a.splice(i, 1); change("controls", "hidden", a) }
  function moveControl(id, delta) { let a = orderedIds.slice(), i = a.indexOf(id), j = i + delta; if (j < 0 || j >= a.length) return; a[i] = a[j]; a[j] = id; change("controls", "order", a) }
  function toggleCalendar(name) { let a = (preferences.calendarHidden || []).slice(), i = a.indexOf(name); if (i < 0) a.push(name); else a.splice(i, 1); change("calendar", "hiddenCalendars", a) }

  component Label: Text { textFormat: Text.PlainText; color: root.ink; font.pixelSize: 12; elide: Text.ElideRight }
  component Note: Text { width: parent.width; textFormat: Text.PlainText; color: Qt.alpha(root.ink, 0.6); font.pixelSize: 11; wrapMode: Text.WordWrap }
  component Press: Rectangle {
    id: press
    property string label: ""
    signal clicked()
    implicitWidth: labelText.implicitWidth + 20; implicitHeight: 30; radius: 7
    color: Qt.alpha(root.ink, !enabled ? 0.035 : mouse.pressed ? 0.23 : mouse.containsMouse ? 0.16 : 0.08); opacity: enabled ? 1 : 0.45
    Label { id: labelText; anchors.centerIn: parent; text: press.label }
    MouseArea { id: mouse; anchors.fill: parent; hoverEnabled: true; onClicked: press.clicked() }
    Accessible.role: Accessible.Button; Accessible.name: label
  }
  component Toggle: Row {
    id: toggle
    property string label: ""; property bool checked: false
    signal changed(bool value)
    width: parent.width; height: 34; spacing: 6
    Label { width: parent.width - 64; anchors.verticalCenter: parent.verticalCenter; text: toggle.label }
    Press { width: 58; label: toggle.checked ? "On" : "Off"; onClicked: toggle.changed(!toggle.checked) }
  }
  component Choice: Row {
    id: choice
    property string label: ""; property var values: []; property var labels: []; property var current
    signal changed(var value)
    width: parent.width; height: 34; spacing: 6
    Label { width: Math.max(80, parent.width - 192); anchors.verticalCenter: parent.verticalCenter; text: choice.label }
    Press { width: 28; label: "‹"; onClicked: { let i = choice.values.indexOf(choice.current); choice.changed(choice.values[(i < 0 ? 0 : i + choice.values.length - 1) % choice.values.length]) } }
    Label { width: 90; height: 30; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter; text: { let i = choice.values.indexOf(choice.current); return i >= 0 ? choice.labels[i] : "Custom" } }
    Press { width: 28; label: "›"; onClicked: { let i = choice.values.indexOf(choice.current); choice.changed(choice.values[(i + 1) % choice.values.length]) } }
  }
  component Input: Column {
    id: input
    property string label: ""; property string value: ""; property int limit: 120; property bool numeric: false
    signal submitted(string value)
    width: parent.width; spacing: 4
    Label { width: parent.width; text: input.label }
    Rectangle {
      width: parent.width; height: 32; radius: 6; color: Qt.alpha(root.ink, 0.08); border.width: field.activeFocus ? 1 : 0; border.color: root.accent
      TextInput { id: field; anchors.fill: parent; anchors.margins: 7; color: root.ink; font.pixelSize: 12; text: input.value; selectByMouse: true; maximumLength: input.limit; inputMethodHints: input.numeric ? Qt.ImhDigitsOnly : Qt.ImhNone; clip: true; onEditingFinished: if (text !== input.value) input.submitted(text) }
    }
  }

  Column {
    anchors.fill: parent; spacing: 8
    Flow {
      id: tabs; width: parent.width; spacing: 5
      Repeater { model: ["Appearance", "Workspaces", "Controls", "Weather", "Calendar", "Behavior", "About"]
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
        Column {
          width: parent.width; spacing: 8; visible: root.category === "Appearance"
          Label { text: "Screen position"; font.bold: true }
          Grid { columns: 3; spacing: 6
            Repeater { model: ["Top left", "Top center", "Top right", "Bottom left", "Bottom center", "Bottom right"]
              Rectangle {
                required property int index; required property string modelData
                width: 100; height: 54; radius: 7; color: index === 5 ? Qt.alpha(root.accent, 0.3) : Qt.alpha(root.ink, 0.06); opacity: index === 5 ? 1 : 0.45
                Rectangle { x: 35; y: 5; width: 30; height: 19; radius: 2; color: "transparent"; border.width: 1; border.color: root.ink
                  Rectangle { width: 5; height: 5; radius: 1; color: root.accent; x: index % 3 === 0 ? 1 : index % 3 === 1 ? (parent.width - width) / 2 : parent.width - width - 1; y: index < 3 ? 1 : parent.height - height - 1 }
                }
                Label { anchors.horizontalCenter: parent.horizontalCenter; anchors.bottom: parent.bottom; anchors.bottomMargin: 6; text: modelData; font.pixelSize: 10 }
                Accessible.role: Accessible.Button; Accessible.name: modelData + (index === 5 ? ", selected" : ", unavailable")
              }
            }
          }
          Note { text: "Bottom right is available. Other positions are not implemented yet." }
          Choice { label: "Clock"; values: ["h:mm AP", "HH:mm"]; labels: ["12-hour", "24-hour"]; current: root.preferences.clockFormat; onChanged: value => root.change("", "clockFormat", value) }
          Choice { label: "Date preset"; values: ["ddd, MMM d", "dddd, MMMM d", "yyyy-MM-dd", "M/d/yyyy"]; labels: ["Short", "Long", "ISO", "Numeric"]; current: root.preferences.dateFormat; onChanged: value => root.change("", "dateFormat", value) }
          Input { label: "Custom Qt date format"; value: root.preferences.dateFormat; onSubmitted: value => { if (value.trim()) root.change("", "dateFormat", value) } }
          Note { text: "Preview: " + Qt.formatTime(root.previewTime, root.preferences.clockFormat) + "  ·  " + Qt.formatDate(root.previewTime, root.preferences.dateFormat) }
        }
        Column {
          width: parent.width; spacing: 8; visible: root.category === "Workspaces"
          Choice { label: "Orientation"; values: ["horizontal", "vertical"]; labels: ["Horizontal", "Vertical"]; current: root.preferences.workspaceOrientation; onChanged: value => root.change("workspace", "orientation", value) }
          Choice { label: "Display"; values: ["fixed", "dynamic"]; labels: ["Fixed", "Dynamic"]; current: root.preferences.workspaceMode; onChanged: value => root.change("workspace", "mode", value) }
          Choice { label: "Workspace count"; values: [1,2,3,4,5,6,7,8,9,10]; labels: ["1","2","3","4","5","6","7","8","9","10"]; current: root.preferences.workspaceCount; onChanged: value => root.change("workspace", "count", value) }
          Note { text: "Fixed count applies in fixed mode. Dynamic mode displays up to ten existing workspaces, including the active workspace." }
        }
        Column {
          width: parent.width; spacing: 6; visible: root.category === "Controls"
          Note { text: "Toggle controls or move them with the arrows." }
          Repeater { model: root.orderedIds
            Row { required property string modelData; width: parent.width; spacing: 6
              Label { width: Math.max(80, parent.width - 136); anchors.verticalCenter: parent.verticalCenter; text: root.controlLabel(modelData) }
              Press { width: 58; label: root.preferences.hiddenControls.indexOf(modelData) < 0 ? "On" : "Off"; onClicked: root.toggleControl(modelData) }
              Press { width: 28; label: "↑"; onClicked: root.moveControl(modelData, -1) }
              Press { width: 28; label: "↓"; onClicked: root.moveControl(modelData, 1) }
            }
          }
          Toggle { label: "Weather card"; checked: root.preferences.showWeather; onChanged: value => root.change("controls", "showWeather", value) }
          Toggle { label: "Calendar card"; checked: root.preferences.showCalendar; onChanged: value => root.change("controls", "showCalendar", value) }
          Toggle { label: "Active state indicators"; checked: root.preferences.persistentIndicators; onChanged: value => root.change("indicators", "persistent", value) }
          Toggle { label: "Battery indicators"; checked: root.preferences.contextualIndicators; onChanged: value => root.change("indicators", "contextual", value) }
        }
        Column {
          width: parent.width; spacing: 8; visible: root.category === "Weather"
          Input { label: "Location (blank uses automatic location)"; limit: 160; value: root.preferences.weatherLocation; onSubmitted: value => root.change("weather", "location", value) }
          Choice { label: "Units"; values: ["system", "metric", "imperial"]; labels: ["System", "Metric", "Imperial"]; current: root.preferences.weatherUnits; onChanged: value => root.change("weather", "units", value) }
          Choice { label: "Refresh interval"; values: [5,10,15,30,60,120]; labels: ["5 min","10 min","15 min","30 min","60 min","120 min"]; current: root.preferences.weatherRefreshMinutes; onChanged: value => root.change("weather", "refreshMinutes", value) }
          Input { label: "Custom interval (5–1440 minutes)"; numeric: true; value: String(root.preferences.weatherRefreshMinutes); onSubmitted: value => { let n = Number(value); if (Number.isInteger(n) && n >= 5 && n <= 1440) root.change("weather", "refreshMinutes", n) } }
          Note { text: "Provider: Island's wttr.in and Open-Meteo integration. Provider selection is not implemented." }
        }
        Column {
          width: parent.width; spacing: 8; visible: root.category === "Calendar"
          Toggle { label: "Calendar synchronization"; checked: root.preferences.calendarEnabled; onChanged: value => root.change("calendar", "enabled", value) }
          Choice { label: "Sync interval"; values: [5,10,15,30,60,120]; labels: ["5 min","10 min","15 min","30 min","60 min","120 min"]; current: root.preferences.calendarSyncMinutes; onChanged: value => root.change("calendar", "syncMinutes", value) }
          Input { label: "Custom interval (5–1440 minutes)"; numeric: true; value: String(root.preferences.calendarSyncMinutes); onSubmitted: value => { let n = Number(value); if (Number.isInteger(n) && n >= 5 && n <= 1440) root.change("calendar", "syncMinutes", n) } }
          Choice { label: "First day"; values: ["locale", "monday", "sunday"]; labels: ["Locale", "Monday", "Sunday"]; current: root.preferences.calendarWeekStart; onChanged: value => root.change("calendar", "weekStart", value) }
          Toggle { label: "Upcoming event on card"; checked: root.preferences.calendarShowUpcoming; onChanged: value => root.change("calendar", "showUpcoming", value) }
          Label { text: "Calendar visibility"; font.bold: true }
          Note { visible: root.calendarSources.length === 0; text: "No synchronized calendar sources available." }
          Repeater { model: root.calendarSources
            Toggle { required property var modelData; label: modelData.name; checked: root.preferences.calendarHidden.indexOf(modelData.name) < 0; onChanged: root.toggleCalendar(modelData.name) }
          }
          Note { text: "Visibility affects the agenda, event markers and card. Calendars with the same name share visibility. Account connection and default destination are not available yet; remote accounts require a security review." }
        }
        Column {
          width: parent.width; spacing: 8; visible: root.category === "Behavior"
          Toggle { label: "Hover expansion"; checked: root.preferences.hoverEnabled; onChanged: value => root.change("", "hoverEnabled", value) }
          Toggle { label: "Surface animations"; checked: root.preferences.animations !== "off"; onChanged: value => root.change("", "animations", value ? "system" : "off") }
          Input { label: "Animation duration (0–500 ms)"; numeric: true; value: String(root.preferences.animationDuration); onSubmitted: value => { let n = Number(value); if (Number.isInteger(n) && n >= 0 && n <= 500) root.change("", "animationDuration", n) } }
          Input { label: "Hover-exit delay (0–2000 ms)"; numeric: true; value: String(root.preferences.hoverExitDelay); onSubmitted: value => { let n = Number(value); if (Number.isInteger(n) && n >= 0 && n <= 2000) root.change("", "hoverExitDelay", n) } }
          Toggle { label: "Confirm logout / restart / shutdown"; checked: root.preferences.confirmPower; onChanged: value => root.change("", "confirmPower", value) }
          Note { text: "Surface morphs respect the system animation setting. Small control animations and panel dismissal are not configurable yet." }
        }
        Column {
          width: parent.width; spacing: 8; visible: root.category === "About"
          Label { text: "Corner " + root.version; font.bold: true }
          Note { text: "Native Omarchy replacement bar. Derived from Omarchy Island, Omarchy and Chronica. See LICENSE.island, LICENSE.omarchy and THIRD_PARTY.md in the project repository for licenses and attribution." }
          Press { label: root.resetting ? "Cancel reset" : "Reset settings…"; onClicked: root.resetting = !root.resetting }
          Row { visible: root.resetting; spacing: 8
            Label { anchors.verticalCenter: parent.verticalCenter; text: "Reset supported settings?" }
            Press { label: "Confirm"; onClicked: { root.resetting = false; root.resetRequested() } }
          }
        }
      }
    }
  }
}
