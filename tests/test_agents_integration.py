#!/usr/bin/env python3
"""Production integration tests for Corner's Omarchy Agents integration.

Tests both agents/bounded_io.py (pre-buffering byte/file/line limits, FIFO/symlink
defenses, credential redaction) and headless Quickshell scenarios running the
production agents/Backend.qml, agents/Panel.qml, island/ControlCenter.qml, and
SettingsPanel.qml components.
"""

import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BOUNDED_IO = REPO_ROOT / "agents" / "bounded_io.py"
AGENTS_DIR = REPO_ROOT / "agents"


def is_pid_running(pid):
    """Return True if pid exists and is not a dead zombie ('Z')."""
    stat_path = Path(f"/proc/{pid}/stat")
    try:
        content = stat_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    rparen = content.rfind(")")
    if rparen == -1 or rparen + 2 >= len(content):
        return False
    state = content[rparen + 2]
    return state not in ("Z", "X", "x")


def write_executable(path, content):
    path = Path(path)
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return str(path)


def pad_json_to_bytes(obj, target_bytes):
    raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    if len(raw) > target_bytes:
        raise ValueError(f"Base payload ({len(raw)} bytes) exceeds {target_bytes}")
    return raw + (b" " * (target_bytes - len(raw)))


def sample_record(agent_id, name, percent=0.45, resets_at="2099-01-01T00:00:00Z", **extra):
    rec = {
        "id": agent_id,
        "name": name,
        "ready": True,
        "tierLabel": "pro",
        "limits": [{"label": "Session (5-hour)", "percent": percent, "resetsAt": resets_at}],
        "todayPrompts": 12,
        "todaySessions": 3,
        "todayTotalTokens": 24000,
        "recentDays": [{"date": "2026-12-06", "messageCount": 24000}],
        "totalPrompts": 50,
        "totalSessions": 10,
        "activeDays": 5,
        "modelUsage": {"claude-sonnet-4-5": {"inputTokens": 18000, "outputTokens": 6000}},
    }
    rec.update(extra)
    return rec


def create_quickshell_harness(temp_dir, shell_qml_content, extra_bin_dir=None, include_system_omarchy=False, i18n_strings=None):
    root = Path(temp_dir)
    qs_dir = root / "qs"
    home_dir = root / "home"
    state_dir = root / "state"
    config_dir = root / "config"
    runtime_dir = root / "runtime"
    for d in (qs_dir / "Commons", qs_dir / "Ui", home_dir, state_dir, config_dir, runtime_dir):
        d.mkdir(parents=True, exist_ok=True)
    runtime_dir.chmod(0o700)

    # Link production Corner files/dirs so QML imports resolve directly to repo sources.
    for name in ("agents", "island", "music", "Settings.js", "SettingsPanel.qml"):
        os.symlink(REPO_ROOT / name, qs_dir / name)

    # Minimal Commons & Ui stubs matching Omarchy 4.5 host contracts.
    (qs_dir / "Commons" / "qmldir").write_text(
        "singleton Color 1.0 Color.qml\n"
        "singleton Style 1.0 Style.qml\n"
        "singleton I18n 1.0 I18n.qml\n",
        encoding="utf-8",
    )
    (qs_dir / "Commons" / "Color.qml").write_text(
        "pragma Singleton\nimport QtQuick\nQtObject {\n"
        "  property color foreground: '#cdd6f4'\n"
        "  property color background: '#1e1e2e'\n"
        "  property color accent: '#89b4fa'\n"
        "  property color urgent: '#f38ba8'\n"
        "  property var popups: ({ background: '#1e1e2e' })\n"
        "}\n",
        encoding="utf-8",
    )
    (qs_dir / "Commons" / "Style.qml").write_text(
        "pragma Singleton\nimport QtQuick\nQtObject {\n"
        "  property int cornerRadius: 8\n"
        "  property int hoverBorderWidth: 1\n"
        "  property var font: ({ family: 'sans-serif', display: 24, heading: 16, body: 13, bodySmall: 12, caption: 11 })\n"
        "  property var spacing: ({ sm: 6, md: 10, controlHeight: 28 })\n"
        "  function space(n) { return n }\n"
        "  function duration(ms) { return 0 }\n"
        "  function selectedFillFor(fg, ac) { return Qt.rgba(fg.r, fg.g, fg.b, 0.14) }\n"
        "}\n",
        encoding="utf-8",
    )
    catalog = i18n_strings if isinstance(i18n_strings, dict) else {"agents.title": "Agents"}
    (qs_dir / "Commons" / "I18n.qml").write_text(
        "pragma Singleton\nimport QtQuick\nQtObject {\n"
        "  property string formatLocale: 'en_US'\n"
        f"  property var strings: ({json.dumps(catalog)})\n"
        "  function t(key) {\n"
        "    var v = strings[key]\n"
        "    if (v && typeof v === 'object') v = v.other\n"
        "    return (typeof v === 'string' && v.length > 0) ? v : String(key)\n"
        "  }\n"
        "  function tn(key, n) {\n"
        "    var v = strings[key]\n"
        "    if (v && typeof v === 'object') {\n"
        "      var picked = Number(n) === 1 ? v.one : v.other\n"
        "      if (typeof picked === 'string' && picked.length > 0) return picked\n"
        "    }\n"
        "    if (typeof v === 'string' && v.length > 0) return v\n"
        "    return String(key) + ':' + n\n"
        "  }\n"
        "  function formatNumber(n, d) { return d === undefined ? String(Math.round(Number(n))) : Number(n).toFixed(d) }\n"
        "}\n",
        encoding="utf-8",
    )

    (qs_dir / "Ui" / "qmldir").write_text(
        "Panel 1.0 Panel.qml\n"
        "PanelKeyCatcher 1.0 PanelKeyCatcher.qml\n"
        "PanelHero 1.0 PanelHero.qml\n"
        "PanelSeparator 1.0 PanelSeparator.qml\n"
        "PanelSectionHeader 1.0 PanelSectionHeader.qml\n"
        "PanelToolTip 1.0 PanelToolTip.qml\n"
        "CursorSurface 1.0 CursorSurface.qml\n"
        "TextField 1.0 TextField.qml\n",
        encoding="utf-8",
    )
    (qs_dir / "Ui" / "Panel.qml").write_text(
        "import QtQuick\nItem {\n"
        "  id: root\n"
        "  property QtObject bar: null\n"
        "  property string moduleName: ''\n"
        "  property var settings: ({})\n"
        "  property string ipcTarget: ''\n"
        "  property bool manageIpc: true\n"
        "  property alias controller: ctrl\n"
        "  readonly property bool opened: ctrl.open\n"
        "  QtObject {\n"
        "    id: ctrl\n"
        "    property bool open: false\n"
        "    function show() { open = true }\n"
        "    function hide() { open = false }\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    (qs_dir / "Ui" / "PanelKeyCatcher.qml").write_text(
        "import QtQuick\nFocusScope {\n"
        "  property bool reorderable: false\n"
        "  signal reorderRequested(int dy)\n"
        "  signal moveRequested(int dx, int dy)\n"
        "  signal activateRequested()\n"
        "  signal closeRequested()\n"
        "  signal textKey(string t)\n"
        "}\n",
        encoding="utf-8",
    )
    (qs_dir / "Ui" / "PanelHero.qml").write_text(
        "import QtQuick\nItem {\n"
        "  property string title: ''\n"
        "  property string meta: ''\n"
        "  property color foreground: '#cdd6f4'\n"
        "  property string fontFamily: 'sans-serif'\n"
        "  property real metaOpacity: 1.0\n"
        "  property Component iconComponent: null\n"
        "  property Component trailingControl: null\n"
        "  implicitHeight: 40\n"
        "}\n",
        encoding="utf-8",
    )
    (qs_dir / "Ui" / "PanelSeparator.qml").write_text(
        "import QtQuick\nRectangle { property color foreground: '#cdd6f4'; width: parent ? parent.width : 0; height: 1 }\n",
        encoding="utf-8",
    )
    (qs_dir / "Ui" / "PanelSectionHeader.qml").write_text(
        "import QtQuick\nText { property color foreground: '#cdd6f4'; property string fontFamily: 'sans-serif'; textFormat: Text.PlainText }\n",
        encoding="utf-8",
    )
    (qs_dir / "Ui" / "PanelToolTip.qml").write_text(
        "import QtQuick\nItem { property string text: ''; property real leftPadding: 0; property real rightPadding: 0; property real implicitContentWidth: 0; visible: false }\n",
        encoding="utf-8",
    )
    (qs_dir / "Ui" / "CursorSurface.qml").write_text(
        "import QtQuick\nItem { property bool hasCursor: false; property color foreground: '#cdd6f4' }\n",
        encoding="utf-8",
    )
    (qs_dir / "Ui" / "TextField.qml").write_text(
        "import QtQuick\nTextInput {\n"
        "  property string placeholderText: ''\n"
        "  property color foreground: '#cdd6f4'\n"
        "  property real horizontalPadding: 0\n"
        "  property real verticalPadding: 0\n"
        "}\n",
        encoding="utf-8",
    )

    shell_path = qs_dir / "shell.qml"
    shell_path.write_text(shell_qml_content, encoding="utf-8")

    env = os.environ.copy()
    env["HOME"] = str(home_dir)
    env["XDG_STATE_HOME"] = str(state_dir)
    env["XDG_CONFIG_HOME"] = str(config_dir)
    env["XDG_RUNTIME_DIR"] = str(runtime_dir)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["QT_QPA_PLATFORMTHEME"] = ""
    env["NO_COLOR"] = "1"
    if not include_system_omarchy:
        # Isolate PATH so tests control whether omarchy-agent-* exists.
        isolated_bin = root / "isolated_bin"
        isolated_bin.mkdir(exist_ok=True)
        for tool in ("python3", "sh", "bash"):
            found = shutil.which(tool)
            if found and not (isolated_bin / tool).exists():
                os.symlink(found, isolated_bin / tool)
        parts = []
        if extra_bin_dir:
            parts.append(str(extra_bin_dir))
        parts.append(str(isolated_bin))
        env["PATH"] = os.pathsep.join(parts)
        env["OMARCHY_PATH"] = str(root / "fake_omarchy")
    return shell_path, env, state_dir


def run_quickshell_scenario(qml_source, extra_bin_dir=None, setup_fn=None, timeout=20, i18n_strings=None):
    quickshell_bin = shutil.which("quickshell")
    if not quickshell_bin:
        raise RuntimeError("quickshell not found in PATH")
    with tempfile.TemporaryDirectory(prefix="corner-agents-test-") as td:
        if setup_fn:
            setup_fn(Path(td))
        shell_path, env, state_dir = create_quickshell_harness(
            td,
            qml_source,
            extra_bin_dir=extra_bin_dir,
            i18n_strings=i18n_strings,
        )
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
                f"Quickshell scenario failed (rc={res.returncode})\n"
                f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
            )
        return json.loads(result_line), res.stdout, res.stderr, state_dir


