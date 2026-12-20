import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Services.UPower
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import ".." as Corner
import "Model.js" as Model

Panel {
  id: root
  property bool destroying: false
  moduleName: "omarchy.power"
  ipcTarget: ""
  readonly property real preferredContentHeight: keyCatcher.implicitHeight
  property bool viewActive: false
  signal backRequested()
  onViewActiveChanged: { if (viewActive) controller.show(); else controller.hide() }
  // manageIpc: false so this panel can own the single IpcHandler the target
  // permits — needed for the togglePercentage method below.
  manageIpc: false
  property var rawTelemetry: ({})
  readonly property var batteryInfo: Model.telemetry(rawTelemetry)
  property bool fullTelemetryPending: false
  property bool requestFull: false
  property var profiles: []
  readonly property string activeProfile: PowerProfiles.profile === PowerProfile.PowerSaver ? "power-saver" : PowerProfiles.profile === PowerProfile.Performance ? "performance" : "balanced"
  property int profileIndex: 0
  property bool cursorActive: false
  readonly property bool showPercentage: setting("showPercentage", false) === true
  // With the percentage shown the button paints a text block wider than an
  // icon, so the open-panel mark takes the painted width instead of the
  // icon-sized fraction of the slot the fallback assumes.
  readonly property bool batteryPresent: {
    var device = UPower.displayDevice
    return !!(device && device.isPresent)
  }

  function upowerStates() {
    return {
      Charging: UPowerDeviceState.Charging,
      Discharging: UPowerDeviceState.Discharging,
      FullyCharged: UPowerDeviceState.FullyCharged,
      PendingCharge: UPowerDeviceState.PendingCharge
    }
  }

  function selectProfileByDelta(delta) {
    profileIndex = Model.selectProfileIndex(profileIndex, delta, profiles)
  }

  function activateSelectedProfile() {
    if (profileIndex < 0 || profileIndex >= profiles.length) return
    setProfile(profiles[profileIndex])
  }

  function batteryIcon() {
    var device = UPower.displayDevice
    return Model.batteryIcon(device, UPower.onBattery, upowerStates(), batteryInfo)
  }

  function modeLabel() {
    var device = UPower.displayDevice
    return Model.modeLabel(device, UPower.onBattery, upowerStates(), batteryInfo)
  }

  function profileIcon(name) {
    return Model.profileIcon(name)
  }

  readonly property string powerState: Model.batteryState(UPower.displayDevice, UPower.onBattery, upowerStates(), batteryInfo)
  readonly property bool fullyCharged: powerState === "full"
  readonly property bool discharging: {
    var device = UPower.displayDevice
    return !!(device && device.isPresent && UPower.onBattery)
  }
  readonly property bool chargeThresholdActive: powerState === "holding"
  readonly property bool batteryFull: fullyCharged
  readonly property bool batteryFlowIdle: batteryFull || chargeThresholdActive
  readonly property real timeRemaining: !batteryPresent ? 0 : powerState === "charging" ? UPower.displayDevice.timeToFull : powerState === "discharging" ? UPower.displayDevice.timeToEmpty : 0

  // 0..1 charge level, used by the visual progress bar.
  readonly property real batteryFraction: {
    var d = UPower.displayDevice
    return Model.batteryFraction(d)
  }

  readonly property bool charging: powerState === "charging"

  readonly property color batteryFillColor: {
    return root.bar ? root.bar.foreground : Commons.Color.foreground
  }

  // Cute agent-flavored phrases shown in the hero status line, rotated on a
  // timer so the panel feels alive when current is flowing (either direction).
  readonly property var chargingPhrases: [
    Commons.I18n.t("power.chargingPhrase1"),
    Commons.I18n.t("power.chargingPhrase2"),
    Commons.I18n.t("power.chargingPhrase3"),
    Commons.I18n.t("power.chargingPhrase4"),
    Commons.I18n.t("power.chargingPhrase5"),
    Commons.I18n.t("power.chargingPhrase6"),
    Commons.I18n.t("power.chargingPhrase7"),
    Commons.I18n.t("power.chargingPhrase8"),
    Commons.I18n.t("power.chargingPhrase9")
  ]
  readonly property var onBatteryPhrases: [
    Commons.I18n.t("power.dischargingPhrase1"),
    Commons.I18n.t("power.dischargingPhrase2"),
    Commons.I18n.t("power.dischargingPhrase3"),
    Commons.I18n.t("power.dischargingPhrase4"),
    Commons.I18n.t("power.dischargingPhrase5"),
    Commons.I18n.t("power.dischargingPhrase6"),
    Commons.I18n.t("power.dischargingPhrase7"),
    Commons.I18n.t("power.dischargingPhrase8"),
    Commons.I18n.t("power.dischargingPhrase9")
  ]
  property int phraseIndex: 0

  // Whichever list is "active" given the current power state.
  readonly property var activePhrases: {
    if (fullyCharged) return []
    if (charging) return chargingPhrases
    if (discharging) return onBatteryPhrases
    return []
  }
  readonly property bool rotatingPhrases: false

  // The battery script's readings in the current language's digits; the
  // time field already comes translated, so it is shown as it arrives.
  function reading(raw) {
    return Model.localizeReading(raw, Commons.I18n.formatNumber)
  }

  readonly property string heroStatusText: {
    return modeLabel()
  }

  function refresh(full) {
    if (!opened || !batteryPresent) return
    if (batteryProc.running && !batteryProc.settled) { if (full) fullTelemetryPending = true; return }
    requestFull = !!full
    batteryProc.startCommand([
      "/bin/sh",
      decodeURIComponent(String(Qt.resolvedUrl("telemetry.sh")).replace(/^file:\/\//, "")),
      full ? "all" : "dynamic"
    ], true)
  }

  function updateTelemetry(raw) {
    if (!opened) return
    var next = Model.parseKeyValue(raw)
    if (!next.device) { rawTelemetry = ({}); return }
    if (requestFull) rawTelemetry = next
    else if (rawTelemetry.device !== next.device) { rawTelemetry = next; fullTelemetryPending = true }
    else {
      var merged = Object.assign({}, rawTelemetry)
      for (var key of ["status", "capacity", "voltage_now", "current_now", "power_now", "charge_now", "energy_now", "charge_control_start_threshold", "charge_control_end_threshold"]) delete merged[key]
      rawTelemetry = Object.assign(merged, next)
    }
  }
  function value(n, unit, decimals) { return n === null || n === undefined ? "—" : Commons.I18n.formatNumber(n, decimals) + (unit ? " " + unit : "") }
  function duration(seconds) { var m = Math.ceil(seconds / 60); return m >= 60 ? Math.floor(m / 60) + "h " + (m % 60) + "m" : m + "m" }

  function updateProfiles(raw) {
    var parsed = Model.parseProfiles(raw, profileIndex)
    // Same guard as battery: preserve the last known profile list across
    // transient empty payloads so the buttons don't blink out.
    if (parsed.profiles.length === 0) return
    profiles = parsed.profiles
    profileIndex = parsed.profileIndex
    if (opened && !cursorActive) {
      var idx = profiles.indexOf(activeProfile)
      if (idx >= 0) profileIndex = idx
    }
  }

  property int actionTimeoutMs: 15000
  property int processKillDelayMs: 2500

  readonly property string _actionGroupWrapper:
    "cancelled=0; in_wait=0; cpid=\"\"\n" +
    "terminate_all() {\n" +
    "  trap '' TERM INT\n" +
    "  if [ -n \"$cpid\" ]; then\n" +
    "    kill -TERM -- \"-$cpid\" \"$cpid\" 2>/dev/null\n" +
    "    for _ in 1 2 3 4 5; do\n" +
    "      kill -0 -- \"-$cpid\" 2>/dev/null || kill -0 \"$cpid\" 2>/dev/null || break\n" +
    "      sleep 0.1\n" +
    "    done\n" +
    "    kill -KILL -- \"-$cpid\" \"$cpid\" 2>/dev/null\n" +
    "  fi\n" +
    "  wait 2>/dev/null\n" +
    "  exit 143\n" +
    "}\n" +
    "on_signal() { cancelled=1; if [ \"$in_wait\" -eq 1 ]; then terminate_all; fi; }\n" +
    "trap on_signal TERM INT\n" +
    "[ \"$cancelled\" -eq 0 ] || exit 143\n" +
    "setsid \"$@\" </dev/null >/dev/null 2>&1 &\n" +
    "cpid=$!\n" +
    "[ \"$cancelled\" -eq 0 ] || terminate_all\n" +
    "in_wait=1\n" +
    "[ \"$cancelled\" -eq 0 ] || terminate_all\n" +
    "wait \"$cpid\"\n" +
    "rc=$?\n" +
    "in_wait=0\n" +
    "[ \"$cancelled\" -eq 0 ] || terminate_all\n" +
    "if kill -0 -- \"-$cpid\" 2>/dev/null; then\n" +
    "  kill -TERM -- \"-$cpid\" 2>/dev/null; sleep 0.1; kill -KILL -- \"-$cpid\" 2>/dev/null\n" +
    "fi\n" +
    "exit \"$rc\""

  function setProfile(profile) {
    if (!profile || actionProc.running || !actionProc.settled) return
    actionProc.runId += 1
    actionProc.activeRunId = actionProc.runId
    actionProc.hasStarted = false
    actionProc.settled = false
    actionProc.termSent = false
    actionProc.killSent = false
    actionKillTimer.stop()
    actionDeadline.restart()
    actionProc.command = ["bash", "-c", _actionGroupWrapper, "corner-power-action", "omarchy-powerprofiles-set", root.discharging ? "battery" : "ac", profile]
    actionProc.running = true
  }

  function terminateActionProc() {
    if (!actionProc.running) {
      actionKillTimer.stop()
      return
    }
    if (!actionProc.termSent) {
      actionProc.termSent = true
      actionProc.signal(15)
      if (processKillDelayMs > 0) actionKillTimer.restart()
    }
  }

  function cancelActionProc() {
    actionProc.runId += 1
    actionProc.activeRunId = 0
    actionProc.hasStarted = false
    actionProc.settled = true
    actionDeadline.stop()
    if (actionProc.running) terminateActionProc()
    else actionKillTimer.stop()
  }

  function togglePercentage() {
    root.settings = Object.assign({}, root.settings, { showPercentage: !root.showPercentage })
    if (root.bar && root.bar.shell) root.bar.shell.updateEntryInline(root.moduleName, root.settings)
  }


  onOpenedChanged: {
    if (opened) {
      if (!batteryPresent) {
        // Deferred: closing here writes the very property whose change
        // is being notified, which QML reports as a binding loop for
        // Panel.opened on every open attempt without a battery.
        Qt.callLater(function() { if (root && !root.destroying) root.close() })
        return
      }

      rawTelemetry = ({})
      refresh(true)
      if (!profilesProc.running || profilesProc.settled) profilesProc.startCommand(["omarchy-powerprofiles-list", "--active-state"], true)
      var idx = profiles.indexOf(activeProfile)
      profileIndex = idx >= 0 ? idx : 0
      cursorActive = false
    } else {
      batteryProc.cancel()
      profilesProc.cancel()
      fullTelemetryPending = false
    }
  }

  Component.onDestruction: {
    destroying = true
    batteryProc.cancel()
    profilesProc.cancel()
    cancelActionProc()
    actionDeadline.stop()
    actionKillTimer.stop()
  }

  onBatteryPresentChanged: if (!batteryPresent) close()

  visible: batteryPresent

  Corner.BoundedProcess {
    id: batteryProc
    maxBytes: 16384
    timeoutMs: 5000
    killDelayMs: root.processKillDelayMs
    onCompleted: function(ok, output) {
      if (ok && root.opened) root.updateTelemetry(output)
      if (root.opened && root.fullTelemetryPending) {
        root.fullTelemetryPending = false
        Qt.callLater(function() { if (root && !root.destroying) root.refresh(true) })
      }
    }
  }

  Corner.BoundedProcess {
    id: profilesProc
    maxBytes: 4096
    timeoutMs: 8000
    killDelayMs: root.processKillDelayMs
    onCompleted: function(ok, output) {
      if (ok && root.opened) root.updateProfiles(output)
    }
  }

  Timer {
    id: actionDeadline
    interval: Math.max(100, root.actionTimeoutMs)
    repeat: false
    onTriggered: {
      if (actionProc.settled || actionProc.activeRunId === 0) return
      actionProc.settled = true
      actionProc.activeRunId = 0
      root.terminateActionProc()
      if (root.opened) root.refresh(true)
    }
  }

  Timer {
    id: actionKillTimer
    interval: Math.max(100, root.processKillDelayMs)
    repeat: false
    onTriggered: {
      if (actionProc.running && actionProc.activeRunId !== actionProc.runId && !actionProc.killSent) {
        actionProc.killSent = true
        actionProc.signal(9)
      }
    }
  }

  Process {
    id: actionProc
    running: false
    property int runId: 0
    property int activeRunId: 0
    property bool hasStarted: false
    property bool settled: true
    property bool termSent: false
    property bool killSent: false
    onStarted: if (!settled && activeRunId !== 0) hasStarted = true
    onExited: function(exitCode, exitStatus) {
      actionDeadline.stop()
      var expectedId = activeRunId
      if (settled || expectedId === 0 || !hasStarted) return
      settled = true
      activeRunId = 0
      if (root.opened) root.refresh(true)
    }
    onRunningChanged: {
      if (!running) {
        actionDeadline.stop()
        actionKillTimer.stop()
        termSent = false
        killSent = false
        if (!settled && activeRunId !== 0 && !hasStarted) {
          var failedId = activeRunId
          Qt.callLater(function() {
            if (!root || root.destroying || !actionProc || actionProc.settled || actionProc.activeRunId !== failedId || actionProc.running || actionProc.hasStarted) return
            actionProc.settled = true
            actionProc.activeRunId = 0
            if (root.opened) root.refresh(true)
          })
        }
      }
    }
  }

  Timer { interval: 5000; running: root.opened; repeat: true; onTriggered: root.refresh(false) }

  // Rotate the status phrase while the panel is open and we're in a
  // rotating state (charging or on battery). The text swap is wrapped in a
  // fade so the changeover reads as one organism rather than a hard cut.
  Timer {
    id: phraseTimer
    interval: 2800
    running: root.opened && root.rotatingPhrases
    repeat: true
    triggeredOnStart: false
    onTriggered: phraseSwap.restart()
  }

  SequentialAnimation {
    id: phraseSwap
    PropertyAnimation {
      target: panel.loadedContent ? panel.loadedContent.heroStatus : null; property: "opacity"
      to: 0.0; duration: Style.duration(150); easing.type: Easing.OutCubic
    }
    ScriptAction {
      script: {
        var n = root.activePhrases.length
        if (n > 0) root.phraseIndex = (root.phraseIndex + 1) % n
      }
    }
    PropertyAnimation {
      target: panel.loadedContent ? panel.loadedContent.heroStatus : null; property: "opacity"
      to: 1.0; duration: Style.duration(200); easing.type: Easing.OutCubic
    }
  }

  // If we leave a rotating state mid-swap, halt the animation and snap back
  // to full opacity so "FULLY CHARGED" is legible immediately rather than
  // appearing dimmed.
  Connections {
    target: root
    function onRotatingPhrasesChanged() {
      if (!root.rotatingPhrases) {
        phraseSwap.stop()
        if (panel.loadedContent) panel.loadedContent.heroStatus.opacity = 1.0
      }
    }
  }

  Flickable {
    id: panel
    anchors.fill: parent
    contentWidth: width
    contentHeight: keyCatcher.implicitHeight
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    property var loadedContent: keyCatcher
    PanelKeyCatcher {
      id: keyCatcher
      property alias heroStatus: heroStatus
      width: panel.width
      height: implicitHeight
      implicitHeight: column.implicitHeight
      onMoveRequested: function(dx, dy) {
        if (!root.cursorActive) { root.cursorActive = true; return }
        if (dx !== 0) root.selectProfileByDelta(dx)
        else if (dy !== 0) root.selectProfileByDelta(dy)
      }
      onActivateRequested: if (root.cursorActive) root.activateSelectedProfile()
      onCloseRequested: root.backRequested()
      onTabRequested: function(direction) { root.switchPanel(direction) }

      Column {
        id: column
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        spacing: Style.space(14)

        // ---------- Hero: battery icon · title/status · percentage ----------
        Item {
          width: parent.width
          implicitHeight: Math.max(heroIcon.implicitHeight, heroLabels.implicitHeight, heroPercent.implicitHeight)

          Text {
            id: heroIcon
            textFormat: Text.PlainText
            text: root.batteryIcon()
            color: root.bar.foreground
            font.family: root.bar.fontFamily
            font.pixelSize: Style.font.display
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter

            Behavior on color { ColorAnimation { duration: Style.duration(200) } }
          }

          Column {
            id: heroLabels
            anchors.left: heroIcon.right
            anchors.leftMargin: Style.space(14)
            anchors.right: heroPercent.left
            anchors.rightMargin: Style.space(10)
            anchors.verticalCenter: parent.verticalCenter
            spacing: Style.space(2)

            Text {
              text: Commons.I18n.t("power.battery")
              textFormat: Text.PlainText
              color: root.bar.foreground
              font.family: root.bar.fontFamily
              font.pixelSize: Style.font.title
              font.bold: true
              elide: Text.ElideRight
              width: parent.width
            }

            Text {
              id: heroStatus
              textFormat: Text.PlainText
              text: root.heroStatusText.toUpperCase()
              color: Qt.darker(root.bar.foreground, 1.4)
              font.family: root.bar.fontFamily
              font.pixelSize: Style.font.caption
              font.bold: true
              font.letterSpacing: 1.2
              elide: Text.ElideRight
              width: parent.width
            }
          }

          Text {
            id: heroPercent
            textFormat: Text.PlainText
            text: root.batteryPresent ? Math.round(root.batteryFraction * 100) + "%" : "—"
            color: root.bar.foreground
            font.family: root.bar.fontFamily
            font.pixelSize: Style.font.displayLarge
            font.bold: true
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter

            Behavior on color { ColorAnimation { duration: Style.duration(200) } }
          }
        }

        // ---------- Battery progress bar ----------
        Item {
          width: parent.width
          implicitHeight: Style.space(8)

          Rectangle {
            id: barTrack
            anchors.fill: parent
            radius: height / 2
            color: Qt.rgba(root.bar.foreground.r, root.bar.foreground.g, root.bar.foreground.b, 0.12)
          }

          Rectangle {
            id: barFill
            anchors.left: barTrack.left
            anchors.verticalCenter: barTrack.verticalCenter
            height: barTrack.height
            radius: barTrack.radius
            color: root.batteryFillColor
            width: Math.max(barTrack.height, barTrack.width * root.batteryFraction)

            Behavior on width { NumberAnimation { duration: Style.duration(320); easing.type: Easing.OutCubic } }
            Behavior on color { ColorAnimation { duration: Style.duration(220) } }

            // Subtle pulse while charging — visible signal that energy is flowing in.
            SequentialAnimation on opacity {
              running: root.charging && !root.fullyCharged && root.opened && !Style.reduceMotion
              loops: Animation.Infinite
              alwaysRunToEnd: true
              NumberAnimation { from: 1.0; to: 0.55; duration: Style.duration(950); easing.type: Easing.InOutSine }
              NumberAnimation { from: 0.55; to: 1.0; duration: Style.duration(950); easing.type: Easing.InOutSine }
            }
          }
        }

        // Battery flow is measured at the battery, not total system draw.
        Row {
          visible: root.batteryInfo.device !== ""
          width: parent.width
          spacing: Style.space(20)

          Column {
            width: (parent.width - parent.spacing) / 2
            spacing: Style.spacing.labelGap
            InfoPair { visible: root.batteryInfo.health !== null; label: "Battery health"; value: root.value(root.batteryInfo.health, "%", 2) }
            InfoPair { visible: root.batteryInfo.design !== null; label: "Design capacity"; value: root.value(root.batteryInfo.design, root.batteryInfo.capacityUnit, 2) }
            InfoPair { visible: root.batteryInfo.full !== null; label: "Full capacity"; value: root.value(root.batteryInfo.full, root.batteryInfo.capacityUnit, 2) }
            InfoPair { visible: root.batteryInfo.cycles !== null; label: "Cycle count"; value: root.value(root.batteryInfo.cycles, "", 0) }
          }

          Column {
            width: (parent.width - parent.spacing) / 2
            spacing: Style.spacing.labelGap
            InfoPair { visible: root.batteryInfo.voltage !== null; label: "Voltage"; value: root.value(root.batteryInfo.voltage, "V", 2) }
            InfoPair { visible: root.batteryInfo.current !== null; label: "Current"; value: root.value(root.batteryInfo.current, "A", 2) }
            InfoPair { visible: root.batteryInfo.power !== null; label: "Battery flow"; value: root.value(root.batteryInfo.power, "W", 2) }
            InfoPair { visible: root.timeRemaining > 0; label: root.charging ? "Time to full" : "Time left"; value: root.duration(root.timeRemaining) }
            InfoPair { visible: root.batteryInfo.limit !== null; label: "Charge limit"; value: root.value(root.batteryInfo.limit, "%", 0) }
          }
        }

        // ---------- Power profile picker ----------
        PanelSeparator {
          foreground: root.bar.foreground
        }

        Column {
          width: parent.width
          spacing: Style.space(10)

          PanelSectionHeader {
            text: Commons.I18n.t("power.powerProfile")
            foreground: root.bar.foreground
            fontFamily: root.bar.fontFamily
          }

          Row {
            id: profileRow
            width: parent.width
            spacing: Style.space(6)

            readonly property real cellWidth: root.profiles.length > 0
              ? (width - spacing * (root.profiles.length - 1)) / root.profiles.length
              : 0

            Repeater {
              model: root.profiles
              Button {
                required property var modelData
                required property int index
                width: profileRow.cellWidth
                iconText: root.profileIcon(String(modelData))
                iconSize: Style.font.title
                text: Model.profileLabel(modelData, Commons.I18n.t)
                fontSize: Style.font.bodySmall
                foreground: root.bar.foreground
                fontFamily: root.bar.fontFamily
                horizontalPadding: Style.spacing.controlPaddingX
                verticalPadding: Style.spacing.controlPaddingY + Style.space(2)
                bordered: true
                active: root.activeProfile === modelData
                hasCursor: root.cursorActive && root.profileIndex === index
                onClicked: root.setProfile(modelData)
                onHovered: function(h) {
                  if (h) {
                    root.cursorActive = true
                    root.profileIndex = index
                  }
                }
              }
            }
          }
        }
      }
    }
  }

  component InfoPair: Row {
    property string label: ""
    property string value: ""

    width: parent.width
    spacing: Style.space(8)

    InfoLabel { text: label }
    Item { width: Math.max(0, parent.width - parent.children[0].implicitWidth - parent.children[2].implicitWidth - parent.spacing * 2); height: 1 }
    InfoValue { text: value }
  }

  component InfoLabel: Text {
    textFormat: Text.PlainText
    color: root.bar.foreground
    opacity: 0.6
    font.family: root.bar.fontFamily
    font.pixelSize: Style.font.bodySmall
  }

  component InfoValue: Text {
    textFormat: Text.PlainText
    color: root.bar.foreground
    font.family: root.bar.fontFamily
    font.pixelSize: Style.font.bodySmall
  }
}
