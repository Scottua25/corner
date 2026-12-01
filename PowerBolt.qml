import QtQuick

Text {
  id: bolt
  property string powerState: "hidden"
  property int cycleDuration: 1000
  property real phase: 0
  readonly property bool warningActive: powerState === "orange-blink" || powerState === "orange-red" || powerState === "red-blink"
  visible: powerState !== "hidden"
  text: ""; textFormat: Text.PlainText
  color: powerState === "external" ? "#30d158" : powerState === "red-blink" ? "#ff4545" : powerState === "orange-red" ? Qt.rgba(1, (179 - 110 * phase) / 255, (64 + 5 * phase) / 255, 1) : "#ffb340"
  opacity: (powerState === "orange-blink" || powerState === "red-blink") ? 1 - 0.65 * phase : 1
  Accessible.name: powerState === "charging" ? "External power, battery charging" : powerState === "external" ? "External power connected" : "Low battery warning"
  SequentialAnimation {
    running: bolt.warningActive && bolt.cycleDuration > 0
    loops: Animation.Infinite
    onRunningChanged: if (!running) bolt.phase = 0
    NumberAnimation { target: bolt; property: "phase"; from: 0; to: 1; duration: bolt.cycleDuration / 2; easing.type: Easing.InOutSine }
    NumberAnimation { target: bolt; property: "phase"; from: 1; to: 0; duration: bolt.cycleDuration / 2; easing.type: Easing.InOutSine }
  }
}
