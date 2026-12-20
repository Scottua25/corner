#!/usr/bin/env python3
"""Regression tests for Corner's Appearance sizing settings (quickControlsScale & idleClockSize).

Verifies:
1. Interactive submission via Return, Numpad Enter, blur, unit-suffixed input ('100%', '18px'),
   Escape cancellation, invalid input rejection, full 32px click target, and Reset while focused
   (without silent blur reversion) against production SettingsPanel.qml in qmltestrunner.
2. End-to-end FileView persistence and live reactive binding application (quickFactor, idleHeight,
   idleWidth) in headless Quickshell using an isolated temporary XDG_CONFIG_HOME.
"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
QMLTESTRUNNER = "/usr/lib/qt6/bin/qmltestrunner"


def create_commons_stub(root: Path) -> Path:
    qs = root / "qs"
    for sub in ("Commons", "Ui"):
        (qs / sub).mkdir(parents=True, exist_ok=True)
    for name in ("Settings.js", "SettingsPanel.qml", "agents", "music"):
        os.symlink(REPO_ROOT / name, qs / name)
    (qs / "Commons" / "qmldir").write_text(
        "singleton Color 1.0 Color.qml\n"
        "singleton Style 1.0 Style.qml\n"
        "singleton I18n 1.0 I18n.qml\n",
        encoding="utf-8",
    )
    (qs / "Commons" / "Color.qml").write_text(
        "pragma Singleton\nimport QtQuick\nQtObject {\n"
        "  property color foreground: '#cdd6f4'\n"
        "  property color background: '#1e1e2e'\n"
        "  property color accent: '#89b4fa'\n"
        "  property color urgent: '#f38ba8'\n"
        "}\n",
        encoding="utf-8",
    )
    (qs / "Commons" / "Style.qml").write_text(
        "pragma Singleton\nimport QtQuick\nQtObject {\n"
        "  property var font: ({ family: 'sans-serif' })\n"
        "  function duration(ms) { return 0 }\n"
        "}\n",
        encoding="utf-8",
    )
    (qs / "Commons" / "I18n.qml").write_text(
        "pragma Singleton\nimport QtQuick\nQtObject {\n"
        "  property string formatLocale: 'en_US'\n"
        "  function t(key) { return String(key) }\n"
        "}\n",
        encoding="utf-8",
    )
    return qs


class SizingSettingsRegressionTest(unittest.TestCase):
    @unittest.skipUnless(os.path.exists(QMLTESTRUNNER), "requires Qt6 qmltestrunner")
    def test_settings_panel_sizing_submission_reset_focus_and_validation(self):
        with tempfile.TemporaryDirectory(prefix="corner-sizing-ui-") as td:
            root = Path(td)
            qs = create_commons_stub(root)
            test_qml = qs / "tst_sizing.qml"
            test_qml.write_text(
                """
import QtQuick
import QtTest
import "." as App
import "Settings.js" as Settings

