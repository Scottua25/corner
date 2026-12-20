#!/usr/bin/env python3
"""M3 acceptance tests: music.* settings persistence/reset/migration, DEC-04
external frontend detection/validation/launch, Music settings tab visibility,
and real-MPD outputs, setvol, disabled-mixer, and duplicate-guarded update.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests.mock_mpd import MockMpdServer  # noqa: E402
from tests.test_mpd_real import DisposableMpd, _find_free_loopback_port  # noqa: E402
from tests.test_music_integration import _run_quickshell_harness  # noqa: E402

QUICKSHELL_BIN = shutil.which("quickshell")
MPD_BIN = shutil.which("mpd")
FRONTEND_PROBE = REPO_ROOT / "music" / "frontend_probe.py"


def _make_fake_exec(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755)


class MusicM3FrontendProbeTest(unittest.TestCase):
    def test_frontend_probe_detects_presets_validates_and_rejects_injection(self) -> None:
        with tempfile.TemporaryDirectory(prefix="corner-m3-probe-") as td:
            root = Path(td)
            fake_bin = root / "bin"
            fake_data = root / "share"
            apps_dir = fake_data / "applications"
            apps_dir.mkdir(parents=True)

            _make_fake_exec(fake_bin / "rmpc")
            _make_fake_exec(fake_bin / "xdg-terminal-exec")
            _make_fake_exec(fake_bin / "gtk-launch")
            custom_gui = root / "custom-mpd-gui"
            _make_fake_exec(custom_gui)
            (apps_dir / "cantata.desktop").write_text("[Desktop Entry]\nName=Cantata\n", encoding="utf-8")

            env = os.environ.copy()
            env["PATH"] = str(fake_bin)
            env["XDG_DATA_HOME"] = str(fake_data)
            env["XDG_DATA_DIRS"] = str(fake_data)

            list_res = subprocess.run(
                [sys.executable, str(FRONTEND_PROBE), "list"],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            listed = json.loads(list_res.stdout)
            self.assertTrue(listed["ok"])
            preset_vals = [p["value"] for p in listed["presets"]]
            self.assertIn("rmpc", preset_vals)
            self.assertIn("cantata.desktop", preset_vals)

            # Resolve TUI preset
            res_rmpc = json.loads(
                subprocess.run(
                    [sys.executable, str(FRONTEND_PROBE), "resolve", "--", "rmpc"],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout
            )
            self.assertTrue(res_rmpc["ok"])
            self.assertEqual(res_rmpc["resolved"]["resolvedPath"], str(fake_bin / "rmpc"))
            self.assertEqual(res_rmpc["resolved"]["terminalLauncher"], str(fake_bin / "xdg-terminal-exec"))

            # Resolve .desktop preset
            res_desk = json.loads(
                subprocess.run(
                    [sys.executable, str(FRONTEND_PROBE), "resolve", "--", "cantata.desktop"],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout
            )
            self.assertTrue(res_desk["ok"])
            self.assertEqual(res_desk["resolved"]["desktopLauncher"], str(fake_bin / "gtk-launch"))

            # Resolve custom absolute GUI path
            res_gui = json.loads(
                subprocess.run(
                    [sys.executable, str(FRONTEND_PROBE), "resolve", "--", str(custom_gui)],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout
            )
            self.assertTrue(res_gui["ok"])
            self.assertEqual(res_gui["resolved"]["resolvedPath"], str(custom_gui))

            # Missing executable fails gracefully
            res_missing = json.loads(
                subprocess.run(
                    [sys.executable, str(FRONTEND_PROBE), "resolve", "--", "nonexistent-client"],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout
            )
            self.assertFalse(res_missing["ok"])
            self.assertFalse(res_missing["resolved"]["available"])

            # Shell injection / traversal rejected
            for bad in ("rmpc;id", "$(whoami)", "../bin/rmpc", "rmpc --arg", "a|b"):
                res_bad = json.loads(
                    subprocess.run(
                        [sys.executable, str(FRONTEND_PROBE), "resolve", "--", bad],
                        env=env,
                        capture_output=True,
                        text=True,
                        check=True,
                    ).stdout
                )
                self.assertFalse(res_bad["ok"], f"Injection must be rejected: {bad}")
                self.assertEqual(res_bad["resolved"]["kind"], "invalid")


@unittest.skipUnless(QUICKSHELL_BIN, "quickshell binary not found")
class MusicM3IntegrationTest(unittest.TestCase):
    @unittest.skipUnless(MPD_BIN, "mpd binary not found")
    def test_real_mpd_outputs_setvol_disabled_mixer_and_update_duplicate_prevention(self) -> None:
        with tempfile.TemporaryDirectory(prefix="corner-m3-real-") as td:
            port = _find_free_loopback_port()
            d = DisposableMpd(td, port)
            d.prepare()
            d.start()
            ep_id = f"tcp:127.0.0.1:{port}"
            try:
                qml = f"""
