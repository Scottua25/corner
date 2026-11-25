import QtQuick
import Quickshell
import Quickshell.Wayland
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

  SystemClock { id: clock; precision: SystemClock.Minutes }
  Variants {
    model: Quickshell.screens
    delegate: Scope {
      id: scope
      required property var modelData
      property bool pinned: false

      PanelWindow {
        id: pill
        screen: scope.modelData
        visible: !scope.pinned && !root.barHidden
        anchors { bottom: true; right: true }
        exclusionMode: ExclusionMode.Ignore
        implicitWidth: surface.width
        implicitHeight: surface.height
        color: "transparent"
        WlrLayershell.namespace: "corner-bar"
        WlrLayershell.layer: WlrLayer.Top
        Ui.BorderSurface {
          id: surface
          width: mouse.containsMouse ? 280 : 112
          height: 38
          radius: Commons.Style.cornerRadius
          color: Commons.Color.bar.background
          borderSpec: Commons.Border.surfaceSpec("popups", "border", Commons.Color.popups.border, 1)
          Behavior on width { NumberAnimation { duration: Commons.Style.duration(180); easing.type: Easing.OutCubic } }
          Text {
            anchors.centerIn: parent
            text: mouse.containsMouse ? "Controls     ·     " + Qt.formatTime(clock.date, "h:mm AP") : Qt.formatTime(clock.date, "h:mm AP")
            textFormat: Text.PlainText
            color: Commons.Color.bar.text
            font.pixelSize: 14
          }
          MouseArea { id: mouse; anchors.fill: parent; hoverEnabled: true; onClicked: scope.pinned = true }
        }
      }
      PanelWindow {
        id: overlay
        screen: scope.modelData
        visible: scope.pinned
        anchors { top: true; bottom: true; left: true; right: true }
        exclusionMode: ExclusionMode.Ignore
        color: "transparent"
        WlrLayershell.namespace: "corner-dashboard"
        WlrLayershell.layer: WlrLayer.Overlay
        WlrLayershell.keyboardFocus: scope.pinned ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None
        MouseArea { anchors.fill: parent; onClicked: scope.pinned = false }
        Ui.BorderSurface {
          width: 320; height: 220
          anchors.right: parent.right; anchors.bottom: parent.bottom
          color: Commons.Color.popups.background
          radius: Commons.Style.cornerRadius
          borderSpec: Commons.Border.surfaceSpec("popups", "border", Commons.Color.popups.border, 1)
          MouseArea { anchors.fill: parent; onClicked: {} }
          Column {
            anchors.fill: parent; anchors.margins: 20; spacing: 18
            Text { text: Qt.formatTime(clock.date, "h:mm AP"); color: Commons.Color.popups.text; textFormat: Text.PlainText; font.pixelSize: 22 }
            Text { text: Qt.formatDate(clock.date, "dddd, MMMM d"); color: Commons.Color.popups.text; textFormat: Text.PlainText; font.pixelSize: 15 }
            Text { text: "Quick controls"; color: Commons.Color.popups.text; textFormat: Text.PlainText; font.pixelSize: 15 }
            Text { text: "Network    Bluetooth    Sound"; color: Commons.Color.popups.text; textFormat: Text.PlainText; opacity: 0.7; font.pixelSize: 13 }
          }
        }
        Item {
          anchors.fill: parent
          focus: scope.pinned
          Keys.onEscapePressed: scope.pinned = false
          onVisibleChanged: if (scope.pinned) forceActiveFocus()
        }
        onVisibleChanged: if (visible) Qt.callLater(function() { keyFocus.forceActiveFocus() })
        Item { id: keyFocus; focus: true; Keys.onEscapePressed: scope.pinned = false }
      }
    }
  }
}
