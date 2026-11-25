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

Item {
  id: root
  property var barConfig: ({})
  property var shell: null
  property var manifest: null
  property var barWidgetRegistry: null
  property var pluginRegistry: null
  property bool barHidden: false
  readonly property string position: "bottom"
  readonly property bool vertical: false
  readonly property int barSize: 0
  readonly property var idle: shell ? shell.firstPartyServiceFor("omarchy.idle") : null
  readonly property var notifications: shell ? shell.firstPartyServiceFor("omarchy.notifications") : null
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
  function readBrightness() { if (!brightnessRead.running) brightnessRead.running = true }
  function setBrightness(v) { brightness = v; pendingBrightness = Math.round(v * 100); if (!brightnessSet.running) flushBrightness() }
  property int pendingBrightness: -1
  function flushBrightness() { if (pendingBrightness < 0) return; brightnessSet.command = ["omarchy-brightness-display", "--no-osd", pendingBrightness + "%"]; pendingBrightness = -1; brightnessSet.running = true }
  Process { id: brightnessRead; command: ["brightnessctl", "-m"]; stdout: StdioCollector { onStreamFinished: { let m = text.match(/,(\d+)%/); if (m) root.brightness = Number(m[1])/100 } } }
  Process { id: brightnessSet; onExited: root.flushBrightness() }
  Process {
    id: borderProbe; running: true
    command: ["bash", "-c", "{ hyprctl -j getoption general:border_size; hyprctl -j getoption general:col.active_border; } | jq -s ."]
    stdout: StdioCollector { onStreamFinished: { try { let a = JSON.parse(text); root.borderWidth = Math.max(0, a[0].int); let parts = String(a[1].gradient || "").trim().split(/\s+/), colors = []; for (let p of parts) { if (/^[0-9a-fA-F]{8}$/.test(p)) colors.push("#"+p); else if (/^-?\d+(\.\d+)?deg$/.test(p)) root.borderAngle = parseFloat(p) } if (colors.length) root.borderColors = colors } catch(e) { console.warn("corner: border settings unavailable", e) } } }
  }
  Connections { target: Hyprland; function onRawEvent(event) { if (event.name === "configreloaded" && !borderProbe.running) borderProbe.running = true } }
  property var scopes: []
  IpcHandler {
    target: "corner.bar"
    function open(): void { if (root.scopes.length) { root.scopes[0].pinned = true; root.readBrightness() } }
    function close(): void { for (let s of root.scopes) { s.pinned = false; s.resetMenu() } }
    function status(): string { return JSON.stringify({ screens: root.scopes.length, open: root.scopes.length ? root.scopes[0].pinned : false, wifi: Networking.wifiEnabled, idleAvailable: !!root.idle, notificationsAvailable: !!root.notifications, sinkAvailable: !!root.sink, batteryAvailable: !!root.battery }) }
  }
  SystemClock { id: clock; precision: SystemClock.Minutes }
  PwObjectTracker { objects: [root.sink] }
  Variants {
    model: Quickshell.screens
    delegate: Scope {
      id: scope
      required property var modelData
      property bool pinned: false
      property bool hover: false
      Component.onCompleted: root.scopes = root.scopes.concat([scope])
      Component.onDestruction: root.scopes = root.scopes.filter(s => s !== scope)
      property var trayItem: null
      property var trayMenu: null
      property var submenuStack: []
      function resetMenu() { let old = submenuStack; submenuStack = []; for (let i = old.length - 1; i >= 0; --i) old[i].destroy(); trayMenu = null }
      function enterMenu(entry) { let opener = submenuComponent.createObject(scope, {menu: entry}); if (opener) submenuStack = submenuStack.concat([opener]) }
      function backMenu() { if (!submenuStack.length) { resetMenu(); return } let stack = submenuStack.slice(); let opener = stack.pop(); submenuStack = stack; opener.destroy() }
      Component { id: submenuComponent; QsMenuOpener {} }
      QsMenuOpener { id: menuOpener; menu: scope.trayMenu }
      PanelWindow {
        id: pill
        screen: scope.modelData
        visible: !scope.pinned && !root.barHidden
        anchors { bottom: true; right: true }
        exclusionMode: ExclusionMode.Ignore
        implicitWidth: surface.width; implicitHeight: surface.height
        color: "transparent"
        WlrLayershell.namespace: "corner-bar"
        WlrLayershell.layer: WlrLayer.Top
        Rectangle {
          id: surface
          width: scope.hover ? 288 : 112; height: 38
          topLeftRadius: Math.min(Commons.Style.cornerRadius, height / 2)
          topRightRadius: 0; bottomLeftRadius: 0; bottomRightRadius: 0
          color: root.bg; clip: true
          Behavior on width { NumberAnimation { duration: Commons.Style.duration(220); easing.type: Easing.OutCubic } }
          IslandBorder { position: "bottom-right"; borderWidth: root.borderWidth; rounding: Commons.Style.cornerRadius; colors: root.borderColors; angle: root.borderAngle }
          HoverHandler { id: hover; onHoveredChanged: scope.hover = hovered }
          Row {
            anchors.left: parent.left; anchors.leftMargin: 10; anchors.verticalCenter: parent.verticalCenter
            visible: surface.width > 260; spacing: 5
            MiniButton { label: "󰀻"; tip: "Tray"; onClicked: { scope.pinned = true; scope.trayItem = null; root.readBrightness() } }
            MiniButton { label: "󰕾"; tip: "Volume"; onClicked: { scope.pinned = true; root.readBrightness() } }
            MiniButton { label: Networking.wifiEnabled ? "󰖩" : "󰖪"; tip: "Wi-Fi"; active: Networking.wifiEnabled; enabled: Networking.backend === NetworkBackendType.NetworkManager; onClicked: Networking.wifiEnabled = !Networking.wifiEnabled }
            MiniButton { label: "󰂯"; tip: "Bluetooth"; active: root.adapter && root.adapter.enabled; enabled: !!root.adapter; onClicked: Quickshell.execDetached(["omarchy-bluetooth-power", root.adapter && root.adapter.enabled ? "off" : "on"]) }
            MiniButton { label: "󰁹"; tip: "Battery"; onClicked: { scope.pinned = true; root.readBrightness() } }
          }
          Text { anchors.right: parent.right; anchors.rightMargin: 14; anchors.verticalCenter: parent.verticalCenter; text: Qt.formatTime(clock.date, "h:mm AP"); textFormat: Text.PlainText; color: root.ink; font.pixelSize: 14; font.family: Commons.Style.font.family }
          MouseArea { anchors.right: parent.right; anchors.top: parent.top; anchors.bottom: parent.bottom; width: 108; onClicked: { scope.pinned = true; root.readBrightness() } }
        }
      }
      PanelWindow {
        id: overlay
        screen: scope.modelData; visible: scope.pinned
        anchors { top: true; bottom: true; left: true; right: true }
        exclusionMode: ExclusionMode.Ignore; color: "transparent"
        WlrLayershell.namespace: "corner-dashboard"; WlrLayershell.layer: WlrLayer.Overlay
        WlrLayershell.keyboardFocus: scope.pinned ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None
        onVisibleChanged: if (visible) Qt.callLater(function() { keyFocus.forceActiveFocus() })
        MouseArea { anchors.fill: parent; onClicked: { scope.pinned = false; scope.resetMenu() } }
        Rectangle {
          id: card
          anchors.right: parent.right; anchors.bottom: parent.bottom
          width: 340; height: scope.trayMenu ? 380 : 260
          topLeftRadius: Math.min(Commons.Style.cornerRadius, height / 2)
          topRightRadius: 0; bottomLeftRadius: 0; bottomRightRadius: 0
          color: root.bg; clip: true
          Behavior on height { NumberAnimation { duration: Commons.Style.duration(220); easing.type: Easing.OutCubic } }
          IslandBorder { position: "bottom-right"; borderWidth: root.borderWidth; rounding: Commons.Style.cornerRadius; colors: root.borderColors; angle: root.borderAngle }
          MouseArea { anchors.fill: parent }
          Column {
            anchors.fill: parent; anchors.margins: 12; spacing: 7
            Row {
              spacing: 4
              Repeater {
                model: 5
                MiniButton {
                  required property int index
                  label: String(index + 1)
                  active: Hyprland.focusedMonitor && Hyprland.focusedMonitor.activeWorkspace && Hyprland.focusedMonitor.activeWorkspace.id === index + 1
                  onClicked: { Hyprland.dispatch("hl.dsp.focus({ workspace = \"" + (index + 1) + "\" })"); scope.pinned = false }
                }
              }
              MiniButton { label: "󰀻"; tip: "Omarchy menu"; onClicked: { scope.pinned = false; root.menu() } }
            }
            Row {
              spacing: 5
              MiniButton { label: "󰖩"; tip: "Wi-Fi"; active: Networking.wifiEnabled; onClicked: Networking.wifiEnabled = !Networking.wifiEnabled }
              MiniButton { label: "󰂯"; tip: "Bluetooth"; active: root.adapter && root.adapter.enabled; enabled: !!root.adapter; onClicked: Quickshell.execDetached(["omarchy-bluetooth-power", active ? "off" : "on"]) }
              MiniButton { label: ""; tip: "Stay awake"; enabled: !!root.idle; active: root.idle && root.idle.stayAwake; onClicked: if (root.idle) root.idle.setIdleEnabled(active) }
              MiniButton { label: "󰂛"; tip: "Do not disturb"; enabled: !!root.notifications; active: root.notifications && root.notifications.doNotDisturb; onClicked: if (root.notifications) root.notifications.setDoNotDisturb(!active) }
              Text { anchors.verticalCenter: parent.verticalCenter; color: root.ink; textFormat: Text.PlainText; font.pixelSize: 12; text: root.battery && root.battery.ready ? (UPower.onBattery ? "󰁹 " : "󰂄 ") + Math.round(root.battery.percentage * 100) + "%" : "" }
            }
            Row { spacing: 6; Text { text: "󰕾"; color: root.ink; font.pixelSize: 16; anchors.verticalCenter: parent.verticalCenter } CompactSlider { width: 250; from: 0; to: 1; value: root.sink && root.sink.audio ? root.sink.audio.volume : 0; onMoved: if (root.sink && root.sink.audio) { root.sink.audio.muted = false; root.sink.audio.volume = value } } }
            Row { spacing: 6; Text { text: "󰃠"; color: root.ink; font.pixelSize: 16; anchors.verticalCenter: parent.verticalCenter } CompactSlider { width: 250; from: 0.01; to: 1; value: root.brightness; onMoved: root.setBrightness(value) } }
            Row { spacing: 6; Repeater { model: SystemTray.items; delegate: Item { required property var modelData; width: 24; height: 24; IconImage { anchors.centerIn: parent; width: 18; height: 18; source: modelData.icon } MouseArea { anchors.fill: parent; acceptedButtons: Qt.LeftButton | Qt.RightButton; onClicked: function(mouse) { if (modelData.menu && (mouse.button === Qt.RightButton || modelData.onlyMenu)) { scope.resetMenu(); scope.trayItem = modelData; scope.trayMenu = modelData.menu } else modelData.activate() } } } } }
            Text { text: clock.date.toLocaleDateString(Qt.locale(Commons.I18n.formatLocale), "dddd, MMMM d"); textFormat: Text.PlainText; color: root.ink; font.pixelSize: 12 }
            ListView {
              visible: !!scope.trayMenu; width: parent.width; height: 110; clip: true; model: scope.submenuStack.length ? scope.submenuStack[scope.submenuStack.length - 1].children : menuOpener.children
              delegate: Text { required property var modelData; width: ListView.view.width; height: 22; text: String(modelData.text || ""); textFormat: Text.PlainText; color: root.ink; font.pixelSize: 12; elide: Text.ElideRight; MouseArea { anchors.fill: parent; enabled: modelData.enabled && !modelData.isSeparator; onClicked: { if (modelData.hasChildren) scope.enterMenu(modelData); else { modelData.triggered(); scope.resetMenu(); scope.pinned = false } } } }
            }
          }
          Text { anchors.right: parent.right; anchors.rightMargin: 14; anchors.bottom: parent.bottom; anchors.bottomMargin: 10; text: Qt.formatTime(clock.date, "h:mm AP"); textFormat: Text.PlainText; color: root.ink; font.pixelSize: 14; font.family: Commons.Style.font.family }
        }
        Item { id: keyFocus; focus: true; Keys.onEscapePressed: { if (scope.trayMenu) scope.backMenu(); else scope.pinned = false } }
      }
    }
  }
  component MiniButton: Rectangle {
    id: btn
    property string label: ""
    property string tip: ""
    property bool active: false
    signal clicked()
    width: 28; height: 28; radius: 4
    color: !enabled ? Qt.alpha(root.ink, 0.04) : m.pressed ? Qt.alpha(Commons.Color.accent, 0.55) : active ? Qt.alpha(Commons.Color.accent, m.containsMouse ? 0.45 : 0.3) : (m.containsMouse ? Qt.alpha(root.ink, 0.16) : Qt.alpha(root.ink, 0.06))
    opacity: enabled ? 1 : 0.4
    border.width: active ? 1 : 0
    border.color: Commons.Color.accent
    Text { anchors.centerIn: parent; text: btn.label; textFormat: Text.PlainText; color: root.ink; font.pixelSize: 15; font.family: Commons.Style.font.family }
    MouseArea { id: m; anchors.fill: parent; hoverEnabled: true; onClicked: btn.clicked() }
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
