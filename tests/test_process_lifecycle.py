#!/usr/bin/env python3
"""Deterministic regression tests for process lifecycle & reliability hardening.

Covers:
- Finding #3 (Calendar): synchronized stdout+exit completion, pre-buffering
  output bounds, stale callback/cancellation guards, rapid disable/re-enable,
  spawn failure with sensitive payload clearing, timeout + SIGKILL escalation,
  and sanitized backend exception reporting.
- Finding #4 (Agents): zero duplicate SIGTERM on deactivation, async-signal-safe
  SIGTERM handling and process-group cleanup in bounded_io.py (both run-update
  and run-add), rapid deactivation/reactivation resuming pending work, and
  bounded SIGTERM -> SIGKILL escalation.
- Finding #6 (Enterprise Wi-Fi): multiline credential validation, credential
  retention clearing across spawn/cancel/timeout/exit, immediate exit failure
  handling, execution deadlines + SIGKILL escalation, and overlapping guards.
- Finding #7 (Network, Audio, Power & BoundedProcess): pre-buffering output
  limits, non-zero exit rejection preserving last-known-good state, unused
  output collector removal, execution deadlines, spawn failure handling, and
  cancellation/stale-response suppression.
"""

import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _write_exec(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    stat_path = Path(f"/proc/{pid}/stat")
    if stat_path.exists():
        try:
            raw = stat_path.read_text(encoding="utf-8", errors="ignore")
            rparen = raw.rfind(")")
            if rparen != -1 and rparen + 2 < len(raw):
                state = raw[rparen + 2]
                if state in ("Z", "X", "x"):
                    return False
        except OSError:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _wait_pid_dead(pid: int, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.05)
    return not _pid_alive(pid)


def _run_quickshell(qml_content: str, extra_env=None, bin_dir: Path = None, timeout: int = 20):
    quickshell_bin = shutil.which("quickshell")
    if not quickshell_bin:
        raise RuntimeError("quickshell not found in PATH")
    with tempfile.TemporaryDirectory(prefix="corner-lifecycle-") as td:
        root = Path(td)
        qs = root / "qs"
        runtime = root / "runtime"
        (qs / "Commons").mkdir(parents=True, exist_ok=True)
        (qs / "Ui").mkdir(parents=True, exist_ok=True)
        runtime.mkdir(parents=True, exist_ok=True)
        runtime.chmod(0o700)

        # Symlink production modules and BoundedProcess.qml into qs root.
        for name in ("BoundedProcess.qml", "calendar", "calendar_backend", "agents", "network", "audio", "power"):
            os.symlink(REPO_ROOT / name, qs / name)

        (qs / "Commons" / "qmldir").write_text(
            "singleton Color 1.0 Color.qml\n"
            "singleton Style 1.0 Style.qml\n"
            "singleton I18n 1.0 I18n.qml\n"
            "singleton Util 1.0 Util.qml\n"
            "singleton AudioNodes 1.0 AudioNodes.qml\n"
            "singleton UntypedInput 1.0 UntypedInput.qml\n",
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
            "  property var font: ({ family: 'sans-serif', body: 12, bodySmall: 11, caption: 10, title: 14, subtitle: 12, display: 24, displayLarge: 28 })\n"
            "  property var spacing: ({ rowGap: 4, labelGap: 4, controlGap: 6, controlPaddingX: 8, controlPaddingY: 4, controlHeight: 28 })\n"
            "  property real cornerRadius: 8\n"
            "  property bool reduceMotion: true\n"
            "  function duration(ms) { return 0 }\n"
            "  function space(n) { return n }\n"
            "  function hoverFillFor(a, b) { return 'transparent' }\n"
            "  function selectedFillFor(a, b) { return 'transparent' }\n"
            "  function normalFillFor(a) { return 'transparent' }\n"
            "}\n",
            encoding="utf-8",
        )
        (qs / "Commons" / "I18n.qml").write_text(
            "pragma Singleton\nimport QtQuick\nQtObject {\n"
            "  property string formatLocale: 'en_US'\n"
            "  function t(key) { return String(key) }\n"
            "  function formatNumber(v, d) { return d === undefined ? String(v) : Number(v).toFixed(d) }\n"
            "}\n",
            encoding="utf-8",
        )
        (qs / "Commons" / "Util.qml").write_text(
            "pragma Singleton\nimport QtQuick\nQtObject {\n"
            "  function shellQuote(s) { return \"'\" + String(s || '').replace(/'/g, \"'\\\\''\") + \"'\" }\n"
            "}\n",
            encoding="utf-8",
        )
        (qs / "Commons" / "AudioNodes.qml").write_text(
            "pragma Singleton\nimport QtQuick\nQtObject {\n"
            "  function platformHides(name, names) { return false }\n"
            "}\n",
            encoding="utf-8",
        )
        (qs / "Commons" / "UntypedInput.qml").write_text(
            "pragma Singleton\nimport QtQuick\nQtObject {\n"
            "  property bool active: false\n"
            "  property bool known: false\n"
            "  property real volume: 0\n"
            "  property bool muted: false\n"
            "  function setVolume(v) {}\n"
            "  function setMuted(m) {}\n"
            "}\n",
            encoding="utf-8",
        )

        shell_path = qs / "shell.qml"
        shell_path.write_text(qml_content, encoding="utf-8")

        env = os.environ.copy()
        env["XDG_RUNTIME_DIR"] = str(runtime)
        env["XDG_CONFIG_HOME"] = str(root / "config")
        env["XDG_STATE_HOME"] = str(root / "state")
        env["XDG_CACHE_HOME"] = str(root / "cache")
        env["QT_QPA_PLATFORM"] = "offscreen"
        env["QT_QPA_PLATFORMTHEME"] = ""
        env["NO_COLOR"] = "1"
        if bin_dir is not None:
            env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
        if extra_env:
            env.update(extra_env)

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
                f"Quickshell lifecycle test failed (rc={res.returncode})\n"
                f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
            )
        return json.loads(result_line), res.stdout, res.stderr


