// Run with: qml6 tools/BatteryWarningPreview.qml
// Simulation only: no UPower, system settings, or battery data are accessed.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import ".." as Corner
import "../BatteryWarning.js" as Warning

ApplicationWindow {
  id: preview
  visible: true; width: 750; height: 530; title: "Corner battery indicator preview"
  property bool leftEdge: corner.currentIndex % 2 === 0
  property bool topEdge: corner.currentIndex < 2
  property string simulatedState: Warning.state(present.checked, onBattery.checked, charging.checked, level.value / 100, external.checked, low.checked)
  color: "#22262d"
  ColumnLayout {
    anchors.fill: parent; anchors.margins: 16; spacing: 8
    Label { text: "Simulated battery — no system state is changed"; color: "white" }
    RowLayout {
      Label { text: "Battery:"; color: "white" }
      Slider { id: level; from: 0; to: 100; stepSize: 1; value: 14; Layout.fillWidth: true }
      Label { text: Math.round(level.value) + "%"; color: "white" }
      ComboBox { id: corner; model: ["Top left", "Top right", "Bottom left", "Bottom right"]; currentIndex: 3 }
    }
    RowLayout {
      CheckBox { id: present; text: "Battery present"; checked: true }
      CheckBox { id: onBattery; text: "On battery"; checked: true }
      CheckBox { id: charging; text: "Charging"; enabled: !onBattery.checked }
    }
    RowLayout {
      CheckBox { id: external; text: "External indicator"; checked: true }
      CheckBox { id: low; text: "Low-battery warning"; checked: true }
      CheckBox { id: motion; text: "Animations"; checked: true }
    }
    RowLayout {
      Label { text: "Quick scale:"; color: "white" }
      Slider { id: quick; from: 25; to: 200; stepSize: 25; value: 100; Layout.fillWidth: true }
      Label { text: Math.round(quick.value) + "%"; color: "white" }
      Label { text: "Idle font:"; color: "white" }
      SpinBox { id: clockSize; from: 8; to: 32; value: 14 }
      CheckBox { id: expanded; text: "Expanded" }
    }
    Label { text: "State: " + preview.simulatedState; color: "white" }
    Rectangle {
      id: screen
      Layout.fillWidth: true; Layout.fillHeight: true; color: "#354253"; clip: true
      Rectangle {
        id: surface
        width: expanded.checked ? Math.min(screen.width, 300 * quick.value / 100) : Math.ceil(clock.implicitWidth * clock.scale) + 24
        height: expanded.checked ? Math.min(screen.height, 60 * quick.value / 100) : Math.max(26, Math.ceil(clock.implicitHeight * clock.scale) + 8)
        x: preview.leftEdge ? 0 : parent.width - width; y: preview.topEdge ? 0 : parent.height - height
        color: "#151a20"; border.color: "#799ac0"; border.width: 1
        Text {
          id: clock
          text: "10:45 AM"; color: "white"; font.pixelSize: 30; font.bold: true
          transformOrigin: Item.TopLeft; scale: expanded.checked ? 20 / 30 * quick.value / 100 : clockSize.value / 30
          x: preview.leftEdge ? (expanded.checked ? 26 * quick.value / 100 : 14) : surface.width - (expanded.checked ? 26 * quick.value / 100 : 14) - width * scale
          y: (surface.height - height * scale) / 2
        }
        Corner.PowerBolt {
          powerState: preview.simulatedState; cycleDuration: motion.checked ? 1000 : 0
          font.family: "Symbols Nerd Font"; font.pixelSize: Math.max(1, 11 * (expanded.checked ? quick.value / 100 : 1))
          x: preview.leftEdge ? clock.x - width - 3 : clock.x + clock.width * clock.scale + 3
          y: clock.y + clock.height * clock.scale / 2 - height / 2
        }
      }
    }
    Label { text: "Preview geometry is illustrative; validate final placement in Corner."; color: "#c0c5cd" }
  }
}
