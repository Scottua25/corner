// Run with: qml6 tools/BatteryWarningPreview.qml
// Simulation only: no UPower, system settings, or battery data are accessed.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import ".." as Corner
import "../BatteryWarning.js" as Warning

ApplicationWindow {
  id: preview
  visible: true
  width: 780
  height: 560
  title: "Corner battery indicator preview"
  property bool leftEdge: corner.currentIndex % 2 === 0
  property bool topEdge: corner.currentIndex < 2
  property int powerClicks: 0
  readonly property var model: Warning.describe(
    present.checked,
    onBattery.checked,
    !onBattery.checked && charging.checked,
    level.value / 100,
    external.checked,
    low.checked
  )
  readonly property int peerCount: (showNeighbors.checked ? 2 : 0) + (model.visible ? 1 : 0)
  readonly property real idleWidth: Math.ceil(clock.implicitWidth * (clockSize.value / 30)) + 24
  readonly property real idleHeight: Math.max(26, Math.ceil(clock.implicitHeight * (clockSize.value / 30)) + 8)
  color: "#22262d"

  ColumnLayout {
    anchors.fill: parent
    anchors.margins: 16
    spacing: 8

    Label { text: "Simulated battery — no system state is changed"; color: "white" }

    RowLayout {
      Label { text: "Battery:"; color: "white" }
      Slider { id: level; from: 0; to: 100; stepSize: 1; value: 12; Layout.fillWidth: true }
      Label { text: Math.round(level.value) + "%"; color: "white"; Layout.preferredWidth: 38 }
      ComboBox { id: corner; model: ["Top left", "Top right", "Bottom left", "Bottom right"]; currentIndex: 3 }
    }

    RowLayout {
      Button { text: "3% Critical"; onClicked: { present.checked = true; onBattery.checked = true; charging.checked = false; level.value = 3 } }
      Button { text: "12% Low"; onClicked: { present.checked = true; onBattery.checked = true; charging.checked = false; level.value = 12 } }
      Button { text: "45% Discharging"; onClicked: { present.checked = true; onBattery.checked = true; charging.checked = false; level.value = 45 } }
      Button { text: "45% Charging"; onClicked: { present.checked = true; onBattery.checked = false; charging.checked = true; level.value = 45 } }
      Button { text: "85% Charging"; onClicked: { present.checked = true; onBattery.checked = false; charging.checked = true; level.value = 85 } }
      Button { text: "92% AC Idle"; onClicked: { present.checked = true; onBattery.checked = false; charging.checked = false; level.value = 92 } }
    }

    RowLayout {
      CheckBox { id: present; text: "Battery present"; checked: true }
      CheckBox { id: onBattery; text: "On battery"; checked: true }
      CheckBox { id: charging; text: "Charging"; enabled: !onBattery.checked; checked: false }
      CheckBox { id: showNeighbors; text: "Show Caffeine & DND"; checked: true }
    }

    RowLayout {
      CheckBox { id: external; text: "External power indicator"; checked: true }
      CheckBox { id: low; text: "Low-battery warnings"; checked: true }
      CheckBox { id: motion; text: "Animations"; checked: true }
      CheckBox { id: expanded; text: "Expanded (idle row hidden)"; checked: false }
    }

    RowLayout {
      Label { text: "Idle font:"; color: "white" }
      SpinBox { id: clockSize; from: 8; to: 32; value: 14 }
      Label {
        text: "Mode: " + preview.model.mode
          + "  ·  Color: " + (preview.model.color || "hidden")
          + "  ·  Sweep: " + (preview.model.sweep ? "on" : "off")
          + "  ·  Flash: " + (preview.model.flash ? "on" : "off")
          + "  ·  Power clicks: " + preview.powerClicks
        color: "#c0c5cd"
        Layout.fillWidth: true
        elide: Text.ElideRight
      }
    }

    Rectangle {
      id: screen
      Layout.fillWidth: true
      Layout.fillHeight: true
      color: "#354253"
      clip: true

      Rectangle {
        id: surface
        width: expanded.checked ? Math.min(screen.width, 300) : preview.idleWidth + preview.peerCount * 26
        height: expanded.checked ? 60 : preview.idleHeight
        x: preview.leftEdge ? 0 : parent.width - width
        y: preview.topEdge ? 0 : parent.height - height
        color: "#151a20"
        border.color: "#799ac0"
        border.width: 1

        Row {
          id: indicatorRow
          x: preview.leftEdge ? preview.idleWidth : parent.width - preview.idleWidth - width
          y: preview.topEdge ? (preview.idleHeight - height) / 2 : parent.height - (preview.idleHeight + height) / 2
          spacing: 2
          opacity: expanded.checked ? 0 : 1
          visible: opacity > 0

          Corner.BatteryIndicator {
            id: previewIndicator
            visible: preview.model.visible
            width: visible ? 24 : 0
            active: !expanded.checked
            level: preview.model.level
            percentText: preview.model.percentText
            indicatorColor: preview.model.color || "#799ac0"
            symbol: preview.model.symbol
            chargingSweep: preview.model.sweep
            criticalFlash: preview.model.flash
            animationsEnabled: motion.checked
            textFont: "JetBrainsMono Nerd Font"
            glyphFont: "JetBrainsMono Nerd Font"
            onClicked: preview.powerClicks += 1
          }

          Item {
            visible: showNeighbors.checked
            width: visible ? 24 : 0
            height: 24
            Text {
              anchors.centerIn: parent
              text: "󰅶"
              color: "#799ac0"
              font.family: "JetBrainsMono Nerd Font"
              font.pixelSize: 14
            }
          }

          Item {
            visible: showNeighbors.checked
            width: visible ? 24 : 0
            height: 24
            Text {
              anchors.centerIn: parent
              text: "󰂛"
              color: "#799ac0"
              font.family: "JetBrainsMono Nerd Font"
              font.pixelSize: 14
            }
          }
        }

        Text {
          id: clock
          text: "10:45 AM"
          color: "white"
          font.pixelSize: 30
          font.bold: true
          transformOrigin: Item.TopLeft
          scale: expanded.checked ? 20 / 30 : clockSize.value / 30
          x: preview.leftEdge ? 14 : surface.width - 14 - width * scale
          y: (surface.height - height * scale) / 2
        }
      }
    }

    Label { text: "Preview geometry is illustrative; validate final placement in Corner."; color: "#c0c5cd" }
  }
}