@unittest.skipUnless(shutil.which("quickshell"), "requires quickshell")
class BoundedProcessLifecycleTest(unittest.TestCase):
    def test_bounded_process_limits_exit_spawn_cancel_and_timeout_escalation(self):
        with tempfile.TemporaryDirectory(prefix="corner-bp-") as td:
            td_path = Path(td)
            pid_file = td_path / "stubborn.pid"
            stubborn = _write_exec(
                td_path / "stubborn.sh",
                f"#!/bin/bash\ntrap '' TERM\necho $$ > {pid_file}\nsleep 30\n",
            )
            qml = f"""
import QtQuick
import Quickshell

ShellRoot {{
  id: root
  property var results: ({{}})
  property int stage: 0

  BoundedProcess {{
    id: bp
    maxBytes: 64
    timeoutMs: 400
    killDelayMs: 900
    onCompleted: function(ok, output, exitCode, timedOut) {{
      if (root.stage === 1) {{
        root.results.normal = {{ ok: ok, output: output, exitCode: exitCode, timedOut: timedOut }}
        root.stage = 2
        // Oversized producer (64 KiB) must be cut off before buffering and rejected.
        bp.startCommand(["sh", "-c", "dd if=/dev/zero bs=1024 count=64 2>/dev/null | tr '\\\\0' 'x'"])
      }} else if (root.stage === 2) {{
        root.results.oversized = {{ ok: ok, outputLen: output.length, exitCode: exitCode, timedOut: timedOut }}
        root.stage = 3
        // Non-zero exit with partial stdout must be rejected.
        bp.startCommand(["sh", "-c", "printf 'partial'; exit 7"])
      }} else if (root.stage === 3) {{
        root.results.nonzero = {{ ok: ok, output: output, exitCode: exitCode, timedOut: timedOut }}
        root.stage = 4
        // Direct spawn failure (wrapStdoutBound: false with nonexistent binary).
        bp.wrapStdoutBound = false
        bp.startCommand(["/nonexistent/corner-binary-xyz"])
      }} else if (root.stage === 4) {{
        root.results.spawnFail = {{ ok: ok, output: output, exitCode: exitCode, timedOut: timedOut }}
        bp.wrapStdoutBound = true
        root.stage = 5
        // Cancellation + replacement: start slow process, cancel, immediately replace.
        root.results.staleCallbacks = 0
        bp.startCommand(["sh", "-c", "sleep 2; printf 'stale'"])
        cancelReplaceTimer.start()
      }} else if (root.stage === 5) {{
        root.results.staleCallbacks = (root.results.staleCallbacks || 0) + 1
      }} else if (root.stage === 6) {{
        root.results.replaced = {{ ok: ok, output: output, exitCode: exitCode, timedOut: timedOut }}
        root.stage = 7
        // Timeout + SIGTERM -> SIGKILL escalation against TERM-ignoring child.
        bp.startCommand(["{stubborn}"])
      }} else if (root.stage === 7) {{
        root.results.timeout = {{ ok: ok, output: output, exitCode: exitCode, timedOut: timedOut }}
        finishTimer.start()
      }}
    }}
  }}

  Timer {{
    id: cancelReplaceTimer
    interval: 80
    repeat: false
    onTriggered: {{
      root.stage = 6
      bp.startCommand(["printf", "fresh-ok"], true)
    }}
  }}

  Timer {{
    id: finishTimer
    interval: 800
    repeat: false
    onTriggered: {{
      console.log("TEST_RESULT=" + JSON.stringify(root.results))
      Qt.quit()
    }}
  }}

  Component.onCompleted: {{
    root.stage = 1
    bp.startCommand(["printf", "hello-bounded"])
  }}
}}
"""
            res, _, _ = _run_quickshell(qml)
            self.assertEqual(res["normal"], {"ok": True, "output": "hello-bounded", "exitCode": 0, "timedOut": False})
            self.assertFalse(res["oversized"]["ok"])
            self.assertEqual(res["oversized"]["outputLen"], 0)
            self.assertFalse(res["nonzero"]["ok"])
            self.assertEqual(res["nonzero"]["output"], "")
            self.assertFalse(res["spawnFail"]["ok"])
            self.assertEqual(res["spawnFail"]["exitCode"], -1)
            self.assertEqual(res["staleCallbacks"], 0)
            self.assertEqual(res["replaced"], {"ok": True, "output": "fresh-ok", "exitCode": 0, "timedOut": False})
            self.assertFalse(res["timeout"]["ok"])
            self.assertTrue(res["timeout"]["timedOut"])
            self.assertEqual(res["timeout"]["exitCode"], 124)
            self.assertTrue(pid_file.exists())
            stubborn_pid = int(pid_file.read_text().strip())
            self.assertTrue(_wait_pid_dead(stubborn_pid, timeout=2.0), "SIGTERM-ignoring child must be SIGKILLed")

    def test_bounded_process_cleans_up_descendant_process_group(self):
        with tempfile.TemporaryDirectory(prefix="corner-bp-pg-") as td:
            td_path = Path(td)
            child_pid_file = td_path / "child.pid"
            grand_pid_file = td_path / "grand.pid"
            spawner = _write_exec(
                td_path / "spawner.sh",
                f"#!/bin/bash\n"
                f"trap '' TERM\n"
                f"echo $$ > {child_pid_file}\n"
                f"(trap '' TERM; sleep 30) &\n"
                f"echo $! > {grand_pid_file}\n"
                f"wait\n",
            )
            qml = f"""
import QtQuick
import Quickshell

ShellRoot {{
  id: root
  property var res: ({{}})

  BoundedProcess {{
    id: bp
    maxBytes: 1024
    timeoutMs: 350
    killDelayMs: 1200
    onCompleted: function(ok, output, exitCode, timedOut) {{
      root.res = {{ ok: ok, exitCode: exitCode, timedOut: timedOut }}
      finishTimer.start()
    }}
  }}

  Timer {{
    id: finishTimer
    interval: 800
    repeat: false
    onTriggered: {{
      console.log("TEST_RESULT=" + JSON.stringify(root.res))
      Qt.quit()
    }}
  }}

  Component.onCompleted: bp.startCommand(["{spawner}"])
}}
"""
            res, _, _ = _run_quickshell(qml)
            self.assertFalse(res["ok"])
            self.assertTrue(res["timedOut"])
            self.assertEqual(res["exitCode"], 124)
            self.assertTrue(child_pid_file.exists() and grand_pid_file.exists())
            self.assertTrue(_wait_pid_dead(int(child_pid_file.read_text().strip()), timeout=2.0), "child leaked")
            self.assertTrue(_wait_pid_dead(int(grand_pid_file.read_text().strip()), timeout=2.0), "descendant leaked")

    def test_bounded_process_cancel_during_startup_leaves_no_orphans(self):
        with tempfile.TemporaryDirectory(prefix="corner-bp-start-") as td:
            td_path = Path(td)
            pids_log = td_path / "pids.log"
            spawner = _write_exec(
                td_path / "startup_spawner.sh",
                f"#!/bin/bash\n"
                f"echo $$ >> {pids_log}\n"
                f"sleep 30 &\n"
                f"echo $! >> {pids_log}\n"
                f"wait\n",
            )
            qml = f"""
import QtQuick
import Quickshell

ShellRoot {{
  id: root
  property int completedCount: 0
  property int round: 0

  BoundedProcess {{
    id: bp
    maxBytes: 1024
    timeoutMs: 5000
    killDelayMs: 1000
    onCompleted: root.completedCount += 1
  }}

  Timer {{
    id: cancelTimer
    repeat: false
    onTriggered: {{
      bp.cancel()
      nextRoundTimer.start()
    }}
  }}

  Timer {{
    id: nextRoundTimer
    interval: 120
    repeat: false
    onTriggered: {{
      root.round += 1
      if (root.round >= 4) {{
        settleTimer.start()
        return
      }}
      bp.startCommand(["{spawner}"], true)
      cancelTimer.interval = root.round === 1 ? 1 : (root.round === 2 ? 15 : 40)
      cancelTimer.start()
    }}
  }}

  Timer {{
    id: settleTimer
    interval: 600
    repeat: false
    onTriggered: {{
      console.log("TEST_RESULT=" + JSON.stringify({{ completedCount: root.completedCount, busy: bp.busy }}))
      Qt.quit()
    }}
  }}

  Component.onCompleted: {{
    bp.startCommand(["{spawner}"])
    cancelTimer.interval = 0
    cancelTimer.start()
  }}
}}
"""
            res, _, _ = _run_quickshell(qml)
            self.assertEqual(res["completedCount"], 0)
            self.assertFalse(res["busy"])
            if pids_log.exists():
                for line in pids_log.read_text().splitlines():
                    line = line.strip()
                    if line.isdigit():
                        self.assertTrue(_wait_pid_dead(int(line), timeout=2.0), f"startup-cancelled pid {line} leaked")