TestCase {
  name: "SizingSettingsUI"
  when: windowShown
  visible: true
  width: 448
  height: 600

  property var raw: ({ quickControlsScale: 75, idleClockSize: 14 })
  property var emitted: []
  property var accounts: ([{
    id: "ics-1",
    accountId: "acct-1",
    name: "Personal",
    provider: "ics",
    color: "#4A90E2",
    webDestination: "google"
  }])
  property bool busy: false
  property bool busyOnRename: false
  property var accountRequests: []

  App.SettingsPanel {
    id: panel
    anchors.fill: parent
    preferences: Settings.normalize(raw)
    calendarAccounts: accounts
    calendarBusy: busy
    onChange: function(group, key, value) {
      emitted.push({ group: group, key: key, value: value })
      let next = JSON.parse(JSON.stringify(raw))
      if (group) { next[group] = next[group] || {}; next[group][key] = value }
      else next[key] = value
      raw = next
    }
    onAccountRequest: function(action, data) {
      accountRequests.push({ action: action, data: data })
      if (action === "rename" && busyOnRename) busy = true
    }
  }

  function findInputs(item, acc) {
    if (!item) return
    if (item.toString().indexOf("QQuickTextInput") >= 0) acc.push(item)
    for (let i = 0; i < item.children.length; i++) findInputs(item.children[i], acc)
  }

  function findButtons(item, acc) {
    if (!item) return
    if (item.Accessible && item.Accessible.role === Accessible.Button) acc.push(item)
    for (let i = 0; i < item.children.length; i++) findButtons(item.children[i], acc)
  }

  function getControls() {
    let inputs = [], buttons = []
    findInputs(panel, inputs)
    findButtons(panel, buttons)
    return {
      scaleInput: inputs.find(x => x.Accessible.name === "Quick controls scale (%)"),
      clockInput: inputs.find(x => x.Accessible.name === "Idle clock size (px)"),
      resetScale: buttons.find(x => x.Accessible.name === "Reset quick controls scale to 100 percent"),
      resetClock: buttons.find(x => x.Accessible.name === "Reset idle clock size to 14 pixels")
    }
  }

  function test_scale_and_clock_submit_reset_escape_and_validation() {
    panel.category = "Appearance"
    waitForRendering(panel)
    let c = getControls()
    verify(c.scaleInput !== null)
    verify(c.clockInput !== null)
    verify(c.resetScale !== null)
    verify(c.resetClock !== null)

    // Full 32px height is clickable (no 7px dead rim).
    compare(c.scaleInput.height, 32)
    mouseClick(c.scaleInput, 12, 3)
    verify(c.scaleInput.activeFocus)

    // Changing 75 -> 100 and pressing Return submits 100 and releases focus.
    c.scaleInput.selectAll()
    keyClick(Qt.Key_1); keyClick(Qt.Key_0); keyClick(Qt.Key_0)
    keyClick(Qt.Key_Return)
    compare(raw.quickControlsScale, 100)
    compare(c.scaleInput.text, "100")
    verify(!c.scaleInput.activeFocus)

    // Unit-suffixed entry ('125%') + Numpad Enter normalizes and submits 125.
    mouseClick(c.scaleInput, 12, 16)
    c.scaleInput.selectAll()
    keyClick(Qt.Key_1); keyClick(Qt.Key_2); keyClick(Qt.Key_5); keyClick(Qt.Key_Percent)
    keyClick(Qt.Key_Enter)
    compare(raw.quickControlsScale, 125)
    compare(c.scaleInput.text, "125")
    verify(!c.scaleInput.activeFocus)

    // Clicking Reset while scaleInput has focus (even with unsaved draft text) resets cleanly
    // and does NOT revert on subsequent focus changes.
    mouseClick(c.scaleInput, 12, 16)
    c.scaleInput.selectAll()
    keyClick(Qt.Key_9); keyClick(Qt.Key_0)
    verify(c.scaleInput.activeFocus)
    mouseClick(c.resetScale, c.resetScale.width / 2, c.resetScale.height / 2)
    compare(raw.quickControlsScale, 100)
    compare(c.scaleInput.text, "100")
    verify(!c.scaleInput.activeFocus)
    mouseClick(c.clockInput, 12, 16)
    compare(raw.quickControlsScale, 100)
    compare(c.scaleInput.text, "100")

    // Idle clock size: submit '20', unit-suffixed '18px', Escape cancel, and Reset while focused.
    c.clockInput.selectAll()
    keyClick(Qt.Key_2); keyClick(Qt.Key_0)
    keyClick(Qt.Key_Return)
    compare(raw.idleClockSize, 20)
    compare(c.clockInput.text, "20")
    verify(!c.clockInput.activeFocus)

    mouseClick(c.clockInput, 12, 16)
    c.clockInput.selectAll()
    keyClick(Qt.Key_1); keyClick(Qt.Key_8); keyClick(Qt.Key_P); keyClick(Qt.Key_X)
    keyClick(Qt.Key_Return)
    compare(raw.idleClockSize, 18)
    compare(c.clockInput.text, "18")

    // Escape cancels draft edit without emitting a change.
    let countBeforeEsc = emitted.length
    mouseClick(c.clockInput, 12, 16)
    c.clockInput.selectAll()
    keyClick(Qt.Key_2); keyClick(Qt.Key_4)
    keyClick(Qt.Key_Escape)
    compare(raw.idleClockSize, 18)
    compare(c.clockInput.text, "18")
    compare(emitted.length, countBeforeEsc)
    verify(!c.clockInput.activeFocus)

    // Reset while focused resets idleClockSize to 14 and stays 14 on blur.
    mouseClick(c.clockInput, 12, 16)
    mouseClick(c.resetClock, c.resetClock.width / 2, c.resetClock.height / 2)
    compare(raw.idleClockSize, 14)
    compare(c.clockInput.text, "14")
    mouseClick(c.scaleInput, 12, 16)
    compare(raw.idleClockSize, 14)

    // Out-of-range invalid input restores committed value and does not emit change.
    let countBeforeInvalid = emitted.length
    c.scaleInput.selectAll()
    keyClick(Qt.Key_9); keyClick(Qt.Key_9); keyClick(Qt.Key_9)
    keyClick(Qt.Key_Return)
    compare(raw.quickControlsScale, 100)
    compare(c.scaleInput.text, "100")
    compare(emitted.length, countBeforeInvalid)
  }

  function test_async_calendar_rename_does_not_submit_twice() {
    panel.category = "Accounts"
    waitForRendering(panel)
    let inputs = []
    findInputs(panel, inputs)
    let renameInput = inputs.find(x => x.Accessible.name === "Subscription name")
    verify(renameInput !== null)
    compare(renameInput.text, "Personal")

    // Case 1: Async rename where modelData.name does NOT update synchronously on Enter.
    accountRequests = []
    busy = false
    busyOnRename = false
    renameInput.forceActiveFocus()
    verify(renameInput.activeFocus)
    renameInput.selectAll()
    keyClick(Qt.Key_W); keyClick(Qt.Key_O); keyClick(Qt.Key_R); keyClick(Qt.Key_K)
    keyClick(Qt.Key_Return)
    verify(!renameInput.activeFocus)
    let renames = accountRequests.filter(r => r.action === "rename")
    compare(renames.length, 1)
    compare(renames[0].data.name, "work")

    // Focusing and blurring again without editing while async rename is still pending must not re-submit.
    renameInput.forceActiveFocus()
    renameInput.focus = false
    compare(accountRequests.filter(r => r.action === "rename").length, 1)

    // Case 2: Async rename that synchronously sets calendarBusy=true (disabling Input mid-commit).
    busyOnRename = true
    renameInput.forceActiveFocus()
    renameInput.selectAll()
    keyClick(Qt.Key_T); keyClick(Qt.Key_E); keyClick(Qt.Key_A); keyClick(Qt.Key_M)
    keyClick(Qt.Key_Return)
    verify(!renameInput.activeFocus)
    renames = accountRequests.filter(r => r.action === "rename")
    compare(renames.length, 2)
    compare(renames[1].data.name, "team")

    // Async completion updates modelData.name and clears pending state cleanly.
    busy = false
    busyOnRename = false
    accounts = [{
      id: "ics-1",
      accountId: "acct-1",
      name: "team",
      provider: "ics",
      color: "#4A90E2",
      webDestination: "google"
    }]
    inputs = []
    findInputs(panel, inputs)
    renameInput = inputs.find(x => x.Accessible.name === "Subscription name")
    compare(renameInput.text, "team")
  }
}
""",
                encoding="utf-8",
            )
            env = os.environ.copy()
            env["QT_QPA_PLATFORMTHEME"] = ""
            env["QML_IMPORT_PATH"] = str(root)
            res = subprocess.run(
                [QMLTESTRUNNER, "-input", str(test_qml), "-platform", "offscreen"],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(res.returncode, 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")

    @unittest.skipUnless(shutil.which("quickshell"), "requires quickshell")
    def test_sizing_persistence_and_live_binding_updates_in_quickshell(self):
        with tempfile.TemporaryDirectory(prefix="corner-sizing-qs-") as td:
            root = Path(td)
            qs = create_commons_stub(root)
            cfg = root / "config"
            runtime = root / "runtime"
            (cfg / "omarchy-corner").mkdir(parents=True)
            runtime.mkdir(parents=True)
            runtime.chmod(0o700)
            settings_path = cfg / "omarchy-corner" / "settings.json"
            settings_path.write_text(
                json.dumps({"version": 1, "quickControlsScale": 75, "idleClockSize": 14}, indent=2) + "\n",
                encoding="utf-8",
            )
            shell_qml = qs / "shell.qml"
            shell_qml.write_text(
                """