class BoundedIoUnitIntegrationTest(unittest.TestCase):
    def test_read_state_enforces_per_file_aggregate_count_fifo_symlink_and_malformed_limits(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-io-") as td:
            root = Path(td)
            usage_dir = root / "usage"
            usage_dir.mkdir()
            order_path = root / "order.json"

            # Exact 256 KiB valid record is accepted.
            (usage_dir / "exact.json").write_bytes(pad_json_to_bytes(sample_record("exact", "Exact"), 262_144))
            # 256 KiB + 1 byte is rejected before buffering.
            (usage_dir / "over1.json").write_bytes(pad_json_to_bytes(sample_record("over1", "Over1"), 262_145))
            # 3 MiB huge file is rejected during reading.
            (usage_dir / "huge.json").write_bytes(b'{"id":"huge","pad":"' + (b"a" * (3 * 1024 * 1024)) + b'"}')
            # Malformed JSON, non-object JSON, NaN JSON, deep nesting.
            (usage_dir / "bad.json").write_text("{not json", encoding="utf-8")
            (usage_dir / "arr.json").write_text("[1,2,3]", encoding="utf-8")
            (usage_dir / "nan.json").write_text('{"id":"nan","todayPrompts":NaN}', encoding="utf-8")
            deep = '{"a":' * 20 + "1" + ("}" * 20)
            (usage_dir / "deep.json").write_text(deep, encoding="utf-8")
            # Invalid filename skipped.
            (usage_dir / "UPPER.json").write_text('{"id":"upper"}', encoding="utf-8")
            # Symlink rejected via O_NOFOLLOW.
            secret_target = root / "outside.json"
            secret_target.write_text(json.dumps(sample_record("sym", "Sym")), encoding="utf-8")
            os.symlink(secret_target, usage_dir / "sym.json")
            # FIFO must not block (O_NONBLOCK + S_ISREG).
            os.mkfifo(usage_dir / "fifo.json")
            # Oversized order.json rejected cleanly.
            order_path.write_bytes(b'["' + (b"a" * 20000) + b'"]')

            res = subprocess.run(
                ["python3", str(BOUNDED_IO), "read-state", str(usage_dir), str(order_path)],
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            payload = json.loads(res.stdout)
            self.assertEqual(list(payload["records"].keys()), ["exact"])
            self.assertEqual(payload["order"], [])
            self.assertGreaterEqual(payload["skippedCount"], 7)

    def test_read_state_enforces_file_count_and_aggregate_limits(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-count-") as td:
            root = Path(td)
            # 1) File count cap (> 64 files)
            many_dir = root / "many"
            many_dir.mkdir()
            for i in range(75):
                aid = f"agent{i:02d}"
                (many_dir / f"{aid}.json").write_text(json.dumps(sample_record(aid, aid)), encoding="utf-8")
            res = subprocess.run(
                ["python3", str(BOUNDED_IO), "read-state", str(many_dir), str(root / "order.json")],
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(res.returncode, 0)
            payload = json.loads(res.stdout)
            self.assertEqual(len(payload["records"]), 64)
            self.assertTrue(payload["truncated"])

            # 2) Aggregate byte cap (2 MiB across 12 x 220 KiB files)
            agg_dir = root / "agg"
            agg_dir.mkdir()
            for i in range(12):
                aid = f"big{i:02d}"
                (agg_dir / f"{aid}.json").write_bytes(pad_json_to_bytes(sample_record(aid, aid), 220_000))
            res2 = subprocess.run(
                ["python3", str(BOUNDED_IO), "read-state", str(agg_dir), str(root / "order.json")],
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(res2.returncode, 0)
            payload2 = json.loads(res2.stdout)
            self.assertTrue(payload2["truncated"])
            # 2 MiB / 220,000 bytes = 9 full files fit before hitting aggregate limit.
            self.assertEqual(len(payload2["records"]), 9)

    def test_sync_snapshots_enforces_per_file_aggregate_and_file_count_limits_during_reading(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-sync-") as td:
            root = Path(td)
            local_snap = json.dumps({"schemaVersion": 1, "deviceId": "this-box", "providers": {}}) + "\n"

            # A. Per-file + FIFO + symlink + malformed
            sync_a = root / "sync_a"
            sync_a.mkdir()
            snap_ok = {"schemaVersion": 1, "deviceId": "peer1", "providers": {"claude": {"todayPrompts": 5}}}
            (sync_a / "peer-exact.json").write_bytes(pad_json_to_bytes(snap_ok, 262_144))
            (sync_a / "peer-over.json").write_bytes(pad_json_to_bytes(snap_ok, 262_145))
            (sync_a / "peer-bad.json").write_text("{corrupt", encoding="utf-8")
            os.mkfifo(sync_a / "peer-fifo.json")
            outside = root / "outside.json"
            outside.write_text(json.dumps(snap_ok), encoding="utf-8")
            os.symlink(outside, sync_a / "peer-sym.json")

            res_a = subprocess.run(
                ["python3", str(BOUNDED_IO), "sync-snapshots", str(sync_a), "this-box.json"],
                input=local_snap,
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(res_a.returncode, 0, res_a.stderr)
            out_a = json.loads(res_a.stdout)
            device_ids = sorted(s["deviceId"] for s in out_a["snapshots"])
            self.assertEqual(device_ids, ["peer1", "this-box"])
            self.assertGreaterEqual(out_a["skippedCount"], 4)

            # B. Aggregate byte cap (1 MiB across 10 x 180 KiB files)
            sync_b = root / "sync_b"
            sync_b.mkdir()
            for i in range(10):
                s = {"schemaVersion": 1, "deviceId": f"dev{i:02d}", "providers": {"claude": {"todayPrompts": 1}}}
                (sync_b / f"dev{i:02d}.json").write_bytes(pad_json_to_bytes(s, 180_000))
            res_b = subprocess.run(
                ["python3", str(BOUNDED_IO), "sync-snapshots", str(sync_b), "zz-local.json"],
                input=local_snap,
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(res_b.returncode, 0)
            out_b = json.loads(res_b.stdout)
            self.assertTrue(out_b["truncated"])
            # 1,048,576 / 180,000 = 5 files max before aggregate cap stops reading.
            self.assertEqual(len(out_b["snapshots"]), 5)

            # C. File count cap (> 64 files)
            sync_c = root / "sync_c"
            sync_c.mkdir()
            for i in range(70):
                s = {"schemaVersion": 1, "deviceId": f"n{i:02d}", "providers": {"claude": {"todayPrompts": 1}}}
                (sync_c / f"n{i:02d}.json").write_text(json.dumps(s), encoding="utf-8")
            res_c = subprocess.run(
                ["python3", str(BOUNDED_IO), "sync-snapshots", str(sync_c), "local.json"],
                input=local_snap,
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(res_c.returncode, 0)
            out_c = json.loads(res_c.stdout)
            self.assertTrue(out_c["truncated"])
            self.assertEqual(len(out_c["snapshots"]), 64)

    def test_sync_rejected_oversized_files_consume_aggregate_budget_dir_scan_and_stdout_cap(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-sync-budget-") as td:
            root = Path(td)
            local_snap = json.dumps({"schemaVersion": 1, "deviceId": "zz-local", "providers": {}}) + "\n"

            # 1) Five oversized 300 KiB files sorted before a small valid file must
            #    exhaust the 1 MiB aggregate budget during reading (4 * 262,145 > 1 MiB).
            sync_over = root / "sync_over"
            sync_over.mkdir()
            snap_ok = {"schemaVersion": 1, "deviceId": "peer", "providers": {"claude": {"todayPrompts": 7}}}
            for i in range(5):
                (sync_over / f"0{i}-over.json").write_bytes(pad_json_to_bytes(snap_ok, 300_000))
            (sync_over / "90-valid.json").write_text(json.dumps(snap_ok), encoding="utf-8")

            res = subprocess.run(
                ["python3", str(BOUNDED_IO), "sync-snapshots", str(sync_over), "zz-local.json"],
                input=local_snap,
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertLessEqual(len(res.stdout.encode("utf-8")), 1_048_576)
            out = json.loads(res.stdout)
            self.assertTrue(out["truncated"])
            self.assertEqual(out["snapshots"], [])
            self.assertEqual(out["skippedCount"], 4)

            # 2) Directory with > MAX_DIR_SCAN_ENTRIES (512) non-JSON entries must bound enumeration.
            sync_many_entries = root / "sync_many_entries"
            sync_many_entries.mkdir()
            for i in range(600):
                (sync_many_entries / f"noise_{i:04d}.txt").write_text("x", encoding="utf-8")
            res2 = subprocess.run(
                ["python3", str(BOUNDED_IO), "sync-snapshots", str(sync_many_entries), "local.json"],
                input=local_snap,
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(res2.returncode, 0, res2.stderr)
            out2 = json.loads(res2.stdout)
            self.assertTrue(out2["truncated"])

            # 3) Serialized stdout cap holds even when JSON contains heavily escaped characters.
            usage_expand = root / "usage_expand"
            usage_expand.mkdir()
            # Compact raw files under 256 KiB each, 10 files total under 2 MiB raw.
            for i in range(10):
                aid = f"esc{i:02d}"
                rec = sample_record(aid, aid, authHelpText=("\\\"" * 20000))
                raw = json.dumps(rec, separators=(",", ":")).encode("utf-8")
                self.assertLessEqual(len(raw), 262_144)
                (usage_expand / f"{aid}.json").write_bytes(raw)
            res3 = subprocess.run(
                ["python3", str(BOUNDED_IO), "read-state", str(usage_expand), str(root / "order.json")],
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(res3.returncode, 0, res3.stderr)
            self.assertLessEqual(len(res3.stdout.encode("utf-8")), 2_097_152)

    def test_run_account_action_validates_args_bounds_stdio_and_handles_failures(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-acct-act-") as td:
            root = Path(td)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            write_executable(
                bin_dir / "omarchy-agent-account-rename",
                """#!/usr/bin/env python3
import sys
# Flood 150 KiB on both stdout and stderr to prove helper drains and bounds stdio.
sys.stdout.write("OUT_" * 40000 + "\\n")
sys.stderr.write("ERR_SECRET_" * 40000 + "\\n")
sys.exit(0 if sys.argv[2] == "good" else 1)
""",
            )
            env = os.environ.copy()
            env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"

            # Invalid argument boundaries rejected with rc=2 before spawning anything.
            for bad_args in (
                ["rename", "openrouter", "good", "Work"],
                ["rename", "claude", "--help", "Work"],
                ["rename", "claude", "../escape", "Work"],
                ["rename", "claude", "good", "-flag"],
                ["rename", "claude", "good", "bad\nname"],
                ["use", "claude", "-x"],
                ["mode", "claude", "turbo"],
            ):
                bad = subprocess.run(
                    ["python3", str(BOUNDED_IO), "run-account-action", *bad_args],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                self.assertEqual(bad.returncode, 2, f"Expected rc=2 for {bad_args}")

            # Valid rename with massive stdout/stderr returns compact bounded JSON.
            ok_res = subprocess.run(
                ["python3", str(BOUNDED_IO), "run-account-action", "rename", "claude", "good", "Team"],
                env=env,
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(ok_res.returncode, 0)
            self.assertLess(len(ok_res.stdout), 512)
            self.assertNotIn("ERR_SECRET_", ok_res.stdout + ok_res.stderr)
            ok_data = json.loads(ok_res.stdout)
            self.assertTrue(ok_data["ok"])
            self.assertEqual(ok_data["exitCode"], 0)

            # Failing command reports ok=False and exitCode=1 cleanly.
            fail_res = subprocess.run(
                ["python3", str(BOUNDED_IO), "run-account-action", "rename", "claude", "missing", "Team"],
                env=env,
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(fail_res.returncode, 0)
            fail_data = json.loads(fail_res.stdout)
            self.assertFalse(fail_data["ok"])
            self.assertEqual(fail_data["exitCode"], 1)

    def test_run_add_allowlists_native_protocol_localized_messages_and_falls_back_on_arbitrary_text(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-sanitize-") as td:
            root = Path(td)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            write_executable(
                bin_dir / "omarchy-agent-account-add",
                """#!/usr/bin/env python3
import sys
# Legitimate native protocol lines (English)
print("@@omarchy status Sign in to Claude in the browser window that opens.", flush=True)
print("https://user:superpass@claude.ai/bad-userinfo", flush=True)
print("https://claude.ai/oauth/authorize?client_id=abc", flush=True)
print("WXYZ-5678", flush=True)
# Unrecognized arbitrary/sensitive lines WITHOUT regex-recognizable prefixes
print("@@omarchy status unprefixed-custom-secret-phrase-98765", flush=True)
print("@@omarchy error raw-unrecognized-password-dump-xyz", flush=True)
# Credential smuggling inside both arbitrary lines and template placeholders
print("@@omarchy error Key sk-ant-api03-SuperSecretKey1234567890 access_token=tok_secret_111", flush=True)
print("@@omarchy done Added Work (access_token=placeholder_secret_555).", flush=True)
# Legitimate native done and duplicate-account error messages
print("@@omarchy error That's Work (user@example.com). Try again, and sign in as the other account in the private window.", flush=True)
print("@@omarchy done Added Work (user@example.com).", flush=True)
""",
            )
            env = os.environ.copy()
            env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
            res = subprocess.run(
                ["python3", str(BOUNDED_IO), "run-add", "claude"],
                input="",
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(res.returncode, 0)
            combined = res.stdout + res.stderr
            for secret in (
                "superpass",
                "unprefixed-custom-secret-phrase-98765",
                "raw-unrecognized-password-dump-xyz",
                "sk-ant-api03-SuperSecretKey1234567890",
                "tok_secret_111",
                "placeholder_secret_555",
            ):
                self.assertNotIn(secret, combined)

            events = [json.loads(line) for line in res.stdout.splitlines() if line.strip()]
            self.assertEqual(
                [e["url"] for e in events if e["type"] == "url"],
                ["https://claude.ai/oauth/authorize?client_id=abc"],
            )
            self.assertEqual([e["code"] for e in events if e["type"] == "code"], ["WXYZ-5678"])

            recognized_texts = [e["text"] for e in events if e["type"] in ("status", "error", "done") and not e.get("fallback")]
            self.assertIn("Sign in to Claude in the browser window that opens.", recognized_texts)
            self.assertIn("Added Work (user@example.com).", recognized_texts)
            self.assertIn(
                "That's Work (user@example.com). Try again, and sign in as the other account in the private window.",
                recognized_texts,
            )

            fallbacks = [e for e in events if e.get("fallback") is True]
            self.assertEqual(len(fallbacks), 4)
            self.assertEqual([e["type"] for e in fallbacks], ["status", "error", "error", "done"])

            # Verify localized native Omarchy catalog support (using a synthetic French catalog)
            fake_omarchy = root / "omarchy"
            fr_dir = fake_omarchy / "default" / "i18n" / "fr"
            fr_dir.mkdir(parents=True)
            (fr_dir / "cli.json").write_text(
                json.dumps({
                    "agents.signInBrowser": "Connectez-vous à %1 dans le navigateur.",
                    "agents.signedIn": "Connecté à %1.",
                }),
                encoding="utf-8",
            )
            lang_file = root / "language"
            lang_file.write_text("fr\n", encoding="utf-8")
            write_executable(
                bin_dir / "omarchy-agent-account-add",
                """#!/usr/bin/env python3
print("@@omarchy status Connectez-vous à Claude dans le navigateur.", flush=True)
print("@@omarchy error secret_non_protocol_fr_string", flush=True)
print("@@omarchy done Connecté à Claude.", flush=True)
""",
            )
            env_fr = env.copy()
            env_fr["OMARCHY_PATH"] = str(fake_omarchy)
            env_fr["OMARCHY_LANGUAGE_FILE"] = str(lang_file)
            res_fr = subprocess.run(
                ["python3", str(BOUNDED_IO), "run-add", "claude"],
                input="",
                env=env_fr,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(res_fr.returncode, 0)
            self.assertNotIn("secret_non_protocol_fr_string", res_fr.stdout + res_fr.stderr)
            fr_events = [json.loads(line) for line in res_fr.stdout.splitlines() if line.strip()]
            self.assertEqual(fr_events[0], {"type": "status", "text": "Connectez-vous à Claude dans le navigateur."})
            self.assertTrue(fr_events[1].get("fallback"))
            self.assertEqual(fr_events[2], {"type": "done", "text": "Connecté à Claude."})

    def test_run_add_bounds_output_filters_secrets_and_forwards_paste_code(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-add-") as td:
            root = Path(td)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            received_file = root / "received_code.txt"
            write_executable(
                bin_dir / "omarchy-agent-account-add",
                f"""#!/usr/bin/env python3
import sys
sys.stderr.write("SECRET_BEARER_STDERR_TOKEN_XYZ\\n")
sys.stderr.flush()
sys.stdout.write("@@omarchy status Opening browser\\n")
sys.stdout.write("Authorization: Bearer SUPER_SECRET_STDOUT_TOKEN_999\\n")
sys.stdout.write("Open https://claude.ai/oauth/test-login to continue\\n")
sys.stdout.write("ABCD-1234\\n")
sys.stdout.write("Please paste code below:\\n")
# Emit an overlong 100 KiB line without newlines, followed by a normal line.
sys.stdout.write("X" * 100000 + "\\n")
sys.stdout.flush()
code = sys.stdin.readline().strip()
open({str(received_file)!r}, "w").write(code)
# Flood 3000 spam lines to prove output cap engages cleanly.
for i in range(3000):
    sys.stdout.write(f"spam line {{i}} SECRET_FLOOD_{{i}}\\n")
sys.stdout.flush()
""",
            )
            env = os.environ.copy()
            env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
            res = subprocess.run(
                ["python3", str(BOUNDED_IO), "run-add", "claude"],
                input="MY-PRIVATE-OAUTH-CODE-777\n",
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(res.returncode, 0)
            self.assertEqual(received_file.read_text(encoding="utf-8"), "MY-PRIVATE-OAUTH-CODE-777")
            # Zero credentials or raw chatter in stdout or stderr.
            combined = res.stdout + res.stderr
            self.assertNotIn("SECRET_BEARER_STDERR_TOKEN_XYZ", combined)
            self.assertNotIn("SUPER_SECRET_STDOUT_TOKEN_999", combined)
            self.assertNotIn("MY-PRIVATE-OAUTH-CODE-777", combined)
            self.assertNotIn("SECRET_FLOOD_", combined)
            self.assertLess(len(res.stdout), 4096)

            events = [json.loads(line) for line in res.stdout.splitlines() if line.strip()]
            types = [e["type"] for e in events]
            self.assertIn("status", types)
            self.assertIn("url", types)
            self.assertIn("code", types)
            self.assertIn("paste", types)
            self.assertEqual([e["code"] for e in events if e["type"] == "code"], ["ABCD-1234"])
            self.assertEqual([e["url"] for e in events if e["type"] == "url"], ["https://claude.ai/oauth/test-login"])

    def test_probe_reports_native_capabilities_without_version_checks(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-probe-") as td:
            root = Path(td)
            python_path = shutil.which("python3")

            def probe_with_bins(names):
                bin_dir = root / ("bin_" + "_".join(sorted(names)) if names else "bin_empty")
                bin_dir.mkdir(exist_ok=True)
                for n in names:
                    write_executable(bin_dir / n, "#!/bin/sh\nexit 0\n")
                env = os.environ.copy()
                env["PATH"] = str(bin_dir)
                res = subprocess.run(
                    [python_path, str(BOUNDED_IO), "probe"],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                return json.loads(res.stdout)

            empty = probe_with_bins([])
            self.assertEqual(
                empty,
                {
                    "available": False,
                    "accountAddAvailable": False,
                    "accountUseAvailable": False,
                    "accountRenameAvailable": False,
                    "accountModeAvailable": False,
                    "accountThresholdAvailable": False,
                    "agentMakeAvailable": False,
                    "agentPromptAvailable": False,
                },
            )

            cap_45 = probe_with_bins([
                "omarchy-agent-usage-update",
                "omarchy-agent-account-add",
                "omarchy-agent-account-use",
                "omarchy-agent-account-rename",
                "omarchy-agent-account-mode",
                "omarchy-agent-prompt",
            ])
            self.assertTrue(cap_45["available"])
            self.assertTrue(cap_45["accountAddAvailable"])
            self.assertTrue(cap_45["accountUseAvailable"])
            self.assertTrue(cap_45["accountRenameAvailable"])
            self.assertTrue(cap_45["accountModeAvailable"])
            self.assertFalse(cap_45["accountThresholdAvailable"])
            self.assertFalse(cap_45["agentMakeAvailable"])
            self.assertTrue(cap_45["agentPromptAvailable"])

            cap_46 = probe_with_bins([
                "omarchy-agent-usage-update",
                "omarchy-agent-account-add",
                "omarchy-agent-account-use",
                "omarchy-agent-account-rename",
                "omarchy-agent-account-threshold",
                "omarchy-agent-make",
                "omarchy-agent-prompt",
            ])
            self.assertTrue(cap_46["available"])
            self.assertTrue(cap_46["accountAddAvailable"])
            self.assertTrue(cap_46["accountUseAvailable"])
            self.assertTrue(cap_46["accountRenameAvailable"])
            self.assertFalse(cap_46["accountModeAvailable"])
            self.assertTrue(cap_46["accountThresholdAvailable"])
            self.assertTrue(cap_46["agentMakeAvailable"])
            self.assertTrue(cap_46["agentPromptAvailable"])

    def test_run_account_action_threshold_validation_and_unavailable_mode(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-threshold-") as td:
            root = Path(td)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            calls_log = root / "threshold_calls.log"
            python_path = shutil.which("python3")
            write_executable(
                bin_dir / "omarchy-agent-account-threshold",
                f"""#!{python_path}
import sys
open({str(calls_log)!r}, "a").write(" ".join(sys.argv[1:]) + "\\n")
""",
            )
            env = os.environ.copy()
            env["PATH"] = str(bin_dir)

            for bad_args in (
                ["threshold", "claude", "49"],
                ["threshold", "claude", "101"],
                ["threshold", "claude", "-5"],
                ["threshold", "claude", "90.5"],
                ["threshold", "claude", "abc"],
                ["threshold", "claude", ""],
                ["threshold", "agy", "90"],
                ["threshold", "claude", "90", "extra"],
            ):
                bad = subprocess.run(
                    [python_path, str(BOUNDED_IO), "run-account-action", *bad_args],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                self.assertEqual(bad.returncode, 2, f"Expected rc=2 for {bad_args}")

            for val in ("50", "85", "100"):
                ok_res = subprocess.run(
                    [python_path, str(BOUNDED_IO), "run-account-action", "threshold", "claude", val],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                self.assertEqual(ok_res.returncode, 0, ok_res.stderr)
                payload = json.loads(ok_res.stdout)
                self.assertTrue(payload["ok"])
                self.assertFalse(payload["unavailable"])
                self.assertEqual(payload["action"], "threshold")

            self.assertEqual(
                calls_log.read_text(encoding="utf-8").splitlines(),
                ["claude 50", "claude 85", "claude 100"],
            )

            # Missing omarchy-agent-account-mode (Omarchy 4.6) fails closed cleanly.
            mode_res = subprocess.run(
                [python_path, str(BOUNDED_IO), "run-account-action", "mode", "claude", "auto"],
                env=env,
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(mode_res.returncode, 0, mode_res.stderr)
            mode_data = json.loads(mode_res.stdout)
            self.assertFalse(mode_data["ok"])
            self.assertTrue(mode_data["unavailable"])
            self.assertEqual(mode_data["exitCode"], 127)

    def test_run_check_filters_expanded_14_provider_output_and_protocol_extensions(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-proto46-") as td:
            root = Path(td)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            write_executable(
                bin_dir / "omarchy-agent-account-add",
                """#!/usr/bin/env python3
import sys
if "--check" in sys.argv:
    for line in (
        "claude additional",
        "codex first",
        "grok first",
        "agy first",
        "copilot first",
        "cursor first",
        "deepseek first",
        "fireworks first",
        "minimax first",
        "muse first",
        "opencode first",
        "openrouter first",
        "synthetic first",
        "zai first",
    ):
        print(line)
    sys.exit(0)
print("@@omarchy progress 45 100 1048576 downloading", flush=True)
print("@@omarchy key It's checked with Fireworks, then saved in OpenCode.", flush=True)
print("@@omarchy paste Once you've signed in, paste the code the page shows here.", flush=True)
print("Enter code: ABCD-9876", flush=True)
print("@@omarchy error That's other@example.com, not Work. Try again, and sign in as Work.", flush=True)
print("@@omarchy error That's token=secret123, not Work. Try again, and sign in as Work.", flush=True)
print("@@omarchy done Added Work (work@example.com), but couldn't switch new sessions to it.", flush=True)
print("@@omarchy done Added access_token=leak456, but couldn't switch new sessions to it.", flush=True)
""",
            )
            env = os.environ.copy()
            env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"

            check_res = subprocess.run(
                ["python3", str(BOUNDED_IO), "run-check"],
                env=env,
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(check_res.returncode, 0, check_res.stderr)
            check_data = json.loads(check_res.stdout)
            self.assertTrue(check_data["available"])
            self.assertEqual(
                check_data["checks"],
                {"claude": "additional", "codex": "first", "grok": "first"},
            )

            add_res = subprocess.run(
                ["python3", str(BOUNDED_IO), "run-add", "claude"],
                input="",
                env=env,
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(add_res.returncode, 0, add_res.stderr)
            combined = add_res.stdout + add_res.stderr
            self.assertNotIn("secret123", combined)
            self.assertNotIn("leak456", combined)
            self.assertNotIn("Fireworks", combined)
            events = [json.loads(line) for line in add_res.stdout.splitlines() if line.strip()]
            self.assertIn({"type": "paste"}, events)
            self.assertIn({"type": "code", "code": "ABCD-9876"}, events)
            self.assertIn(
                {
                    "type": "error",
                    "text": "That's other@example.com, not Work. Try again, and sign in as Work.",
                },
                events,
            )
            self.assertIn(
                {
                    "type": "done",
                    "text": "Added Work (work@example.com), but couldn't switch new sessions to it.",
                },
                events,
            )
            fallbacks = [e for e in events if e.get("fallback") is True]
            self.assertEqual([e["type"] for e in fallbacks], ["error", "done"])

    def test_i18n_keys_audit_against_host_shell_catalog_and_fallback_resilience(self):
        panel_text = (AGENTS_DIR / "Panel.qml").read_text(encoding="utf-8")
        backend_text = (AGENTS_DIR / "Backend.qml").read_text(encoding="utf-8")
        bounded_text = BOUNDED_IO.read_text(encoding="utf-8")

        removed_or_renamed = {
            "agents.active",
            "agents.addAccount",
            "agents.addProviderAccount",
            "agents.addSubscription",
            "agents.autoswitch",
            "agents.balanceSpent",
            "agents.balanceSpentEstimated",
            "agents.signInIntro",
            "agents.startDefaultAgent",
            "agents.stopAutoSwitch",
            "agents.subscriptions",
            "agents.switchAutoAt",
            "agents.use",
        }

        for name, text in (("agents/Panel.qml", panel_text), ("agents/Backend.qml", backend_text)):
            bare_keys = sorted(set(re.findall(r'Commons\.I18n\.tn?\("([^"]+)"', text)))
            self.assertEqual(
                removed_or_renamed.intersection(bare_keys),
                set(),
                f"{name} must not call bare Commons.I18n.t() on retired/renamed keys",
            )
            shell_catalog_path = Path("/usr/share/omarchy/default/i18n/en/shell.json")
            if shell_catalog_path.is_file():
                shell_catalog = json.loads(shell_catalog_path.read_text(encoding="utf-8"))
                missing = [k for k in bare_keys if k not in shell_catalog]
                self.assertEqual(
                    missing,
                    [],
                    f"{name} references bare Commons.I18n keys missing from {shell_catalog_path}: {missing}",
                )

        # Quick prompt must reference omarchy-make-app rather than legacy omarchy-app skill.
        self.assertNotIn("omarchy-app skill", panel_text)
        self.assertIn("omarchy-make-app", panel_text)

        # Every protocol template key in bounded_io.py must exist in host cli.json when present.
        cli_catalog_path = Path("/usr/share/omarchy/default/i18n/en/cli.json")
        if cli_catalog_path.is_file():
            cli_catalog = json.loads(cli_catalog_path.read_text(encoding="utf-8"))
            proto_keys = sorted(set(re.findall(r'"(agents\.[A-Za-z0-9_]+)"', bounded_text)))
            missing_cli = [k for k in proto_keys if k not in cli_catalog]
            self.assertEqual(
                missing_cli,
                [],
                f"agents/bounded_io.py protocol keys missing from {cli_catalog_path}: {missing_cli}",
            )


@unittest.skipUnless(shutil.which("quickshell") and shutil.which("python3"), "requires quickshell and python3")
class AgentsQuickshellIntegrationTest(unittest.TestCase):
    def test_hidden_by_default_has_zero_background_activity_and_enabling_activates(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-bin-") as bin_td:
            bin_dir = Path(bin_td)
            log_file = bin_dir / "update_calls.log"
            rec_json = json.dumps(sample_record("claude", "Claude Code", percent=0.93))
            write_executable(
                bin_dir / "omarchy-agent-usage-update",
                f"""#!/usr/bin/env python3
import os, sys
open({str(log_file)!r}, "a").write(" ".join(sys.argv[1:]) + "\\n")
usage_dir = os.path.join(os.environ["XDG_STATE_HOME"], "omarchy", "agents", "usage")
os.makedirs(usage_dir, exist_ok=True)
open(os.path.join(usage_dir, "claude.json"), "w").write({rec_json!r})
""",
            )
            qml = """
import QtQuick
import Quickshell
import "agents" as Agents

ShellRoot {
  property int stage: 0
  property var out: ({})

  Agents.Backend {
    id: backend
    enabled: false
    panelVisible: false
  }

  Timer {
    id: step1
    interval: 600
    running: true
    onTriggered: {
      out.disabledCliChecked = backend.cliChecked
      out.disabledActive = backend.active
      out.disabledProviders = backend.enabledProviders.length
      backend.enabled = true
      step2.start()
    }
  }

  Timer {
    id: step2
    interval: 1200
    onTriggered: {
      out.enabledCliChecked = backend.cliChecked
      out.enabledActive = backend.active
      out.enabledProviders = backend.subscribedProviders.length
      out.alarming = backend.alarming
      out.pillSubtitle = backend.pillSubtitle
      backend.enabled = false
      step3.start()
    }
  }

  Timer {
    id: step3
    interval: 300
    onTriggered: {
      out.afterDisableActive = backend.active
      out.afterDisableCliChecked = backend.cliChecked
      console.log("TEST_RESULT=" + JSON.stringify(out))
      Qt.quit()
    }
  }
}
"""
            res, _stdout, _stderr, _state = run_quickshell_scenario(qml, extra_bin_dir=bin_dir)
            self.assertFalse(res["disabledCliChecked"])
            self.assertFalse(res["disabledActive"])
            self.assertEqual(res["disabledProviders"], 0)
            self.assertTrue(res["enabledCliChecked"])
            self.assertTrue(res["enabledActive"])
            self.assertEqual(res["enabledProviders"], 1)
            self.assertTrue(res["alarming"])
            self.assertEqual(res["pillSubtitle"], "Claude Code · 5h/7%")
            self.assertFalse(res["afterDisableActive"])
            self.assertFalse(res["afterDisableCliChecked"])
            # Update was called once after enabling (never while disabled).
            calls = [line for line in log_file.read_text(encoding="utf-8").splitlines() if line is not None]
            self.assertEqual(len(calls), 1)

    def test_graceful_degradation_when_omarchy_agents_unavailable(self):
        qml = """
import QtQuick
import Quickshell
import "agents" as Agents

ShellRoot {
  QtObject {
    id: barStub
    property color foreground: "#cdd6f4"
    property color background: "#1e1e2e"
    property color urgent: "#f38ba8"
    property string fontFamily: "sans-serif"
  }

  Agents.Backend {
    id: backend
    enabled: true
    panelVisible: true
  }

  Agents.Panel {
    id: panel
    width: 448
    height: 400
    backend: backend
    bar: barStub
    viewActive: true
  }

  Timer {
    interval: 900
    running: true
    onTriggered: {
      console.log("TEST_RESULT=" + JSON.stringify({
        cliChecked: backend.cliChecked,
        cliAvailable: backend.cliAvailable,
        available: backend.available,
        active: backend.active,
        panelAvailable: panel.backendAvailable,
        heroPhrase: panel.heroPhrase,
        providers: backend.subscribedProviders.length
      }))
      Qt.quit()
    }
  }
}
"""
        res, _stdout, _stderr, _state = run_quickshell_scenario(qml, extra_bin_dir=None)
        self.assertTrue(res["cliChecked"])
        self.assertFalse(res["cliAvailable"])
        self.assertFalse(res["available"])
        self.assertFalse(res["active"])
        self.assertFalse(res["panelAvailable"])
        self.assertEqual(res["heroPhrase"], "Unavailable")
        self.assertEqual(res["providers"], 0)

    def test_active_auth_flow_preserved_on_focus_loss_and_no_credentials_logged(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-auth-") as bin_td:
            bin_dir = Path(bin_td)
            code_capture = bin_dir / "captured_paste.txt"
            write_executable(
                bin_dir / "omarchy-agent-usage-update",
                "#!/usr/bin/env python3\nimport sys; sys.exit(0)\n",
            )
            write_executable(
                bin_dir / "omarchy-agent-account-add",
                f"""#!/usr/bin/env python3
import sys, time
if "--check" in sys.argv:
    print("claude first")
    print("codex first")
    print("grok first")
    sys.exit(0)
sys.stderr.write("STDERR_TOKEN_DO_NOT_LOG_123\\n")
sys.stderr.flush()
print("@@omarchy status Sign in to Claude in the browser window that opens.", flush=True)
print("Visit https://claude.ai/oauth/authorize?state=abc", flush=True)
print("Paste code here:", flush=True)
line = sys.stdin.readline().strip()
open({str(code_capture)!r}, "w").write(line)
print("@@omarchy done Signed in to Claude.", flush=True)
""",
            )
            qml = """
import QtQuick
import Quickshell
import "agents" as Agents

ShellRoot {
  property var out: ({})

  QtObject {
    id: barStub
    property color foreground: "#cdd6f4"
    property color background: "#1e1e2e"
    property color urgent: "#f38ba8"
    property string fontFamily: "sans-serif"
  }

  Agents.Backend {
    id: backend
    enabled: true
    panelVisible: true
  }

  Agents.Panel {
    id: panel
    width: 448
    height: 400
    backend: backend
    bar: barStub
    viewActive: true
  }

  property bool addRequested: false
  property bool providerChosen: false
  property bool blurred: false
  property bool submitted: false
  property bool finished: false

  function finish() {
    if (finished) return
    finished = true
    out.finalStage = backend.addStage
    out.finalResult = backend.addResult
    console.log("TEST_RESULT=" + JSON.stringify(out))
    Qt.quit()
  }

  function maybeStartAdd() {
    if (!addRequested && backend.cliChecked) {
      addRequested = true
      backend.addAccount()
    }
  }

  function maybePickProvider() {
    if (addRequested && !providerChosen && (backend.addChecks.claude || "") !== "") {
      providerChosen = true
      out.checkClaude = backend.addChecks.claude || ""
      backend.chooseAddProvider("claude")
    }
  }

  function maybeBlur() {
    if (providerChosen && !blurred && backend.addStage === "running" && backend.addUrl !== "") {
      blurred = true
      out.stageBeforeBlur = backend.addStage
      out.urlBeforeBlur = backend.addUrl
      // Simulate Corner losing focus to browser and hiding panel.
      panel.viewActive = false
      backend.panelVisible = false
      tCheckAlive.start()
    }
  }

  Connections {
    target: backend
    function onCliCheckedChanged() { maybeStartAdd() }
    function onAddChecksChanged() { maybePickProvider() }
    function onAddUrlChanged() { maybeBlur() }
    function onAddStageChanged() {
      maybeBlur()
      if (submitted && (backend.addStage === "done" || backend.addStage === "error")) finish()
    }
  }

  Component.onCompleted: maybeStartAdd()

  Timer {
    id: tCheckAlive
    interval: 250
    onTriggered: {
      out.runningAfterBlur = backend.addRunning
      out.stageAfterBlur = backend.addStage
      // Re-open panel and paste secret code.
      panel.viewActive = true
      backend.panelVisible = true
      out.stageAfterReopen = backend.addStage
      submitted = true
      backend.submitPaste("SUPER-SECRET-AUTH-CODE-42")
    }
  }

  Timer {
    id: tSafety
    interval: 10000
    running: true
    onTriggered: finish()
  }
}
"""
            res, stdout, stderr, _state = run_quickshell_scenario(qml, extra_bin_dir=bin_dir)
            self.assertEqual(res["checkClaude"], "first")
            self.assertEqual(res["stageBeforeBlur"], "running")
            self.assertEqual(res["urlBeforeBlur"], "https://claude.ai/oauth/authorize?state=abc")
            self.assertTrue(res["runningAfterBlur"])
            self.assertEqual(res["stageAfterBlur"], "running")
            self.assertEqual(res["stageAfterReopen"], "running")
            self.assertEqual(res["finalStage"], "done")
            self.assertEqual(res["finalResult"], "Signed in to Claude.")
            self.assertEqual(code_capture.read_text(encoding="utf-8"), "SUPER-SECRET-AUTH-CODE-42")
            self.assertNotIn("SUPER-SECRET-AUTH-CODE-42", stdout + stderr)
            self.assertNotIn("STDERR_TOKEN_DO_NOT_LOG_123", stdout + stderr)

    def test_reorder_sync_bounds_and_account_actions_in_quickshell(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-ops-") as bin_td:
            bin_dir = Path(bin_td)
            sync_dir = bin_dir / "sync_folder"
            sync_dir.mkdir()
            actions_log = bin_dir / "actions.log"

            # Put one valid peer snapshot and one oversized 300 KiB snapshot in sync_dir.
            peer_ok = {
                "schemaVersion": 1,
                "deviceId": "peer-laptop",
                "providers": {
                    "claude": {
                        "providerName": "Claude Code",
                        "scope": "device",
                        "todayPrompts": 100,
                        "todayTotalTokens": 50000,
                        "activeDates": ["2026-12-06"],
                    }
                },
            }
            (sync_dir / "peer-laptop.json").write_text(json.dumps(peer_ok), encoding="utf-8")
            (sync_dir / "peer-huge.json").write_bytes(pad_json_to_bytes(peer_ok, 300_000))

            claude_json = json.dumps(sample_record("claude", "Claude Code", percent=0.4, accounts=[
                {"id": "a1", "label": "Primary", "active": True, "primary": True, "limits": []},
                {"id": "a2", "label": "Work", "active": False, "primary": False, "limits": []},
            ], accountSwitch={"mode": "manual", "threshold": 95}))
            codex_json = json.dumps(sample_record("codex", "Codex", percent=0.2))
            write_executable(
                bin_dir / "omarchy-agent-usage-update",
                f"""#!/usr/bin/env python3
import os
usage_dir = os.path.join(os.environ["XDG_STATE_HOME"], "omarchy", "agents", "usage")
os.makedirs(usage_dir, exist_ok=True)
open(os.path.join(usage_dir, "claude.json"), "w").write({claude_json!r})
open(os.path.join(usage_dir, "codex.json"), "w").write({codex_json!r})
""",
            )
            for script in ("omarchy-agent-account-rename", "omarchy-agent-account-use", "omarchy-agent-account-mode"):
                write_executable(
                    bin_dir / script,
                    f"""#!/usr/bin/env python3
import sys
open({str(actions_log)!r}, "a").write("{script} " + " ".join(sys.argv[1:]) + "\\n")
""",
                )

            qml = f"""
import QtQuick
import Quickshell
import "agents" as Agents

ShellRoot {{
  property var out: ({{}})

  Agents.Backend {{
    id: backend
    enabled: true
    panelVisible: true
    barConfig: ({{
      layout: {{
        right: [{{
          id: "omarchy.agents",
          syncMode: "On",
          syncDir: {json.dumps(str(sync_dir))},
          syncDeviceId: "test-box"
        }}]
      }}
    }})
  }}

  Timer {{
    id: t1
    interval: 1000
    running: true
    onTriggered: {{
      out.initialOrder = backend.subscribedProviders.map(function(p) {{ return p.providerId }})
      backend.moveProvider("codex", 0)
      var claude = backend.subscribedProviders.find(function(p) {{ return p.providerId === "claude" }})
      if (claude && claude.accounts.length > 1) {{
        backend.renameAccount(claude, claude.accounts[1], "Team")
        backend.setSwitchMode(claude, "auto")
        backend.useAccount(claude, claude.accounts[1])
      }}
      t2.start()
    }}
  }}

  Timer {{
    id: t2
    interval: 1800
    onTriggered: {{
      out.reordered = backend.subscribedProviders.map(function(p) {{ return p.providerId }})
      var claude = backend.subscribedProviders.find(function(p) {{ return p.providerId === "claude" }})
      out.mergedTodayPrompts = claude ? claude.todayPrompts : 0
      out.syncSkipped = backend.syncSkippedCount
      console.log("TEST_RESULT=" + JSON.stringify(out))
      Qt.quit()
    }}
  }}
}}
"""
            res, _stdout, _stderr, _state = run_quickshell_scenario(qml, extra_bin_dir=bin_dir)
            self.assertEqual(res["initialOrder"], ["claude", "codex"])
            self.assertEqual(res["reordered"], ["codex", "claude"])
            # 12 local + 100 peer_ok = 112 (oversized 300 KiB peer-huge.json skipped).
            self.assertEqual(res["mergedTodayPrompts"], 112)
            self.assertGreaterEqual(res["syncSkipped"], 1)
            logged = actions_log.read_text(encoding="utf-8").splitlines()
            self.assertIn("omarchy-agent-account-rename claude a2 Team", logged)
            self.assertIn("omarchy-agent-account-mode claude auto", logged)
            self.assertIn("omarchy-agent-account-use claude a2", logged)

    def test_control_center_and_settings_persistence_for_agents(self):
        qml = """
import QtQuick
import Quickshell
import "island" as Island
import "Settings.js" as Settings

ShellRoot {
  property var raw: ({ unknownFutureField: "keep-me", controls: { hidden: ["dnd"] } })
  property var prefs: Settings.normalize(raw)
  property int manageAgentsClicks: 0

  function applyChange(group, key, value) {
    value = Settings.inputValue(group, key, value)
    if (!Settings.valid(group, key, value)) return
    var next = JSON.parse(JSON.stringify(raw))
    if (group) {
      if (!next[group] || typeof next[group] !== "object") next[group] = {}
      next[group][key] = value
    } else {
      next[key] = value
    }
    raw = next
    prefs = Settings.normalize(next)
  }

  Island.ControlCenter {
    id: cc
    width: 400
    agentsVisible: prefs.showAgents
    agentsAvailable: true
    agentsAlarming: true
    agentsSub: "Claude · 95%"
    controlOrder: prefs.controlOrder
    hiddenControls: prefs.hiddenControls
    onManageAgents: manageAgentsClicks++
  }

  SettingsPanel {
    id: sp
    width: 400
    height: 400
    preferences: prefs
    onChange: function(group, key, value) { applyChange(group, key, value) }
  }

  Timer {
    interval: 150
    running: true
    onTriggered: {
      var defaultVisible = prefs.showAgents
      var defaultList = cc.sortedControls([
        { act: "wifi" }, { act: "bt" }, { act: "caffeine" }, { act: "dnd" }, { act: "power" }, { act: "audio" }, { act: "agents" }
      ]).map(function(x) { return x.act })

      // Enable and reorder Agents to first position via SettingsPanel helpers.
      sp.toggleControl("agents")
      while (sp.orderedIds.indexOf("agents") > 0) sp.moveControl("agents", -1)

      var enabledVisible = prefs.showAgents
      var enabledList = cc.sortedControls([
        { act: "wifi" }, { act: "bt" }, { act: "caffeine" }, { act: "dnd" }, { act: "power" }, { act: "audio" }, { act: "agents" }
      ]).map(function(x) { return x.act })

      // Disable Agents again and verify unknown field preserved.
      sp.toggleControl("agents")
      var reHidden = prefs.showAgents

      console.log("TEST_RESULT=" + JSON.stringify({
        defaultVisible: defaultVisible,
        defaultList: defaultList,
        enabledVisible: enabledVisible,
        enabledList: enabledList,
        reHidden: reHidden,
        unknownPreserved: raw.unknownFutureField,
        orderSaved: raw.controls.order
      }))
      Qt.quit()
    }
  }
}
"""
        res, _stdout, _stderr, _state = run_quickshell_scenario(qml)
        self.assertFalse(res["defaultVisible"])
        self.assertNotIn("agents", res["defaultList"])
        self.assertTrue(res["enabledVisible"])
        self.assertEqual(res["enabledList"][0], "agents")
        self.assertFalse(res["reHidden"])
        self.assertEqual(res["unknownPreserved"], "keep-me")
        self.assertEqual(res["orderSaved"][0], "agents")

    def test_deactivation_kills_update_process_group_and_rapid_reenable_recovers(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-lifecycle-") as bin_td:
            bin_dir = Path(bin_td)
            count_file = bin_dir / "run_count.txt"
            child_pid_file = bin_dir / "grandchild.pid"
            rec_json = json.dumps(sample_record("claude", "Claude Code", percent=0.55))
            write_executable(
                bin_dir / "omarchy-agent-usage-update",
                f"""#!/usr/bin/env python3
import os, subprocess, sys, time
count_path = {str(count_file)!r}
n = int(open(count_path).read().strip()) + 1 if os.path.exists(count_path) else 1
open(count_path, "w").write(str(n))
if n == 1:
    # Spawn a grandchild process in the same process group and block.
    p = subprocess.Popen(["python3", "-c", "import time; time.sleep(30)"])
    tmp_pid = {str(child_pid_file)!r} + ".tmp"
    open(tmp_pid, "w").write(str(p.pid))
    os.replace(tmp_pid, {str(child_pid_file)!r})
    time.sleep(30)
else:
    usage_dir = os.path.join(os.environ["XDG_STATE_HOME"], "omarchy", "agents", "usage")
    os.makedirs(usage_dir, exist_ok=True)
    open(os.path.join(usage_dir, "claude.json"), "w").write({rec_json!r})
""",
            )
            qml = f"""
import QtQuick
import Quickshell
import Quickshell.Io
import "agents" as Agents

ShellRoot {{
  property var out: ({{}})
  property bool toggled: false
  property bool reenabled: false
  property bool finished: false
  property bool grandchildReady: false

  function finish() {{
    if (finished) return
    finished = true
    out.activeAfterReenable = backend.active
    out.providersAfterReenable = backend.subscribedProviders.length
    out.subtitleAfterReenable = backend.pillSubtitle
    console.log("TEST_RESULT=" + JSON.stringify(out))
    Qt.quit()
  }}

  function maybeDisable() {{
    if (!toggled && backend.refreshing && grandchildReady) {{
      toggled = true
      out.refreshingBeforeDisable = backend.refreshing
      backend.enabled = false
      // Re-enable immediately while old process is terminating (tests no stranded probe/update).
      tReenable.start()
    }}
  }}

  Agents.Backend {{
    id: backend
    enabled: true
    onRefreshingChanged: maybeDisable()
    onSubscribedProvidersChanged: if (reenabled && backend.active && backend.subscribedProviders.length >= 1) Qt.callLater(finish)
  }}

  FileView {{
    id: pidMarker
    path: {json.dumps(str(child_pid_file))}
    printErrors: false
    onLoaded: {{
      if (text().trim() !== "") {{
        grandchildReady = true
        maybeDisable()
      }}
    }}
  }}

  Timer {{
    id: tPollReady
    interval: 40
    repeat: true
    running: !toggled
    onTriggered: pidMarker.reload()
  }}

  Timer {{
    id: tReenable
    interval: 120
    onTriggered: {{
      out.activeWhileDisabled = backend.active
      reenabled = true
      backend.enabled = true
    }}
  }}

  Timer {{
    id: tSafety
    interval: 8000
    running: true
    onTriggered: finish()
  }}
}}
"""
            res, _stdout, _stderr, _state = run_quickshell_scenario(qml, extra_bin_dir=bin_dir)
            self.assertTrue(res["refreshingBeforeDisable"])
            self.assertFalse(res["activeWhileDisabled"])
            self.assertTrue(res["activeAfterReenable"])
            self.assertEqual(res["providersAfterReenable"], 1)
            self.assertEqual(res["subtitleAfterReenable"], "Claude Code · 5h/45%")
            # Confirm grandchild process from first run was killed with its process group.
            self.assertTrue(child_pid_file.exists())
            grandchild_pid = int(child_pid_file.read_text(encoding="utf-8").strip())
            self.assertFalse(is_pid_running(grandchild_pid), f"Grandchild PID {grandchild_pid} survived deactivation")

    def test_auth_cancel_ignores_stale_events_cleans_group_and_restarts_immediately(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-restart-") as bin_td:
            bin_dir = Path(bin_td)
            child_pid_file = bin_dir / "auth_child.pid"
            write_executable(
                bin_dir / "omarchy-agent-usage-update",
                "#!/usr/bin/env python3\nimport sys; sys.exit(0)\n",
            )
            write_executable(
                bin_dir / "omarchy-agent-account-add",
                f"""#!/usr/bin/env python3
import os, signal, subprocess, sys, time
if "--check" in sys.argv:
    print("claude first")
    print("codex first")
    print("grok first")
    sys.exit(0)
provider = sys.argv[-1]
if provider == "claude":
    p = subprocess.Popen(["python3", "-c", "import time; time.sleep(30)"])
    tmp_pid = {str(child_pid_file)!r} + ".tmp"
    open(tmp_pid, "w").write(str(p.pid))
    os.replace(tmp_pid, {str(child_pid_file)!r})
    def on_term(_s, _f):
        # Emit a stale error right as cancellation terminates us.
        print("@@omarchy error STALE_CLAUDE_ERROR", flush=True)
        time.sleep(0.15)
        sys.exit(143)
    signal.signal(signal.SIGTERM, on_term)
    print("@@omarchy status Sign in to Claude in the browser window that opens.", flush=True)
    time.sleep(30)
else:
    print("@@omarchy status Sign in to Codex in the browser window that opens.", flush=True)
    time.sleep(0.15)
    print("@@omarchy done Signed in to Codex.", flush=True)
""",
            )
            qml = """
import QtQuick
import Quickshell
import "agents" as Agents

ShellRoot {
  property var out: ({})
  property bool claudeStarted: false
  property bool restarted: false
  property bool finished: false

  function finish() {
    if (finished) return
    finished = true
    out.finalStage = backend.addStage
    out.finalProvider = backend.addProvider
    out.finalResult = backend.addResult
    console.log("TEST_RESULT=" + JSON.stringify(out))
    Qt.quit()
  }

  function maybeStartClaude() {
    if (!claudeStarted && backend.cliChecked) {
      claudeStarted = true
      backend.addProvider = "claude"
      backend.startAdd("")
    }
  }

  Agents.Backend {
    id: backend
    enabled: true
    panelVisible: true
    onCliCheckedChanged: maybeStartClaude()
    onAddStatusChanged: {
      if (claudeStarted && !restarted && backend.addStatus === "Sign in to Claude in the browser window that opens.") {
        restarted = true
        out.claudeStatus = backend.addStatus
        backend.cancelAdd()
        // Immediately restart with Codex before cancelled Claude process exits.
        backend.addProvider = "codex"
        backend.startAdd("")
      }
    }
    onAddStageChanged: {
      if (restarted && backend.addProvider === "codex" && (backend.addStage === "done" || backend.addStage === "error")) {
        finish()
      }
    }
  }

  Component.onCompleted: maybeStartClaude()

  Timer {
    id: tSafety
    interval: 10000
    running: true
    onTriggered: finish()
  }
}
"""
            res, _stdout, _stderr, _state = run_quickshell_scenario(qml, extra_bin_dir=bin_dir)
            self.assertEqual(res["claudeStatus"], "Sign in to Claude in the browser window that opens.")
            self.assertEqual(res["finalStage"], "done")
            self.assertEqual(res["finalProvider"], "codex")
            self.assertEqual(res["finalResult"], "Signed in to Codex.")
            self.assertNotIn("STALE_CLAUDE_ERROR", res["finalResult"])
            self.assertTrue(child_pid_file.exists())
            grandchild_pid = int(child_pid_file.read_text(encoding="utf-8").strip())
            self.assertFalse(is_pid_running(grandchild_pid), f"Cancelled auth grandchild PID {grandchild_pid} survived")

    def test_auth_spawn_failure_and_account_action_failure_surface_cleanly(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-fail-") as bin_td:
            bin_dir = Path(bin_td)
            rec_json = json.dumps(sample_record("claude", "Claude Code", percent=0.4, accounts=[
                {"id": "a1", "label": "Primary", "active": True, "primary": True, "limits": []},
                {"id": "a2", "label": "Work", "active": False, "primary": False, "limits": []},
            ]))
            write_executable(
                bin_dir / "omarchy-agent-usage-update",
                f"""#!/usr/bin/env python3
import os
usage_dir = os.path.join(os.environ["XDG_STATE_HOME"], "omarchy", "agents", "usage")
os.makedirs(usage_dir, exist_ok=True)
open(os.path.join(usage_dir, "claude.json"), "w").write({rec_json!r})
""",
            )
            # Non-failing binary absent for add, failing binary for rename.
            write_executable(
                bin_dir / "omarchy-agent-account-rename",
                "#!/usr/bin/env python3\nimport sys; sys.stderr.write('failed\\n'); sys.exit(1)\n",
            )
            qml = """
import QtQuick
import Quickshell
import "agents" as Agents

ShellRoot {
  property var out: ({})

  Agents.Backend {
    id: backend
    enabled: true
    panelVisible: true
  }

  Timer {
    id: tRun
    interval: 700
    running: true
    onTriggered: {
      // 1) Missing omarchy-agent-account-add must transition to error cleanly.
      backend.addProvider = "claude"
      backend.startAdd("")
      // 2) Failing rename must set actionError and increment actionErrorSerial.
      var c = backend.subscribedProviders[0]
      if (c && c.accounts.length > 1) backend.renameAccount(c, c.accounts[1], "NewName")
      tCheck.start()
    }
  }

  Timer {
    id: tCheck
    interval: 700
    onTriggered: {
      out.addStage = backend.addStage
      out.addResult = backend.addResult
      out.actionError = backend.actionError
      out.actionErrorSerial = backend.actionErrorSerial
      console.log("TEST_RESULT=" + JSON.stringify(out))
      Qt.quit()
    }
  }
}
"""
            res, _stdout, _stderr, _state = run_quickshell_scenario(qml, extra_bin_dir=bin_dir)
            self.assertEqual(res["addStage"], "error")
            self.assertEqual(res["actionError"], "Account action failed")
            self.assertGreaterEqual(res["actionErrorSerial"], 1)

    def test_signal_ordering_preserves_action_metadata_and_lkg_on_helper_failures(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-lkg-") as bin_td:
            bin_dir = Path(bin_td)
            update_log = bin_dir / "update_args.log"
            rec_json = json.dumps(sample_record("claude", "Claude Code", percent=0.92))
            write_executable(
                bin_dir / "omarchy-agent-usage-update",
                f"""#!/usr/bin/env python3
import os, sys
open({str(update_log)!r}, "a").write(" ".join(sys.argv[1:]) + "\\n")
usage_dir = os.path.join(os.environ["XDG_STATE_HOME"], "omarchy", "agents", "usage")
os.makedirs(usage_dir, exist_ok=True)
open(os.path.join(usage_dir, "claude.json"), "w").write({rec_json!r})
""",
            )
            qml = """
import QtQuick
import Quickshell
import "agents" as Agents

ShellRoot {
  property var out: ({})

  Agents.Backend {
    id: backend
    enabled: true
  }

  Timer {
    id: tTest
    interval: 900
    running: true
    onTriggered: {
      // Existing authenticated CLI session automatically discovered with zero auth flow.
      out.initialProviders = backend.subscribedProviders.length
      out.initialSubtitle = backend.pillSubtitle
      out.initialAlarming = backend.alarming
      out.initialAddStage = backend.addStage

      // 1) Simulate helper failure, empty stdout, corrupt JSON, and missing records on readState:
      //    last-known-good usage data MUST be preserved in every case.
      function simulateReadState(code, stdoutText, exitFirst) {
        backend.stateRunId++
        var id = backend.stateRunId
        backend.stateSettled = false
        backend.stateExited = false
        backend.stateStdoutDone = false
        backend.stateExitCode = -1
        backend.stateExitStatus = -1
        backend.stateStdout = ""
        if (exitFirst) {
          backend.stateExitCode = code
          backend.stateExitStatus = 0
          backend.stateExited = true
          backend.finalizeReadState(id)
          backend.stateStdout = stdoutText
          backend.stateStdoutDone = true
          backend.finalizeReadState(id)
        } else {
          backend.stateStdout = stdoutText
          backend.stateStdoutDone = true
          backend.finalizeReadState(id)
          backend.stateExitCode = code
          backend.stateExitStatus = 0
          backend.stateExited = true
          backend.finalizeReadState(id)
        }
      }
      simulateReadState(1, '{"records":{},"order":[]}', true)
      simulateReadState(0, '', true)
      simulateReadState(0, '{not valid json', false)
      simulateReadState(0, '{}', true)

      out.lkgProvidersAfterFailures = backend.subscribedProviders.length
      out.lkgSubtitleAfterFailures = backend.pillSubtitle
      out.lkgAlarmingAfterFailures = backend.alarming

      // 2) Simulate onExited arriving BEFORE onStreamFinished on an account action
      //    with refreshKind="limits", targetProvider="claude", ensuring per-request
      //    metadata is preserved until finalization and triggers targeted --limits-only claude.
      backend.actionRunId++
      var aid = backend.actionRunId
      backend.actionSettled = false
      backend.actionExited = false
      backend.actionStdoutDone = false
      backend.activeActionMeta = { runId: aid, refreshKind: "limits", targetProvider: "claude" }
      // Step A: onExited fires first -> must NOT finalize or clear activeActionMeta yet.
      backend.actionExitCode = 0
      backend.actionExitStatus = 0
      backend.actionExited = true
      backend.finalizeAction(aid)
      out.metaPreservedBeforeStdout = !!backend.activeActionMeta && backend.activeActionMeta.targetProvider === "claude"
      out.settledBeforeStdout = backend.actionSettled
      // Step B: onStreamFinished arrives -> now finalizes using preserved metadata.
      backend.actionStdout = '{"ok":true,"exitCode":0,"timedOut":false,"unavailable":false,"action":"use"}'
      backend.actionStdoutDone = true
      backend.finalizeAction(aid)
      out.settledAfterStdout = backend.actionSettled
      out.metaClearedAfterSettle = backend.activeActionMeta === null
      tDone.start()
    }
  }

  Timer {
    id: tDone
    interval: 700
    onTriggered: {
      console.log("TEST_RESULT=" + JSON.stringify(out))
      Qt.quit()
    }
  }
}
"""
            res, _stdout, _stderr, _state = run_quickshell_scenario(qml, extra_bin_dir=bin_dir)
            self.assertEqual(res["initialProviders"], 1)
            self.assertEqual(res["initialSubtitle"], "Claude Code · 5h/8%")
            self.assertTrue(res["initialAlarming"])
            self.assertEqual(res["initialAddStage"], "")
            self.assertEqual(res["lkgProvidersAfterFailures"], 1)
            self.assertEqual(res["lkgSubtitleAfterFailures"], "Claude Code · 5h/8%")
            self.assertTrue(res["lkgAlarmingAfterFailures"])
            self.assertTrue(res["metaPreservedBeforeStdout"])
            self.assertFalse(res["settledBeforeStdout"])
            self.assertTrue(res["settledAfterStdout"])
            self.assertTrue(res["metaClearedAfterSettle"])
            update_invocations = update_log.read_text(encoding="utf-8").splitlines()
            self.assertIn("--limits-only claude", update_invocations)

    def test_embedded_panel_inline_remaining_quota_and_tooltips(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-panel-") as bin_td:
            bin_dir = Path(bin_td)
            agy_json = json.dumps({
                "id": "agy",
                "name": "Antigravity",
                "ready": True,
                "tierLabel": "Pro",
                "limits": [
                    {"label": "Session (5-hour)", "title": "Session", "percent": 0.0, "resetsAt": ""},
                    {"label": "Weekly (7-day)", "title": "Weekly", "percent": 0.0, "resetsAt": ""},
                ],
                "limitsStale": False,
                "todayTotalTokens": 0,
            })
            codex_json = json.dumps({
                "id": "codex",
                "name": "Codex",
                "ready": True,
                "tierLabel": "Plus",
                "limits": [
                    {"label": "5h window", "percent": 0.55, "resetsAt": "2099-01-01T05:00:00Z"},
                    {"label": "Weekly (7-day)", "percent": 0.22, "resetsAt": "2099-01-06T00:00:00Z"},
                ],
                "limitsStale": False,
                "todayTotalTokens": 12000,
            })
            claude_json = json.dumps({
                "id": "claude",
                "name": "Claude Code",
                "ready": True,
                "tierLabel": "Max",
                "limits": [
                    {"label": "Session (5-hour)", "percent": 0.92, "resetsAt": "2099-01-01T03:00:00Z"},
                    {"label": "Weekly (7-day)", "percent": 0.20, "resetsAt": "2099-01-06T00:00:00Z"},
                ],
                "limitsStale": False,
                "todayTotalTokens": 5000,
            })
            gemini_json = json.dumps({
                "id": "gemini",
                "name": "Gemini",
                "ready": True,
                "tierLabel": "Pro",
                "limits": [],
                "limitsStale": False,
                "todayTotalTokens": 0,
            })
            order_json = json.dumps(["agy", "codex", "claude", "gemini"])
            write_executable(
                bin_dir / "omarchy-agent-usage-update",
                f"""#!/usr/bin/env python3
import os
base = os.path.join(os.environ["XDG_STATE_HOME"], "omarchy", "agents")
usage_dir = os.path.join(base, "usage")
os.makedirs(usage_dir, exist_ok=True)
open(os.path.join(usage_dir, "agy.json"), "w").write({agy_json!r})
open(os.path.join(usage_dir, "codex.json"), "w").write({codex_json!r})
open(os.path.join(usage_dir, "claude.json"), "w").write({claude_json!r})
open(os.path.join(usage_dir, "gemini.json"), "w").write({gemini_json!r})
open(os.path.join(base, "order.json"), "w").write({order_json!r})
""",
            )
            qml = """
import QtQuick
import Quickshell
import qs.Commons as Commons
import "agents" as Agents

ShellRoot {
  property var out: ({})

  QtObject {
    id: fakeBar
    property color foreground: Commons.Color.foreground
    property color background: Commons.Color.background
    property color urgent: Commons.Color.urgent
    property string fontFamily: Commons.Style.font.family
    property var shell: null
  }

  Agents.Backend {
    id: backend
    enabled: true
    panelVisible: true
  }

  Item {
    id: host
    width: 448
    height: 600
    Agents.Panel {
      id: panel
      width: 448
      height: 600
      backend: backend
      viewActive: true
      bar: fakeBar
    }
  }

  function collectTexts(item, list) {
    if (!item) return
    if (item.hasOwnProperty("text") && typeof item.text === "string" && item.text !== "" && item.visible) {
      list.push({ text: item.text, color: String(item.color || "") })
    }
    var kids = item.children || []
    for (var i = 0; i < kids.length; i++) collectTexts(kids[i], list)
  }

  Timer {
    id: tCheck
    interval: 1000
    running: true
    onTriggered: {
      var texts = []
      collectTexts(panel, texts)
      out.texts = texts
      out.providerCount = backend.subscribedProviders.length
      var codex = null
      var claude = null
      for (var i = 0; i < backend.subscribedProviders.length; i++) {
        var p = backend.subscribedProviders[i]
        if (p.providerId === "codex") codex = p
        if (p.providerId === "claude") claude = p
      }
      out.codexTooltip = codex ? panel.quotaTooltipText(panel.inlineQuotaItems(codex), false, 0, null) : ""
      out.claudeTooltip = claude ? panel.quotaTooltipText(panel.inlineQuotaItems(claude), false, 0, null) : ""
      console.log("TEST_RESULT=" + JSON.stringify(out))
      Qt.quit()
    }
  }
}
"""
            res, _stdout, _stderr, _state = run_quickshell_scenario(qml, extra_bin_dir=bin_dir)
            self.assertEqual(res["providerCount"], 4)
            text_map = {}
            all_texts = [entry["text"] for entry in res["texts"]]
            for entry in res["texts"]:
                text_map.setdefault(entry["text"], []).append(entry["color"])

            self.assertIn("REMAINING", all_texts)
            self.assertIn("Antigravity", all_texts)
            self.assertIn("Codex", all_texts)
            self.assertIn("Claude Code", all_texts)
            self.assertIn("Gemini", all_texts)
            self.assertIn("100% 5hr", all_texts)
            self.assertIn("100% Weekly", all_texts)
            self.assertIn("45% 5hr", all_texts)
            self.assertIn("78% Weekly", all_texts)
            self.assertIn("8% 5hr", all_texts)
            self.assertIn("80% Weekly", all_texts)
            self.assertIn("Quota unavailable", all_texts)
            self.assertIn("Pro", all_texts)
            self.assertIn("Plus", all_texts)
            self.assertIn("Max", all_texts)

            # Nearly depleted 8% 5hr uses urgent color; healthy 80% Weekly on same row does not.
            self.assertTrue(any("#f38ba8" in c for c in text_map.get("8% 5hr", [])))
            self.assertFalse(any("#f38ba8" in c for c in text_map.get("80% Weekly", [])))
            self.assertFalse(any("#f38ba8" in c for c in text_map.get("45% 5hr", [])))

            # Tooltips retain remaining allowance and reset countdowns.
            self.assertIn("45% remaining", res["codexTooltip"])
            self.assertIn("78% remaining", res["codexTooltip"])
            self.assertIn("resets in", res["codexTooltip"])
            self.assertIn("8% remaining", res["claudeTooltip"])

    def test_configurable_pill_settings_persistence_and_alarm_independence(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-pill-cfg-") as bin_td:
            bin_dir = Path(bin_td)
            agy_json = json.dumps({
                "id": "agy",
                "name": "Antigravity",
                "ready": True,
                "tierLabel": "Pro",
                "limits": [
                    {"label": "Session (5-hour)", "title": "Session", "percent": 0.86, "resetsAt": ""},
                    {"label": "Weekly (7-day)", "title": "Weekly", "percent": 0.0, "resetsAt": ""},
                ],
            })
            codex_json = json.dumps({
                "id": "codex",
                "name": "Codex",
                "ready": True,
                "tierLabel": "Plus",
                "limits": [
                    {"label": "5h window", "percent": 0.55, "resetsAt": "2099-01-01T05:00:00Z"},
                    {"label": "Weekly (7-day)", "percent": 0.22, "resetsAt": "2099-01-06T00:00:00Z"},
                ],
            })
            claude_json = json.dumps({
                "id": "claude",
                "name": "Claude Code",
                "ready": True,
                "tierLabel": "Max",
                "limits": [
                    {"label": "Session (5-hour)", "percent": 0.94, "resetsAt": "2099-01-01T03:00:00Z"},
                ],
            })
            order_json = json.dumps(["agy", "codex", "claude"])
            write_executable(
                bin_dir / "omarchy-agent-usage-update",
                f"""#!/usr/bin/env python3
import os
base = os.path.join(os.environ["XDG_STATE_HOME"], "omarchy", "agents")
usage_dir = os.path.join(base, "usage")
os.makedirs(usage_dir, exist_ok=True)
open(os.path.join(usage_dir, "agy.json"), "w").write({agy_json!r})
open(os.path.join(usage_dir, "codex.json"), "w").write({codex_json!r})
open(os.path.join(usage_dir, "claude.json"), "w").write({claude_json!r})
open(os.path.join(base, "order.json"), "w").write({order_json!r})
""",
            )
            qml = """
import QtQuick
import Quickshell
import Quickshell.Io
import "agents" as Agents
import "island" as Island
import "Settings.js" as Settings

ShellRoot {
  property var rawSettings: ({ controls: { showAgents: true } })
  property var preferences: Settings.normalize(rawSettings)
  property var out: ({})

  function updateSetting(group, key, value) {
    if (!Settings.valid(group, key, value)) return
    var next = JSON.parse(JSON.stringify(rawSettings))
    if (group) {
      if (!next[group] || typeof next[group] !== "object") next[group] = {}
      next[group][key] = value
    } else {
      next[key] = value
    }
    rawSettings = next
    preferences = Settings.normalize(next)
  }

  Agents.Backend {
    id: backend
    enabled: preferences.showAgents
    pillProvider: preferences.agentsProvider
    pillWindow: preferences.agentsWindow
  }

  Item {
    width: 448; height: 500
    SettingsPanel {
      id: settingsPanel
      width: 448; height: 500
      category: "Agents"
      preferences: rootScope.preferences
      agentsProviders: backend.subscribedProviders
      agentsAvailable: backend.available
      agentsPillPreview: backend.pillSubtitle
      agentsNowMs: backend.nowMs
      onChange: (group, key, value) => rootScope.updateSetting(group, key, value)
    }
    Island.ControlCenter {
      id: cc
      width: 408
      agentsVisible: rootScope.preferences.showAgents
      agentsAvailable: backend.available
      agentsAlarming: backend.alarming
      agentsSub: backend.pillSubtitle
    }
  }

  id: rootScope

  FileView {
    id: settingsPersist
    path: (Quickshell.env("XDG_CONFIG_HOME") || "/tmp") + "/corner-agents-pill-test.json"
    atomicWrites: true
    blockLoading: true
    printErrors: false
    onSaved: {
      settingsReload.reload()
    }
  }

  FileView {
    id: settingsReload
    path: settingsPersist.path
    blockLoading: true
    printErrors: false
    onLoaded: {
      var reloaded = Settings.normalize(JSON.parse(text()))
      out.reloadedProvider = reloaded.agentsProvider
      out.reloadedWindow = reloaded.agentsWindow
      console.log("TEST_RESULT=" + JSON.stringify(out))
      Qt.quit()
    }
  }

  Timer {
    id: tRun
    interval: 1000
    running: true
    onTriggered: {
      out.autoSubtitle = cc.agentsSub
      out.autoAlarming = cc.agentsAlarming
      out.providerValues = settingsPanel.agentsProviderOptions.values
      out.autoWindowValues = settingsPanel.agentsWindowOptions.values

      // Switch to Codex + 5hr
      updateSetting("agents", "provider", "codex")
      updateSetting("agents", "window", "session")
      out.codex5hrSubtitle = cc.agentsSub
      out.codexWindowValues = settingsPanel.agentsWindowOptions.values
      out.alarmingDuringCodex5hr = cc.agentsAlarming

      // Switch to Codex + Weekly
      updateSetting("agents", "window", "weekly")
      out.codexWeeklySubtitle = cc.agentsSub
      out.alarmingDuringCodexWeekly = cc.agentsAlarming

      // Switch to Codex + Both
      updateSetting("agents", "window", "both")
      out.codexBothSubtitle = cc.agentsSub
      out.codexBothProvider = backend.pillProviderText
      out.codexBothUsage = backend.pillUsageText
      out.alarmingDuringCodexBoth = cc.agentsAlarming

      // Switch to Antigravity + 5hr and Both
      updateSetting("agents", "provider", "agy")
      updateSetting("agents", "window", "session")
      out.agy5hrSubtitle = cc.agentsSub
      updateSetting("agents", "window", "both")
      out.agyBothSubtitle = cc.agentsSub

      // Unavailable window on Claude (only has 5hr, no weekly) -> no silent substitution
      updateSetting("agents", "provider", "claude")
      updateSetting("agents", "window", "weekly")
      out.claudeWeeklyUnavailable = cc.agentsSub
      out.claudeWindowValuesWithSavedWeekly = settingsPanel.agentsWindowOptions.values

      // Persist Codex + Both and verify round-trip reload
      updateSetting("agents", "provider", "codex")
      updateSetting("agents", "window", "both")
      settingsPersist.setText(JSON.stringify(rawSettings))
    }
  }
}
"""
            res, _stdout, _stderr, _state = run_quickshell_scenario(qml, extra_bin_dir=bin_dir)
            self.assertEqual(res["autoSubtitle"], "Claude Code · 5h/6%")
            self.assertTrue(res["autoAlarming"])
            self.assertEqual(res["providerValues"], ["auto", "agy", "codex", "claude"])
            self.assertEqual(res["autoWindowValues"], ["auto", "session", "weekly", "both"])
            self.assertEqual(res["codex5hrSubtitle"], "Codex · 5h/45%")
            self.assertEqual(res["codexWindowValues"], ["auto", "session", "weekly", "both"])
            self.assertTrue(res["alarmingDuringCodex5hr"])
            self.assertEqual(res["codexWeeklySubtitle"], "Codex · W/78%")
            self.assertTrue(res["alarmingDuringCodexWeekly"])
            self.assertEqual(res["codexBothSubtitle"], "Codex · 5h/45% - W/78%")
            self.assertEqual(res["codexBothProvider"], "Codex")
            self.assertEqual(res["codexBothUsage"], "5h/45% - W/78%")
            self.assertTrue(res["alarmingDuringCodexBoth"])
            self.assertEqual(res["agy5hrSubtitle"], "Antigravity · 5h/14%")
            self.assertEqual(res["agyBothSubtitle"], "Antigravity · 5h/14% - W/100%")
            self.assertEqual(res["claudeWeeklyUnavailable"], "Claude Code · Weekly unavailable")
            self.assertEqual(res["claudeWindowValuesWithSavedWeekly"], ["auto", "session", "weekly"])
            self.assertEqual(res["reloadedProvider"], "codex")
            self.assertEqual(res["reloadedWindow"], "both")

    def test_settings_panel_no_resize_on_routine_save_preserves_recovery_and_tab_resize(self):
        qml = """
import QtQuick
import QtQuick.Window
import Quickshell
import "Settings.js" as Settings

ShellRoot {
  property var out: ({})

  Window {
    width: 448; height: 420; visible: true
    SettingsPanel {
      id: sp
      width: 448; height: 420
      category: "Agents"
      preferences: Settings.normalize({ controls: { showAgents: true } })
    }
  }

  function findVisibleLabels(item, labels) {
    if (!item || !item.visible) return
    if (item.hasOwnProperty("text") && typeof item.text === "string" && item.text !== "") {
      labels.push(item.text)
    }
    var kids = item.children || []
    for (var i = 0; i < kids.length; i++) findVisibleLabels(kids[i], labels)
  }

  function findItemYByText(item, target) {
    if (!item || !item.visible) return -1
    if (item.hasOwnProperty("text") && item.text === target) return item.mapToItem(sp, 0, 0).y
    var kids = item.children || []
    for (var i = 0; i < kids.length; i++) {
      var y = findItemYByText(kids[i], target)
      if (y >= 0) return y
    }
    return -1
  }

  function findFlickable(item) {
    if (!item) return null
    if (item.hasOwnProperty("contentY") && item.hasOwnProperty("contentHeight")) return item
    var kids = item.children || []
    for (var i = 0; i < kids.length; i++) {
      var f = findFlickable(kids[i])
      if (f) return f
    }
    return null
  }

  property int step: 0
  property real hBeforeError: 0

  Timer {
    interval: 60
    repeat: true
    running: true
    onTriggered: {
      step++
      if (step === 1) {
        out.agentsHeights = [sp.preferredContentHeight]
        out.agentsYs = [findItemYByText(sp, "Displayed provider")]
        sp.settingsDirty = true
      } else if (step === 2) {
        out.agentsHeights.push(sp.preferredContentHeight)
        out.agentsYs.push(findItemYByText(sp, "Displayed provider"))
        sp.settingsSaving = true
      } else if (step === 3) {
        out.agentsHeights.push(sp.preferredContentHeight)
        out.agentsYs.push(findItemYByText(sp, "Displayed provider"))
        sp.settingsSaving = false
        sp.settingsDirty = false
      } else if (step === 4) {
        out.agentsHeights.push(sp.preferredContentHeight)
        sp.category = "Controls"
      } else if (step === 5) {
        out.controlsHeights = [sp.preferredContentHeight]
        var flick = findFlickable(sp)
        if (flick) flick.contentY = 48
        out.scrolls = [flick ? flick.contentY : -1]
        sp.settingsDirty = true
        sp.settingsSaving = true
      } else if (step === 6) {
        out.controlsHeights.push(sp.preferredContentHeight)
        var flick2 = findFlickable(sp)
        out.scrolls.push(flick2 ? flick2.contentY : -1)
        sp.settingsSaving = false
        sp.settingsDirty = false
      } else if (step === 7) {
        var flick3 = findFlickable(sp)
        out.scrolls.push(flick3 ? flick3.contentY : -1)
        sp.category = "Agents"
      } else if (step === 8) {
        hBeforeError = sp.preferredContentHeight
        sp.settingsDirty = true
        sp.errorText = "Could not save settings; changes are not saved"
      } else if (step === 9) {
        var errLabels = []
        findVisibleLabels(sp, errLabels)
        out.errorHeightIncreased = sp.preferredContentHeight > hBeforeError
        out.errorLabels = errLabels
        sp.settingsConflict = true
        sp.errorText = "Settings changed externally; reload to discard unsaved edits"
      } else if (step === 10) {
        var conflictLabels = []
        findVisibleLabels(sp, conflictLabels)
        out.conflictLabels = conflictLabels
        sp.settingsConflict = false
        sp.settingsDirty = false
        sp.settingsValid = false
        sp.errorText = "Invalid settings file; back it up before recovery"
      } else if (step === 11) {
        var invalidLabels = []
        findVisibleLabels(sp, invalidLabels)
        out.invalidLabels = invalidLabels
        console.log("TEST_RESULT=" + JSON.stringify(out))
        Qt.quit()
      }
    }
  }
}
"""
        res, _stdout, _stderr, _state = run_quickshell_scenario(qml)
        self.assertEqual(len(set(res["agentsHeights"])), 1, res["agentsHeights"])
        self.assertEqual(len(set(res["agentsYs"])), 1, res["agentsYs"])
        self.assertGreater(res["agentsYs"][0], 0)
        self.assertNotEqual(res["agentsHeights"][0], res["controlsHeights"][0])
        self.assertEqual(res["controlsHeights"][0], res["controlsHeights"][1])
        self.assertEqual(res["scrolls"], [48, 48, 48])
        self.assertTrue(res["errorHeightIncreased"])
        self.assertIn("Could not save settings; changes are not saved", res["errorLabels"])
        self.assertIn("Retry save", res["errorLabels"])
        self.assertIn("Reload saved", res["errorLabels"])
        self.assertIn("Reload saved", res["conflictLabels"])
        self.assertNotIn("Retry save", res["conflictLabels"])
        self.assertIn("Recover settings…", res["invalidLabels"])

    def test_control_center_agents_pill_keeps_percentage_visible_in_narrow_sidebar_width(self):
        qml = """
import QtQuick
import QtQuick.Window
import Quickshell
import "island" as Island

ShellRoot {
  property var out: ({})
  property int step: 0

  Window {
    width: 370; height: 300; visible: true
    Island.ControlCenter {
      id: cc
      width: 370
      textFont: "monospace"
      glyphFont: "monospace"
      agentsVisible: true
      agentsAvailable: true
      agentsAlarming: false
      agentsSub: "Antigravity · 5h/45%"
      agentsProviderLabel: "Antigravity"
      agentsUsageLabel: "5h/45%"
    }
  }

  function findAgentsPill(item) {
    if (!item) return null
    if (item.hasOwnProperty("modelData") && item.modelData && item.modelData.act === "agents") return item
    var kids = item.children || []
    for (var i = 0; i < kids.length; i++) {
      var hit = findAgentsPill(kids[i])
      if (hit) return hit
    }
    return null
  }

  function collectTexts(item, pill, list) {
    if (!item || !item.visible) return
    if (item.hasOwnProperty("text") && typeof item.text === "string" && item.text !== "") {
      var pos = item.mapToItem(pill, 0, 0)
      list.push({
        text: item.text,
        truncated: item.hasOwnProperty("truncated") ? item.truncated : false,
        x: pos.x,
        width: item.width,
        rightEdge: pos.x + item.width,
        implicitWidth: item.implicitWidth
      })
    }
    var kids = item.children || []
    for (var i = 0; i < kids.length; i++) collectTexts(kids[i], pill, list)
  }

  function inspectPill() {
    var pill = findAgentsPill(cc)
    if (!pill) return null
    var texts = []
    collectTexts(pill, pill, texts)
    return { pillWidth: pill.width, pillHeight: pill.height, texts: texts }
  }

  Timer {
    interval: 60
    repeat: true
    running: true
    onTriggered: {
      step++
      if (step === 1) {
        out.agy5h = inspectPill()
        cc.agentsProviderLabel = "Antigravity"
        cc.agentsUsageLabel = "W/78%"
        cc.agentsSub = "Antigravity · W/78%"
      } else if (step === 2) {
        out.agyWeekly = inspectPill()
        cc.agentsProviderLabel = "Antigravity"
        cc.agentsUsageLabel = "5h/45% - W/78%"
        cc.agentsSub = "Antigravity · 5h/45% - W/78%"
      } else if (step === 3) {
        out.agyBoth = inspectPill()
        cc.agentsProviderLabel = "Codex"
        cc.agentsUsageLabel = "5h/100% - W/55%"
        cc.agentsSub = "Codex · 5h/100% - W/55%"
      } else if (step === 4) {
        out.codexBoth = inspectPill()
        cc.agentsProviderLabel = "OpenRouter"
        cc.agentsUsageLabel = "$12.50"
        cc.agentsSub = "OpenRouter · $12.50"
      } else if (step === 5) {
        out.prepaid = inspectPill()
        cc.agentsProviderLabel = "Gemini · Quota unavailable"
        cc.agentsUsageLabel = ""
        cc.agentsSub = "Gemini · Quota unavailable"
      } else if (step === 6) {
        out.fallback = inspectPill()
        console.log("TEST_RESULT=" + JSON.stringify(out))
        Qt.quit()
      }
    }
  }
}
"""
        res, _stdout, _stderr, _state = run_quickshell_scenario(qml)
        pill_dims = set()
        for key, prov, usage in [
            ("agy5h", "Antigravity", "5h/45%"),
            ("agyWeekly", "Antigravity", "W/78%"),
            ("agyBoth", "Antigravity", "5h/45% - W/78%"),
            ("codexBoth", "Codex", "5h/100% - W/55%"),
            ("prepaid", "OpenRouter", "$12.50"),
        ]:
            snap = res[key]
            self.assertIsNotNone(snap)
            self.assertEqual(snap["pillHeight"], 48)
            pill_dims.add((snap["pillWidth"], snap["pillHeight"]))
            by_text = {t["text"]: t for t in snap["texts"]}
            self.assertIn(usage, by_text, f"{key}: missing usage {usage} in {snap['texts']}")
            self.assertIn(prov, by_text, f"{key}: missing provider {prov} in {snap['texts']}")
            u = by_text[usage]
            p = by_text[prov]
            # Usage text is never truncated and sits off the right edge of the pill.
            self.assertFalse(u["truncated"], f"{key}: usage truncated: {u}")
            self.assertLessEqual(u["rightEdge"], snap["pillWidth"] - 10, f"{key}: usage too close to pill edge: {u}")
            # Provider is to the left of usage with a clean gutter and no overlap.
            self.assertLess(p["x"], u["x"], f"{key}: provider not left of usage")
            self.assertLessEqual(p["rightEdge"], u["x"] - 4, f"{key}: provider overlaps usage")
            # Fallback mode keeps identical pill dimensions and shows fallback text.
        fb = res["fallback"]
        pill_dims.add((fb["pillWidth"], fb["pillHeight"]))
        self.assertEqual(len(pill_dims), 1, f"Pill dimensions changed across settings: {pill_dims}")
        self.assertTrue(any(t["text"] == "Gemini · Quota unavailable" for t in fb["texts"]))

    def test_corrected_upstream_agy_schema_and_strict_both_no_substitution(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-agy-schema-") as bin_td:
            bin_dir = Path(bin_td)
            agy_json = json.dumps({
                "id": "agy",
                "name": "Antigravity",
                "ready": True,
                "tierLabel": "Pro",
                "limitsStale": False,
                "limits": [
                    {"label": "Session (5-hour)", "title": "Session", "percent": 0.0645, "resetsAt": "2099-01-01T05:00:00+00:00"},
                    {"label": "Weekly (7-day)", "title": "Weekly", "percent": 0.2716, "resetsAt": "2099-01-07T00:00:00+00:00"},
                    {"label": "Claude/GPT Session", "title": "Claude/GPT Session", "percent": 0.15, "resetsAt": "2099-01-01T05:00:00+00:00"},
                    {"label": "Claude/GPT Weekly", "title": "Claude/GPT Weekly", "percent": 0.05, "resetsAt": "2099-01-07T00:00:00+00:00"},
                ],
                "todayTotalTokens": 94000000,
            })
            cursor_json = json.dumps({
                "id": "cursor",
                "name": "Cursor",
                "ready": True,
                "tierLabel": "Pro",
                "limitsStale": False,
                "limits": [
                    {"label": "Monthly allowance", "title": "Monthly", "percent": 0.30, "resetsAt": "2099-02-01T00:00:00+00:00"},
                    {"label": "Spend limit", "title": "Spend limit", "percent": 0.60, "resetsAt": "2099-02-01T00:00:00+00:00"},
                ],
            })
            order_json = json.dumps(["agy", "cursor"])
            write_executable(
                bin_dir / "omarchy-agent-usage-update",
                f"""#!/usr/bin/env python3
import os
base = os.path.join(os.environ["XDG_STATE_HOME"], "omarchy", "agents")
usage_dir = os.path.join(base, "usage")
os.makedirs(usage_dir, exist_ok=True)
open(os.path.join(usage_dir, "agy.json"), "w").write({agy_json!r})
open(os.path.join(usage_dir, "cursor.json"), "w").write({cursor_json!r})
open(os.path.join(base, "order.json"), "w").write({order_json!r})
""",
            )
            qml = """
import QtQuick
import QtQuick.Window
import Quickshell
import qs.Commons as Commons
import "agents" as Agents

ShellRoot {
  property var out: ({})

  QtObject {
    id: fakeBar
    property color foreground: Commons.Color.foreground
    property color background: Commons.Color.background
    property color urgent: Commons.Color.urgent
    property string fontFamily: Commons.Style.font.family
    property var shell: null
  }

  Agents.Backend {
    id: backend
    enabled: true
    panelVisible: true
    pillProvider: "agy"
    pillWindow: "both"
  }

  Window {
    width: 448; height: 500; visible: true
    Agents.Panel {
      id: panel
      width: 448; height: 500
      backend: backend
      viewActive: true
      bar: fakeBar
    }
  }

  function collectTexts(item, list) {
    if (!item || !item.visible) return
    if (item.hasOwnProperty("text") && typeof item.text === "string" && item.text !== "") list.push(item.text)
    var kids = item.children || []
    for (var i = 0; i < kids.length; i++) collectTexts(kids[i], list)
  }

  Timer {
    interval: 900
    running: true
    onTriggered: {
      var texts = []
      collectTexts(panel, texts)
      out.panelTexts = texts
      out.agyBothProvider = backend.pillProviderText
      out.agyBothUsage = backend.pillUsageText
      var agy = backend.subscribedProviders[0]
      out.agyTooltip = agy ? panel.quotaTooltipText(panel.inlineQuotaItems(agy), false, 0, null) : ""

      // Switch to Cursor (Monthly + Spend only) with Both -> must NOT substitute Monthly or Spend
      backend.pillProvider = "cursor"
      backend.pillWindow = "both"
      out.cursorBothSub = backend.pillSubtitle
      out.cursorBothUsage = backend.pillUsageText

      console.log("TEST_RESULT=" + JSON.stringify(out))
      Qt.quit()
    }
  }
}
"""
            res, _stdout, _stderr, _state = run_quickshell_scenario(qml, extra_bin_dir=bin_dir)
            self.assertIn("94% 5hr", res["panelTexts"])
            self.assertIn("73% Weekly", res["panelTexts"])
            self.assertEqual(res["agyBothProvider"], "Antigravity")
            self.assertEqual(res["agyBothUsage"], "5h/94% - W/73%")
            self.assertIn("94% remaining", res["agyTooltip"])
            self.assertIn("73% remaining", res["agyTooltip"])
            self.assertIn("Claude/GPT: 85% remaining", res["agyTooltip"])
            self.assertIn("Claude/GPT: 95% remaining", res["agyTooltip"])
            self.assertEqual(res["cursorBothSub"], "Cursor · 5h & Weekly unavailable")
            self.assertEqual(res["cursorBothUsage"], "")

    def test_omarchy_46_capabilities_threshold_manual_switch_and_missing_translations(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-46-") as bin_td:
            bin_dir = Path(bin_td)
            actions_log = bin_dir / "actions.log"
            claude_json = json.dumps(sample_record(
                "claude",
                "Claude Code",
                percent=0.40,
                accounts=[
                    {"id": "main", "label": "Main", "active": True, "primary": True, "limits": [{"label": "Session (5-hour)", "percent": 0.40}]},
                    {"id": "work", "label": "Work", "active": False, "primary": False, "limits": [{"label": "Session (5-hour)", "percent": 0.10}]},
                ],
                accountSwitch={"threshold": 95},
                todayTotalTokens=0,
                recentDays=[],
                todayPrompts=0,
                todaySessions=0,
                modelUsage={},
            ))
            openrouter_json = json.dumps({
                "id": "openrouter",
                "name": "OpenRouter",
                "ready": True,
                "tierLabel": "Prepaid",
                "limits": [],
                "balance": {"remaining": 12.5, "funded": 50.0, "spent": 37.5, "currency": "USD", "estimated": True},
            })
            write_executable(
                bin_dir / "omarchy-agent-usage-update",
                f"""#!/usr/bin/env python3
import os
usage_dir = os.path.join(os.environ["XDG_STATE_HOME"], "omarchy", "agents", "usage")
os.makedirs(usage_dir, exist_ok=True)
open(os.path.join(usage_dir, "claude.json"), "w").write({claude_json!r})
open(os.path.join(usage_dir, "openrouter.json"), "w").write({openrouter_json!r})
""",
            )
            # Omarchy 4.6 binaries: threshold + use + rename + make (NO omarchy-agent-account-mode).
            for script in (
                "omarchy-agent-account-add",
                "omarchy-agent-account-use",
                "omarchy-agent-account-rename",
                "omarchy-agent-account-threshold",
                "omarchy-agent-make",
                "omarchy-agent-prompt",
            ):
                write_executable(
                    bin_dir / script,
                    f"""#!/usr/bin/env python3
import sys
open({str(actions_log)!r}, "a").write("{script} " + " ".join(sys.argv[1:]) + "\\n")
""",
                )

            # Omarchy 4.6-like catalog: includes renamed 4.6 keys, omits all 13 removed keys.
            catalog_46 = {
                "agents.title": "Agents",
                "agents.addTitle": "Add an agent",
                "agents.setUpTitle": "Set up your agent",
                "agents.letsMakeSomethingCool": "Let's make something cool",
                "agents.firstBecomesDefault": "The first one is your default",
                "agents.backToLimits": "Back to the limits",
                "agents.makeSomethingCool": "MAKE SOMETHING COOL",
                "agents.theme": "Theme",
                "agents.plugin": "Plugin",
                "agents.app": "App",
                "agents.startOnNew": "Start your default agent on a new %1",
                "agents.tierPrepaid": "Prepaid",
                "agents.balance": "Balance",
                "agents.starting": "Starting…",
                "agents.signInRequired": "Sign-in required",
                "agents.signInAgainAccount": "Sign in to this account again",
                "agents.signInAgainProvider": "Sign in to %1 again",
            }
            qml = """
import QtQuick
import QtQuick.Window
import Quickshell
import qs.Commons as Commons
import "agents" as Agents
import "agents/Model.js" as Model

ShellRoot {
  property var out: ({})
  property bool actionsSent: false
  property bool finished: false

  QtObject {
    id: fakeBar
    property color foreground: Commons.Color.foreground
    property color background: Commons.Color.background
    property color urgent: Commons.Color.urgent
    property string fontFamily: Commons.Style.font.family
    property var shell: null
  }

  Agents.Backend {
    id: backend
    enabled: true
    panelVisible: true
    onSubscribedProvidersChanged: {
      if (!actionsSent && backend.cliChecked && backend.subscribedProviders.length === 2) {
        actionsSent = true
        tInspect.start()
      }
    }
  }

  Window {
    width: 448; height: 600; visible: true
    Agents.Panel {
      id: panel
      width: 448; height: 600
      backend: backend
      viewActive: true
      bar: fakeBar
    }
  }

  function collectTexts(item, list) {
    if (!item || !item.visible) return
    if (item.hasOwnProperty("text") && typeof item.text === "string" && item.text !== "") list.push(item.text)
    var kids = item.children || []
    for (var i = 0; i < kids.length; i++) collectTexts(kids[i], list)
  }

  Timer {
    id: tInspect
    interval: 120
    onTriggered: {
      var texts = []
      collectTexts(panel, texts)
      out.panelTexts = texts
      out.heroPhrase = panel.heroPhrase
      out.addHeadingDefault = panel.addHeading
      backend.addProvider = "claude"
      backend.addStage = "name"
      out.addHeadingProvider = panel.addHeading
      backend.addStage = ""
      backend.addProvider = ""

      out.accountModeAvailable = backend.accountModeAvailable
      out.accountThresholdAvailable = backend.accountThresholdAvailable
      out.accountUseAvailable = backend.accountUseAvailable
      out.accountRenameAvailable = backend.accountRenameAvailable
      out.agentMakeAvailable = backend.agentMakeAvailable

      var rowKinds = []
      for (var r = 0; r < panel.keyRows.length; r++) {
        for (var c = 0; c < panel.keyRows[r].length; c++) rowKinds.push(panel.keyRows[r][c].kind)
      }
      out.keyRowKinds = rowKinds

      var openrouter = backend.subscribedProviders.find(function(p) { return p.providerId === "openrouter" })
      out.balanceDetail = openrouter ? panel.balanceDetailText(openrouter.balance) : ""
      out.starterAppCmd = Model.starterCommand(panel.starterPrompts[2], panel.agentMakeAvailable)
      out.starterAppPromptFallback = Model.starterCommand(panel.starterPrompts[2], false)

      // Toggle autoswitch via Panel helper must be a no-op on 4.6 (no error, no subprocess).
      panel.toggleSwitchMode()
      out.errorAfterPanelToggle = backend.actionError

      var claude = backend.subscribedProviders.find(function(p) { return p.providerId === "claude" })
      // Direct setSwitchMode fails closed without spawning a subprocess.
      backend.setSwitchMode(claude, "auto")
      out.errorAfterDirectMode = backend.actionError

      // Out-of-range threshold rejected cleanly without spawning a subprocess.
      backend.setSwitchThreshold(claude, 40)
      out.errorAfterBadThreshold = backend.actionError

      // Supported 4.6 account actions work end-to-end.
      backend.setSwitchThreshold(claude, 85)
      backend.useAccount(claude, claude.accounts[1])
      backend.renameAccount(claude, claude.accounts[1], "Team")
      tFinish.start()
    }
  }

  Timer {
    id: tFinish
    interval: 900
    onTriggered: {
      if (finished) return
      finished = true
      console.log("TEST_RESULT=" + JSON.stringify(out))
      Qt.quit()
    }
  }

  Timer {
    id: tSafety
    interval: 10000
    running: true
    onTriggered: {
      if (finished) return
      finished = true
      console.log("TEST_RESULT=" + JSON.stringify(out))
      Qt.quit()
    }
  }
}
"""
            res, _stdout, _stderr, _state = run_quickshell_scenario(
                qml, extra_bin_dir=bin_dir, i18n_strings=catalog_46
            )
            self.assertFalse(res["accountModeAvailable"])
            self.assertTrue(res["accountThresholdAvailable"])
            self.assertTrue(res["accountUseAvailable"])
            self.assertTrue(res["accountRenameAvailable"])
            self.assertTrue(res["agentMakeAvailable"])

            # Zero raw agents.* translation keys rendered anywhere.
            raw_keys = [t for t in res["panelTexts"] if "agents." in t]
            self.assertEqual(raw_keys, [], f"Raw i18n keys leaked to UI: {raw_keys}")
            self.assertEqual(res["heroPhrase"], "Let's make something cool")
            self.assertEqual(res["addHeadingDefault"], "Add an agent")
            self.assertEqual(res["addHeadingProvider"], "Add a Claude Code account")
            self.assertEqual(res["balanceDetail"], "≈ $37.50 of $50.00 spent")

            # Multi-account UI adapts to 4.6 notification threshold + manual switch.
            self.assertIn("Active", res["panelTexts"])
            self.assertIn("Use", res["panelTexts"])
            self.assertIn("Notify at 95%", res["panelTexts"])
            self.assertNotIn("Autoswitch", res["panelTexts"])
            self.assertIn("threshold", res["keyRowKinds"])
            self.assertIn("account", res["keyRowKinds"])
            self.assertNotIn("autoswitch", res["keyRowKinds"])

            # Starter prompts delegate to omarchy-agent-make when available and use omarchy-make-app on fallback.
            self.assertEqual(res["starterAppCmd"], ["omarchy-agent-make", "app"])
            self.assertEqual(res["starterAppPromptFallback"][0], "omarchy-agent-prompt")
            self.assertIn("omarchy-make-app", res["starterAppPromptFallback"][1])

            # Mode toggle is ignored cleanly; direct setSwitchMode fails closed; threshold/use/rename execute.
            self.assertEqual(res["errorAfterPanelToggle"], "")
            self.assertEqual(res["errorAfterDirectMode"], "Account action unavailable")
            self.assertEqual(res["errorAfterBadThreshold"], "Threshold must be between 50% and 100%")
            logged = actions_log.read_text(encoding="utf-8").splitlines()
            self.assertIn("omarchy-agent-account-threshold claude 85", logged)
            self.assertFalse(any("claude 40" in line for line in logged))
            self.assertIn("omarchy-agent-account-use claude work", logged)
            self.assertIn("omarchy-agent-account-rename claude work Team", logged)
            self.assertFalse(any("account-mode" in line for line in logged))

            # Empty catalog fallback resilience: none of the 13 reconciled strings leak raw keys.
            res_empty, _, _, _ = run_quickshell_scenario(
                qml, extra_bin_dir=bin_dir, i18n_strings={}
            )
            self.assertEqual(res_empty["heroPhrase"], "Subscriptions")
            self.assertEqual(res_empty["addHeadingDefault"], "Add an agent")
            self.assertEqual(res_empty["addHeadingProvider"], "Add a Claude Code account")
            self.assertEqual(res_empty["balanceDetail"], "≈ $37.50 of $50.00 spent")
            self.assertIn("Active", res_empty["panelTexts"])
            self.assertIn("Use", res_empty["panelTexts"])
            self.assertIn("Notify at 95%", res_empty["panelTexts"])

    def test_omarchy_45_backward_compatibility_preserves_autoswitch_when_mode_binary_exists(self):
        with tempfile.TemporaryDirectory(prefix="corner-agents-45-") as bin_td:
            bin_dir = Path(bin_td)
            actions_log = bin_dir / "actions.log"
            claude_json = json.dumps(sample_record(
                "claude",
                "Claude Code",
                percent=0.40,
                accounts=[
                    {"id": "main", "label": "Main", "active": True, "primary": True, "limits": [{"label": "Session (5-hour)", "percent": 0.40}]},
                    {"id": "work", "label": "Work", "active": False, "primary": False, "limits": [{"label": "Session (5-hour)", "percent": 0.10}]},
                ],
                accountSwitch={"mode": "manual", "threshold": 95},
                todayTotalTokens=0,
                recentDays=[],
                todayPrompts=0,
                todaySessions=0,
                modelUsage={},
            ))
            write_executable(
                bin_dir / "omarchy-agent-usage-update",
                f"""#!/usr/bin/env python3
import os
usage_dir = os.path.join(os.environ["XDG_STATE_HOME"], "omarchy", "agents", "usage")
os.makedirs(usage_dir, exist_ok=True)
open(os.path.join(usage_dir, "claude.json"), "w").write({claude_json!r})
""",
            )
            # Omarchy 4.5 binaries: mode + use + rename + prompt (NO threshold or make).
            for script in (
                "omarchy-agent-account-add",
                "omarchy-agent-account-use",
                "omarchy-agent-account-rename",
                "omarchy-agent-account-mode",
                "omarchy-agent-prompt",
            ):
                write_executable(
                    bin_dir / script,
                    f"""#!/usr/bin/env python3
import sys
open({str(actions_log)!r}, "a").write("{script} " + " ".join(sys.argv[1:]) + "\\n")
""",
                )

            catalog_45 = {
                "agents.title": "Agents",
                "agents.addAccount": "Add an account (4.5)",
                "agents.subscriptions": "Subscriptions (4.5)",
                "agents.active": "Active (4.5)",
                "agents.use": "Use (4.5)",
                "agents.autoswitch": "Autoswitch (4.5)",
                "agents.stopAutoSwitch": "Stop auto",
                "agents.switchAutoAt": "Auto at %1%",
                "agents.makeSomethingCool": "MAKE SOMETHING COOL",
                "agents.theme": "Theme",
                "agents.plugin": "Plugin",
                "agents.app": "App",
                "agents.startOnNew": "Start on %1",
            }
            qml = """
import QtQuick
import QtQuick.Window
import Quickshell
import qs.Commons as Commons
import "agents" as Agents

ShellRoot {
  property var out: ({})
  property bool actionsSent: false
  property bool finished: false

  QtObject {
    id: fakeBar
    property color foreground: Commons.Color.foreground
    property color background: Commons.Color.background
    property color urgent: Commons.Color.urgent
    property string fontFamily: Commons.Style.font.family
    property var shell: null
  }

  Agents.Backend {
    id: backend
    enabled: true
    panelVisible: true
    onSubscribedProvidersChanged: {
      if (!actionsSent && backend.cliChecked && backend.subscribedProviders.length === 1) {
        actionsSent = true
        tInspect.start()
      }
    }
  }

  Window {
    width: 448; height: 600; visible: true
    Agents.Panel {
      id: panel
      width: 448; height: 600
      backend: backend
      viewActive: true
      bar: fakeBar
    }
  }

  function collectTexts(item, list) {
    if (!item || !item.visible) return
    if (item.hasOwnProperty("text") && typeof item.text === "string" && item.text !== "") list.push(item.text)
    var kids = item.children || []
    for (var i = 0; i < kids.length; i++) collectTexts(kids[i], list)
  }

  Timer {
    id: tInspect
    interval: 120
    onTriggered: {
      var texts = []
      collectTexts(panel, texts)
      out.panelTexts = texts
      out.heroPhrase = panel.heroPhrase
      out.addHeadingDefault = panel.addHeading
      out.accountModeAvailable = backend.accountModeAvailable
      out.accountThresholdAvailable = backend.accountThresholdAvailable
      out.agentMakeAvailable = backend.agentMakeAvailable

      var rowKinds = []
      for (var r = 0; r < panel.keyRows.length; r++) {
        for (var c = 0; c < panel.keyRows[r].length; c++) rowKinds.push(panel.keyRows[r][c].kind)
      }
      out.keyRowKinds = rowKinds

      var claude = backend.subscribedProviders[0]
      backend.setSwitchThreshold(claude, 85)
      out.errorAfterThreshold = backend.actionError

      panel.toggleSwitchMode()
      tFinish.start()
    }
  }

  Timer {
    id: tFinish
    interval: 700
    onTriggered: {
      if (finished) return
      finished = true
      console.log("TEST_RESULT=" + JSON.stringify(out))
      Qt.quit()
    }
  }

  Timer {
    id: tSafety
    interval: 10000
    running: true
    onTriggered: {
      if (finished) return
      finished = true
      console.log("TEST_RESULT=" + JSON.stringify(out))
      Qt.quit()
    }
  }
}
"""
            res, _stdout, _stderr, _state = run_quickshell_scenario(
                qml, extra_bin_dir=bin_dir, i18n_strings=catalog_45
            )
            self.assertTrue(res["accountModeAvailable"])
            self.assertFalse(res["accountThresholdAvailable"])
            self.assertFalse(res["agentMakeAvailable"])
            self.assertEqual(res["heroPhrase"], "Subscriptions (4.5)")
            self.assertEqual(res["addHeadingDefault"], "Add an account (4.5)")
            self.assertIn("Active (4.5)", res["panelTexts"])
            self.assertIn("Use (4.5)", res["panelTexts"])
            self.assertFalse(any("Notify at" in t for t in res["panelTexts"]))
            self.assertIn("autoswitch", res["keyRowKinds"])
            self.assertIn("account", res["keyRowKinds"])
            self.assertNotIn("threshold", res["keyRowKinds"])
            self.assertEqual(res["errorAfterThreshold"], "Account action unavailable")
            logged = actions_log.read_text(encoding="utf-8").splitlines()
            self.assertIn("omarchy-agent-account-mode claude auto", logged)


if __name__ == "__main__":
    unittest.main()