@unittest.skipUnless(shutil.which("quickshell"), "requires quickshell")
class CalendarLifecycleHardeningTest(unittest.TestCase):
    def test_backend_exception_reporting_never_leaks_secrets(self):
        secret = "https://private.example.invalid/calendar/SECRET_TOKEN_987654321.ics"
        with tempfile.TemporaryDirectory(prefix="corner-cal-exc-") as td:
            env = dict(os.environ, XDG_CONFIG_HOME=td + "/config", XDG_STATE_HOME=td + "/state")
            # Force an exception containing a secret string via invalid --save-config payload
            # and via accounts.py invalid request.
            res = subprocess.run(
                [sys.executable, str(REPO_ROOT / "calendar_backend" / "fetch-events.py"), "--save-config"],
                input=json.dumps({"not": "a list", "secret": secret}) + "\n",
                text=True,
                capture_output=True,
                env=env,
                timeout=15,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertNotIn(secret, res.stdout)
            self.assertNotIn(secret, res.stderr)
            parsed = json.loads(res.stdout)
            self.assertEqual(parsed["status"], "error")

            res_acc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "calendar_backend" / "accounts.py")],
                input=json.dumps({"action": "add_ics", "name": "Bad", "url": secret}) + "\n",
                text=True,
                capture_output=True,
                env=env,
                timeout=15,
            )
            self.assertNotEqual(res_acc.returncode, 0)
            self.assertNotIn(secret, res_acc.stdout)
            self.assertNotIn(secret, res_acc.stderr)
            parsed_acc = json.loads(res_acc.stdout)
            self.assertEqual(parsed_acc["status"], "error")

    def test_calendar_spawn_fail_payload_clear_cancel_reactivate_and_timeout(self):
        with tempfile.TemporaryDirectory(prefix="corner-cal-qs-") as td:
            td_path = Path(td)
            count_file = td_path / "sync_count.txt"
            pid_file = td_path / "hang.pid"
            # Script 1: slow on first invocation (exits 0 after 200ms), fast success on second.
            toggle_script = td_path / "toggle_sync.py"
            toggle_script.write_text(
                f"import json, pathlib, sys, time\n"
                f"p = pathlib.Path({str(count_file)!r})\n"
                f"n = int(p.read_text()) + 1 if p.exists() else 1\n"
                f"p.write_text(str(n))\n"
                f"if n == 1:\n"
                f"    time.sleep(0.35)\n"
                f"print(json.dumps({{'status': 'success', 'sourceStatuses': [{{'id': 'c1', 'status': 'ok'}}]}}))\n",
                encoding="utf-8",
            )
            # Script 2: ignores SIGTERM to verify timeout + SIGKILL escalation.
            hang_script = td_path / "hang_sync.py"
            hang_script.write_text(
                f"import os, pathlib, signal, time\n"
                f"signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()))\n"
                f"time.sleep(30)\n",
                encoding="utf-8",
            )
            # Script 3: emits oversized stdout (> maxReplyBytes)
            big_script = td_path / "big_sync.py"
            big_script.write_text(
                "import json; print(json.dumps({'status': 'success', 'pad': 'A' * 2048}))\n",
                encoding="utf-8",
            )

            qml = f"""
import QtQuick
import Quickshell
import "calendar" as Calendar

ShellRoot {{
  id: root
  property var results: ({{}})
  property int phase: 0

  Calendar.Backend {{
    id: backend
    enabled: false
    maxReplyBytes: 512
    syncTimeoutMs: 350
    killDelayMs: 250
    scriptPath: "{toggle_script}"
    onAccountResultSerialChanged: {{
      if (root.phase === 1) {{
        root.results.spawnFail = {{
          succeeded: backend.accountResultSucceeded,
          payloadAfter: backend.accountPayload,
          message: backend.accountMessage,
          busy: backend.accountBusy
        }}
        // Phase 2: rapid disable/re-enable while sync is running.
        backend.pythonBinary = "python3"
        root.phase = 2
        backend.enabled = true
        backend.refresh()
        toggleTimer.start()
      }}
    }}
    onSyncingChanged: {{
      if (!backend.syncing && root.phase === 3) {{
        // Wait a tick for pendingSyncRefresh to drain and finish.
        phase3Check.restart()
      }} else if (!backend.syncing && root.phase === 4) {{
        root.results.oversized = {{ failed: backend.failed, failureCount: backend.failureCount }}
        root.phase = 5
        backend.scriptPath = "{hang_script}"
        backend.refresh()
        timeoutWatch.start()
      }}
    }}
  }}

  Timer {{
    id: toggleTimer
    interval: 80
    repeat: false
    onTriggered: {{
      // Disable then immediately re-enable while sync #1 is shutting down.
      backend.enabled = false
      root.results.afterDisableFailed = backend.failed
      root.results.afterDisableFailureCount = backend.failureCount
      root.phase = 3
      backend.enabled = true
      backend.refresh()
    }}
  }}

  Timer {{
    id: phase3Check
    interval: 250
    repeat: false
    onTriggered: {{
      if (backend.syncing) {{
        phase3Check.restart()
        return
      }}
      root.results.rapidReenable = {{
        failed: backend.failed,
        failureCount: backend.failureCount,
        sourceCount: backend.sourceStatuses.length
      }}
      root.phase = 4
      backend.scriptPath = "{big_script}"
      backend.refresh()
    }}
  }}

  Timer {{
    id: timeoutWatch
    interval: 900
    repeat: false
    onTriggered: {{
      root.results.timeout = {{
        failed: backend.failed,
        failureCount: backend.failureCount,
        syncing: backend.syncing
      }}
      console.log("TEST_RESULT=" + JSON.stringify(root.results))
      Qt.quit()
    }}
  }}

  Component.onCompleted: {{
    // Phase 1: spawn failure on accountRequest with sensitive password payload.
    root.phase = 1
    backend.pythonBinary = "/nonexistent/python3-missing"
    backend.accountRequest("add_caldav", {{ username: "alice", password: "TOP_SECRET_PASSWORD" }})
  }}
}}
"""
            res, _, _ = _run_quickshell(qml)
            self.assertFalse(res["spawnFail"]["succeeded"])
            self.assertEqual(res["spawnFail"]["payloadAfter"], "")
            self.assertFalse(res["spawnFail"]["busy"])
            self.assertFalse(res["afterDisableFailed"])
            self.assertEqual(res["afterDisableFailureCount"], 0)
            self.assertFalse(res["rapidReenable"]["failed"])
            self.assertEqual(res["rapidReenable"]["sourceCount"], 1)
            self.assertGreaterEqual(int(count_file.read_text().strip()), 2)
            self.assertTrue(res["oversized"]["failed"])
            self.assertTrue(res["timeout"]["failed"])
            self.assertFalse(res["timeout"]["syncing"])
            self.assertTrue(pid_file.exists())
            self.assertTrue(_wait_pid_dead(int(pid_file.read_text().strip()), timeout=2.0))


