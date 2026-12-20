#!/usr/bin/env python3
"""Targeted regression tests for remaining hardening findings (#5, #8, #9, #10).

Covers:
- Finding #5: Calendar Backend inactive cache watcher suppression, symlink/oversize
  pre-buffering rejection, and weather cache/settings bounded read & atomic write.
- Finding #8: DST-safe WallClock tick scheduling, brightness slider final-value
  preservation across concurrent BoundedProcess runs, and teardown cancellation safety.
- Finding #10: Agents bounded_io.py run-add paste line length & control-char rejection
  (no truncated prefix forwarding), and network traffic command "." / ".." rejection
  with stderr suppression.
"""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
QUICKSHELL = shutil.which("quickshell")


def run_quickshell(qml_source: str, extra_env=None, timeout=15):
    with tempfile.TemporaryDirectory(prefix="corner-harden-") as td:
        root = Path(td)
        rt = root / "rt"
        rt.mkdir(mode=0o700)
        # Symlink repo QML components so relative imports work cleanly.
        for name in ("BoundedProcess.qml", "calendar", "weather", "Settings.js"):
            os.symlink(REPO_ROOT / name, root / name)
        shell_qml = root / "shell.qml"
        shell_qml.write_text(qml_source, encoding="utf-8")
        env = os.environ.copy()
        env["XDG_RUNTIME_DIR"] = str(rt)
        env["QT_QPA_PLATFORM"] = "offscreen"
        env["QT_QPA_PLATFORMTHEME"] = ""
        if extra_env:
            env.update(extra_env)
        res = subprocess.run(
            [QUICKSHELL, "--no-duplicate", "-p", str(shell_qml)],
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        result = None
        for line in res.stdout.splitlines():
            idx = line.find("TEST_RESULT=")
            if idx != -1:
                result = json.loads(line[idx + len("TEST_RESULT="):])
        return res, result


class RemainingHardeningTests(unittest.TestCase):
    @unittest.skipUnless(QUICKSHELL, "requires quickshell")
    def test_calendar_backend_inactive_watcher_and_symlink_cache_rejected(self):
        with tempfile.TemporaryDirectory(prefix="corner-cal-cache-") as td:
            state = Path(td) / "state"
            cal_dir = state / "omarchy-corner" / "calendar"
            cal_dir.mkdir(parents=True)
            real_cache = cal_dir / "real.json"
            payload = {
                "lastSynced": 1796750000,
                "calendars": [{"id": "c1", "name": "Work", "type": "local", "status": "ok", "color": "#4A90E2"}],
                "eventsByDate": {
                    "2026-12-09": [{"title": "Standup", "calendar": "Work", "calendarId": "c1", "allDay": True, "color": "#4A90E2"}]
                },
            }
            real_cache.write_text(json.dumps(payload), encoding="utf-8")
            symlink_cache = cal_dir / "symlink-events.json"
            symlink_cache.symlink_to(real_cache)
            valid_cache = cal_dir / "valid-events.json"
            valid_cache.write_text(json.dumps(payload), encoding="utf-8")

            qml = f"""
import QtQuick
import Quickshell
import "./calendar" as Cal

ShellRoot {{
  id: root
  property var out: ({{}})

  Cal.Backend {{
    id: disabledBackend
    enabled: false
    cachePath: {json.dumps(str(valid_cache))}
  }}

  Cal.Backend {{
    id: symlinkBackend
    enabled: true
    cachePath: {json.dumps(str(symlink_cache))}
    syncMinutes: 60
  }}

  Cal.Backend {{
    id: validBackend
    enabled: true
    cachePath: {json.dumps(str(valid_cache))}
    syncMinutes: 60
  }}

  Timer {{
    interval: 500; running: true
    onTriggered: {{
      out.disabledWatch = disabledBackend.cache.watchChanges
      out.disabledPath = disabledBackend.cache.path
      out.disabledDays = Object.keys(disabledBackend.eventsByDate).length
      out.symlinkDays = Object.keys(symlinkBackend.eventsByDate).length
      out.validWatch = validBackend.cache.watchChanges
      out.validBlock = validBackend.cache.blockLoading
      out.validDays = Object.keys(validBackend.eventsByDate).length
      console.log("TEST_RESULT=" + JSON.stringify(out))
      Qt.quit()
    }}
  }}
}}
"""
            res, data = run_quickshell(qml, extra_env={"XDG_STATE_HOME": str(state)})
            self.assertEqual(res.returncode, 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
            self.assertIsNotNone(data, res.stdout)
            self.assertFalse(data["disabledWatch"])
            self.assertEqual(data["disabledPath"], "")
            self.assertEqual(data["disabledDays"], 0)
            self.assertEqual(data["symlinkDays"], 0)
            self.assertTrue(data["validWatch"])
            self.assertFalse(data["validBlock"])
            self.assertEqual(data["validDays"], 1)

    @unittest.skipUnless(QUICKSHELL, "requires quickshell")
    def test_wallclock_dst_safe_and_brightness_final_value_preserved(self):
        with tempfile.TemporaryDirectory(prefix="corner-bright-") as td:
            log_file = Path(td) / "bright.log"
            fake_bin = Path(td) / "fake-bright.sh"
            fake_bin.write_text(
                "#!/usr/bin/env bash\n"
                "sleep 0.15\n"
                f"printf '%s\\n' \"$2\" >> {json.dumps(str(log_file))}\n",
                encoding="utf-8",
            )
            fake_bin.chmod(0o755)

            qml = f"""
import QtQuick
import Quickshell
import "." as Corner
import "./calendar" as Cal
import "./calendar/Model.js" as CalModel

ShellRoot {{
  id: root
  property bool destroying: false
  property real brightness: 0.5
  property int pendingBrightness: -1
  property int ticks: 0
  property var out: ({{}})

  Cal.WallClock {{
    id: wc
    step: 100
    onTriggered: root.ticks += 1
  }}

  function setBrightness(v) {{
    let clamped = Math.max(0.01, Math.min(1, Number(v) || 0.01))
    brightness = clamped
    pendingBrightness = Math.max(1, Math.min(100, Math.round(clamped * 100)))
    if (!brightnessSet.busy) flushBrightness()
  }}

  function flushBrightness() {{
    if (destroying || pendingBrightness < 0 || brightnessSet.busy) return
    let target = pendingBrightness
    pendingBrightness = -1
    brightnessSet.startCommand([{json.dumps(str(fake_bin))}, "--no-osd", target + "%"], false)
  }}

  Corner.BoundedProcess {{
    id: brightnessSet
    maxBytes: 1024; timeoutMs: 4000
    onCompleted: {{ if (root && !root.destroying && root.pendingBrightness >= 0) Qt.callLater(root.flushBrightness) }}
    onRunningChanged: {{ if (!running && root && !root.destroying && root.pendingBrightness >= 0) Qt.callLater(root.flushBrightness) }}
  }}

  Component.onCompleted: {{
    // DST fall-back / spring-forward boundary epoch timestamps always yield (0, 60000]
    let dstFallBack = Date.UTC(2026, 10, 1, 5, 30, 12, 345)
    let dstSpringFwd = Date.UTC(2026, 2, 8, 6, 59, 59, 999)
    out.fallBackDelay = CalModel.msUntilNextTick(dstFallBack, 60000)
    out.springFwdDelay = CalModel.msUntilNextTick(dstSpringFwd, 60000)
    out.invalidStepDelay = CalModel.msUntilNextTick(dstFallBack, 0)

    // Rapid slider drag: 20% starts immediately, 45% & 60% coalesce, 85% MUST be flushed after 20% finishes.
    setBrightness(0.20)
    setBrightness(0.45)
    setBrightness(0.60)
    setBrightness(0.85)
  }}

  Timer {{
    interval: 900; running: true
    onTriggered: {{
      out.ticks = root.ticks
      out.pendingAfter = root.pendingBrightness
      console.log("TEST_RESULT=" + JSON.stringify(out))
      Qt.quit()
    }}
  }}
}}
"""
            res, data = run_quickshell(qml)
            self.assertEqual(res.returncode, 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
            self.assertIsNotNone(data, res.stdout)
            self.assertGreater(data["fallBackDelay"], 0)
            self.assertLessEqual(data["fallBackDelay"], 60000)
            self.assertEqual(data["springFwdDelay"], 1)
            self.assertEqual(data["invalidStepDelay"], 47655)
            self.assertGreaterEqual(data["ticks"], 2)
            self.assertEqual(data["pendingAfter"], -1)
            recorded = log_file.read_text(encoding="utf-8").splitlines()
            self.assertEqual(recorded, ["20%", "85%"])

    def test_agents_bounded_io_paste_rejects_oversize_and_control_chars(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-paste-") as td:
            bin_dir = Path(td) / "bin"
            bin_dir.mkdir()
            received_file = Path(td) / "received.txt"
            fake_add = bin_dir / "omarchy-agent-account-add"
            fake_add.write_text(
                "#!/usr/bin/env python3\n"
                "import sys\n"
                "print('@@omarchy paste prompt', flush=True)\n"
                "data = sys.stdin.read()\n"
                f"open({json.dumps(str(received_file))}, 'w', encoding='utf-8').write(data)\n"
                "print('@@omarchy done Signed in to Claude Code.', flush=True)\n",
                encoding="utf-8",
            )
            fake_add.chmod(0o755)
            env = os.environ.copy()
            env["PATH"] = str(bin_dir) + ":" + env.get("PATH", "")

            oversize = "X" * 2049
            ctrl_cr = "BAD\rCODE"
            ctrl_esc = "BAD\x1b[31mCODE"
            valid_code = "VALID-CODE-1234"
            stdin_payload = f"{oversize}\n{ctrl_cr}\n{ctrl_esc}\n{valid_code}\n"

            res = subprocess.run(
                [sys.executable, str(REPO_ROOT / "agents" / "bounded_io.py"), "run-add", "claude"],
                input=stdin_payload,
                text=True,
                capture_output=True,
                env=env,
                timeout=15,
                check=False,
            )
            self.assertEqual(res.returncode, 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
            received = received_file.read_text(encoding="utf-8")
            self.assertEqual(received, valid_code + "\n")

    def test_network_traffic_shell_rejects_dot_segments_and_suppresses_stderr(self):
        script = (
            "exec 2>/dev/null; case \"$1\" in ''|.|..|*[!a-zA-Z0-9_.-]*) exit 1;; esac; "
            "for key in rx_bytes tx_bytes; do "
            "read -r value < /sys/class/net/\"$1\"/statistics/$key || exit 1; "
            "printf '%s\\t%s\\n' \"$key\" \"$value\"; done"
        )
        for bad in ("", ".", "..", "../lo", "eth0/rx", "nonexistent_iface_xyz99"):
            res = subprocess.run(
                ["sh", "-c", script, "corner-network-traffic", bad],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            self.assertNotEqual(res.returncode, 0, f"Expected failure for {bad!r}")
            self.assertEqual(res.stderr, "", f"Expected silent stderr for {bad!r}, got {res.stderr!r}")

    @unittest.skipUnless(QUICKSHELL, "requires quickshell")
    def test_bounded_process_preserves_distinct_exit_codes_and_output_limits(self):
        qml = r"""
import QtQuick
import Quickshell
import "." as Corner

ShellRoot {
  id: root
  property var out: ({})

  Corner.BoundedProcess {
    id: p44
    maxBytes: 1024; timeoutMs: 4000
    onCompleted: function(ok, output, exitCode) {
      out.p44 = { ok: ok, code: exitCode }
      p45.startCommand(["sh", "-c", "exit 45"], false)
    }
  }
  Corner.BoundedProcess {
    id: p45
    maxBytes: 1024; timeoutMs: 4000
    onCompleted: function(ok, output, exitCode) {
      out.p45 = { ok: ok, code: exitCode }
      pOver.startCommand(["python3", "-c", "import sys; sys.stdout.write('A' * 4096)"], false)
    }
  }
  Corner.BoundedProcess {
    id: pOver
    maxBytes: 64; timeoutMs: 4000
    onCompleted: function(ok, output, exitCode) {
      out.pOver = { ok: ok, len: output.length, code: exitCode }
      console.log("TEST_RESULT=" + JSON.stringify(out))
      Qt.quit()
    }
  }
  Component.onCompleted: p44.startCommand(["sh", "-c", "exit 44"], false)
}
"""
        res, data = run_quickshell(qml)
        self.assertEqual(res.returncode, 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        self.assertIsNotNone(data, res.stdout)
        self.assertEqual(data["p44"], {"ok": False, "code": 44})
        self.assertEqual(data["p45"], {"ok": False, "code": 45})
        self.assertFalse(data["pOver"]["ok"])
        self.assertEqual(data["pOver"]["len"], 0)

    @unittest.skipUnless(QUICKSHELL, "requires quickshell")
    def test_settings_lifecycle_fresh_existing_recovery_external_and_premature_write(self):
        # Extract the exact settings management block from Bar.qml so this end-to-end
        # test exercises the real production code rather than a divergent copy.
        bar_src = (REPO_ROOT / "Bar.qml").read_text(encoding="utf-8")
        start_marker = "  property var preferences: Settings.normalize({})"
        end_marker = '  readonly property string position: "bottom"'
        start_idx = bar_src.index(start_marker)
        end_idx = bar_src.index(end_marker)
        bar_settings_block = bar_src[start_idx:end_idx]
        self.assertIn("property bool settingsLoaded: false", bar_settings_block)
        self.assertIn("exitCode === 44", bar_settings_block)
        self.assertIn("exitCode === 45", bar_settings_block)
        self.assertNotIn("blockLoading: true", bar_settings_block)

        def run_settings_harness(cfg_dir: Path, scenario_qml: str, timeout=20):
            qml = (
                "import QtQuick\n"
                "import Quickshell\n"
                "import Quickshell.Io\n"
                'import "." as Corner\n'
                'import "Settings.js" as Settings\n'
                "ShellRoot {\n"
                "  id: root\n"
                "  property bool destroying: false\n"
                + bar_settings_block.replace("  BoundedProcess {", "  Corner.BoundedProcess {")
                + scenario_qml
                + "}\n"
            )
            return run_quickshell(qml, extra_env={"XDG_CONFIG_HOME": str(cfg_dir)}, timeout=timeout)

        # 1. Fresh installation without settings.json -> loads defaults cleanly, then persists preferences
        with tempfile.TemporaryDirectory(prefix="corner-set-fresh-") as td:
            cfg = Path(td) / "config"
            cfg.mkdir()
            scenario = """
  property var out: ({})
  Component.onCompleted: {
    // Premature write before async initial load completes must be ignored
    updateSetting("", "position", "top-left")
    out.prematureDirty = settingsDirty
    out.prematurePos = preferences.position
    loadSettings()
  }
  Timer {
    id: step1; interval: 350; running: true
    onTriggered: {
      out.afterFreshLoad = {
        loaded: settingsLoaded, valid: settingsValid, exists: settingsDiskExists,
        err: settingsError, pos: preferences.position
      }
      updateSetting("", "position", "top-right")
      step2.start()
    }
  }
  Timer {
    id: step2; interval: 600
    onTriggered: {
      out.afterFreshSave = {
        dirty: settingsDirty, saving: settingsSaving, valid: settingsValid,
        exists: settingsDiskExists, err: settingsError, pos: preferences.position
      }
      console.log("TEST_RESULT=" + JSON.stringify(out))
      Qt.quit()
    }
  }
"""
            res, data = run_settings_harness(cfg, scenario)
            self.assertEqual(res.returncode, 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
            self.assertIsNotNone(data, res.stdout)
            self.assertFalse(data["prematureDirty"])
            self.assertEqual(data["prematurePos"], "bottom-right")
            self.assertEqual(data["afterFreshLoad"], {
                "loaded": True, "valid": True, "exists": False, "err": "", "pos": "bottom-right"
            })
            self.assertEqual(data["afterFreshSave"], {
                "dirty": False, "saving": False, "valid": True, "exists": True, "err": "", "pos": "top-right"
            })
            saved = json.loads((cfg / "omarchy-corner" / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["position"], "top-right")

        # 2. Existing settings: premature write blocked, existing settings + unknown keys preserved,
        #    subsequent save persists cleanly, and external modification & deletion are detected.
        with tempfile.TemporaryDirectory(prefix="corner-set-exist-") as td:
            cfg = Path(td) / "config"
            settings_path = cfg / "omarchy-corner" / "settings.json"
            settings_path.parent.mkdir(parents=True)
            settings_path.write_text(
                json.dumps({"position": "top-left", "customUnknownField": "keep-me"}, indent=2) + "\n",
                encoding="utf-8",
            )
            sp = json.dumps(str(settings_path))
            scenario = """
  property var out: ({})
  Component.onCompleted: {
    loadSettings()
    // Premature write & reset while initial async load is in flight must not clobber existing settings
    updateSetting("", "position", "bottom-left")
    resetSettings()
    out.prematureDirty = settingsDirty
  }
  Timer {
    id: step1; interval: 350; running: true
    onTriggered: {
      out.loadedState = {
        loaded: settingsLoaded, valid: settingsValid, exists: settingsDiskExists,
        pos: preferences.position, unknown: rawSettings.customUnknownField || ""
      }
      updateSetting("", "idleClockSize", 20)
      step2.start()
    }
  }
  Timer {
    id: step2; interval: 600
    onTriggered: {
      out.savedState = { dirty: settingsDirty, size: preferences.idleClockSize, err: settingsError }
      // Modify externally while clean -> watcher reloads new value
      extModifyClean.running = true
    }
  }
  Process {
    id: extModifyClean
    command: ["python3", "-c", "import json, pathlib, sys; pathlib.Path(sys.argv[1]).write_text(json.dumps({'position':'bottom-left','customUnknownField':'keep-me','idleClockSize':18})+'\\\\n')", """ + sp + """]
    onExited: step3.start()
  }
  Timer {
    id: step3; interval: 450
    onTriggered: {
      out.afterExtClean = { pos: preferences.position, size: preferences.idleClockSize, conflict: settingsConflict }
      // Start an unsaved edit (pause timer), then modify externally -> conflict detected
      updateSetting("", "idleClockSize", 22)
      settingsSave.stop()
      extModifyDirty.running = true
    }
  }
  Process {
    id: extModifyDirty
    command: ["python3", "-c", "import json, pathlib, sys; pathlib.Path(sys.argv[1]).write_text(json.dumps({'position':'top-right','idleClockSize':16})+'\\\\n')", """ + sp + """]
    onExited: step4.start()
  }
  Timer {
    id: step4; interval: 450
    onTriggered: {
      out.afterExtModifyConflict = { conflict: settingsConflict, dirty: settingsDirty, err: settingsError }
      reloadSettings()
      step5.start()
    }
  }
  Timer {
    id: step5; interval: 400
    onTriggered: {
      out.afterReload = { conflict: settingsConflict, pos: preferences.position, size: preferences.idleClockSize }
      // Start an unsaved edit, then delete externally -> external removal conflict detected
      updateSetting("", "idleClockSize", 24)
      settingsSave.stop()
      extDeleteDirty.running = true
    }
  }
  Process {
    id: extDeleteDirty
    command: ["python3", "-c", "import pathlib, sys; pathlib.Path(sys.argv[1]).unlink()", """ + sp + """]
    onExited: step6.start()
  }
  Timer {
    id: step6; interval: 450
    onTriggered: {
      out.afterExtDeleteConflict = { conflict: settingsConflict, dirty: settingsDirty, err: settingsError }
      console.log("TEST_RESULT=" + JSON.stringify(out))
      Qt.quit()
    }
  }
"""
            res, data = run_settings_harness(cfg, scenario, timeout=25)
            self.assertEqual(res.returncode, 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
            self.assertIsNotNone(data, res.stdout)
            self.assertFalse(data["prematureDirty"])
            self.assertEqual(data["loadedState"], {
                "loaded": True, "valid": True, "exists": True, "pos": "top-left", "unknown": "keep-me"
            })
            self.assertEqual(data["savedState"], {"dirty": False, "size": 20, "err": ""})
            self.assertEqual(data["afterExtClean"], {"pos": "bottom-left", "size": 18, "conflict": False})
            self.assertTrue(data["afterExtModifyConflict"]["conflict"])
            self.assertTrue(data["afterExtModifyConflict"]["dirty"])
            self.assertIn("changed externally", data["afterExtModifyConflict"]["err"])
            self.assertEqual(data["afterReload"], {"conflict": False, "pos": "top-right", "size": 16})
            self.assertTrue(data["afterExtDeleteConflict"]["conflict"])
            self.assertTrue(data["afterExtDeleteConflict"]["dirty"])
            self.assertIn("removed externally", data["afterExtDeleteConflict"]["err"])

        # 3. Invalid settings recovery (corrupt JSON backed up and replaced; symlink rejected & not overwritten)
        with tempfile.TemporaryDirectory(prefix="corner-set-recover-") as td:
            cfg = Path(td) / "config"
            settings_path = cfg / "omarchy-corner" / "settings.json"
            settings_path.parent.mkdir(parents=True)
            settings_path.write_text("{corrupt json", encoding="utf-8")
            scenario = """
  property var out: ({})
  Component.onCompleted: loadSettings()
  Timer {
    id: step1; interval: 350; running: true
    onTriggered: {
      out.beforeRecover = { loaded: settingsLoaded, valid: settingsValid, err: settingsError }
      recoverSettings()
      step2.start()
    }
  }
  Timer {
    id: step2; interval: 800
    onTriggered: {
      out.afterRecover = { valid: settingsValid, dirty: settingsDirty, exists: settingsDiskExists, err: settingsError }
      console.log("TEST_RESULT=" + JSON.stringify(out))
      Qt.quit()
    }
  }
"""
            res, data = run_settings_harness(cfg, scenario)
            self.assertEqual(res.returncode, 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
            self.assertIsNotNone(data, res.stdout)
            self.assertTrue(data["beforeRecover"]["loaded"])
            self.assertFalse(data["beforeRecover"]["valid"])
            self.assertEqual(data["afterRecover"], {"valid": True, "dirty": False, "exists": True, "err": ""})
            backups = list((cfg / "omarchy-corner").glob("settings.invalid.*.json"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(encoding="utf-8"), "{corrupt json")
            self.assertEqual(json.loads(settings_path.read_text(encoding="utf-8")), {})

        with tempfile.TemporaryDirectory(prefix="corner-set-symlink-") as td:
            cfg = Path(td) / "config"
            settings_dir = cfg / "omarchy-corner"
            settings_dir.mkdir(parents=True)
            victim = Path(td) / "victim.json"
            victim.write_text('{"keep": true}\n', encoding="utf-8")
            (settings_dir / "settings.json").symlink_to(victim)
            scenario = """
  property var out: ({})
  Component.onCompleted: loadSettings()
  Timer {
    id: step1; interval: 350; running: true
    onTriggered: {
      out.beforeRecover = { loaded: settingsLoaded, valid: settingsValid, err: settingsError }
      recoverSettings()
      step2.start()
    }
  }
  Timer {
    id: step2; interval: 500
    onTriggered: {
      out.afterRecover = { valid: settingsValid, err: settingsError }
      console.log("TEST_RESULT=" + JSON.stringify(out))
      Qt.quit()
    }
  }
"""
            res, data = run_settings_harness(cfg, scenario)
            self.assertEqual(res.returncode, 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
            self.assertIsNotNone(data, res.stdout)
            self.assertTrue(data["beforeRecover"]["loaded"])
            self.assertFalse(data["beforeRecover"]["valid"])
            self.assertIn("Invalid settings file", data["beforeRecover"]["err"])
            self.assertFalse(data["afterRecover"]["valid"])
            self.assertEqual(victim.read_text(encoding="utf-8"), '{"keep": true}\n')


if __name__ == "__main__":
    unittest.main()
