#!/usr/bin/env python3
"""Headless Quickshell regression tests for Corner's Wi-Fi dashboard pill SSID display.

Exercises production island/ControlCenter.qml and network/Model.js inside the
real Quickshell runtime to verify:
- Connected SSID, enabled-but-disconnected ('Not connected'), and disabled ('Off') subtitles.
- Reactive transitions on connect, disconnect, network switch, dynamic SSID update, and toggle.
- Graceful elision of long SSIDs at both full (408px) and vertical-sidebar (370px) dashboard
  widths with strictly unchanged pill and ControlCenter dimensions.
- Preserved Wi-Fi icon glyphs and separate dot-toggle vs body-open-panel click actions.
"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def run_quickshell_wifi_test(qml_content: str, timeout: int = 15):
    quickshell_bin = shutil.which("quickshell")
    if not quickshell_bin:
        raise RuntimeError("quickshell not found in PATH")
    with tempfile.TemporaryDirectory(prefix="corner-wifi-pill-") as td:
        root = Path(td)
        qs = root / "qs"
        runtime = root / "runtime"
        (qs / "Commons").mkdir(parents=True, exist_ok=True)
        runtime.mkdir(parents=True, exist_ok=True)
        runtime.chmod(0o700)
        for name in ("island", "network"):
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
            "  function t(key) { return key === 'agents.title' ? 'Agents' : String(key) }\n"
            "}\n",
            encoding="utf-8",
        )
        shell_path = qs / "shell.qml"
        shell_path.write_text(qml_content, encoding="utf-8")

        env = os.environ.copy()
        env["XDG_RUNTIME_DIR"] = str(runtime)
        env["QT_QPA_PLATFORM"] = "offscreen"
        env["QT_QPA_PLATFORMTHEME"] = ""
        env["NO_COLOR"] = "1"
        res = subprocess.run(
            [quickshell_bin, "--no-duplicate", "-p", str(shell_path)],
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        result_line = None
        for line in res.stdout.splitlines():
            idx = line.find("TEST_RESULT=")
            if idx != -1:
                result_line = line[idx + len("TEST_RESULT="):]
        if res.returncode != 0 or result_line is None:
            raise AssertionError(
                f"Quickshell Wi-Fi pill scenario failed (rc={res.returncode})\n"
                f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
            )
        return json.loads(result_line), res.stdout, res.stderr


@unittest.skipUnless(shutil.which("quickshell"), "requires quickshell")
class WifiPillRegressionTest(unittest.TestCase):
    def test_wifi_pill_states_reactivity_elision_and_clicks(self):
        qml = """
import QtQuick
import Quickshell
import "island" as Island
import "network/Model.js" as NetworkModel

