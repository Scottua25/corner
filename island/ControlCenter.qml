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
  property bool idleAvailable: true
  property bool dndAvailable: true
  property bool audioAvailable: false
  property bool wifiAvailable: true
  property bool btAvailable: true
  property bool batteryAvailable: false
  property string batteryState: ""
  property string powerProfile: ""
  property bool btOn: false
  property string btDevice: ""
  property bool stayAwake: false
  property bool dnd: false
  property bool recording: false
  property string recElapsed: ""
  property real volume: 0
  property bool muted: false
  property bool active: false
  property var controlOrder: []
  property var hiddenControls: []
  property bool agentsVisible: false
  property bool agentsAvailable: true
  property bool agentsAlarming: false
  property string agentsSub: "Usage"
  property string agentsProviderLabel: ""
  property string agentsUsageLabel: ""
  // style
  property color accent: "white"
  property color bgForAccent: "black"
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
  signal manageWifi()
  signal manageBt()
  signal managePower()
  signal manageAudio()
  signal manageAgents()
  signal toggleMute()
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
  // Two independent hit areas avoid a button press also opening its panel.
  Grid {
    id: connGrid
    width: parent.width
    columns: 2; columnSpacing: 8; rowSpacing: 8
    Repeater {
      model: cc.sortedControls([
        { glyph: cc.wifiOn ? "󰤨" : "󰤮", title: "Wi-Fi", sub: cc.wifiOn ? (String(cc.wifiName || "").trim() || I18n.t("notConnected")) : I18n.t("off"), on: cc.wifiOn, alarm: false, available: cc.wifiAvailable, act: "wifi" },
        { glyph: cc.btOn ? "󰂯" : "󰂲", title: "Bluetooth", sub: cc.btOn ? (cc.btDevice || I18n.t("on")) : I18n.t("off"), on: cc.btOn, alarm: false, available: cc.btAvailable, act: "bt" },
        { glyph: "󰅶", title: I18n.t("caffeine"), sub: cc.stayAwake ? I18n.t("caffeineOn") : I18n.t("off"), on: cc.stayAwake, alarm: false, available: cc.idleAvailable, act: "caffeine" },
        { glyph: "󰂛", title: I18n.t("dnd"), sub: cc.dnd ? I18n.t("active") : I18n.t("off"), on: cc.dnd, alarm: false, available: cc.dndAvailable, act: "dnd" },
        { glyph: "󰁹", title: "Battery", sub: cc.batteryState + (cc.powerProfile ? " · " + cc.powerProfile : ""), on: false, alarm: false, available: cc.batteryAvailable, act: "power" },
        { glyph: cc.muted ? "󰖁" : "󰕾", title: "Audio", sub: cc.muted ? "Muted" : Math.round(cc.volume * 100) + "%", on: !cc.muted, alarm: false, available: cc.audioAvailable, act: "audio" },
        { glyph: "󱚣", title: Commons.I18n.t("agents.title") || "Agents", sub: cc.agentsSub, leftSub: cc.agentsProviderLabel, rightSub: cc.agentsUsageLabel, on: false, alarm: cc.agentsAlarming, available: cc.agentsAvailable, act: "agents" }
      ])
      Rectangle {
        id: pill
        required property var modelData
        width: (connGrid.width - connGrid.columnSpacing) / 2; height: 48; radius: 24
        color: Qt.alpha(cc.textColor, !modelData.available ? 0.035 : body.containsMouse ? 0.15 : 0.08)
        border.width: modelData.available && modelData.alarm ? 1 : 0
        border.color: Qt.alpha(cc.red, 0.7)
        opacity: modelData.available ? 1 : 0.45
        function action() {
          if (modelData.act === "wifi") cc.toggleWifi()
          else if (modelData.act === "bt") cc.toggleBt()
          else if (modelData.act === "caffeine") cc.toggleCaffeine()
          else if (modelData.act === "dnd") cc.toggleDnd()
          else if (modelData.act === "audio") cc.toggleMute()
          else if (modelData.act === "agents") cc.manageAgents()
          else cc.managePower()
        }
        MouseArea {
          id: body; anchors.fill: parent; hoverEnabled: true; enabled: pill.modelData.available
          onClicked: {
            if (pill.modelData.act === "wifi") cc.manageWifi()
            else if (pill.modelData.act === "bt") cc.manageBt()
            else if (pill.modelData.act === "audio") cc.manageAudio()
            else if (pill.modelData.act === "agents") cc.manageAgents()
            else pill.action()
          }
        }
        Rectangle {
          id: dot; x: 6; anchors.verticalCenter: parent.verticalCenter
          width: 36; height: 36; radius: 18
          color: pill.modelData.alarm ? cc.red : pill.modelData.on ? cc.accent : Qt.alpha(cc.textColor, click.containsMouse ? 0.22 : 0.12)
          Text { anchors.centerIn: parent; text: pill.modelData.glyph; textFormat: Text.PlainText; color: (pill.modelData.on || pill.modelData.alarm) ? cc.bgForAccent : cc.textColor; font.family: cc.glyphFont; font.pixelSize: 15 }
          MouseArea { id: click; anchors.fill: parent; hoverEnabled: true; enabled: pill.modelData.available; onClicked: pill.action() }
          Accessible.role: Accessible.Button; Accessible.name: pill.modelData.title
        }
        Column {
          anchors.left: dot.right; anchors.leftMargin: 8; anchors.right: parent.right; anchors.rightMargin: (pill.modelData.act === "agents" || pill.modelData.act === "wifi") ? 12 : 6; anchors.verticalCenter: parent.verticalCenter
          Text { width: parent.width; text: pill.modelData.title; textFormat: Text.PlainText; elide: Text.ElideRight; color: cc.textColor; font.family: cc.textFont; font.pixelSize: 12; font.weight: Font.DemiBold }
          Item {
            id: splitSub
            visible: pill.modelData.available && !!pill.modelData.rightSub
            width: parent.width
            height: Math.max(leftSubText.implicitHeight, rightSubText.implicitHeight)
            Text {
              id: rightSubText
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              width: Math.min(implicitWidth, parent.width)
              horizontalAlignment: Text.AlignRight
              text: pill.modelData.rightSub || ""
              textFormat: Text.PlainText
              color: cc.subColor
              font.family: cc.textFont
              font.pixelSize: 10
              font.features: { "tnum": 1 }
            }
            Text {
              id: leftSubText
              visible: parent.width - rightSubText.width > 12
              anchors.left: parent.left
              anchors.right: rightSubText.left
              anchors.rightMargin: 6
              anchors.verticalCenter: parent.verticalCenter
              horizontalAlignment: Text.AlignLeft
              text: pill.modelData.leftSub || ""
              textFormat: Text.PlainText
              elide: Text.ElideRight
              color: cc.subColor
              font.family: cc.textFont
              font.pixelSize: 10
            }
          }
          Text {
            visible: !splitSub.visible
            width: parent.width
            text: pill.modelData.available ? pill.modelData.sub : "Unavailable"
            textFormat: Text.PlainText
            elide: Text.ElideRight
            maximumLineCount: 1
            color: cc.subColor
            font.family: cc.textFont
            font.pixelSize: 10
          }
        }
        Accessible.role: Accessible.Button; Accessible.name: pill.modelData.title + ": " + pill.modelData.sub
      }
    }
  }

  function sortedControls(items) {
    let names = { bt: "bluetooth", power: "battery" }
    let order = cc.controlOrder.concat(["wifi", "bluetooth", "caffeine", "dnd", "battery", "audio", "agents"])
    return items.filter(function(item) {
      let id = names[item.act] || item.act
      if (id === "agents") return cc.agentsVisible
      return cc.hiddenControls.indexOf(id) < 0 && (id !== "battery" || cc.batteryAvailable)
    })
      .sort(function(a, b) { return order.indexOf(names[a.act] || a.act) - order.indexOf(names[b.act] || b.act) })
  }

  // ── Brightness and volume sliders ─────────────────────────────────────────
  component BigSlider: Rectangle {
    id: sl
    property real value: 0
    property string glyph: ""
    signal moved(real v)
    signal iconClicked()
    width: parent ? parent.width : 300
    height: 28
    radius: 14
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