import QtQuick
import Quickshell
import Quickshell.Io
import "." as App
import "Settings.js" as Settings

ShellRoot {
  id: root
  property var preferences: Settings.normalize({})
  property var rawSettings: ({})
  property bool settingsValid: true
  property string settingsError: ""
  property bool settingsDirty: false
  property bool settingsSaving: false
  property bool settingsConflict: false
  property string settingsDiskText: ""
  property bool settingsDiskExists: false
  property string settingsWriteText: ""
  property var settingsWriterInstance: null
  readonly property string settingsDirectory: (Quickshell.env("XDG_CONFIG_HOME") || Quickshell.env("HOME") + "/.config") + "/omarchy-corner"

  // Mirror Bar.qml live sizing bindings.
  property bool pinned: false
  readonly property real quickFactor: Math.min(root.preferences.quickControlsScale / 100, 1600 / 300, 900 / 60)
  readonly property real idleHeight: Math.max(26, Math.ceil(36 * ((pinned ? 14 : root.preferences.idleClockSize) / 30)) + 8)
  readonly property real idleWidth: Math.ceil(120 * ((pinned ? 14 : root.preferences.idleClockSize) / 30)) + 24

  function updateSetting(group, key, value) {
    if (!settingsValid) return
    value = Settings.inputValue(group, key, value)
    if (!Settings.valid(group, key, value)) return
    let next = JSON.parse(JSON.stringify(rawSettings))
    if (group) { if (!next[group] || typeof next[group] !== "object" || Array.isArray(next[group])) next[group] = {}; next[group][key] = value }
    else next[key] = value
    if (JSON.stringify(next) === JSON.stringify(rawSettings)) return
    rawSettings = next; preferences = Settings.normalize(next); settingsDirty = true; if (!settingsConflict) settingsSave.restart()
  }

  Timer { id: settingsSave; interval: 200; onTriggered: if (!root.settingsSaving && !root.settingsConflict && !settingsMkdir.running) settingsMkdir.running = true }
  Process { id: settingsMkdir; command: ["mkdir", "-p", root.settingsDirectory]; onExited: function(code) { if (code === 0 && !root.settingsConflict) { root.settingsWriteText = JSON.stringify(root.rawSettings, null, 2) + "\\n"; root.settingsSaving = true; root.settingsWriterInstance = settingsWriter.createObject(root); root.settingsWriterInstance.setText(root.settingsWriteText) } } }
  Component {
    id: settingsWriter
    FileView {
      path: root.settingsDirectory + "/settings.json"; atomicWrites: true; blockLoading: true; printErrors: false
      onSaved: { root.settingsSaving = false; root.settingsDiskText = root.settingsWriteText; root.settingsDiskExists = true; if (!root.settingsConflict && JSON.stringify(root.rawSettings, null, 2) + "\\n" === root.settingsWriteText) { root.settingsDirty = false; root.settingsError = "" } else if (!root.settingsConflict) settingsSave.restart(); let writer = root.settingsWriterInstance; root.settingsWriterInstance = null; Qt.callLater(function() { writer.destroy() }) }
      onSaveFailed: { root.settingsSaving = false; root.settingsDirty = true; let writer = root.settingsWriterInstance; root.settingsWriterInstance = null; Qt.callLater(function() { writer.destroy() }) }
    }
  }
  FileView {
    id: settingsFile
    path: root.settingsDirectory + "/settings.json"
    watchChanges: true; printErrors: false; blockLoading: true; atomicWrites: true
    onFileChanged: reload()
    onLoaded: { try { let data = text(); let obj = JSON.parse(data); if (root.settingsDirty) return; root.settingsDiskText = data; root.settingsDiskExists = true; root.rawSettings = obj; root.preferences = Settings.normalize(obj) } catch (e) {} }
  }

  property var out: ({})

  Timer {
    interval: 150; running: true
    onTriggered: {
      out.initialScale = root.preferences.quickControlsScale
      out.initialFactor = root.quickFactor
      out.initialClock = root.preferences.idleClockSize
      out.initialIdleHeight = root.idleHeight
      out.initialIdleWidth = root.idleWidth
      root.updateSetting("", "quickControlsScale", 100)
      root.updateSetting("", "idleClockSize", 22)
      out.liveScale = root.preferences.quickControlsScale
      out.liveFactor = root.quickFactor
      out.liveClock = root.preferences.idleClockSize
      out.liveIdleHeight = root.idleHeight
      out.liveIdleWidth = root.idleWidth
      tDone.start()
    }
  }

  Timer {
    id: tDone; interval: 650
    onTriggered: {
      out.dirtyAfterSave = root.settingsDirty
      out.errorAfterSave = root.settingsError
      console.log("TEST_RESULT=" + JSON.stringify(out))
      Qt.quit()
    }
  }
}
""",
                encoding="utf-8",
            )
            env = os.environ.copy()
            env["XDG_CONFIG_HOME"] = str(cfg)
            env["XDG_RUNTIME_DIR"] = str(runtime)
            env["QT_QPA_PLATFORM"] = "offscreen"
            env["QT_QPA_PLATFORMTHEME"] = ""
            res = subprocess.run(
                [shutil.which("quickshell"), "--no-duplicate", "-p", str(shell_qml)],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            result_line = None
            for line in res.stdout.splitlines():
                idx = line.find("TEST_RESULT=")
                if idx != -1:
                    result_line = line[idx + len("TEST_RESULT="):]
            self.assertEqual(res.returncode, 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
            self.assertIsNotNone(result_line, f"Missing TEST_RESULT in:\n{res.stdout}")
            data = json.loads(result_line)
            self.assertEqual(data["initialScale"], 75)
            self.assertAlmostEqual(data["initialFactor"], 0.75)
            self.assertEqual(data["initialClock"], 14)
            self.assertEqual(data["liveScale"], 100)
            self.assertAlmostEqual(data["liveFactor"], 1.0)
            self.assertEqual(data["liveClock"], 22)
            self.assertGreater(data["liveIdleHeight"], data["initialIdleHeight"])
            self.assertGreater(data["liveIdleWidth"], data["initialIdleWidth"])
            self.assertFalse(data["dirtyAfterSave"])
            self.assertEqual(data["errorAfterSave"], "")

            persisted = json.loads(settings_path.read_text(encoding="utf-8"))
            self.assertEqual(persisted["quickControlsScale"], 100)
            self.assertEqual(persisted["idleClockSize"], 22)


if __name__ == "__main__":
    unittest.main()