ShellRoot {
  id: root

  // Reactive mock mirroring Quickshell.Networking WifiDevice + WifiNetwork objects.
  QtObject {
    id: netHome
    property string name: "HomeWiFi"
    property bool connected: false
  }
  QtObject {
    id: netOffice
    property string name: "Office-Corp-5GHz"
    property bool connected: false
  }
  QtObject {
    id: netLong
    property string name: "Extremely Long Corporate Conference Room Guest Wireless Network 5GHz"
    property bool connected: false
  }
  QtObject {
    id: mockNetworking
    property bool wifiEnabled: false
    property var networks: [netHome, netOffice, netLong]
    readonly property var connectedNetwork: {
      for (let i = 0; i < networks.length; i++) {
        if (networks[i] && networks[i].connected) return networks[i]
      }
      return null
    }
    readonly property string connectedSsid: wifiEnabled
      ? NetworkModel.sanitizeSsid(connectedNetwork ? connectedNetwork.name : "")
      : ""
  }

  property int toggleClicks: 0
  property int manageClicks: 0

  Island.ControlCenter {
    id: cc
    width: 408
    active: true
    wifiAvailable: true
    wifiOn: mockNetworking.wifiEnabled
    wifiName: mockNetworking.connectedSsid
    btAvailable: true
    btOn: false
    idleAvailable: true
    dndAvailable: true
    audioAvailable: true
    batteryAvailable: false
    onToggleWifi: root.toggleClicks += 1
    onManageWifi: root.manageClicks += 1
  }

  function findWifiPill() {
    let grid = cc.children[0]
    for (let i = 0; i < grid.children.length; i++) {
      let child = grid.children[i]
      if (child && child.modelData && child.modelData.act === "wifi") return child
    }
    return null
  }

  function findTexts(item, acc) {
    if (!item) return
    if (item.toString().indexOf("QQuickText") >= 0) acc.push(item)
    for (let i = 0; i < item.children.length; i++) findTexts(item.children[i], acc)
  }

  function findMouseAreas(item, acc) {
    if (!item) return
    if (item.toString().indexOf("QQuickMouseArea") >= 0) acc.push(item)
    for (let i = 0; i < item.children.length; i++) findMouseAreas(item.children[i], acc)
  }

  function snapshot() {
    let pill = findWifiPill()
    let texts = []
    findTexts(pill, texts)
    let glyph = texts.find(t => t.text === "󰤨" || t.text === "󰤮")
    let title = texts.find(t => t.text === "Wi-Fi")
    let sub = texts.find(t => t !== glyph && t !== title && t.visible)
    return {
      subText: sub ? sub.text : "",
      glyph: glyph ? glyph.text : "",
      accessible: pill ? pill.Accessible.name : "",
      pillWidth: pill ? pill.width : -1,
      pillHeight: pill ? pill.height : -1,
      ccHeight: cc.implicitHeight,
      subWidth: sub ? sub.width : -1,
      subImplicitWidth: sub ? sub.implicitWidth : -1,
      subTruncated: sub ? !!sub.truncated : false,
      subElide: sub ? sub.elide : -1,
      subPlainText: sub ? (sub.textFormat === Text.PlainText) : false,
      subMaxLines: sub ? sub.maximumLineCount : -1
    }
  }

  Timer {
    interval: 80
    running: true
    onTriggered: {
      let out = { transitions: {}, layouts: {} }

      // 1. Disabled -> "Off"
      out.transitions.disabled = root.snapshot()

      // 2. Enabled, disconnected -> "Not connected"
      mockNetworking.wifiEnabled = true
      out.transitions.disconnected = root.snapshot()

      // 3. Connect to HomeWiFi
      netHome.connected = true
      out.transitions.connectedHome = root.snapshot()

      // 4. Switch to Office-Corp-5GHz
      netHome.connected = false
      netOffice.connected = true
      out.transitions.switchedOffice = root.snapshot()

      // 5. Dynamic SSID update while connected
      netOffice.name = "Office-6GHz"
      out.transitions.renamedOffice = root.snapshot()
      netOffice.name = "Office-Corp-5GHz"

      // 6. Disconnect while enabled -> "Not connected"
      netOffice.connected = false
      out.transitions.afterDisconnect = root.snapshot()

      // 7. Disable while connected -> immediately "Off"
      netHome.connected = true
      out.transitions.reconnectedHome = root.snapshot()
      mockNetworking.wifiEnabled = false
      out.transitions.disabledWhileConnected = root.snapshot()

      // 8. Long SSID elision and invariant pill dimensions at full (408px) & sidebar (370px) widths
      mockNetworking.wifiEnabled = true
      netHome.connected = false
      for (const w of [408, 370]) {
        cc.width = w
        let baseSnap = root.snapshot()
        netHome.connected = true
        let shortSnap = root.snapshot()
        netHome.connected = false
        netLong.connected = true
        let longSnap = root.snapshot()
        netLong.connected = false
        out.layouts[String(w)] = { base: baseSnap, short: shortSnap, long: longSnap }
      }

      // 9. Preserved click targets: dot toggles Wi-Fi, pill body opens Network panel.
      cc.width = 408
      netHome.connected = true
      let pill = root.findWifiPill()
      let areas = []
      root.findMouseAreas(pill, areas)
      let bodyArea = areas.find(a => a.parent === pill)
      let dotArea = areas.find(a => a.parent !== pill)
      if (dotArea) dotArea.clicked(null)
      let afterDot = { toggle: root.toggleClicks, manage: root.manageClicks }
      if (bodyArea) bodyArea.clicked(null)
      let afterBody = { toggle: root.toggleClicks, manage: root.manageClicks }
      out.clicks = { afterDot: afterDot, afterBody: afterBody }

      console.log("TEST_RESULT=" + JSON.stringify(out))
      Qt.quit()
    }
  }
}
"""
        data, _stdout, stderr = run_quickshell_wifi_test(qml)
        self.assertNotIn("TypeError", stderr)
        self.assertNotIn("ReferenceError", stderr)

        tr = data["transitions"]
        self.assertEqual(tr["disabled"]["subText"], "Off")
        self.assertEqual(tr["disabled"]["glyph"], "󰤮")
        self.assertEqual(tr["disabled"]["accessible"], "Wi-Fi: Off")

        self.assertEqual(tr["disconnected"]["subText"], "Not connected")
        self.assertEqual(tr["disconnected"]["glyph"], "󰤨")
        self.assertEqual(tr["disconnected"]["accessible"], "Wi-Fi: Not connected")

        self.assertEqual(tr["connectedHome"]["subText"], "HomeWiFi")
        self.assertEqual(tr["connectedHome"]["accessible"], "Wi-Fi: HomeWiFi")

        self.assertEqual(tr["switchedOffice"]["subText"], "Office-Corp-5GHz")
        self.assertEqual(tr["renamedOffice"]["subText"], "Office-6GHz")
        self.assertEqual(tr["afterDisconnect"]["subText"], "Not connected")
        self.assertEqual(tr["reconnectedHome"]["subText"], "HomeWiFi")
        self.assertEqual(tr["disabledWhileConnected"]["subText"], "Off")
        self.assertEqual(tr["disabledWhileConnected"]["glyph"], "󰤮")

        # Long SSID must elide gracefully without changing pill or ControlCenter dimensions.
        for width_key in ("408", "370"):
            lay = data["layouts"][width_key]
            base_s, short_s, long_s = lay["base"], lay["short"], lay["long"]
            self.assertEqual(base_s["pillHeight"], 48)
            self.assertEqual(short_s["pillWidth"], base_s["pillWidth"])
            self.assertEqual(short_s["pillHeight"], base_s["pillHeight"])
            self.assertEqual(short_s["ccHeight"], base_s["ccHeight"])
            self.assertEqual(long_s["pillWidth"], base_s["pillWidth"])
            self.assertEqual(long_s["pillHeight"], base_s["pillHeight"])
            self.assertEqual(long_s["ccHeight"], base_s["ccHeight"])
            self.assertTrue(long_s["subPlainText"])
            self.assertEqual(long_s["subMaxLines"], 1)
            self.assertGreater(long_s["subImplicitWidth"], long_s["subWidth"])
            self.assertTrue(long_s["subTruncated"])
            # 6px dot x + 36px dot + 8px leftMargin + 12px rightMargin = 62px reserved.
            self.assertLessEqual(long_s["subWidth"], long_s["pillWidth"] - 62 + 0.5)

        # Click actions remain distinct and intact.
        self.assertEqual(data["clicks"]["afterDot"], {"toggle": 1, "manage": 0})
        self.assertEqual(data["clicks"]["afterBody"], {"toggle": 1, "manage": 1})


if __name__ == "__main__":
    unittest.main()