import QtQuick
import Quickshell
import "music" as MusicPanel

ShellRoot {{
  property var out: ({{}})
  property int stage: 0

  MusicPanel.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "settings"
    musicSettingsVisible: true
    endpointOverride: "{ep_id}"
    teardownGraceMs: 150
  }}

  Timer {{
    interval: 60
    repeat: true
    running: true
    onTriggered: {{
      if (stage === 0 && backend.sessionReady && backend.outputs.length === 2) {{
        out.settingsSubsystems = backend.activeSubsystemsKey
        out.initialOutputs = backend.outputs.map(function(o) {{ return {{ id: o.id, name: o.name, enabled: o.enabled }} }})
        out.initialVolSupported = backend.status.volumeSupported
        out.setVol42Accepted = backend.setVolume(42)
        stage = 1
      }} else if (stage === 1 && backend.status.volume === 42) {{
        out.volAfterSet = backend.status.volume
        // Enable Null BitPerfect (id 1, mixer_type "none") and disable Null Software (id 0)
        backend.setOutputEnabled(1, true)
        backend.setOutputEnabled(0, false)
        stage = 2
      }} else if (stage === 2 && backend.outputs.length === 2 && backend.outputs[0].enabled === false && backend.outputs[1].enabled === true) {{
        out.toggledOutputs = backend.outputs.map(function(o) {{ return {{ id: o.id, enabled: o.enabled }} }})
        // Re-enable Null Software (id 0) and test duplicate-guarded library update
        backend.setOutputEnabled(0, true)
        stage = 3
      }} else if (stage === 3 && backend.outputs.length === 2 && backend.outputs[0].enabled === true) {{
        out.firstUpdateAccepted = backend.updateLibrary()
        out.updatingImmediately = backend.libraryUpdating
        out.duplicateUpdateAccepted = backend.updateLibrary()
        stage = 4
      }} else if (stage === 4 && !backend.libraryUpdating && !backend.actionBusy && !backend.reconcileBusy) {{
        out.statusAfterUpdate = backend.libraryUpdateStatus
        // Leave Music settings tab -> watcher must stop cleanly after teardownGraceMs
        backend.musicSettingsVisible = false
        stage = 5
      }} else if (stage === 5 && !backend.watching && !backend.connected) {{
        out.stoppedAfterTabLeave = !backend.watching && !backend.connected
        console.log("RESULT_JSON:" + JSON.stringify(out))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 15000
    running: true
    onTriggered: {{
      out.timeoutStage = stage
      out.vol = backend.status.volume
      out.volSup = backend.status.volumeSupported
      out.outputsLen = backend.outputs.length
      out.updating = backend.libraryUpdating
      out.lastError = backend.lastError
      console.log("RESULT_JSON:" + JSON.stringify(out))
      Qt.quit()
    }}
  }}
}}
"""
                res = _run_quickshell_harness(qml, timeout=20.0)
                self.assertNotIn("timeoutStage", res, f"Harness timed out: {res}")
                self.assertEqual(res["settingsSubsystems"], "mixer,output,update")
                self.assertEqual(len(res["initialOutputs"]), 2)
                self.assertTrue(res["initialVolSupported"])
                self.assertTrue(res["setVol42Accepted"])
                self.assertEqual(res["volAfterSet"], 42)
                self.assertEqual(res["toggledOutputs"], [{"id": 0, "enabled": False}, {"id": 1, "enabled": True}])
                self.assertTrue(res["firstUpdateAccepted"])
                self.assertTrue(res["updatingImmediately"])
                self.assertFalse(res["duplicateUpdateAccepted"])
                self.assertEqual(res["statusAfterUpdate"], "Idle")
                self.assertTrue(res["stoppedAfterTabLeave"])
            finally:
                d.stop()

    @unittest.skipUnless(MPD_BIN, "mpd binary not found")
    def test_real_mpd_disabled_mixer_only_hides_and_rejects_setvol(self) -> None:
        with tempfile.TemporaryDirectory(prefix="corner-m3-nomixer-") as td:
            port = _find_free_loopback_port()
            d = DisposableMpd(td, port)
            d.prepare()
            # Configure real MPD strictly with mixer_type "none" (bit-perfect DAC).
            conf = f'''
music_directory "{d.music_dir}"
playlist_directory "{d.playlist_dir}"
db_file "{d.db_file}"
state_file "{d.state_file}"
pid_file "{d.pid_file}"
log_file "{d.log_file}"
bind_to_address "{d.unix_socket}"
bind_to_address "127.0.0.1"
port "{port}"
auto_update "no"

audio_output {{
    type "null"
    name "BitPerfect DAC"
    mixer_type "none"
}}
'''
            Path(d.conf_path).write_text(conf.strip() + "\n", encoding="utf-8")
            d.start()
            ep_id = f"tcp:127.0.0.1:{port}"
            try:
                qml = f"""
import QtQuick
import Quickshell
import "music" as MusicPanel

ShellRoot {{
  property var out: ({{}})

  MusicPanel.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "settings"
    musicSettingsVisible: true
    endpointOverride: "{ep_id}"
    teardownGraceMs: 100
  }}

  Timer {{
    interval: 60
    repeat: true
    running: true
    onTriggered: {{
      if (backend.sessionReady) {{
        out.vol = backend.status.volume
        out.volSupported = backend.status.volumeSupported
        out.setVolAccepted = backend.setVolume(50)
        out.outputsCount = backend.outputs.length
        backend.surfacePinned = false
        console.log("RESULT_JSON:" + JSON.stringify(out))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 10000
    running: true
    onTriggered: {{
      out.timeout = true
      console.log("RESULT_JSON:" + JSON.stringify(out))
      Qt.quit()
    }}
  }}
}}
"""
                res = _run_quickshell_harness(qml, timeout=15.0)
                self.assertNotIn("timeout", res, f"Harness timed out: {res}")
                self.assertEqual(res["vol"], -1)
                self.assertFalse(res["volSupported"])
                self.assertFalse(res["setVolAccepted"])
                self.assertEqual(res["outputsCount"], 1)
            finally:
                d.stop()

    @unittest.skipUnless(MPD_BIN, "mpd binary not found")
    def test_settings_persistence_reset_unknown_fields_and_external_launch_in_bar(self) -> None:
        with tempfile.TemporaryDirectory(prefix="corner-m3-bar-") as td:
            root = Path(td)
            fake_bin = root / "bin"
            _make_fake_exec(fake_bin / "rmpc")
            _make_fake_exec(fake_bin / "xdg-terminal-exec")
            cfg_home = root / "cfg"
            corner_cfg = cfg_home / "omarchy-corner"
            corner_cfg.mkdir(parents=True)
            settings_file = corner_cfg / "settings.json"
            # Existing pre-v1.3.0 settings file (no music group, plus unknown key preserved).
            settings_file.write_text(
                json.dumps({"position": "top-left", "customTop": "preserve-me"}) + "\n",
                encoding="utf-8",
            )

            port = _find_free_loopback_port()
            d = DisposableMpd(str(root / "mpd"), port)
            d.prepare()
            d.start()
            try:
                qml = f"""
import QtQuick
import Quickshell
import "." as Corner

ShellRoot {{
  property var out: ({{}})
  property int stage: 0

  Corner.Bar {{
    id: bar
  }}

  Timer {{
    interval: 80
    repeat: true
    running: true
    onTriggered: {{
      if (stage === 0 && bar.settingsLoaded && bar.scopes.length > 0) {{
        let sc = bar.scopes[0]
        let mb = sc.media.musicBackend
        mb.dryRunExternalLaunch = true
        out.defaultMpdMode = bar.preferences.musicMpdMode
        out.defaultCardAction = bar.preferences.musicCardAction
        out.defaultExternal = bar.preferences.musicExternalFrontend
        out.defaultAlbumView = bar.preferences.musicAlbumView
        out.defaultRemember = bar.preferences.musicRememberPosition
        out.musicSettingsOpenInitially = bar.musicSettingsOpen

        // Persist music settings + unknown key inside music group
        bar.updateSetting("music", "cardAction", "external")
        bar.updateSetting("music", "externalFrontend", "rmpc")
        bar.updateSetting("music", "albumView", "grid")
        bar.updateSetting("music", "rememberPosition", false)
        // Verify invalid external frontend is rejected cleanly
        bar.updateSetting("music", "externalFrontend", "rmpc;id")
        out.afterInvalidExternal = bar.preferences.musicExternalFrontend
        out.cardActionBound = sc.media.musicCardAction
        out.cardExternalBound = sc.media.musicExternalFrontend

        // Test validated DEC-04 launch (dry-run argv)
        mb.launchExternalFrontend("rmpc")
        stage = 1
      }} else if (stage === 1 && bar.scopes[0].media.musicBackend.lastLaunchedArgv.length > 0 && !bar.settingsDirty) {{
        let sc = bar.scopes[0]
        let mb = sc.media.musicBackend
        out.launchedArgv = mb.lastLaunchedArgv
        // Test unavailable frontend error handling
        mb.launchExternalFrontend("no-such-mpd-frontend")
        stage = 2
      }} else if (stage === 2 && bar.scopes[0].media.musicBackend.frontendLaunchError !== "") {{
        let sc = bar.scopes[0]
        let mb = sc.media.musicBackend
        out.missingFrontendError = mb.frontendLaunchError
        // Reset settings and verify music.* keys reset cleanly
        bar.resetSettings()
        stage = 3
      }} else if (stage === 3 && !bar.settingsDirty) {{
        out.afterResetCardAction = bar.preferences.musicCardAction
        out.afterResetExternal = bar.preferences.musicExternalFrontend
        out.afterResetAlbumView = bar.preferences.musicAlbumView
        out.afterResetRemember = bar.preferences.musicRememberPosition
        console.log("RESULT_JSON:" + JSON.stringify(out))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 15000
    running: true
    onTriggered: {{
      out.timeoutStage = stage
      out.settingsDirty = bar.settingsDirty
      out.settingsError = bar.settingsError
      console.log("RESULT_JSON:" + JSON.stringify(out))
      Qt.quit()
    }}
  }}
}}
"""
                res, logs = _run_quickshell_harness(
                    qml,
                    timeout=20.0,
                    extra_env={
                        "XDG_CONFIG_HOME": str(cfg_home),
                        "PATH": str(fake_bin) + ":" + os.environ.get("PATH", ""),
                        "MPD_HOST": "127.0.0.1",
                        "MPD_PORT": str(port),
                    },
                    stage_full_bar=True,
                    return_logs=True,
                )
                self.assertNotIn("timeoutStage", res, f"Bar M3 harness timed out: {res}\nLOGS:\n{logs}")
                self.assertNotIn("Binding loop", logs, f"Binding loop detected:\n{logs}")
                self.assertEqual(res["defaultMpdMode"], "auto")
                self.assertEqual(res["defaultCardAction"], "panel")
                self.assertEqual(res["defaultExternal"], "")
                self.assertEqual(res["defaultAlbumView"], "list")
                self.assertTrue(res["defaultRemember"])
                self.assertFalse(res["musicSettingsOpenInitially"])
                self.assertEqual(res["afterInvalidExternal"], "rmpc")
                self.assertEqual(res["cardActionBound"], "external")
                self.assertEqual(res["cardExternalBound"], "rmpc")
                self.assertEqual(res["launchedArgv"], [str(fake_bin / "xdg-terminal-exec"), "-e", str(fake_bin / "rmpc")])
                self.assertNotEqual(res["missingFrontendError"], "")
                self.assertEqual(res["afterResetCardAction"], "panel")
                self.assertEqual(res["afterResetExternal"], "")
                self.assertEqual(res["afterResetAlbumView"], "list")
                self.assertTrue(res["afterResetRemember"])

                # Verify settings.json on disk preserved unknown key and cleared known music keys on reset.
                saved = json.loads(settings_file.read_text(encoding="utf-8"))
                self.assertEqual(saved.get("customTop"), "preserve-me")
                self.assertNotIn("cardAction", saved.get("music", {}))
                self.assertNotIn("externalFrontend", saved.get("music", {}))
            finally:
                d.stop()

    def test_update_pending_survives_unrelated_reconcile_and_skips_when_external_update_active(self) -> None:
        """Finding 1: Unrelated reconciliation must not clear updateRequestPending while an
        update is queued/in-flight; if another MPD client starts an update while our update
        is queued, the queued update is dropped without sending a duplicate `update` RPC."""
        ext_triggered = {"done": False}

        def custom_handler(cmd_name, cmd_args, srv):
            if cmd_name == "setvol":
                if cmd_args == ["60"] and not ext_triggered["done"]:
                    ext_triggered["done"] = True
                    # Simulate another MPD client starting DB update job #9 while setvol is running
                    srv.status_map["updating_db"] = "9"
                    srv.push_idle_event(["update"])
                import time as _t
                _t.sleep(0.35)
            return None

        server = MockMpdServer(kind="tcp", custom_handler=custom_handler)
        server.start()
        try:
            qml = f"""
import QtQuick
import Quickshell
import "music" as MusicPanel

ShellRoot {{
  property var out: ({{}})
  property int stage: 0
  property bool sawReconcileBusy: false

  MusicPanel.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "settings"
    musicSettingsVisible: true
    endpointOverride: "{server.endpoint_id}"
    teardownGraceMs: 100
  }}

  Timer {{
    interval: 40
    repeat: true
    running: true
    onTriggered: {{
      if (stage === 0 && backend.sessionReady) {{
        // Part A: Queue setvol (200ms) + updateLibrary(), then run an UNRELATED reconcile!
        backend.setVolume(55)
        out.partAUpdateAccepted = backend.updateLibrary()
        backend.requestReconcile()
        stage = 1
      }} else if (stage === 1) {{
        if (backend.reconcileBusy) sawReconcileBusy = true
        if (sawReconcileBusy && !backend.reconcileBusy) {{
          // Unrelated reconcile finished while update is still queued/in-flight!
          out.pendingAfterUnrelatedReconcile = backend.updateRequestPending
          out.duplicateBlockedAfterReconcile = !backend.updateLibrary()
          stage = 2
        }}
      }} else if (stage === 2 && !backend.libraryUpdating && !backend.actionBusy && !backend.reconcileBusy) {{
        // Part B: Queue setvol 60 (triggers external updating_db=9 via idle) + updateLibrary()
        backend.setVolume(60)
        out.partBUpdateQueued = backend.updateLibrary()
        stage = 3
      }} else if (stage === 3 && backend.status.updatingDb === 9 && !backend.actionBusy) {{
        out.externalUpdatingDb = backend.status.updatingDb
        out.externalUpdateStatus = backend.libraryUpdateStatus
        out.blockedWhileExternalActive = !backend.updateLibrary()
        backend.surfacePinned = false
        stage = 4
      }} else if (stage === 4 && !backend.watching && !backend.connected) {{
        console.log("RESULT_JSON:" + JSON.stringify(out))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 14000
    running: true
    onTriggered: {{
      out.timeoutStage = stage
      out.pending = backend.updateRequestPending
      out.updatingDb = backend.status.updatingDb
      out.actionBusy = backend.actionBusy
      console.log("RESULT_JSON:" + JSON.stringify(out))
      Qt.quit()
    }}
  }}
}}
"""
            res = _run_quickshell_harness(qml, timeout=18.0)
            self.assertNotIn("timeoutStage", res, f"Harness timed out: {res}")
            self.assertTrue(res["partAUpdateAccepted"])
            self.assertTrue(res["pendingAfterUnrelatedReconcile"])
            self.assertTrue(res["duplicateBlockedAfterReconcile"])
            self.assertTrue(res["partBUpdateQueued"])
            self.assertEqual(res["externalUpdatingDb"], 9)
            self.assertEqual(res["externalUpdateStatus"], "Updating library… (Job #9)")
            self.assertTrue(res["blockedWhileExternalActive"])
            # Part A sent 1 `update`; Part B dropped its queued `update` when updating_db=9 arrived!
            update_cmds = [c for c in server.received_commands if c == "update"]
            self.assertEqual(len(update_cmds), 1)
        finally:
            server.stop()

    @unittest.skipUnless(MPD_BIN, "mpd binary not found")
    def test_mediacard_external_launch_failure_keeps_bar_open_and_shows_feedback(self) -> None:
        """Finding 2: Through the actual MediaCard activation path in production Bar.qml,
        an unavailable external frontend keeps Corner open and shows visible error feedback;
        a valid available frontend dismisses Corner only after launch dispatch."""
        with tempfile.TemporaryDirectory(prefix="corner-m3-card-ext-") as td:
            root = Path(td)
            fake_bin = root / "bin"
            _make_fake_exec(fake_bin / "rmpc")
            _make_fake_exec(fake_bin / "xdg-terminal-exec")
            cfg_home = root / "cfg"
            corner_cfg = cfg_home / "omarchy-corner"
            corner_cfg.mkdir(parents=True)
            (corner_cfg / "settings.json").write_text(
                json.dumps({
                    "music": {
                        "mpdMode": "auto",
                        "cardAction": "external",
                        "externalFrontend": "missing-mpd-client",
                    }
                }) + "\n",
                encoding="utf-8",
            )

            port = _find_free_loopback_port()
            d = DisposableMpd(str(root / "mpd"), port)
            d.prepare()
            d.start()
            try:
                qml = """
import QtQuick
import Quickshell
import "." as Corner

ShellRoot {
  property var out: ({})
  property int stage: 0

  Corner.Bar {
    id: bar
  }

  Timer {
    interval: 80
    repeat: true
    running: true
    onTriggered: {
      if (stage === 0 && bar.settingsLoaded && bar.scopes.length > 0) {
        let sc = bar.scopes[0]
        sc.media.musicBackend.dryRunExternalLaunch = true
        sc.pinned = true
        stage = 1
      } else if (stage === 1 && bar.scopes[0].media.musicBackend.sessionReady && bar.scopes[0].media.isNativeMpdSelected) {
        let sc = bar.scopes[0]
        // Trigger actual MediaCard activation with missing frontend
        sc.media.activateMpdCard()
        out.pinnedImmediatelyAfterActivate = sc.pinned
        stage = 2
      } else if (stage === 2 && bar.scopes[0].media.handoffMessage !== "") {
        let sc = bar.scopes[0]
        out.pinnedAfterMissingFailure = sc.pinned
        out.visibleErrorMessage = sc.media.handoffMessage
        // Now configure an available frontend and activate MediaCard again
        bar.updateSetting("music", "externalFrontend", "rmpc")
        stage = 3
      } else if (stage === 3 && bar.scopes[0].media.musicExternalFrontend === "rmpc") {
        let sc = bar.scopes[0]
        sc.media.activateMpdCard()
        stage = 4
      } else if (stage === 4 && !bar.scopes[0].pinned && bar.scopes[0].media.musicBackend.lastLaunchedArgv.length > 0) {
        let sc = bar.scopes[0]
        out.dismissedAfterValidLaunch = !sc.pinned
        out.launchedArgv = sc.media.musicBackend.lastLaunchedArgv
        console.log("RESULT_JSON:" + JSON.stringify(out))
        Qt.quit()
      }
    }
  }

  Timer {
    interval: 15000
    running: true
    onTriggered: {
      let sc = bar.scopes.length > 0 ? bar.scopes[0] : null
      out.timeoutStage = stage
      out.pinned = sc ? sc.pinned : false
      out.handoffMessage = sc && sc.media ? sc.media.handoffMessage : ""
      console.log("RESULT_JSON:" + JSON.stringify(out))
      Qt.quit()
    }
  }
}
"""
                res, logs = _run_quickshell_harness(
                    qml,
                    timeout=20.0,
                    extra_env={
                        "XDG_CONFIG_HOME": str(cfg_home),
                        "PATH": str(fake_bin) + ":" + os.environ.get("PATH", ""),
                        "MPD_HOST": "127.0.0.1",
                        "MPD_PORT": str(port),
                    },
                    stage_full_bar=True,
                    return_logs=True,
                )
                self.assertNotIn("timeoutStage", res, f"Harness timed out: {res}\nLOGS:\n{logs}")
                self.assertNotIn("Binding loop", logs, f"Binding loop detected:\n{logs}")
                self.assertTrue(res["pinnedImmediatelyAfterActivate"])
                self.assertTrue(res["pinnedAfterMissingFailure"])
                self.assertIn("missing-mpd-client", res["visibleErrorMessage"])
                self.assertTrue(res["dismissedAfterValidLaunch"])
                self.assertEqual(res["launchedArgv"], [str(fake_bin / "xdg-terminal-exec"), "-e", str(fake_bin / "rmpc")])
            finally:
                d.stop()


if __name__ == "__main__":
    unittest.main()