class AgentsBoundedIoSignalSafetyTest(unittest.TestCase):
    def test_run_update_sigterm_cleans_process_group_without_orphans(self):
        with tempfile.TemporaryDirectory(prefix="corner-agent-pg-") as td:
            td_path = Path(td)
            bin_dir = td_path / "bin"
            bin_dir.mkdir()
            child_pid_file = td_path / "child.pid"
            grand_pid_file = td_path / "grand.pid"
            _write_exec(
                bin_dir / "omarchy-agent-usage-update",
                f"#!/bin/bash\n"
                f"echo $$ > {child_pid_file}\n"
                f"sleep 30 &\n"
                f"echo $! > {grand_pid_file}\n"
                f"wait\n",
            )
            env = dict(os.environ, PATH=f"{bin_dir}:{os.environ.get('PATH', '')}")
            proc = subprocess.Popen(
                [sys.executable, str(REPO_ROOT / "agents" / "bounded_io.py"), "run-update"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            try:
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline and (not child_pid_file.exists() or not grand_pid_file.exists()):
                    time.sleep(0.02)
                self.assertTrue(child_pid_file.exists() and grand_pid_file.exists())
                child_pid = int(child_pid_file.read_text().strip())
                grand_pid = int(grand_pid_file.read_text().strip())

                proc.send_signal(signal.SIGTERM)
                out, _err = proc.communicate(timeout=4)
                self.assertEqual(proc.returncode, 0)
                parsed = json.loads(out.decode("utf-8"))
                self.assertFalse(parsed["ok"])
                self.assertEqual(parsed["exitCode"], 128 + signal.SIGTERM)
                self.assertTrue(_wait_pid_dead(child_pid, timeout=2.0), "child leaked")
                self.assertTrue(_wait_pid_dead(grand_pid, timeout=2.0), "grandchild leaked")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2)

    def test_run_add_sigterm_cleans_process_group_without_orphans(self):
        with tempfile.TemporaryDirectory(prefix="corner-agent-add-pg-") as td:
            td_path = Path(td)
            bin_dir = td_path / "bin"
            bin_dir.mkdir()
            child_pid_file = td_path / "child.pid"
            grand_pid_file = td_path / "grand.pid"
            _write_exec(
                bin_dir / "omarchy-agent-account-add",
                f"#!/bin/bash\n"
                f"echo $$ > {child_pid_file}\n"
                f"sleep 30 &\n"
                f"echo $! > {grand_pid_file}\n"
                f"echo '@@omarchy status Sign in to Codex in the browser window that opens.'\n"
                f"wait\n",
            )
            env = dict(os.environ, PATH=f"{bin_dir}:{os.environ.get('PATH', '')}")
            proc = subprocess.Popen(
                [sys.executable, str(REPO_ROOT / "agents" / "bounded_io.py"), "run-add", "codex"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            try:
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline and (not child_pid_file.exists() or not grand_pid_file.exists()):
                    time.sleep(0.02)
                self.assertTrue(child_pid_file.exists() and grand_pid_file.exists())
                child_pid = int(child_pid_file.read_text().strip())
                grand_pid = int(grand_pid_file.read_text().strip())

                proc.send_signal(signal.SIGTERM)
                proc.communicate(timeout=4)
                self.assertEqual(proc.returncode, 128 + signal.SIGTERM)
                self.assertTrue(_wait_pid_dead(child_pid, timeout=2.0), "add child leaked")
                self.assertTrue(_wait_pid_dead(grand_pid, timeout=2.0), "add grandchild leaked")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2)

    def test_run_add_sigterm_after_stdout_close_cleans_group_promptly(self):
        with tempfile.TemporaryDirectory(prefix="corner-agent-eof-wait-") as td:
            td_path = Path(td)
            bin_dir = td_path / "bin"
            bin_dir.mkdir()
            child_pid_file = td_path / "child.pid"
            grand_pid_file = td_path / "grand.pid"
            closed_marker = td_path / "closed.marker"
            # Emits a status line, spawns a grandchild, closes stdout while staying alive.
            _write_exec(
                bin_dir / "omarchy-agent-account-add",
                f"#!/bin/bash\n"
                f"echo $$ > {child_pid_file}\n"
                f"sleep 30 &\n"
                f"echo $! > {grand_pid_file}\n"
                f"echo '@@omarchy status Sign in to Codex in the browser window that opens.'\n"
                f"exec 1>&-\n"
                f"touch {closed_marker}\n"
                f"wait\n",
            )
            env = dict(os.environ, PATH=f"{bin_dir}:{os.environ.get('PATH', '')}")
            proc = subprocess.Popen(
                [sys.executable, str(REPO_ROOT / "agents" / "bounded_io.py"), "run-add", "codex"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            try:
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline and not closed_marker.exists():
                    time.sleep(0.02)
                self.assertTrue(closed_marker.exists())
                # Give bounded_io.py a moment to see stdout EOF and enter its final wait loop.
                time.sleep(0.15)
                child_pid = int(child_pid_file.read_text().strip())
                grand_pid = int(grand_pid_file.read_text().strip())

                t0 = time.monotonic()
                proc.send_signal(signal.SIGTERM)
                proc.communicate(timeout=3)
                elapsed = time.monotonic() - t0
                self.assertEqual(proc.returncode, 128 + signal.SIGTERM)
                self.assertLess(elapsed, 2.5, "SIGTERM after stdout close must cancel promptly")
                self.assertTrue(_wait_pid_dead(child_pid, timeout=2.0), "post-EOF add child leaked")
                self.assertTrue(_wait_pid_dead(grand_pid, timeout=2.0), "post-EOF add grandchild leaked")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2)


@unittest.skipUnless(shutil.which("quickshell"), "requires quickshell")
class AgentsBackendLifecycleTest(unittest.TestCase):
    def test_single_sigterm_on_disable_and_bounded_sigkill_escalation(self):
        with tempfile.TemporaryDirectory(prefix="corner-agent-term-") as td:
            td_path = Path(td)
            bin_dir = td_path / "bin"
            bin_dir.mkdir()
            term_count_file = td_path / "term_count.txt"
            stubborn_pid_file = td_path / "stubborn.pid"
            # Fake update binary: counts SIGTERM deliveries and refuses to exit on TERM
            # so we verify BOTH (a) exactly 1 SIGTERM sent by Backend.qml and
            # (b) bounded SIGKILL escalation kills it!
            _write_exec(
                bin_dir / "omarchy-agent-usage-update",
                f"#!/bin/bash\n"
                f"count=0\n"
                f"echo $$ > {stubborn_pid_file}\n"
                f"trap 'count=$((count+1)); echo $count > {term_count_file}' TERM\n"
                f"while true; do sleep 0.2; done\n",
            )
            qml = f"""
import QtQuick
import Quickshell
import "agents" as Agents

ShellRoot {{
  id: root
  property bool disabledOnce: false

  Agents.Backend {{
    id: backend
    enabled: true
    processKillDelayMs: 1500
    onActiveChanged: {{
      if (backend.active && !root.disabledOnce) {{
        waitStartTimer.start()
      }}
    }}
  }}

  Timer {{
    id: waitStartTimer
    interval: 350
    repeat: false
    onTriggered: {{
      root.disabledOnce = true
      // Disabling while active must send SIGTERM once (not twice) and escalate to SIGKILL.
      backend.enabled = false
      verifyTimer.start()
    }}
  }}

  Timer {{
    id: verifyTimer
    interval: 1400
    repeat: false
    onTriggered: {{
      console.log("TEST_RESULT=" + JSON.stringify({{
        enabled: backend.enabled,
        active: backend.active,
        refreshing: backend.refreshing
      }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, _, _ = _run_quickshell(qml, bin_dir=bin_dir)
            self.assertFalse(res["enabled"])
            self.assertFalse(res["active"])
            self.assertFalse(res["refreshing"])
            self.assertTrue(stubborn_pid_file.exists())
            stubborn_pid = int(stubborn_pid_file.read_text().strip())
            self.assertTrue(_wait_pid_dead(stubborn_pid, timeout=2.0), "Stubborn agent child must be SIGKILLed")
            if term_count_file.exists():
                self.assertEqual(int(term_count_file.read_text().strip()), 1, "Must not send duplicate SIGTERM")

    def test_rapid_deactivation_reactivation_resumes_pending_work(self):
        with tempfile.TemporaryDirectory(prefix="corner-agent-reactivate-") as td:
            td_path = Path(td)
            bin_dir = td_path / "bin"
            bin_dir.mkdir()
            calls_file = td_path / "update_calls.txt"
            usage_dir = td_path / "state" / "omarchy" / "agents" / "usage"
            usage_dir.mkdir(parents=True)
            (usage_dir / "codex.json").write_text(
                json.dumps({
                    "name": "Codex",
                    "plan": "plus",
                    "updatedAt": "2026-12-08T19:00:00Z",
                    "windows": [{"id": "5h", "label": "5h", "usedPercent": 25}],
                }),
                encoding="utf-8",
            )
            _write_exec(
                bin_dir / "omarchy-agent-usage-update",
                f"#!/bin/bash\n"
                f"n=0; [ -f {calls_file} ] && n=$(cat {calls_file})\n"
                f"n=$((n + 1)); echo $n > {calls_file}\n"
                f"if [ \"$n\" -eq 1 ]; then sleep 2; fi\n"
                f"exit 0\n",
            )
            qml = f"""
import QtQuick
import Quickshell
import "agents" as Agents

ShellRoot {{
  id: root
  property bool cycled: false
  property bool done: false

  Agents.Backend {{
    id: backend
    enabled: true
    processKillDelayMs: 1200
    onActiveChanged: {{
      if (backend.active && !root.cycled) {{
        cycleTimer.start()
      }}
    }}
    onDataRevisionChanged: {{
      if (root.cycled && backend.active && backend.dataRevision > 0 && !root.done) {{
        root.done = true
        finishDelay.start()
      }}
    }}
  }}

  Timer {{
    id: cycleTimer
    interval: 150
    repeat: false
    onTriggered: {{
      root.cycled = true
      backend.enabled = false
      backend.enabled = true
    }}
  }}

  Timer {{
    id: finishDelay
    interval: 250
    repeat: false
    onTriggered: {{
      console.log("TEST_RESULT=" + JSON.stringify({{
        enabled: backend.enabled,
        active: backend.active,
        recordCount: Object.keys(backend.recordsById || {{}}).length,
        dataRevision: backend.dataRevision
      }}))
      Qt.quit()
    }}
  }}

  Timer {{
    interval: 6000
    running: true
    repeat: false
    onTriggered: {{
      console.log("TEST_RESULT=" + JSON.stringify({{
        timedOut: true,
        enabled: backend.enabled,
        active: backend.active,
        providerCount: backend.enabledProviders.length
      }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, _, _ = _run_quickshell(qml, bin_dir=bin_dir, extra_env={"XDG_STATE_HOME": str(td_path / "state")})
            self.assertFalse(res.get("timedOut", False))
            self.assertTrue(res["enabled"])
            self.assertTrue(res["active"])
            self.assertGreaterEqual(res["recordCount"], 1)
            self.assertGreaterEqual(int(calls_file.read_text().strip()), 2)


@unittest.skipUnless(shutil.which("quickshell"), "requires quickshell")
class NetworkAudioPowerHardeningTest(unittest.TestCase):
    def test_network_actionproc_has_no_unused_collectors_and_panels_preserve_lkg_state(self):
        # Static verification: network/Panel.qml actionProc has no unused StdioCollectors.
        net_src = (REPO_ROOT / "network" / "Panel.qml").read_text(encoding="utf-8")
        self.assertNotIn("actionStdout", net_src)
        self.assertNotIn("actionStderr", net_src)

        # Runtime Quickshell test: verify Enterprise Wi-Fi script rejects multiline/empty,
        # and verify BoundedProcess-backed state preserves last-known-good on failure/cancel.
        with tempfile.TemporaryDirectory(prefix="corner-nap-") as td:
            td_path = Path(td)
            bin_dir = td_path / "bin"
            bin_dir.mkdir()
            dns_mode = td_path / "dns_mode.txt"
            dns_mode.write_text("ok")
            _write_exec(
                bin_dir / "fake-dns",
                f"#!/bin/bash\n"
                f"mode=$(cat {dns_mode})\n"
                f"if [ \"$mode\" = ok ]; then echo Cloudflare; exit 0; fi\n"
                f"echo ''; exit 1\n",
            )
            qml = f"""
import QtQuick
import Quickshell
import "network/Model.js" as NetModel

ShellRoot {{
  id: root
  property string dnsProvider: "DHCP"
  property int stage: 0
  property var results: ({{}})

  BoundedProcess {{
    id: dnsProc
    maxBytes: 4096
    timeoutMs: 1000
    onCompleted: function(ok, output) {{
      if (ok) {{
        var val = String(output || "").trim()
        root.dnsProvider = val || "DHCP"
      }}
      if (root.stage === 1) {{
        root.results.afterOk = root.dnsProvider
        root.stage = 2
        // Now make command fail; dnsProvider must stay "Cloudflare" (not reset to "DHCP")!
        flipMode.running = true
      }} else if (root.stage === 2) {{
        root.results.afterFail = root.dnsProvider
        root.results.multilineValid = NetModel.validateEnterpriseCredentials("Corp", "alice", "p1\\np2").ok
        root.results.validCreds = NetModel.validateEnterpriseCredentials("Corp", "alice", "p1p2").ok
        console.log("TEST_RESULT=" + JSON.stringify(root.results))
        Qt.quit()
      }}
    }}
  }}

  BoundedProcess {{
    id: flipMode
    wrapStdoutBound: false
    command: ["sh", "-c", "echo fail > {dns_mode}"]
    onExited: dnsProc.startCommand(["fake-dns"])
  }}

  Component.onCompleted: {{
    root.stage = 1
    dnsProc.startCommand(["fake-dns"])
  }}
}}
"""
            res, _, _ = _run_quickshell(qml, bin_dir=bin_dir)
            self.assertEqual(res["afterOk"], "Cloudflare")
            self.assertEqual(res["afterFail"], "Cloudflare")
            self.assertFalse(res["multilineValid"])
            self.assertTrue(res["validCreds"])

    def test_enterprise_connect_script_stdin_secret_and_failure_cleanup(self):
        script = subprocess.check_output(
            ["node", "-e", "const M = require('./network/Model.js'); process.stdout.write(M.enterpriseConnectScript);"],
            cwd=REPO_ROOT,
            text=True,
        )
        with tempfile.TemporaryDirectory(prefix="corner-eap-") as td:
            td_path = Path(td)
            bin_dir = td_path / "bin"
            bin_dir.mkdir()
            log_file = td_path / "nmcli.log"
            mode_file = td_path / "mode.txt"
            _write_exec(bin_dir / "uuidgen", "#!/bin/sh\necho 11111111-2222-3333-4444-555555555555\n")
            _write_exec(
                bin_dir / "nmcli",
                f"#!/bin/bash\n"
                f"echo \"ARGV:$*\" >> {log_file}\n"
                f"if [ \"$1\" = connection ] && [ \"$2\" = edit ]; then\n"
                f"  cat >> {log_file}\n"
                f"fi\n"
                f"if [ \"$1\" = connection ] && [ \"$2\" = up ] && [ \"$(cat {mode_file})\" = fail ]; then\n"
                f"  exit 4\n"
                f"fi\n"
                f"exit 0\n",
            )
            env = dict(os.environ, PATH=f"{bin_dir}:{os.environ.get('PATH', '')}")

            # 1. Success path: password sent via stdin to nmcli edit, never in argv.
            mode_file.write_text("ok")
            r_ok = subprocess.run(
                ["bash", "-c", script, "nmcli-eap", "CorpWiFi", "alice@corp"],
                input="s3cr3t-pass\n",
                text=True,
                capture_output=True,
                env=env,
                timeout=10,
            )
            self.assertEqual(r_ok.returncode, 0)
            logged = log_file.read_text()
            for line in logged.splitlines():
                if line.startswith("ARGV:"):
                    self.assertNotIn("s3cr3t-pass", line)
            self.assertIn("set 802-1x.password s3cr3t-pass", logged)

            # 2. Failure path: connection up fails -> profile UUID is deleted.
            log_file.write_text("")
            mode_file.write_text("fail")
            r_fail = subprocess.run(
                ["bash", "-c", script, "nmcli-eap", "CorpWiFi", "alice@corp"],
                input="s3cr3t-pass\n",
                text=True,
                capture_output=True,
                env=env,
                timeout=10,
            )
            self.assertNotEqual(r_fail.returncode, 0)
            self.assertIn("ARGV:connection delete uuid 11111111-2222-3333-4444-555555555555", log_file.read_text())

            # 3. CR injection rejected before invoking nmcli.
            log_file.write_text("")
            r_cr = subprocess.run(
                ["bash", "-c", script, "nmcli-eap", "CorpWiFi", "alice@corp"],
                input="bad\rpass\n",
                text=True,
                capture_output=True,
                env=env,
                timeout=10,
            )
            self.assertNotEqual(r_cr.returncode, 0)
            self.assertEqual(log_file.read_text(), "")

    def test_enterprise_connect_cancellation_cleans_partial_profile_and_kills_nmcli(self):
        script = subprocess.check_output(
            ["node", "-e", "const M = require('./network/Model.js'); process.stdout.write(M.enterpriseConnectScript);"],
            cwd=REPO_ROOT,
            text=True,
        )
        with tempfile.TemporaryDirectory(prefix="corner-eap-cancel-") as td:
            td_path = Path(td)
            bin_dir = td_path / "bin"
            bin_dir.mkdir()
            log_file = td_path / "nmcli.log"
            nmcli_pid_file = td_path / "nmcli.pid"
            desc_pid_file = td_path / "desc.pid"
            new_uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
            preexisting_uuid = "99999999-8888-7777-6666-555555555555"
            profiles_file = td_path / "profiles.txt"
            profiles_file.write_text(preexisting_uuid + "\n")

            _write_exec(bin_dir / "uuidgen", f"#!/bin/sh\necho {new_uuid}\n")
            _write_exec(
                bin_dir / "nmcli",
                f"#!/bin/bash\n"
                f"echo \"ARGV:$*\" >> {log_file}\n"
                f"if [ \"$1\" = connection ] && [ \"$2\" = add ]; then\n"
                f"  echo {new_uuid} >> {profiles_file}\n"
                f"  exit 0\n"
                f"fi\n"
                f"if [ \"$1\" = connection ] && [ \"$2\" = edit ]; then\n"
                f"  cat >/dev/null\n"
                f"  exit 0\n"
                f"fi\n"
                f"if [ \"$1\" = connection ] && [ \"$2\" = delete ]; then\n"
                f"  target=\"$4\"\n"
                f"  grep -vx \"$target\" {profiles_file} > {profiles_file}.tmp || true\n"
                f"  mv {profiles_file}.tmp {profiles_file}\n"
                f"  exit 0\n"
                f"fi\n"
                f"if [ \"$1\" = connection ] && [ \"$2\" = up ]; then\n"
                f"  trap '' TERM\n"
                f"  echo $$ > {nmcli_pid_file}\n"
                f"  (trap '' TERM; sleep 30) &\n"
                f"  echo $! > {desc_pid_file}\n"
                f"  wait\n"
                f"fi\n"
                f"exit 0\n",
            )
            env = dict(os.environ, PATH=f"{bin_dir}:{os.environ.get('PATH', '')}")
            proc = subprocess.Popen(
                ["bash", "-c", script, "nmcli-eap", "CorpWiFi", "alice@corp"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            try:
                proc.stdin.write(b"s3cr3t-pass\n")
                proc.stdin.flush()
                proc.stdin.close()
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline and (not nmcli_pid_file.exists() or not desc_pid_file.exists()):
                    time.sleep(0.02)
                self.assertTrue(nmcli_pid_file.exists() and desc_pid_file.exists())
                nmcli_pid = int(nmcli_pid_file.read_text().strip())
                desc_pid = int(desc_pid_file.read_text().strip())

                proc.send_signal(signal.SIGTERM)
                proc.communicate(timeout=4)
                self.assertEqual(proc.returncode, 143)
                self.assertTrue(_wait_pid_dead(nmcli_pid, timeout=2.0), "nmcli child leaked on cancel")
                self.assertTrue(_wait_pid_dead(desc_pid, timeout=2.0), "nmcli descendant leaked on cancel")
                remaining = [line.strip() for line in profiles_file.read_text().splitlines() if line.strip()]
                self.assertNotIn(new_uuid, remaining, "partial profile must be deleted on cancel")
                self.assertIn(preexisting_uuid, remaining, "pre-existing profile must never be deleted")
                self.assertIn(f"ARGV:connection delete uuid {new_uuid}", log_file.read_text())
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2)


if __name__ == "__main__":
    unittest.main()
