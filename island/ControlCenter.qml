// Control Center-style dashboard: Connections block, Music block,
// real brightness and volume sliders, two rows of shortcuts.
// State comes from the island (shell.qml); actions go back as signals.
import QtQuick
import qs.Commons as Commons
import "I18n.js" as I18n
import Quickshell
import Quickshell.Io

Column {
  id: cc
  // state
  property var player: null
  property bool wifiOn: false
  property string wifiName: ""
  property bool btOn: false
  property string btDevice: ""
  property bool stayAwake: false
  property bool dnd: false
  property bool recording: false
  property string recElapsed: ""
  property real volume: 0
  property bool muted: false
  property bool active: false
  // style
  property color accent: "white"
  property color textColor: "white"
  property color subColor: "gray"
  property color red: "red"
  property string textFont: "sans"
  property string displayFont: "sans"
  property string glyphFont: "monospace"
  // where the cover art sits (the island draws it while it travels)
  readonly property real artX: 0
  readonly property real artY: 0
  readonly property real artSize: 58

  property var plugins: []          // ids in ~/.config/omarchy/plugins
  signal toggleWifi()
  signal toggleBt()
  signal toggleCaffeine()
  signal toggleDnd()
  signal openPanel(string id)
  signal run(var argv)
  signal action(string act)
  signal setVolume(real v)

  spacing: 14

  // ── Brightness (read when the dashboard opens) ────────────────────────────
  property real brightness: 1
  signal setBrightness(real value)
  // ── Top blocks ────────────────────────────────────────────────────────────
  Row {
    id: tiles
    width: parent.width
    spacing: 12

    // Connections
    Rectangle {
      id: connTile
      // Without music, connections take the full width, in a 2×2 grid.
      width: parent.width
      height: 2 * 44 + 2 + 24
      radius: 26
      color: Qt.alpha(cc.textColor, 0.07)
      Grid {
        id: connGrid
        anchors.fill: parent
        anchors.margins: 12
        columns: 2
        columnSpacing: 10
        rowSpacing: 2
        Repeater {
          model: [
            { glyph: cc.wifiOn ? "󰤨" : "󰤮", title: "Wi-Fi", sub: cc.wifiOn ? (cc.wifiName || I18n.t("on")) : I18n.t("off"), on: cc.wifiOn, act: "wifi", panel: "" },
            { glyph: cc.btOn ? "󰂯" : "󰂲", title: "Bluetooth", sub: cc.btOn ? (cc.btDevice || I18n.t("on")) : I18n.t("off"), on: cc.btOn, act: "bt", panel: "" },
            { glyph: "󰅶", title: I18n.t("caffeine"), sub: cc.stayAwake ? I18n.t("caffeineOn") : I18n.t("off"), on: cc.stayAwake, act: "caffeine", panel: "" },
            { glyph: "󰂛", title: I18n.t("dnd"), sub: cc.dnd ? I18n.t("active") : I18n.t("off"), on: cc.dnd, act: "dnd", panel: "" }
          ]
          Item {
            required property var modelData
            width: (connGrid.width - (connGrid.columns - 1) * connGrid.columnSpacing) / connGrid.columns
            height: 44
            Rectangle {
              id: dot
              anchors.left: parent.left
              anchors.verticalCenter: parent.verticalCenter
              width: 36; height: 36; radius: 18
              color: modelData.on ? cc.accent : Qt.alpha(cc.textColor, dotHover.hovered ? 0.2 : 0.12)
              Behavior on color { ColorAnimation { duration: Commons.Style.duration(140) } }
              scale: dotTap.pressed ? 0.9 : 1
              Behavior on scale { NumberAnimation { duration: Commons.Style.duration(90) } }
              Text {
                anchors.centerIn: parent
                text: modelData.glyph
                color: modelData.on ? "white" : cc.textColor
                font.family: cc.glyphFont
                font.pixelSize: 15
              }
              HoverHandler { id: dotHover; cursorShape: Qt.PointingHandCursor }
              TapHandler {
                id: dotTap
                gesturePolicy: TapHandler.ReleaseWithinBounds
                onTapped: {
                  if (modelData.act === "wifi") cc.toggleWifi()
                  else if (modelData.act === "bt") cc.toggleBt()
                  else if (modelData.act === "caffeine") cc.toggleCaffeine()
                  else cc.toggleDnd()
                }
              }
            }
            Column {
              anchors.left: dot.right
              anchors.leftMargin: 10
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              Text {
                width: parent.width
                text: modelData.title
                elide: Text.ElideRight
                color: cc.textColor
                font.family: cc.textFont
                font.pixelSize: 13
                font.weight: Font.DemiBold
              }
              Text {
                width: parent.width
                text: modelData.sub
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: cc.subColor
                font.family: cc.textFont
                font.pixelSize: 11
              }
            }
            // Click on the name: opens the full panel
            HoverHandler { enabled: modelData.panel !== ""; cursorShape: Qt.PointingHandCursor }
            TapHandler {
              enabled: modelData.panel !== ""
              gesturePolicy: TapHandler.ReleaseWithinBounds
              onTapped: cc.openPanel(modelData.panel)
            }
          }
        }
      }
    }

  }

  // ── Brightness and volume sliders ─────────────────────────────────────────
  component BigSlider: Rectangle {
    id: sl
    property real value: 0
    property string glyph: ""
    signal moved(real v)
    signal iconClicked()
    width: parent ? parent.width : 300
    height: 44
    radius: 22
    color: Qt.alpha(cc.textColor, 0.09)
    clip: true
    Rectangle {
      width: Math.max(sl.height, sl.width * Math.max(0, Math.min(1, sl.value)))
      height: parent.height
      radius: parent.radius
      color: Qt.alpha(cc.textColor, drag.active || area.containsMouse ? 0.92 : 0.85)
      Behavior on width { enabled: !area.pressed; NumberAnimation { duration: Commons.Style.duration(120) } }
    }
    MouseArea {
      id: area
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      property bool dragging: false
      function setFrom(x) { sl.moved(Math.max(0, Math.min(1, x / sl.width))) }
      onPressed: function(m) { if (m.x > 46) setFrom(m.x) }
      onPositionChanged: function(m) { if (pressed && m.x > 0) setFrom(m.x) }
      onClicked: function(m) { if (m.x <= 46) sl.iconClicked() }
      onWheel: function(w) { sl.moved(Math.max(0, Math.min(1, sl.value + (w.angleDelta.y > 0 ? 0.05 : -0.05)))) }
    }
    DragHandler { id: drag; target: null; enabled: false }
    Text { anchors.right: parent.right; anchors.rightMargin: 14; anchors.verticalCenter: parent.verticalCenter; text: Math.round(sl.value * 100) + "%"; textFormat: Text.PlainText; color: sl.value > 0.88 ? "black" : cc.textColor; font.pixelSize: 11 }
    Text {
      anchors.left: parent.left
      anchors.leftMargin: 15
      anchors.verticalCenter: parent.verticalCenter
      text: sl.glyph
      color: sl.value > 0.08 ? "black" : cc.textColor
      opacity: 0.75
      font.family: cc.glyphFont
      font.pixelSize: 16
    }
  }

  BigSlider {
    value: cc.brightness
    glyph: "󰃠"
    onMoved: function(v) { cc.setBrightness(Math.max(0.01, v)) }
    onIconClicked: cc.openPanel("omarchy.monitor")
  }
  BigSlider {
    value: cc.muted ? 0 : cc.volume
    glyph: cc.muted || cc.volume < 0.01 ? "󰖁" : cc.volume < 0.5 ? "󰖀" : "󰕾"
    onMoved: function(v) { cc.setVolume(v) }
    onIconClicked: cc.openPanel("omarchy.audio")
  }

}
