#!/usr/bin/env python3
"""Headless Quickshell integration & acceptance tests for Corner v1.3.0 M4:
Expanded Music Panel (`music/Panel.qml`, `music/NowPlaying.qml`, `music/QueueView.qml`),
`Bar.qml` integration (`480 px` / `448 px` geometry & height bounds),
Queue operations (Play Now/Next/Append, playid, deleteid, drag-and-drop + keyboard moveid,
stale-queue rejection, partial/unknown outcome handling without retry, Clear Queue confirm,
Save Queue with safe native replace & MPD < 0.24 rejection),
expanded-panel playback handoff + ambiguous-bridge safeguards,
bounded session navigation persistence (`music.rememberPosition`, `music.albumView`),
array release & query cancellation on panel close, and 2s watcher teardown grace.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from music import mpd_client as mpd  # noqa: E402
from tests.mock_mpd import MockMpdServer  # noqa: E402
from tests.test_mpd_real import DisposableMpd, _find_free_loopback_port, _write_silent_wav  # noqa: E402

QUICKSHELL_BIN = shutil.which("quickshell")
MPD_BIN = shutil.which("mpd")


def _stage_music_panel_qml(qs_dir: Path) -> None:
    """Stage minimal Corner QML/JS files and qs.Commons/qs.Ui stubs into qs_dir."""
    (qs_dir / "Commons").mkdir(parents=True, exist_ok=True)
    (qs_dir / "Ui").mkdir(parents=True, exist_ok=True)
    (qs_dir / "music").mkdir(parents=True, exist_ok=True)

    (qs_dir / "Commons" / "qmldir").write_text(
        "singleton Color 1.0 Color.qml\nsingleton Style 1.0 Style.qml\nsingleton Util 1.0 Util.qml\n",
        encoding="utf-8",
    )
    (qs_dir / "Commons" / "Color.qml").write_text(
        "pragma Singleton\nimport QtQuick\nQtObject {\n"
        "  readonly property color foreground: '#ffffff'\n"
        "  readonly property color background: '#121212'\n"
        "  readonly property color accent: '#4ea1ff'\n"
        "  readonly property color urgent: '#ff4545'\n"
        "}\n",
        encoding="utf-8",
    )
    (qs_dir / "Commons" / "Style.qml").write_text(
        "pragma Singleton\nimport QtQuick\nQtObject {\n"
        "  readonly property var font: ({ family: 'sans' })\n"
        "  readonly property real cornerRadius: 14\n"
        "  function duration(ms) { return ms }\n"
        "}\n",
        encoding="utf-8",
    )
    (qs_dir / "Commons" / "Util.qml").write_text(
        "pragma Singleton\nimport QtQuick\nQtObject { function fileUrl(p) { return 'file://' + p } }\n",
        encoding="utf-8",
    )
    (qs_dir / "Ui" / "qmldir").write_text(
        "SizedImage 1.0 SizedImage.qml\nPanelToolTip 1.0 PanelToolTip.qml\n",
        encoding="utf-8",
    )
    (qs_dir / "Ui" / "SizedImage.qml").write_text(
        "import QtQuick\nImage { property string url: ''; property bool crop: false; source: url; asynchronous: false }\n",
        encoding="utf-8",
    )
    (qs_dir / "Ui" / "PanelToolTip.qml").write_text(
        "import QtQuick\nItem { property string text: ''; property string fontFamily: ''; property int delay: 400 }\n",
        encoding="utf-8",
    )

    for rel in (
        "BoundedProcess.qml",
        "MediaCard.qml",
        "MediaModel.js",
        "media_artwork.py",
        "music/Backend.qml",
        "music/Model.js",
        "music/NowPlaying.qml",
        "music/QueueView.qml",
        "music/LibraryView.qml",
        "music/PlaylistsView.qml",
        "music/Panel.qml",
        "music/mpd_client.py",
        "music/mpd_ops.py",
        "music/frontend_probe.py",
    ):
        shutil.copy2(REPO_ROOT / rel, qs_dir / rel)


def _run_qs(
    qml_body: str,
    timeout: float = 25.0,
    extra_env: dict | None = None,
    stage_full_bar: bool = False,
    window_size: tuple[int, int] = (1280, 720),
) -> tuple[dict, str, str]:
    with tempfile.TemporaryDirectory(prefix="corner-m4-qs-") as td:
        root = Path(td)
        qs_dir = root / "qs"
        runtime_dir = root / "runtime"
        home_dir = root / "home"
        runtime_dir.mkdir(parents=True)
        runtime_dir.chmod(0o700)
        home_dir.mkdir(parents=True)

        if stage_full_bar:
            qs_dir.mkdir(parents=True, exist_ok=True)
            omarchy_shell = Path("/usr/share/omarchy/shell")
            if (omarchy_shell / "Commons").is_dir() and (omarchy_shell / "Ui").is_dir():
                os.symlink(omarchy_shell / "Commons", qs_dir / "Commons")
                os.symlink(omarchy_shell / "Ui", qs_dir / "Ui")
            else:
                _stage_music_panel_qml(qs_dir)
            for item in REPO_ROOT.iterdir():
                if item.name in (".git", "tests", "__pycache__", "Commons", "Ui", "shell.qml", "Bar.qml"):
                    continue
                target = qs_dir / item.name
                if not target.exists():
                    os.symlink(item, target)
            w, h = window_size
            bar_src = (REPO_ROOT / "Bar.qml").read_text(encoding="utf-8")
            bar_lines = []
            for ln in bar_src.splitlines():
                stripped = ln.strip()
                if stripped == "PanelWindow {":
                    bar_lines.append(ln.replace("PanelWindow {", f"FloatingWindow {{ visible: true; width: {w}; height: {h}"))
                elif stripped.startswith(("WlrLayershell.", "exclusionMode:", "mask:", "screen: scope.modelData", "anchors { top: true; bottom: true; left: true; right: true }")):
                    continue
                else:
                    bar_lines.append(ln)
            (qs_dir / "Bar.qml").write_text("\n".join(bar_lines) + "\n", encoding="utf-8")
        else:
            _stage_music_panel_qml(qs_dir)

        (qs_dir / "shell.qml").write_text(qml_body, encoding="utf-8")

        env = os.environ.copy()
        env["QT_QPA_PLATFORM"] = "offscreen"
        env["QT_QPA_PLATFORMTHEME"] = ""
        env["XDG_RUNTIME_DIR"] = str(runtime_dir)
        env["HOME"] = str(home_dir)
        env["XDG_CONFIG_HOME"] = str(home_dir / ".config")
        env["XDG_CACHE_HOME"] = str(home_dir / ".cache")
        env["QML2_IMPORT_PATH"] = str(qs_dir)
        env.pop("MPD_HOST", None)
        env.pop("MPD_PORT", None)
        if extra_env:
            env.update(extra_env)

        proc = subprocess.run(
            [QUICKSHELL_BIN, "-p", str(qs_dir / "shell.qml"), "--no-duplicate"],
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        result = None
        for line in (proc.stdout + "\n" + proc.stderr).splitlines():
            if "M4_RESULT:" in line:
                raw = line.split("M4_RESULT:", 1)[1].strip()
                if raw.endswith('"'):
                    raw = raw[:-1]
                result = json.loads(raw)
        if result is None:
            raise AssertionError(
                f"Quickshell harness failed (rc={proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return result, proc.stdout, proc.stderr


def _assert_clean_qml_logs(testcase: unittest.TestCase, stdout: str, stderr: str) -> None:
    combined = stdout + "\n" + stderr
    for line in combined.splitlines():
        if "M4_RESULT:" in line:
            continue
        lower = line.lower()
        for bad in ("typeerror", "referenceerror", "cannot assign", "unable to assign", "binding loop", "qml warning"):
            if bad in lower and "music/" in lower:
                testcase.fail(f"Unexpected QML error/warning in log: {line}")


@unittest.skipIf(QUICKSHELL_BIN is None, "quickshell not installed")
class TestMusicPanelM4(unittest.TestCase):
    def _create_real_mpd(self) -> tuple[tempfile.TemporaryDirectory, DisposableMpd, mpd.Endpoint, mpd.Endpoint]:
        td = tempfile.TemporaryDirectory(prefix="corner-m4-qs-mpd-")
        self.addCleanup(td.cleanup)
        port = _find_free_loopback_port()
        srv = DisposableMpd(td.name, port)
        self.addCleanup(srv.stop)
        srv.prepare()
        for nm in ("A.wav", "B.wav", "C.wav", "D.wav", "X.wav"):
            _write_silent_wav(os.path.join(srv.music_dir, "Set", nm), duration_sec=4.0)
        srv.start()
        unix_ep = mpd.parse_mpd_host(srv.unix_socket)
        tcp_ep = mpd.parse_mpd_host("127.0.0.1", str(port))
        with mpd.MpdConnection(unix_ep) as conn:
            conn.execute("update")
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))["updatingDb"] == 0:
                    break
                time.sleep(0.05)
            conn.execute("clear")
            for nm in ("A.wav", "B.wav", "C.wav", "D.wav"):
                conn.execute("addid", (f"Set/{nm}",))
            conn.execute("play", (0,))
        return td, srv, unix_ep, tcp_ep

    @unittest.skipIf(MPD_BIN is None, "mpd not installed")
    def test_staged_production_bar_music_panel_geometry_and_external_launch(self) -> None:
        _td, srv, _unix_ep, _tcp_ep = self._create_real_mpd()
        fake_bin_dir = tempfile.TemporaryDirectory(prefix="corner-m4-bin-")
        self.addCleanup(fake_bin_dir.cleanup)
        fake_gui = Path(fake_bin_dir.name) / "my-mpd-gui"
        fake_gui.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_gui.chmod(0o755)

        qml = f"""
import QtQuick
import Quickshell
import "." as Corner

ShellRoot {{
  id: root
  Corner.Bar {{ id: bar }}

  property int step: 0
  property var report: ({{}})

  function findByName(obj, name) {{
    if (!obj) return null
    if (obj.objectName === name) return obj
    var lists = [obj.children || [], obj.resources || []]
    for (var l = 0; l < lists.length; l++) {{
      var ch = lists[l]
      for (var i = 0; i < ch.length; i++) {{
        var found = findByName(ch[i], name)
        if (found) return found
      }}
    }}
    return null
  }}

  function failNow(msg) {{
    console.log("M4_RESULT:" + JSON.stringify({{ ok: false, error: msg, report: report }}))
    Qt.quit()
  }}

  Timer {{
    interval: 120
    repeat: true
    running: true
    onTriggered: {{
      if (!bar.scopes || bar.scopes.length === 0) return
      let sc = bar.scopes[0]
      let mb = sc.musicBackend
      if (!mb) return

      if (root.step === 0) {{
        mb.dryRunExternalLaunch = true
        sc.pinned = true
        sc.view = "music"
        root.step = 1
        return
      }}

      if (root.step === 5 && !sc.pinned) {{
        report.dismissedAfterLaunch = !sc.pinned
        report.launchedArgv = mb.lastLaunchedArgv
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
        return
      }}

      let mv = sc.music
      if (!mv || !mv.backend) return

      if (root.step === 1 && mv.backend.connected && mv.backend.queueItems.length === 4 && Math.round(mv.width) === 448) {{
        let extBtn = findByName(mv, "musicExternalBtn")
        let queueList = findByName(mv, "musicQueueList")
        report.panelWidth = mv.width
        report.expectedHeight = Math.min(720, Math.max(460, Math.round(720 * 0.72)))
        report.preferredContentHeight = mv.preferredContentHeight
        report.extHiddenWhenEmpty = extBtn ? !extBtn.visible : false
        report.queueLoadedCount = mv.backend.queueItems.length
        report.listVisible = queueList ? queueList.visible : false
        report.tabCount = mv.tabSpecs.length

        // Configure invalid external frontend -> button stays hidden; configure nonexistent -> visible & error keeps panel open
        bar.updateSetting("music", "externalFrontend", "nonexistent-mpd-client-xyz")
        root.step = 2
        return
      }}

      if (root.step === 2 && mv.externalFrontend === "nonexistent-mpd-client-xyz") {{
        let extBtn = findByName(mv, "musicExternalBtn")
        let badge = findByName(mv, "musicStatusBadge")
        let badgeText = findByName(mv, "musicStatusBadgeText")
        let badgeTip = findByName(mv, "musicStatusBadgeToolTip")
        report.extVisibleWhenConfigured = extBtn ? extBtn.visible : false
        report.badgeRight = badge ? (badge.mapToItem(mv, 0, 0).x + badge.width) : -1
        report.extBtnLeft = extBtn ? extBtn.mapToItem(mv, 0, 0).x : -1
        report.badgeText = badgeText ? String(badgeText.text || "") : ""
        report.badgeTooltip = badgeTip ? String(badgeTip.text || "") : ""
        mv.backend.launchExternalFrontend(mv.externalFrontend)
        root.step = 3
        return
      }}

      if (root.step === 3 && mv.backend.frontendLaunchError !== "") {{
        report.launchFailureKeptOpen = sc.pinned === true
        report.launchFailureBanner = mv.bannerText
        // Now configure real fake_gui executable -> launch succeeds and dismisses Corner!
        bar.updateSetting("music", "externalFrontend", "{fake_gui}")
        root.step = 4
        return
      }}

      if (root.step === 4 && mv.externalFrontend === "{fake_gui}") {{
        mv.backend.launchExternalFrontend(mv.externalFrontend)
        root.step = 5
        return
      }}
    }}
  }}

  Timer {{
    interval: 15000
    running: true
    onTriggered: root.failNow("Timeout at step " + root.step)
  }}
}}
"""
        res, stdout, stderr = _run_qs(
            qml,
            stage_full_bar=True,
            extra_env={"MPD_HOST": srv.unix_socket, "PATH": fake_bin_dir.name + ":" + os.environ.get("PATH", "")},
            window_size=(1280, 720),
        )
        _assert_clean_qml_logs(self, stdout, stderr)
        self.assertTrue(res["ok"], res)
        rep = res["report"]
        self.assertEqual(rep["panelWidth"], 448)
        self.assertEqual(rep["tabCount"], 6)
        self.assertEqual(rep["queueLoadedCount"], 4)
        self.assertTrue(rep["listVisible"])
        self.assertTrue(rep["extHiddenWhenEmpty"])
        self.assertTrue(rep["extVisibleWhenConfigured"])
        self.assertEqual(rep["badgeText"], "MPD")
        self.assertIn("Connected", rep["badgeTooltip"])
        self.assertLess(rep["badgeRight"], rep["extBtnLeft"], f"Status badge overlapped external launch button: {rep}")
        self.assertTrue(rep["launchFailureKeptOpen"])
        self.assertNotEqual(rep["launchFailureBanner"], "")
        self.assertTrue(rep["dismissedAfterLaunch"])
        self.assertEqual(rep["launchedArgv"], [str(fake_gui)])

    @unittest.skipIf(MPD_BIN is None, "mpd not installed")
    def test_queue_view_reorder_clear_save_and_external_sync_real_mpd(self) -> None:
        _td, srv, unix_ep, tcp_ep = self._create_real_mpd()

        qml = f"""
import QtQuick
import Quickshell
import "music" as Music

ShellRoot {{
  id: root

  Music.Backend {{
    id: backend
    endpointOverride: "unix:{srv.unix_socket}"
    surfacePinned: true
    activeView: "music"
    teardownGraceMs: 200
  }}

  FloatingWindow {{
    visible: true
    width: 480
    height: 600
    Music.Panel {{
      id: panel
      anchors.fill: parent
      anchors.margins: 16
      backend: backend
      viewActive: true
      playersOverride: []
    }}
  }}

  property int step: 0
  property var report: ({{}})
  property int baselineVersion: -1

  function findByName(obj, name) {{
    if (!obj) return null
    if (obj.objectName === name) return obj
    var lists = [obj.children || [], obj.resources || []]
    for (var l = 0; l < lists.length; l++) {{
      var ch = lists[l]
      for (var i = 0; i < ch.length; i++) {{
        var found = findByName(ch[i], name)
        if (found) return found
      }}
    }}
    return null
  }}

  function uris() {{
    return backend.queueItems.map(function(x) {{ return x.uri }})
  }}

  Timer {{
    interval: 100
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady && backend.queueItems.length === 4) {{
        let qv = findByName(panel, "musicQueueView")
        // 1. Click/play existing queue item C (index 2) without duplicate insertion
        report.initialUris = uris()
        let cId = backend.queueItems[2].id
        qv.playItemRequested(cId)
        root.step = 1
        return
      }}

      if (root.step === 1 && backend.currentSong.uri === "Set/C.wav") {{
        report.afterPlayIdCount = backend.queueItems.length
        // 2. Keyboard reorder: select index 3 (D.wav) by stable song ID and Shift+Up -> moves to index 2
        let qv = findByName(panel, "musicQueueView")
        qv.selectByIndex(3)
        qv.handleKeyEvent({{ key: Qt.Key_Up, modifiers: Qt.ShiftModifier, accepted: false }})
        root.step = 2
        return
      }}

      if (root.step === 2 && uris().join(",") === "Set/A.wav,Set/B.wav,Set/D.wav,Set/C.wav") {{
        report.afterKeyboardReorder = uris()
        // 3. Drag-and-drop reorder: move index 2 (D.wav) to index 0 -> [D, A, B, C]
        let qv = findByName(panel, "musicQueueView")
        qv.commitDragReorder(2, 0)
        root.step = 3
        return
      }}

      if (root.step === 3 && uris().join(",") === "Set/D.wav,Set/A.wav,Set/B.wav,Set/C.wav") {{
        report.afterDragReorder = uris()
        // 4. Stale revision reorder rejected conservatively (expectedVersion = current - 1)
        let staleVer = backend.queuePlaylistVersion - 1
        backend.reorderQueueItem(backend.queueItems[0].id, 2, staleVer)
        root.step = 4
        return
      }}

      if (root.step === 4 && backend.queueNotice.indexOf("changed externally") >= 0) {{
        report.staleNotice = backend.queueNotice
        report.afterStaleUris = uris()
        // 5. Save Queue as Playlist -> create "PanelMix", then trigger overwrite confirmation & replace
        panel.openSaveQueue()
        panel.saveQueueDraft = "PanelMix"
        panel.submitSaveQueue(false)
        root.step = 5
        return
      }}

      if (root.step === 5 && !panel.saveQueueOpen && backend.queueNotice.indexOf("Saved playlist") >= 0) {{
        report.savedNew = true
        // Remove B.wav via deleteid, then save again under same name "PanelMix" -> triggers inline replace confirm
        backend.removeQueueItem(backend.queueItems[2].id)
        root.step = 6
        return
      }}

      if (root.step === 6 && backend.queueItems.length === 3) {{
        report.afterDeleteId = uris()
        panel.openSaveQueue()
        panel.saveQueueDraft = "PanelMix"
        panel.submitSaveQueue(false)
        root.step = 7
        return
      }}

      if (root.step === 7 && panel.saveConflictName === "PanelMix" && panel.saveConflictCanReplace) {{
        let confirmRow = findByName(panel, "saveQueueReplaceConfirm")
        report.replaceConfirmVisible = confirmRow ? confirmRow.visible : false
        panel.submitSaveQueue(true)
        root.step = 8
        return
      }}

      if (root.step === 8 && !panel.saveQueueOpen && backend.queueNotice.indexOf("Replaced playlist") >= 0) {{
        report.replacedExisting = true
        // 6. Clear Queue requires inline confirmation (cancel preserves queue, confirm clears)
        panel.openClearConfirm()
        report.clearConfirmShown = panel.confirmClearOpen
        panel.confirmClearOpen = false
        report.afterCancelClearLen = backend.queueTotalLength
        panel.openClearConfirm()
        panel.confirmClearQueue()
        root.step = 9
        return
      }}

      if (root.step === 9 && backend.queueTotalLength === 0 && backend.queueItems.length === 0) {{
        report.clearedQueue = true
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 18000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, error: "Timeout at step " + root.step, notice: backend.queueNotice, uris: uris(), report: report }}))
      Qt.quit()
    }}
  }}
}}
"""
        res, stdout, stderr = _run_qs(qml)
        _assert_clean_qml_logs(self, stdout, stderr)
        self.assertTrue(res["ok"], res)
        rep = res["report"]
        self.assertEqual(rep["afterPlayIdCount"], 4)
        self.assertEqual(rep["afterKeyboardReorder"], ["Set/A.wav", "Set/B.wav", "Set/D.wav", "Set/C.wav"])
        self.assertEqual(rep["afterDragReorder"], ["Set/D.wav", "Set/A.wav", "Set/B.wav", "Set/C.wav"])
        self.assertEqual(rep["afterStaleUris"], ["Set/D.wav", "Set/A.wav", "Set/B.wav", "Set/C.wav"])
        self.assertTrue(rep["savedNew"])
        self.assertEqual(rep["afterDeleteId"], ["Set/D.wav", "Set/A.wav", "Set/C.wav"])
        self.assertTrue(rep["replaceConfirmVisible"])
        self.assertTrue(rep["replacedExisting"])
        self.assertTrue(rep["clearConfirmShown"])
        self.assertEqual(rep["afterCancelClearLen"], 3)
        self.assertTrue(rep["clearedQueue"])

        # Verify authoritative real MPD stored playlist contains the replaced 3-track queue!
        with mpd.MpdConnection(tcp_ep) as ext:
            pl_uris = mpd.parse_list_values(ext.execute("listplaylist", ("PanelMix",)), "file")
            self.assertEqual(pl_uris, ["Set/D.wav", "Set/A.wav", "Set/C.wav"])

    def test_mpd_pre024_unsupported_replace_partial_outcome_stale_query_and_501_limit(self) -> None:
        with MockMpdServer(kind="tcp", version="0.23.15") as srv:
            srv.queue = [(10, "A.flac"), (11, "B.flac")]
            srv.status_map.update({"playlistlength": "2", "playlist": "5", "state": "play", "song": "0", "songid": "10"})
            srv.stored_playlists["OldList"] = ["Legacy.flac"]

            qml = f"""
import QtQuick
import Quickshell
import "music" as Music

ShellRoot {{
  id: root

  Music.Backend {{
    id: backend
    endpointOverride: "{srv.endpoint_id}"
    surfacePinned: true
    activeView: "music"
    teardownGraceMs: 200
  }}

  FloatingWindow {{
    visible: true
    width: 480
    height: 560
    Music.Panel {{
      id: panel
      anchors.fill: parent
      backend: backend
      viewActive: true
      playersOverride: []
    }}
  }}

  property int step: 0
  property var report: ({{}})
  property var outcomes: []

  Connections {{
    target: backend
    function onActionCompleted(ok, outcome, actionName, errorText) {{
      root.outcomes.push({{ ok: ok, outcome: outcome, actionName: actionName, errorText: errorText }})
    }}
  }}

  Timer {{
    interval: 100
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady && backend.queueItems.length === 2) {{
        // 1. Unsupported replace on MPD 0.23.15
        panel.openSaveQueue()
        panel.saveQueueDraft = "OldList"
        panel.submitSaveQueue(false)
        root.step = 1
        return
      }}

      if (root.step === 1 && panel.saveConflictName === "OldList") {{
        report.canReplace = panel.saveConflictCanReplace
        report.conflictMsg = panel.saveConflictMessage
        panel.closeInlineForms()

        // 2. Oversized 501-URI batch rejected without silent truncation
        var big = []
        for (var i = 0; i < 501; i++) big.push("T/" + i + ".flac")
        report.over501Accepted = backend.playNow(big)
        report.over501Notice = backend.queueNotice

        // 3. Partial command-list outcome on playNow (X1 succeeds, BAD fails -> no blind retry, reconciles)
        backend.playNow(["X1.flac", "BAD:missing.flac", "X3.flac"])
        root.step = 2
        return
      }}

      if (root.step === 2 && root.outcomes.some(function(o) {{ return o.actionName === "play_now" && o.outcome === "partial" }})) {{
        report.sawPartial = true
        // Wait for authoritative reconcile refresh showing X1 was committed (3 tracks) and NOT duplicated by retry!
        if (backend.queueItems.length === 3) {{
          report.reconciledLen = backend.queueItems.length
          // 4. Verify stale query version guard: setting queuePlaylistVersion higher refuses older snapshot
          var newerVer = backend.queuePlaylistVersion + 10
          backend.queuePlaylistVersion = newerVer
          backend.fetchQueue(0)
          root.step = 3
        }}
        return
      }}

      if (root.step === 3 && !backend.queueLoading) {{
        report.preservedNewerVersion = backend.queuePlaylistVersion
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report, outcomes: root.outcomes }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 15000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, error: "Timeout at step " + root.step, report: report, outcomes: root.outcomes }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, stdout, stderr = _run_qs(qml)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res["ok"], res)
            rep = res["report"]
            self.assertFalse(rep["canReplace"])
            self.assertIn("0.24+", rep["conflictMsg"])
            self.assertFalse(rep["over501Accepted"])
            self.assertIn("500", rep["over501Notice"])
            self.assertTrue(rep["sawPartial"])
            self.assertEqual(rep["reconciledLen"], 3)
            self.assertGreaterEqual(rep["preservedNewerVersion"], 10)
            # Crucially: rm was NEVER sent and OldList was preserved intact!
            self.assertNotIn("rm", srv.received_commands)
            self.assertEqual(srv.stored_playlists["OldList"], ["Legacy.flac"])

    def test_expanded_panel_playback_handoff_and_ambiguous_bridge_safeguard(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            srv.queue = [(10, "A.flac"), (11, "B.flac")]
            srv.status_map.update({"playlistlength": "2", "playlist": "5", "state": "pause", "song": "0", "songid": "10"})

            qml = f"""
import QtQuick
import Quickshell
import "music" as Music

ShellRoot {{
  id: root

  Music.Backend {{
    id: backend
    endpointOverride: "{srv.endpoint_id}"
    surfacePinned: true
    activeView: "music"
    teardownGraceMs: 200
  }}

  QtObject {{
    id: spotifyMock
    property string dbusName: "org.mpris.MediaPlayer2.spotify"
    property string identity: "Spotify"
    property bool isPlaying: true
    property bool canControl: true
    property bool canPause: true
    property int pauseCalls: 0
    function pause() {{
      pauseCalls += 1
      isPlaying = false
    }}
  }}

  QtObject {{
    id: ambigMpdBridge
    property string dbusName: "org.mpris.MediaPlayer2.mpd"
    property string identity: "MPD on localhost:6600"
    property bool isPlaying: true
    property bool canControl: true
    property bool canPause: true
    property int pauseCalls: 0
    function pause() {{
      pauseCalls += 1
      isPlaying = false
    }}
  }}

  FloatingWindow {{
    visible: true
    width: 480
    height: 560
    Music.Panel {{
      id: panel
      anchors.fill: parent
      backend: backend
      viewActive: true
      playersOverride: [spotifyMock, ambigMpdBridge]
    }}
  }}

  property int step: 0
  property var completedActions: []

  Connections {{
    target: backend
    function onActionCompleted(ok, outcome, actionName) {{
      if (ok) root.completedActions.push(actionName)
    }}
  }}

  Timer {{
    interval: 100
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady && backend.queueItems.length === 2) {{
        // Trigger playNowWithHandoff while both Spotify and ambiguous mpd-mpris are playing
        panel.playNowWithHandoff(["X.flac"])
        root.step = 1
        return
      }}
      if (root.step === 1 && root.completedActions.indexOf("play_now") >= 0) {{
        console.log("M4_RESULT:" + JSON.stringify({{
          ok: true,
          spotifyPauseCalls: spotifyMock.pauseCalls,
          ambigBridgePauseCalls: ambigMpdBridge.pauseCalls,
          completedActions: root.completedActions
        }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 12000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, error: "Timeout at step " + root.step }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, stdout, stderr = _run_qs(qml)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["spotifyPauseCalls"], 1)
            self.assertEqual(res["ambigBridgePauseCalls"], 0)

    def test_lifecycle_array_release_session_memory_album_view_and_passive_badges(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            srv.queue = [(10 + i, f"T/{i}.flac") for i in range(40)]
            srv.status_map.update({
                "playlistlength": "40",
                "playlist": "3",
                "state": "play",
                "song": "0",
                "songid": "10",
                "single": "1",
                "consume": "oneshot",
                "random": "0",
                "repeat": "0",
            })

            qml = f"""
import QtQuick
import Quickshell
import "music" as Music

ShellRoot {{
  id: root

  Music.Backend {{
    id: backend
    endpointOverride: "{srv.endpoint_id}"
    surfacePinned: true
    activeView: "music"
    rememberPosition: true
    defaultAlbumView: "grid"
    teardownGraceMs: 250
  }}

  FloatingWindow {{
    visible: true
    width: 480
    height: 560
    Music.Panel {{
      id: panel
      anchors.fill: parent
      backend: backend
      viewActive: backend.musicPanelOpen
      playersOverride: []
    }}
  }}

  property int step: 0
  property var report: ({{}})

  function findByName(obj, name) {{
    if (!obj) return null
    if (obj.objectName === name) return obj
    var lists = [obj.children || [], obj.resources || []]
    for (var l = 0; l < lists.length; l++) {{
      var ch = lists[l]
      for (var i = 0; i < ch.length; i++) {{
        var found = findByName(ch[i], name)
        if (found) return found
      }}
    }}
    return null
  }}

  Timer {{
    interval: 100
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady && backend.queueItems.length === 40) {{
        let np = findByName(panel, "musicNowPlaying")
        report.loadedLen = backend.queueItems.length
        report.passiveBadges = np.passiveBadges
        report.initialAlbumLayout = backend.effectiveAlbumLayoutMode
        // Mutate bounded session state and toggle shuffle + repeat
        backend.setSessionTab("albums")
        backend.setSessionAlbumLayout("list")
        backend.setSessionScrollOffset("queue", 144)
        backend.setSessionSearchQuery("miles")
        backend.toggleRandom()
        backend.toggleRepeat()
        root.step = 1
        return
      }}

      if (root.step === 1 && !backend.actionBusy) {{
        // Close Music panel while rememberPosition === true -> array MUST release immediately, session retained
        backend.surfacePinned = false
        report.afterCloseQueueLen = backend.queueItems.length
        report.afterCloseTabRemembered = backend.sessionActiveTab
        report.afterCloseAlbumRemembered = backend.effectiveAlbumLayoutMode
        report.afterCloseScrollRemembered = backend.sessionScrollOffsets.queue
        report.afterCloseSearchRemembered = backend.sessionSearchQuery
        report.watchingDuringGrace = backend.watching
        root.step = 2
        return
      }}

      if (root.step === 2 && !backend.watching) {{
        report.watcherStoppedAfterGrace = !backend.watching
        // Now switch rememberPosition to false -> session navigation resets!
        backend.rememberPosition = false
        report.afterForgetTab = backend.sessionActiveTab
        report.afterForgetAlbum = backend.effectiveAlbumLayoutMode
        report.afterForgetSearch = backend.sessionSearchQuery
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 12000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, error: "Timeout at step " + root.step, report: report }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, stdout, stderr = _run_qs(qml)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res["ok"], res)
            rep = res["report"]
            self.assertEqual(rep["loadedLen"], 40)
            self.assertEqual(rep["passiveBadges"], [{"id": "single", "label": "Single"}, {"id": "consume", "label": "Consume (1)"}])
            self.assertEqual(rep["initialAlbumLayout"], "grid")
            self.assertEqual(rep["afterCloseQueueLen"], 0)
            self.assertEqual(rep["afterCloseTabRemembered"], "albums")
            self.assertEqual(rep["afterCloseAlbumRemembered"], "list")
            self.assertEqual(rep["afterCloseScrollRemembered"], 144)
            self.assertEqual(rep["afterCloseSearchRemembered"], "miles")
            self.assertTrue(rep["watchingDuringGrace"])
            self.assertTrue(rep["watcherStoppedAfterGrace"])
            self.assertEqual(rep["afterForgetTab"], "queue")
            self.assertEqual(rep["afterForgetAlbum"], "grid")
            self.assertEqual(rep["afterForgetSearch"], "")
            self.assertIn("random", srv.received_commands)
            self.assertIn("repeat", srv.received_commands)

    @unittest.skipIf(MPD_BIN is None, "mpd not installed")
    def test_external_client_idle_sync_and_disconnect_reconnect_real_mpd(self) -> None:
        _td, srv, unix_ep, tcp_ep = self._create_real_mpd()
        import threading

        # Background controller triggers an external TCP queue edit, then restarts MPD
        # based on marker files written by the QML harness via a tiny state handoff.
        marker_dir = Path(_td.name) / "markers"
        marker_dir.mkdir(parents=True, exist_ok=True)
        ext_trigger = marker_dir / "do_external_edit"
        restart_trigger = marker_dir / "do_restart"
        stop_thread = threading.Event()

        def _external_driver() -> None:
            did_edit = False
            did_restart = False
            while not stop_thread.is_set():
                if not did_edit and ext_trigger.exists():
                    did_edit = True
                    with mpd.MpdConnection(tcp_ep) as ext:
                        ext.execute("addid", ("Set/X.wav",))
                if not did_restart and restart_trigger.exists():
                    did_restart = True
                    srv.stop()
                    time.sleep(0.5)
                    srv.start()
                    stop_thread.wait(timeout=20.0)
                    break
                time.sleep(0.05)

        driver = threading.Thread(target=_external_driver, daemon=True)
        driver.start()
        try:
            qml = f"""
import QtQuick
import Quickshell
import Quickshell.Io
import "music" as Music

ShellRoot {{
  id: root

  Music.Backend {{
    id: backend
    endpointOverride: "unix:{srv.unix_socket}"
    surfacePinned: true
    activeView: "music"
    backoffScheduleMs: [150, 250, 400]
    teardownGraceMs: 200
  }}

  FloatingWindow {{
    visible: true
    width: 480
    height: 560
    Music.Panel {{
      id: panel
      anchors.fill: parent
      backend: backend
      viewActive: true
      playersOverride: []
    }}
  }}

  FileView {{ id: editMarker; path: "{ext_trigger}"; preload: false; blockLoading: false; printErrors: false }}
  FileView {{ id: restartMarker; path: "{restart_trigger}"; preload: false; blockLoading: false; printErrors: false }}

  property int step: 0
  property var report: ({{}})

  Timer {{
    interval: 100
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady && backend.queueItems.length === 4) {{
        report.initialCount = backend.queueItems.length
        editMarker.setText("go")
        root.step = 1
        return
      }}
      if (root.step === 1 && backend.queueItems.length === 5) {{
        report.externalSyncedCount = backend.queueItems.length
        report.externalAddedUri = backend.queueItems[4].uri
        restartMarker.setText("go")
        root.step = 2
        return
      }}
      if (root.step === 2 && !backend.connected) {{
        report.sawDisconnected = true
        report.disconnectedQueueCleared = backend.queueItems.length === 0
        root.step = 3
        return
      }}
      if (root.step === 3 && backend.sessionReady && backend.queueItems.length === 5) {{
        report.reconnectedCount = backend.queueItems.length
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 18000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, error: "Timeout at step " + root.step, connected: backend.connected, qlen: backend.queueItems.length, report: report }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, stdout, stderr = _run_qs(qml, timeout=25.0)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res["ok"], res)
            rep = res["report"]
            self.assertEqual(rep["initialCount"], 4)
            self.assertEqual(rep["externalSyncedCount"], 5)
            self.assertEqual(rep["externalAddedUri"], "Set/X.wav")
            self.assertTrue(rep["sawDisconnected"])
            self.assertTrue(rep["disconnectedQueueCleared"])
            self.assertEqual(rep["reconnectedCount"], 5)
        finally:
            stop_thread.set()
            driver.join(timeout=3.0)

    def test_unknown_outcome_reconciles_without_blind_retry(self) -> None:
        with MockMpdServer(kind="tcp", disconnect_on_cmd="playid") as srv:
            srv.queue = [(10, "A.flac")]
            srv.status_map.update({"playlistlength": "1", "playlist": "5", "state": "play", "song": "0", "songid": "10"})

            qml = f"""
import QtQuick
import Quickshell
import "music" as Music

ShellRoot {{
  id: root

  Music.Backend {{
    id: backend
    endpointOverride: "{srv.endpoint_id}"
    surfacePinned: true
    activeView: "music"
    teardownGraceMs: 200
  }}

  property int step: 0
  property var outcomes: []

  Connections {{
    target: backend
    function onActionCompleted(ok, outcome, actionName, errorText) {{
      root.outcomes.push({{ ok: ok, outcome: outcome, actionName: actionName, errorText: errorText }})
    }}
  }}

  Timer {{
    interval: 100
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady && backend.queueItems.length === 1) {{
        backend.playNow(["X.flac"])
        root.step = 1
        return
      }}
      if (root.step === 1 && root.outcomes.length > 0 && backend.queueItems.length === 2 && !backend.actionBusy) {{
        console.log("M4_RESULT:" + JSON.stringify({{
          ok: true,
          outcomes: root.outcomes,
          reconciledLen: backend.queueItems.length
        }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 12000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, error: "Timeout at step " + root.step, outcomes: root.outcomes, qlen: backend.queueItems.length }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, stdout, stderr = _run_qs(qml)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res["ok"], res)
            self.assertEqual(len(res["outcomes"]), 1)
            self.assertEqual(res["outcomes"][0]["outcome"], "unknown")
            self.assertEqual(res["reconciledLen"], 2)
            # Zero blind retry: addid was sent ONLY once!
            self.assertEqual(srv.received_commands.count("addid"), 1)

    def test_finding1_inconsistent_queue_reconciliation_and_delayed_query_no_playback_overwrite(self) -> None:
        # Part A + B: First playlistinfo mutates queue -> rejected as inconsistent, bounded retry succeeds.
        # Second (explicit) playlistinfo is delayed while newer player/options idle event arrives ->
        # delayed queue response MUST NOT overwrite newer playback state!
        state = {"playlistinfo_calls": 0, "delay_next": False}

        def handler(cmd: str, args: list[str], srv: MockMpdServer):
            if cmd == "playlistinfo":
                state["playlistinfo_calls"] += 1
                if state["playlistinfo_calls"] == 1:
                    # External mutation mid-retrieval -> inconsistent_queue_snapshot
                    srv.queue.append((12, "C.flac"))
                    srv.status_map["playlistlength"] = str(len(srv.queue))
                    srv.status_map["playlist"] = str(int(srv.status_map["playlist"]) + 1)
                elif state["delay_next"]:
                    state["delay_next"] = False
                    # Push newer playback/options state while this queue query is delayed (same playlistVersion!)
                    srv.status_map["state"] = "pause"
                    srv.status_map["song"] = "1"
                    srv.status_map["songid"] = "11"
                    srv.status_map["elapsed"] = "42.0"
                    srv.status_map["random"] = "1"
                    srv.current_song = {
                        "file": "B.flac",
                        "Id": "11",
                        "Pos": "1",
                        "Title": "Track B Newer",
                        "Artist": "Mock Artist",
                        "Album": "Mock Album",
                        "duration": "180.0",
                    }
                    srv.push_idle_event(["player", "options"])
                    time.sleep(0.35)
            return None

        with MockMpdServer(kind="tcp", custom_handler=handler) as srv:
            srv.queue = [(10, "A.flac"), (11, "B.flac")]
            srv.status_map.update({
                "playlistlength": "2",
                "playlist": "5",
                "state": "play",
                "song": "0",
                "songid": "10",
                "elapsed": "5.0",
                "random": "0",
            })

            qml = f"""
import QtQuick
import Quickshell
import "music" as Music

ShellRoot {{
  id: root

  Music.Backend {{
    id: backend
    endpointOverride: "{srv.endpoint_id}"
    surfacePinned: true
    activeView: "music"
    teardownGraceMs: 200
  }}

  property int step: 0
  property var report: ({{}})
  property int revBeforeDelay: 0

  Timer {{
    interval: 80
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady && backend.queueItems.length === 3 && backend.queueConsistencyRejectCount >= 1) {{
        report.rejectCountAfterFirst = backend.queueConsistencyRejectCount
        report.reconciledLen = backend.queueItems.length
        report.reconciledVer = backend.queuePlaylistVersion
        root.revBeforeDelay = backend.queueRevision
        // Now trigger another queue fetch; server will push newer playback state while query is delayed
        backend.fetchQueue(0)
        root.step = 1
        return
      }}
      if (root.step === 1 && backend.queueRevision > root.revBeforeDelay && !backend.queueLoading) {{
        report.finalState = backend.status.state
        report.finalSongId = backend.currentSong.id
        report.finalElapsed = backend.status.elapsed
        report.finalRandom = backend.status.random
        report.finalQueueLen = backend.queueItems.length
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 12000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, error: "Timeout at step " + root.step, report: report, rejects: backend.queueConsistencyRejectCount, qlen: backend.queueItems.length }}))
      Qt.quit()
    }}
  }}
}}
"""
            # Arm delay_next right after the first 2 playlistinfo calls settle via custom trigger:
            # Instead, arm delay_next on playlistinfo_calls == 3 inside handler!
            def handler_v2(cmd: str, args: list[str], s: MockMpdServer):
                if cmd == "playlistinfo":
                    state["playlistinfo_calls"] += 1
                    if state["playlistinfo_calls"] == 1:
                        s.queue.append((12, "C.flac"))
                        s.status_map["playlistlength"] = str(len(s.queue))
                        s.status_map["playlist"] = str(int(s.status_map["playlist"]) + 1)
                    elif state["playlistinfo_calls"] == 3:
                        s.status_map["state"] = "pause"
                        s.status_map["song"] = "1"
                        s.status_map["songid"] = "11"
                        s.status_map["elapsed"] = "42.0"
                        s.status_map["random"] = "1"
                        s.current_song = {
                            "file": "B.flac",
                            "Id": "11",
                            "Pos": "1",
                            "Title": "Track B Newer",
                            "Artist": "Mock Artist",
                            "Album": "Mock Album",
                            "duration": "180.0",
                        }
                        s.push_idle_event(["player", "options"])
                        time.sleep(0.35)
                return None

            srv.custom_handler = handler_v2
            res, stdout, stderr = _run_qs(qml)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res["ok"], res)
            rep = res["report"]
            self.assertEqual(rep["rejectCountAfterFirst"], 1)
            self.assertEqual(rep["reconciledLen"], 3)
            self.assertEqual(rep["reconciledVer"], 6)
            self.assertEqual(rep["finalState"], "pause")
            self.assertEqual(rep["finalSongId"], 11)
            self.assertGreaterEqual(rep["finalElapsed"], 42.0)
            self.assertTrue(rep["finalRandom"])
            self.assertEqual(rep["finalQueueLen"], 3)

        # Part C: Repeated external mutations during retrieval MUST stop after bounded retries (no infinite loop!)
        calls = {"n": 0}

        def always_inconsistent(cmd: str, args: list[str], s: MockMpdServer):
            if cmd == "playlistinfo":
                calls["n"] += 1
                s.status_map["playlist"] = str(int(s.status_map["playlist"]) + 1)
            return None

        with MockMpdServer(kind="tcp", custom_handler=always_inconsistent) as srv2:
            srv2.queue = [(10, "A.flac"), (11, "B.flac")]
            srv2.status_map.update({"playlistlength": "2", "playlist": "5"})
            qml_bound = f"""
import QtQuick
import Quickshell
import "music" as Music

ShellRoot {{
  id: root
  Music.Backend {{
    id: backend
    endpointOverride: "{srv2.endpoint_id}"
    surfacePinned: true
    activeView: "music"
    maxQueueConsistencyRetries: 2
    teardownGraceMs: 200
  }}
  property int settledTicks: 0
  Timer {{
    interval: 100
    repeat: true
    running: true
    onTriggered: {{
      if (backend.queueConsistencyRejectCount >= 3 && !backend.queueLoading) {{
        root.settledTicks += 1
        if (root.settledTicks >= 4) {{
          console.log("M4_RESULT:" + JSON.stringify({{
            ok: true,
            rejects: backend.queueConsistencyRejectCount,
            notice: backend.queueNotice,
            qlen: backend.queueItems.length
          }}))
          Qt.quit()
        }}
      }}
    }}
  }}
  Timer {{
    interval: 10000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, rejects: backend.queueConsistencyRejectCount, notice: backend.queueNotice }}))
      Qt.quit()
    }}
  }}
}}
"""
            res2, out2, err2 = _run_qs(qml_bound)
            _assert_clean_qml_logs(self, out2, err2)
            self.assertTrue(res2["ok"], res2)
            # Exactly 1 initial attempt + 2 bounded retries = 3 total, then stopped!
            self.assertEqual(res2["rejects"], 3)
            self.assertEqual(calls["n"], 3)
            self.assertIn("settle", res2["notice"])

    def test_finding2_stable_selection_rapid_keyboard_and_page_boundary_reorder(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            srv.queue = [
                (10, "T0.flac"),
                (11, "T1.flac"),
                (12, "T2.flac"),
                (13, "T3.flac"),
                (14, "T4.flac"),
                (15, "T5.flac"),
            ]
            srv.status_map.update({"playlistlength": "6", "playlist": "5", "state": "play", "song": "0", "songid": "10"})

            qml = f"""
import QtQuick
import Quickshell
import "music" as Music

ShellRoot {{
  id: root

  Music.Backend {{
    id: backend
    endpointOverride: "{srv.endpoint_id}"
    surfacePinned: true
    activeView: "music"
    queuePageSize: 4
    teardownGraceMs: 200
  }}

  FloatingWindow {{
    visible: true
    width: 480
    height: 560
    Music.Panel {{
      id: panel
      anchors.fill: parent
      backend: backend
      viewActive: true
      playersOverride: []
    }}
  }}

  property int step: 0
  property var report: ({{}})
  property int sawRev: 0
  property int failedActions: 0

  Connections {{
    target: backend
    function onActionCompleted(ok, outcome, actionName) {{
      if (!ok && actionName === "reorder") root.failedActions += 1
    }}
  }}

  function findByName(obj, name) {{
    if (!obj) return null
    if (obj.objectName === name) return obj
    var lists = [obj.children || [], obj.resources || []]
    for (var l = 0; l < lists.length; l++) {{
      var ch = lists[l]
      for (var i = 0; i < ch.length; i++) {{
        var found = findByName(ch[i], name)
        if (found) return found
      }}
    }}
    return null
  }}

  Timer {{
    interval: 90
    repeat: true
    running: true
    onTriggered: {{
      let qv = findByName(panel, "musicQueueView")
      if (!qv) return

      if (root.step === 0 && backend.sessionReady && backend.queueItems.length === 4) {{
        // 1. Select T2 (id=12, index=2) and verify selection survives external insertion at index 0
        qv.selectById(12)
        report.selBeforeExt = qv.selectedSongId
        report.idxBeforeExt = qv.selectedIndex
        // Simulate external insertion at index 0 + refresh via backend.queueItems update
        // First test failed stale reorder: MUST NOT optimistically change selectedSongId!
        backend.reorderQueueItem(12, 3, backend.queuePlaylistVersion - 1)
        report.selImmediatelyAfterStaleCall = qv.selectedSongId
        root.step = 1
        return
      }}

      if (root.step === 1 && root.failedActions >= 1 && !backend.actionBusy) {{
        report.selAfterFailedReorder = qv.selectedSongId
        report.idxAfterFailedReorder = qv.selectedIndex

        // 2. Rapid consecutive keyboard Shift+Down on T1 (id=11, index=1):
        // Immediately after two rapid keystrokes (before MPD replies), selectedSongId MUST still be 11 (NOT 12)!
        qv.selectById(11)
        qv.handleKeyEvent({{ key: Qt.Key_Down, modifiers: Qt.ShiftModifier, accepted: false }})
        report.selRightAfterFirstKey = qv.selectedSongId
        qv.handleKeyEvent({{ key: Qt.Key_Down, modifiers: Qt.ShiftModifier, accepted: false }})
        report.selRightAfterSecondRapidKey = qv.selectedSongId
        root.sawRev = backend.queueRevision
        root.step = 2
        return
      }}

      if (root.step === 2 && !backend.actionBusy && backend.queueItems.length === 4) {{
        // Force refresh to observe authoritative server order after rapid Shift+Down pair
        backend.fetchQueue(0)
        root.step = 3
        return
      }}

      if (root.step === 3 && backend.queueRevision > root.sawRev && !backend.queueLoading) {{
        report.selAfterRapidAuthoritative = qv.selectedSongId
        report.idxAfterRapidAuthoritative = qv.selectedIndex
        report.page1IdsAfterRapid = backend.queueItems.map(function(x) {{ return x.id }})

        // 3. Page-boundary reorder: select last item on Page 1 (pos=3, index=3) and press Shift+Down -> moves to pos=4 (Page 2)!
        let boundaryId = backend.queueItems[3].id
        report.boundaryId = boundaryId
        qv.selectById(boundaryId)
        qv.handleKeyEvent({{ key: Qt.Key_Down, modifiers: Qt.ShiftModifier, accepted: false }})
        report.selBeforePageCrossReply = qv.selectedSongId
        root.step = 4
        return
      }}

      if (root.step === 4 && backend.queueStart === 4 && backend.queueItems.length === 2 && !backend.queueLoading) {{
        report.page2Start = backend.queueStart
        report.page2Ids = backend.queueItems.map(function(x) {{ return x.id }})
        report.selOnPage2 = qv.selectedSongId
        report.idxOnPage2 = qv.selectedIndex

        // 4. Move it right back across boundary onto Page 1 with Shift+Up (pos=4 -> pos=3)!
        qv.handleKeyEvent({{ key: Qt.Key_Up, modifiers: Qt.ShiftModifier, accepted: false }})
        root.step = 5
        return
      }}

      if (root.step === 5 && backend.queueStart === 0 && backend.queueItems.length === 4 && !backend.queueLoading && backend.queueItems[3].id === report.boundaryId) {{
        report.backOnPage1Start = backend.queueStart
        report.selBackOnPage1 = qv.selectedSongId
        report.idxBackOnPage1 = qv.selectedIndex
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 15000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, error: "Timeout at step " + root.step, report: report, qStart: backend.queueStart, qIds: backend.queueItems.map(function(x){{return x.id}}) }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, stdout, stderr = _run_qs(qml)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res["ok"], res)
            rep = res["report"]
            self.assertEqual(rep["selBeforeExt"], 12)
            self.assertEqual(rep["idxBeforeExt"], 2)
            self.assertEqual(rep["selImmediatelyAfterStaleCall"], 12)
            self.assertEqual(rep["selAfterFailedReorder"], 12)
            self.assertEqual(rep["idxAfterFailedReorder"], 2)
            # Rapid Shift+Down never optimistically jumped selection to neighbor track 12
            self.assertEqual(rep["selRightAfterFirstKey"], 11)
            self.assertEqual(rep["selRightAfterSecondRapidKey"], 11)
            self.assertEqual(rep["selAfterRapidAuthoritative"], 11)
            self.assertEqual(rep["idxAfterRapidAuthoritative"], 2)
            self.assertEqual(rep["page1IdsAfterRapid"], [10, 12, 11, 13])
            # Page-boundary move down (pos 3 -> pos 4, Page 2) and back up (pos 4 -> pos 3, Page 1)
            self.assertEqual(rep["boundaryId"], 13)
            self.assertEqual(rep["selBeforePageCrossReply"], 13)
            self.assertEqual(rep["page2Start"], 4)
            self.assertEqual(rep["page2Ids"][0], 13)
            self.assertEqual(rep["selOnPage2"], 13)
            self.assertEqual(rep["idxOnPage2"], 0)
            self.assertEqual(rep["backOnPage1Start"], 0)
            self.assertEqual(rep["selBackOnPage1"], 13)
            self.assertEqual(rep["idxBackOnPage1"], 3)

    def test_finding3_play_next_incomplete_scan_and_unsupported_prioid_ui_notice(self) -> None:
        # 1. Unsupported prioid surfaces explicit UI warning in Backend.queueNotice
        cmds_no_prioid = [c for c in MockMpdServer().commands if c != "prioid"]
        with MockMpdServer(kind="tcp", commands=cmds_no_prioid) as srv:
            srv.queue = [(10, "A.flac"), (11, "B.flac")]
            srv.status_map.update({"playlistlength": "2", "playlist": "5", "state": "play", "song": "0", "songid": "10", "random": "1"})
            qml1 = f"""
import QtQuick
import Quickshell
import "music" as Music
ShellRoot {{
  id: root
  Music.Backend {{
    id: backend
    endpointOverride: "{srv.endpoint_id}"
    surfacePinned: true
    activeView: "music"
    teardownGraceMs: 200
  }}
  property bool sent: false
  property bool done: false
  Connections {{
    target: backend
    function onActionCompleted(ok, outcome, actionName) {{
      if (actionName === "play_next") root.done = true
    }}
  }}
  Timer {{
    interval: 80; repeat: true; running: true
    onTriggered: {{
      if (!root.sent && backend.sessionReady && backend.queueItems.length === 2) {{
        root.sent = true
        backend.playNext(["X.flac"])
      }} else if (root.done) {{
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, notice: backend.queueNotice }}))
        Qt.quit()
      }}
    }}
  }}
  Timer {{ interval: 10000; running: true; onTriggered: {{ console.log("M4_RESULT:" + JSON.stringify({{ ok: false }})); Qt.quit() }} }}
}}
"""
            res1, o1, e1 = _run_qs(qml1)
            _assert_clean_qml_logs(self, o1, e1)
            self.assertTrue(res1["ok"], res1)
            self.assertIn("prioid", res1["notice"])

        # 2. Incomplete bounded priority scan (620 tracks, maxPrioScanPages=1) surfaces explicit UI notice
        with MockMpdServer(kind="tcp") as srv2:
            srv2.queue = [(100 + i, f"T/{i:04d}.flac") for i in range(620)]
            srv2.status_map.update({"playlistlength": "620", "playlist": "5", "state": "play", "song": "0", "songid": "100", "random": "1"})
            qml2 = f"""
import QtQuick
import Quickshell
import "music" as Music
ShellRoot {{
  id: root
  Music.Backend {{
    id: backend
    endpointOverride: "{srv2.endpoint_id}"
    surfacePinned: true
    activeView: "music"
    maxPrioScanPages: 1
    teardownGraceMs: 200
  }}
  property bool sent: false
  property bool done: false
  Connections {{
    target: backend
    function onActionCompleted(ok, outcome, actionName) {{
      if (actionName === "play_next") root.done = true
    }}
  }}
  Timer {{
    interval: 80; repeat: true; running: true
    onTriggered: {{
      if (!root.sent && backend.sessionReady && backend.queueItems.length === 500) {{
        root.sent = true
        backend.playNext(["X.flac"])
      }} else if (root.done) {{
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, notice: backend.queueNotice }}))
        Qt.quit()
      }}
    }}
  }}
  Timer {{ interval: 12000; running: true; onTriggered: {{ console.log("M4_RESULT:" + JSON.stringify({{ ok: false }})); Qt.quit() }} }}
}}
"""
            res2, o2, e2 = _run_qs(qml2)
            _assert_clean_qml_logs(self, o2, e2)
            self.assertTrue(res2["ok"], res2)
            self.assertIn("500 of 620", res2["notice"])
            self.assertIn("cannot be guaranteed", res2["notice"])

    def test_finding4_action_queue_saturation_explicit_rejection_and_volume_coalescing(self) -> None:
        with MockMpdServer(kind="tcp", command_delay=0.18) as srv:
            srv.queue = [(10, "A.flac"), (11, "B.flac")]
            srv.status_map.update({"playlistlength": "2", "playlist": "5", "state": "play", "song": "0", "songid": "10", "volume": "50"})

            qml = f"""
import QtQuick
import Quickshell
import "music" as Music

ShellRoot {{
  id: root

  Music.Backend {{
    id: backend
    endpointOverride: "{srv.endpoint_id}"
    surfacePinned: true
    activeView: "music"
    maxActionQueue: 3
    teardownGraceMs: 200
  }}

  property int step: 0
  property var report: ({{}})
  property var completed: []

  Connections {{
    target: backend
    function onActionCompleted(ok, outcome, actionName, errorText) {{
      root.completed.push({{ ok: ok, outcome: outcome, actionName: actionName, errorText: errorText }})
    }}
  }}

  Timer {{
    interval: 80
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady && backend.queueItems.length === 2) {{
        // 1st action dispatches immediately into actionProc; next 3 fill actionQueue to capacity 3:
        report.r0 = backend.setRandom(true)    // in-flight
        report.r1 = backend.setVolume(40)      // queued slot 0
        report.r2 = backend.appendToQueue(["Q1.flac"]) // queued slot 1
        report.r3 = backend.appendToQueue(["Q2.flac"]) // queued slot 2 (now FULL: 3/3)
        report.queuedAtFull = backend.queuedActionCount

        // Volume coalescing MUST still succeed in-place even when full (updates slot 0 from 40 -> 65)!
        report.rVolCoalesce = backend.setVolume(65)
        report.queuedAfterVolCoalesce = backend.queuedActionCount

        // Excess non-coalesceable user mutation MUST be rejected explicitly with UI notice & ZERO eviction!
        report.rOverflow = backend.setRepeat(true)
        report.queuedAfterOverflow = backend.queuedActionCount
        report.overflowNotice = backend.queueNotice
        report.overflowIsError = backend.queueNoticeIsError
        root.step = 1
        return
      }}

      if (root.step === 1 && !backend.actionBusy && root.completed.length >= 5) {{
        report.completed = root.completed
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 15000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, error: "Timeout at step " + root.step, report: report, completed: root.completed }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, stdout, stderr = _run_qs(qml)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res["ok"], res)
            rep = res["report"]
            self.assertTrue(rep["r0"])
            self.assertTrue(rep["r1"])
            self.assertTrue(rep["r2"])
            self.assertTrue(rep["r3"])
            self.assertEqual(rep["queuedAtFull"], 3)
            # Volume coalescing succeeded without evicting or growing queue
            self.assertTrue(rep["rVolCoalesce"])
            self.assertEqual(rep["queuedAfterVolCoalesce"], 3)
            # Overflow rejected explicitly with visible error feedback
            self.assertFalse(rep["rOverflow"])
            self.assertEqual(rep["queuedAfterOverflow"], 3)
            self.assertIn("Too many pending", rep["overflowNotice"])
            self.assertTrue(rep["overflowIsError"])

            # Verify strict FIFO execution order on MPD, volume coalesced to 65 (not 40), and rejected repeat NEVER sent!
            muts = [(cmd, args) for cmd, args in srv.received_full_commands if cmd in ("random", "setvol", "addid", "repeat")]
            self.assertEqual(
                muts,
                [
                    ("random", ["1"]),
                    ("setvol", ["65"]),
                    ("addid", ["Q1.flac"]),
                    ("addid", ["Q2.flac"]),
                ],
            )
            self.assertNotIn("repeat", srv.received_commands)

    @unittest.skipIf(MPD_BIN is None, "mpd not installed")
    def test_finding2_selection_preserved_across_external_insert_delete_and_reorder_real_mpd(self) -> None:
        _td, srv, _unix_ep, tcp_ep = self._create_real_mpd()
        import threading

        marker_dir = Path(_td.name) / "sel_markers"
        marker_dir.mkdir(parents=True, exist_ok=True)
        m_ins = marker_dir / "do_insert"
        m_del = marker_dir / "do_delete"
        stop_ev = threading.Event()
        inserted_id = {"id": -1}

        def driver() -> None:
            did_ins = False
            did_del = False
            while not stop_ev.is_set():
                if not did_ins and m_ins.exists():
                    did_ins = True
                    with mpd.MpdConnection(tcp_ep) as ext:
                        res = mpd.parse_kv_pairs(ext.execute("addid", ("Set/X.wav", 0)))
                        inserted_id["id"] = int(res["Id"])
                if not did_del and m_del.exists():
                    did_del = True
                    with mpd.MpdConnection(tcp_ep) as ext:
                        ext.execute("deleteid", (inserted_id["id"],))
                    break
                time.sleep(0.05)

        t = threading.Thread(target=driver, daemon=True)
        t.start()
        try:
            qml = f"""
import QtQuick
import Quickshell
import Quickshell.Io
import "music" as Music

ShellRoot {{
  id: root

  Music.Backend {{
    id: backend
    endpointOverride: "unix:{srv.unix_socket}"
    surfacePinned: true
    activeView: "music"
    teardownGraceMs: 200
  }}

  FloatingWindow {{
    visible: true
    width: 480
    height: 560
    Music.Panel {{
      id: panel
      anchors.fill: parent
      backend: backend
      viewActive: true
      playersOverride: []
    }}
  }}

  FileView {{ id: insM; path: "{m_ins}"; preload: false; blockLoading: false; printErrors: false }}
  FileView {{ id: delM; path: "{m_del}"; preload: false; blockLoading: false; printErrors: false }}

  property int step: 0
  property int targetSongId: -1
  property var report: ({{}})

  function findByName(obj, name) {{
    if (!obj) return null
    if (obj.objectName === name) return obj
    var lists = [obj.children || [], obj.resources || []]
    for (var l = 0; l < lists.length; l++) {{
      var ch = lists[l]
      for (var i = 0; i < ch.length; i++) {{
        var found = findByName(ch[i], name)
        if (found) return found
      }}
    }}
    return null
  }}

  Timer {{
    interval: 80; repeat: true; running: true
    onTriggered: {{
      let qv = findByName(panel, "musicQueueView")
      if (!qv) return
      if (root.step === 0 && backend.sessionReady && backend.queueItems.length === 4) {{
        // Select C.wav (index 2) by stable song ID
        root.targetSongId = backend.queueItems[2].id
        qv.selectById(root.targetSongId)
        report.initialIdx = qv.selectedIndex
        insM.setText("go")
        root.step = 1
        return
      }}
      if (root.step === 1 && backend.queueItems.length === 5) {{
        // External insert at pos 0 shifted C.wav from index 2 -> index 3; selection follows stable ID!
        report.afterExtInsertId = qv.selectedSongId
        report.afterExtInsertIdx = qv.selectedIndex
        delM.setText("go")
        root.step = 2
        return
      }}
      if (root.step === 2 && backend.queueItems.length === 4) {{
        // External delete of pos 0 shifted C.wav back to index 2; selection stays on stable ID!
        report.afterExtDeleteId = qv.selectedSongId
        report.afterExtDeleteIdx = qv.selectedIndex
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, targetId: root.targetSongId, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{ interval: 12000; running: true; onTriggered: {{ console.log("M4_RESULT:" + JSON.stringify({{ ok: false, step: root.step, report: report }})); Qt.quit() }} }}
}}
"""
            res, stdout, stderr = _run_qs(qml)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res["ok"], res)
            tid = res["targetId"]
            rep = res["report"]
            self.assertEqual(rep["initialIdx"], 2)
            self.assertEqual(rep["afterExtInsertId"], tid)
            self.assertEqual(rep["afterExtInsertIdx"], 3)
            self.assertEqual(rep["afterExtDeleteId"], tid)
            self.assertEqual(rep["afterExtDeleteIdx"], 2)
        finally:
            stop_ev.set()
            t.join(timeout=3.0)

    def test_issue1_and_issue2_bridge_dedup_selection_navigation_and_elapsed_sync(self) -> None:
        """Regression test for live M4 acceptance Issues #1 and #2:
        - `mpd-mpris -no-instance` (`Identity: "MPD"`, drifted position) deduplicates into one
          canonical native MPD player once kernel `same_process` correlation succeeds, while
          unrelated players (Audacious) and ambiguous/mismatch safeguards are preserved.
        - Clicking the canonical MPD card opens Music; navigating dashboard <-> music (which
          restarts the watcher across subsystem sets) preserves native MPD selection rather than
          resetting to the first player, and elapsed time reflects authoritative native MPD.
        """
        with MockMpdServer(kind="tcp") as srv:
            srv.queue = [(2, "Bush/EverythingZen.flac"), (3, "Bush/LittleThings.flac")]
            srv.current_song = {
                "file": "Bush/EverythingZen.flac",
                "Title": "Everything Zen",
                "Artist": "Bush",
                "Album": "Sixteen Stone",
                "duration": "278.432",
                "Pos": "0",
                "Id": "2",
            }
            srv.status_map.update({
                "playlistlength": "2",
                "playlist": "12",
                "state": "pause",
                "song": "0",
                "songid": "2",
                "elapsed": "245.945",
                "duration": "278.432",
            })
            with tempfile.TemporaryDirectory(prefix="corner-issue12-stub-") as td:
                stub_path = os.path.join(td, "stub_bridge_client.py")
                probe_log = os.path.join(td, "probes.log")
                real_client = os.path.join(REPO_ROOT, "music", "mpd_client.py")
                stub_code = f'''#!/usr/bin/env python3
import json, subprocess, sys

PROBE_LOG = {probe_log!r}
REAL_CLIENT = {real_client!r}
args = sys.argv[1:]

if len(args) >= 2 and args[0] == "call" and args[-1] == "correlate_bridge":
    bus_name = ""
    ep = ""
    gen = 0
    for i, a in enumerate(args):
        if a == "--bus-name" and i + 1 < len(args):
            bus_name = args[i + 1]
        elif a == "--endpoint" and i + 1 < len(args):
            ep = args[i + 1]
        elif a == "--generation" and i + 1 < len(args):
            gen = int(args[i + 1])
    with open(PROBE_LOG, "a", encoding="utf-8") as fh:
        fh.write(f"{{gen}}:{{ep}}:{{bus_name}}\\n")
    print(json.dumps({{
        "ok": True,
        "outcome": "ok",
        "busName": bus_name,
        "bridgeMatch": "same_process",
        "reason": "pid_verified_same_daemon",
        "endpoint": {{"id": ep, "kind": "tcp", "label": ep}},
        "connectionGeneration": gen,
    }}))
    raise SystemExit(0)

res = subprocess.run([sys.executable, REAL_CLIENT] + args)
raise SystemExit(res.returncode)
'''
                with open(stub_path, "w", encoding="utf-8") as fh:
                    fh.write(stub_code)

                qml = f"""
import QtQuick
import Quickshell
import "music" as Music
import "." as Corner

ShellRoot {{
  id: root

  Music.Backend {{
    id: backend
    clientPath: "{stub_path}"
    endpointOverride: "{srv.endpoint_id}"
    surfacePinned: true
    activeView: root.view
    teardownGraceMs: 250
  }}

  property string view: "dashboard"
  property int openMusicCount: 0
  property int step: 0
  property var report: ({{}})

  QtObject {{
    id: mockAudacious
    property string dbusName: "org.mpris.MediaPlayer2.audacious"
    property string uniqueId: "org.mpris.MediaPlayer2.audacious"
    property string identity: "Audacious"
    property string desktopEntry: "audacious"
    property bool isPlaying: false
    property int playbackState: 2
    property string trackTitle: "Audacious Track"
    property string trackArtist: "Audacious Artist"
    property string trackAlbum: "Audacious Album"
    property string trackArtUrl: ""
    property bool canControl: true
    property bool canPlay: true
    property bool canPause: true
    property bool canTogglePlaying: true
    property bool canGoPrevious: true
    property bool canGoNext: true
    property bool canSeek: true
    property bool positionSupported: true
    property bool lengthSupported: true
    property real length: 200.0
    property real position: 30.0
    property var metadata: ({{}})
    property bool canRaise: false
  }}

  QtObject {{
    id: mockMpdBridge
    property string dbusName: "org.mpris.MediaPlayer2.mpd"
    property string uniqueId: "org.mpris.MediaPlayer2.mpd"
    property string identity: "MPD"
    property string desktopEntry: "mpd-mpris"
    property bool isPlaying: false
    property int playbackState: 2
    property string trackTitle: "Everything Zen"
    property string trackArtist: "Bush"
    property string trackAlbum: "Sixteen Stone"
    property string trackArtUrl: ""
    property bool canControl: true
    property bool canPlay: true
    property bool canPause: true
    property bool canTogglePlaying: true
    property bool canGoPrevious: true
    property bool canGoNext: true
    property bool canSeek: true
    property bool positionSupported: true
    property bool lengthSupported: true
    property real length: 278.432
    property real position: 190.0  // drifted relative to authoritative MPD 245.945
    property var metadata: ({{ "mpris:trackid": "/org/mpd/Tracks/2" }})
    property bool canRaise: false
  }}

  FloatingWindow {{
    visible: true
    width: 440
    height: 160
    Corner.MediaCard {{
      id: card
      width: 408
      active: root.view === "dashboard"
      showMedia: true
      musicBackend: backend
      musicCardAction: "panel"
      playersOverride: [mockAudacious, mockMpdBridge]
      onOpenMusicRequested: {{
        root.openMusicCount += 1
        card.selectNativeMpd()
        root.view = "music"
      }}
    }}
  }}

  Timer {{
    interval: 80
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady && card.mprisCorrelationState === "matched") {{
        // Automatic MediaCard -> Backend.requestBridgeCorrelation -> correlate_bridge RPC succeeded!
        report.afterSameProcKeys = card.sourceRows.map(function(r) {{ return r.key }})
        report.afterSameProcState = card.mprisCorrelationState
        card.selectNativeMpd()
        report.isNativeSelected = card.isNativeMpdSelected
        report.canActivateCard = card.canActivateMpdCard
        report.shownPosBeforeNav = card.shownPosition
        // Activate canonical native MPD card -> opens Music (triggers 5 -> 8 subsystem restart)
        card.activateMpdCard()
        report.openMusicCount = root.openMusicCount
        report.viewAfterOpen = root.view
        root.step = 1
        return
      }}
      if (root.step === 1 && backend.sessionReady && root.view === "music") {{
        // Navigate back via back arrow (triggers 8 -> 5 subsystem restart)
        card.selectNativeMpd()
        root.view = "dashboard"
        root.step = 2
        return
      }}
      if (root.step === 2 && backend.sessionReady && root.view === "dashboard" && card.mprisCorrelationState === "matched") {{
        report.selectedKeyAfterBack = card.selectedKey
        report.activePlayerKeyAfterBack = card.player ? card.player.dbusName : ""
        report.isNativeAfterBack = card.isNativeMpdSelected
        report.shownPosAfterBack = card.shownPosition
        report.afterBackKeys = card.sourceRows.map(function(r) {{ return r.key }})
        // Verify mismatch safeguard preserves BOTH MPD entries + Audacious
        backend.verifiedBridgeMatches = ({{ "org.mpris.MediaPlayer2.mpd": "mismatch" }})
        root.step = 3
        return
      }}
      if (root.step === 3) {{
        report.mismatchKeys = card.sourceRows.map(function(r) {{ return r.key }})
        report.mismatchState = card.mprisCorrelationState
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 12000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, error: "Timeout at step " + root.step, state: card.mprisCorrelationState, report: report }}))
      Qt.quit()
    }}
  }}
}}
"""
                res, stdout, stderr = _run_qs(qml, stage_full_bar=True)
                _assert_clean_qml_logs(self, stdout, stderr)
                self.assertTrue(res["ok"], res)
                rep = res["report"]
                self.assertEqual(rep["afterSameProcState"], "matched")
                self.assertEqual(
                    rep["afterSameProcKeys"],
                    ["org.mpris.MediaPlayer2.audacious", "corner.mpd.local"],
                )
                self.assertTrue(rep["isNativeSelected"])
                self.assertTrue(rep["canActivateCard"])
                self.assertAlmostEqual(rep["shownPosBeforeNav"], 245.945, places=1)
                self.assertEqual(rep["openMusicCount"], 1)
                self.assertEqual(rep["viewAfterOpen"], "music")
                self.assertEqual(rep["selectedKeyAfterBack"], "corner.mpd.local")
                self.assertEqual(rep["activePlayerKeyAfterBack"], "corner.mpd.local")
                self.assertTrue(rep["isNativeAfterBack"])
                self.assertAlmostEqual(rep["shownPosAfterBack"], 245.945, places=1)
                self.assertEqual(
                    rep["afterBackKeys"],
                    ["org.mpris.MediaPlayer2.audacious", "corner.mpd.local"],
                )
                self.assertEqual(rep["mismatchState"], "unmatched")
                self.assertEqual(
                    rep["mismatchKeys"],
                    ["org.mpris.MediaPlayer2.audacious", "org.mpris.MediaPlayer2.mpd", "corner.mpd.local"],
                )
                with open(probe_log, "r", encoding="utf-8") as fh:
                    probes = [ln.strip() for ln in fh if ln.strip()]
                # Strictly bounded: probed once per generation (no polling loop!)
                self.assertGreaterEqual(len(probes), 2, probes)
                self.assertLessEqual(len(probes), 3, probes)

    def test_issue4_deferred_queue_consistency_retries_validate_generation_and_endpoint(self) -> None:
        """Deterministic regression test for Issue #4 (`Qt.callLater` retry race):
        Both deferred retry paths (`inconsistent_queue_snapshot` and stale
        `playlistVersion < status.playlistVersion`) MUST validate queryGeneration,
        connectionGeneration, and endpointId before dispatching another fetchQueue().
        """
        with MockMpdServer(kind="tcp") as srv:
            srv.queue = [(100 + i, f"Track/{i:04d}.wav") for i in range(620)]
            srv.status_map.update({
                "playlistlength": "620",
                "playlist": "20",
                "state": "stop",
            })
            # Custom stub client script that returns:
            # - call 1 (start=0): inconsistent_queue_snapshot
            # - call 2 (start=500): valid page 500..620 at playlistVersion=20
            # - call 3 (start=0): stale playlistVersion=15 (< status.playlistVersion=20)
            # - call 4 (start=500): valid page 500..620 at playlistVersion=20
            # and logs every `queue` call to a file so we can assert exact dispatches.
            with tempfile.TemporaryDirectory(prefix="corner-issue4-retry-") as td:
                log_path = os.path.join(td, "queue_calls.log")
                stub_path = os.path.join(td, "stub_client.py")
                real_client = os.path.join(REPO_ROOT, "music", "mpd_client.py")
                stub_code = f'''#!/usr/bin/env python3
import json, os, subprocess, sys

LOG_PATH = {log_path!r}
REAL_CLIENT = {real_client!r}
args = sys.argv[1:]

if len(args) >= 2 and args[0] == "call" and args[-1] == "queue":
    start = 0
    gen = 0
    ep = ""
    for i, a in enumerate(args):
        if a == "--start" and i + 1 < len(args):
            start = int(args[i + 1])
        elif a == "--generation" and i + 1 < len(args):
            gen = int(args[i + 1])
        elif a == "--endpoint" and i + 1 < len(args):
            ep = args[i + 1]
    calls = []
    if os.path.exists(LOG_PATH):
        with open(LOG_PATH, "r", encoding="utf-8") as fh:
            calls = [ln.strip() for ln in fh if ln.strip()]
    seq = len(calls) + 1
    with open(LOG_PATH, "a", encoding="utf-8") as fh:
        fh.write(f"{{seq}}:start={{start}}:gen={{gen}}:ep={{ep}}\\n")
    if seq == 1:
        # Path A: inconsistent_queue_snapshot on initial start=0 fetch
        print(json.dumps({{
            "ok": False,
            "outcome": "failed",
            "code": "inconsistent_queue_snapshot",
            "error": "Queue changed while fetching snapshot",
            "endpoint": {{"id": ep, "kind": "tcp", "label": ep}},
            "connectionGeneration": gen,
        }}))
        raise SystemExit(1)
    if seq == 3:
        # Path B: stale playlistVersion (15 < status.playlistVersion 20) on start=0 fetch
        print(json.dumps({{
            "ok": True,
            "outcome": "ok",
            "endpoint": {{"id": ep, "kind": "tcp", "label": ep}},
            "connectionGeneration": gen,
            "queue": {{
                "items": [{{"id": 100, "pos": 0, "uri": "Track/0000.wav", "title": "0000", "artist": "", "album": "", "duration": 10.0, "prio": 0}}],
                "totalLength": 620,
                "start": 0,
                "end": 1,
                "hasMore": True,
                "playlistVersion": 15,
            }},
        }}))
        raise SystemExit(0)

    if seq == 5:
        # Path C: inconsistent_queue_snapshot followed by connectionGeneration bump before Qt.callLater
        print(json.dumps({{
            "ok": False,
            "outcome": "failed",
            "code": "inconsistent_queue_snapshot",
            "error": "Queue changed while fetching snapshot",
            "endpoint": {{"id": ep, "kind": "tcp", "label": ep}},
            "connectionGeneration": gen,
        }}))
        raise SystemExit(1)

res = subprocess.run([sys.executable, REAL_CLIENT] + args)
raise SystemExit(res.returncode)
'''
                with open(stub_path, "w", encoding="utf-8") as fh:
                    fh.write(stub_code)

                qml = f"""
import QtQuick
import Quickshell
import "music" as Music

ShellRoot {{
  id: root

  Music.Backend {{
    id: backend
    clientPath: "{stub_path}"
    endpointOverride: "{srv.endpoint_id}"
    surfacePinned: true
    activeView: "music"
    teardownGraceMs: 200
  }}

  property int step: 0
  property var report: ({{}})

  Connections {{
    target: backend
    function onQueueConsistencyRejectCountChanged() {{
      if (root.step === 0 && backend.queueConsistencyRejectCount === 1) {{
        // Path A: supersede start=0's deferred Qt.callLater retry with a newer page 500 request.
        Qt.callLater(function() {{
          if (root.step === 0) {{
            root.step = 1
            backend.fetchQueue(500)
          }}
        }})
      }} else if (root.step === 4 && backend.queueConsistencyRejectCount === 2) {{
        // Path C: advance connectionGeneration before deferred retry runs -> retry must not fire.
        Qt.callLater(function() {{
          if (root.step === 4) {{
            root.step = 5
            backend.connectionGeneration += 1
          }}
        }})
      }}
    }}
    function onQueueLoadingChanged() {{
      if (root.step === 2 && !backend.queueLoading) {{
        // Path B: queued FIFO ahead of Backend's line-1289 Qt.callLater retry;
        // supersedes start=0's stale-revision retry with a newer page 500 request.
        Qt.callLater(function() {{
          if (root.step === 2) {{
            root.step = 3
            backend.fetchQueue(500)
          }}
        }})
      }}
    }}
  }}

  Timer {{
    interval: 80
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 1 && !backend.queueLoading && backend.queueStart === 500 && backend.queueItems.length === 120) {{
        report.afterPathAStart = backend.queueStart
        report.afterPathALen = backend.queueItems.length
        // Reset queuePlaylistVersion to -1 so stub seq=3 (playlistVersion=15 < status 20) triggers Path B
        backend.queuePlaylistVersion = -1
        root.step = 2
        backend.fetchQueue(0)
        return
      }}
      if (root.step === 3 && !backend.queueLoading && backend.queueStart === 500 && backend.queueItems.length === 120) {{
        report.afterPathBStart = backend.queueStart
        report.afterPathBLen = backend.queueItems.length
        // Trigger Path C (seq=5 inconsistent_queue_snapshot + connectionGeneration bump)
        root.step = 4
        backend.fetchQueue(0)
        return
      }}
      if (root.step === 5 && !backend.queueLoading) {{
        report.finalStart = backend.queueStart
        report.finalLen = backend.queueItems.length
        report.rejectCount = backend.queueConsistencyRejectCount
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 12000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, error: "Timeout at step " + root.step, report: report }}))
      Qt.quit()
    }}
  }}
}}
"""
                res, stdout, stderr = _run_qs(qml)
                _assert_clean_qml_logs(self, stdout, stderr)
                self.assertTrue(res["ok"], res)
                rep = res["report"]
                self.assertEqual(rep["afterPathAStart"], 500)
                self.assertEqual(rep["afterPathALen"], 120)
                self.assertEqual(rep["afterPathBStart"], 500)
                self.assertEqual(rep["afterPathBLen"], 120)
                self.assertEqual(rep["finalStart"], 500)
                self.assertEqual(rep["finalLen"], 120)
                self.assertEqual(rep["rejectCount"], 2)
                with open(log_path, "r", encoding="utf-8") as fh:
                    logged = [ln.strip() for ln in fh if ln.strip()]
                # Strictly 5 queue calls total:
                # 1: start=0 (inconsistent -> retry skipped because page 500 superseded queryGeneration)
                # 2: start=500 (ok)
                # 3: start=0 (stale playlistVersion -> retry skipped because page 500 superseded queryGeneration)
                # 4: start=500 (ok)
                # 5: start=0 (inconsistent -> retry skipped because connectionGeneration advanced)
                self.assertEqual(len(logged), 5, logged)
                self.assertTrue(logged[0].startswith("1:start=0:"), logged)
                self.assertTrue(logged[1].startswith("2:start=500:"), logged)
                self.assertTrue(logged[2].startswith("3:start=0:"), logged)
                self.assertTrue(logged[3].startswith("4:start=500:"), logged)
                self.assertTrue(logged[4].startswith("5:start=0:"), logged)

    def test_finding1_bridge_lifecycle_same_name_replacement_and_inflight_rejection(self) -> None:
        """Regression test for Bridge Identity Lifecycle (Finding 1):
        - While Corner's MPD connectionGeneration remains UNCHANGED:
          1. Same-name bridge replacement (`org.mpris.MediaPlayer2.mpd`) connected to a
             different MPD daemon playing the identical track immediately invalidates cached
             correlation & latch, reprobes, and reveals both players (`unmatched`).
          2. An obsolete in-flight correlation result belonging to a replaced bridge owner is
             rejected and never suppresses the replacement bridge.
          3. Bridge disappearance immediately clears cached correlation evidence and latches.
          4. Zero periodic polling (probes fire strictly on lifecycle events).
        """
        with MockMpdServer(kind="tcp") as srv:
            srv.queue = [(2, "Bush/EverythingZen.flac")]
            srv.current_song = {
                "file": "Bush/EverythingZen.flac",
                "Title": "Everything Zen",
                "Artist": "Bush",
                "Album": "Sixteen Stone",
                "duration": "278.432",
                "Pos": "0",
                "Id": "2",
            }
            srv.status_map.update({
                "playlistlength": "1",
                "playlist": "5",
                "state": "play",
                "song": "0",
                "songid": "2",
                "elapsed": "40.0",
                "duration": "278.432",
            })
            with tempfile.TemporaryDirectory(prefix="corner-f1-lifecycle-") as td:
                stub_path = os.path.join(td, "stub_lifecycle_client.py")
                probe_log = os.path.join(td, "probes.log")
                mode_file = os.path.join(td, "mode.txt")
                Path(mode_file).write_text("same_process|:1.11|0\n", encoding="utf-8")
                real_client = os.path.join(REPO_ROOT, "music", "mpd_client.py")
                stub_code = f'''#!/usr/bin/env python3
import json, subprocess, sys, time

PROBE_LOG = {probe_log!r}
MODE_FILE = {mode_file!r}
REAL_CLIENT = {real_client!r}
args = sys.argv[1:]

if len(args) >= 2 and args[0] == "call" and args[-1] == "correlate_bridge":
    bus_name = ""
    ep = ""
    gen = 0
    for i, a in enumerate(args):
        if a == "--bus-name" and i + 1 < len(args):
            bus_name = args[i + 1]
        elif a == "--endpoint" and i + 1 < len(args):
            ep = args[i + 1]
        elif a == "--generation" and i + 1 < len(args):
            gen = int(args[i + 1])
    raw_mode = open(MODE_FILE, "r", encoding="utf-8").read().strip()
    parts = raw_mode.split("|")
    match_val = parts[0]
    owner_val = parts[1] if len(parts) > 1 else ""
    delay_ms = int(parts[2]) if len(parts) > 2 else 0
    with open(PROBE_LOG, "a", encoding="utf-8") as fh:
        fh.write(f"{{gen}}:{{bus_name}}:{{match_val}}:{{owner_val}}:{{delay_ms}}\\n")
    if delay_ms > 0:
        time.sleep(delay_ms / 1000.0)
    print(json.dumps({{
        "ok": True,
        "outcome": "ok",
        "busName": bus_name,
        "bridgeOwner": owner_val,
        "bridgeMatch": match_val,
        "reason": "stub",
        "endpoint": {{"id": ep, "kind": "tcp", "label": ep}},
        "connectionGeneration": gen,
    }}))
    raise SystemExit(0)

res = subprocess.run([sys.executable, REAL_CLIENT] + args)
raise SystemExit(res.returncode)
'''
                Path(stub_path).write_text(stub_code, encoding="utf-8")

                qml = f"""
import QtQuick
import Quickshell
import Quickshell.Io
import "music" as Music
import "." as Corner

ShellRoot {{
  id: root

  FileView {{ id: modeView; path: "{mode_file}"; preload: false; blockLoading: false; printErrors: false }}

  Music.Backend {{
    id: backend
    clientPath: "{stub_path}"
    endpointOverride: "{srv.endpoint_id}"
    surfacePinned: true
    activeView: "dashboard"
    teardownGraceMs: 250
  }}

  component FakeMpdBridge: QtObject {{
    property string dbusName: "org.mpris.MediaPlayer2.mpd"
    property int uniqueId: 1
    property string identity: "MPD"
    property string desktopEntry: "mpd-mpris"
    property bool isPlaying: true
    property int playbackState: 1
    property string trackTitle: "Everything Zen"
    property string trackArtist: "Bush"
    property string trackAlbum: "Sixteen Stone"
    property string trackArtUrl: ""
    property bool canControl: true
    property bool canPlay: true
    property bool canPause: true
    property bool canTogglePlaying: true
    property bool canGoPrevious: true
    property bool canGoNext: true
    property bool canSeek: true
    property bool positionSupported: true
    property bool lengthSupported: true
    property real length: 278.432
    property real position: 40.0
    property var metadata: ({{ "mpris:trackid": "/org/mpd/Tracks/2" }})
    property bool canRaise: false
  }}

  FakeMpdBridge {{ id: bridgeA }}
  FakeMpdBridge {{ id: bridgeB }}
  FakeMpdBridge {{ id: bridgeC }}
  FakeMpdBridge {{ id: bridgeD }}

  property var currentPlayers: [bridgeA]
  property int initialGen: -1
  property int step: 0
  property int settleTicks: 0
  property var report: ({{}})

  FloatingWindow {{
    visible: true
    width: 440
    height: 160
    Corner.MediaCard {{
      id: card
      width: 408
      active: true
      showMedia: true
      musicBackend: backend
      playersOverride: root.currentPlayers
    }}
  }}

  Timer {{
    interval: 60
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady && card.mprisCorrelationState === "matched") {{
        root.initialGen = backend.connectionGeneration
        report.step0State = card.mprisCorrelationState
        report.step0Keys = card.sourceRows.map(function(r) {{ return r.key }})
        report.step0Owner = backend.verifiedBridgeMatches["org.mpris.MediaPlayer2.mpd"] ? backend.verifiedBridgeMatches["org.mpris.MediaPlayer2.mpd"].bridgeOwner : ""
        // Ordinary track transition: uniqueId increments (Quickshell 0.3.2 current-track counter),
        // with transient metadata skew before both align. MUST NOT invalidate daemon identity or reprobe!
        bridgeA.uniqueId = 2
        bridgeA.trackTitle = "Everything Zen"
        bridgeA.metadata = ({{ "mpris:trackid": "/org/mpd/Tracks/999" }})
        card.refreshMprisCorrelation()
        report.afterTrackSkewCacheIntact = !!(backend.verifiedBridgeMatches["org.mpris.MediaPlayer2.mpd"] && backend.verifiedBridgeMatches["org.mpris.MediaPlayer2.mpd"].match === "same_process")
        // Align track back (simulating both sides now on the same track with incremented uniqueId)
        bridgeA.uniqueId = 3
        bridgeA.metadata = ({{ "mpris:trackid": "/org/mpd/Tracks/2" }})
        card.refreshMprisCorrelation()
        report.afterTrackAlignState = card.mprisCorrelationState
        report.afterTrackAlignKeys = card.sourceRows.map(function(r) {{ return r.key }})
        // Now replace bridgeA directly with same-name bridgeB (new MprisPlayer object, different daemon!)
        modeView.setText("mismatch|:1.22|0\\n")
        root.step = 1
        return
      }}
      if (root.step === 1) {{
        // Swap directly on next tick so modeView write is flushed
        root.currentPlayers = [bridgeB]
        // Immediately after swap (before reprobe finishes), cache & latch MUST already be cleared!
        report.afterSwapImmediateState = card.mprisCorrelationState
        report.afterSwapImmediateSuppressed = card.suppressedMprisKey
        root.step = 2
        return
      }}
      if (root.step === 2 && card.mprisCorrelationState === "unmatched" && backend.verifiedBridgeMatches["org.mpris.MediaPlayer2.mpd"] && backend.verifiedBridgeMatches["org.mpris.MediaPlayer2.mpd"].match === "mismatch") {{
        report.step2GenUnchanged = (backend.connectionGeneration === root.initialGen)
        report.step2State = card.mprisCorrelationState
        report.step2Keys = card.sourceRows.map(function(r) {{ return r.key }})
        report.step2Owner = backend.verifiedBridgeMatches["org.mpris.MediaPlayer2.mpd"].bridgeOwner
        // Prepare slow in-flight probe (300 ms -> same_process) for bridgeC
        modeView.setText("same_process|:1.33|300\\n")
        root.step = 3
        return
      }}
      if (root.step === 3) {{
        root.currentPlayers = [bridgeC]
        root.step = 4
        return
      }}
      if (root.step === 4 && backend.activeBridgeProbeMeta !== null) {{
        // bridgeC probe is actively in-flight; switch mode to ambiguous and replace with bridgeD!
        modeView.setText("ambiguous|:1.44|0\\n")
        root.step = 5
        return
      }}
      if (root.step === 5) {{
        root.currentPlayers = [bridgeD]
        root.step = 6
        return
      }}
      if (root.step === 6 && backend.verifiedBridgeMatches["org.mpris.MediaPlayer2.mpd"] && backend.verifiedBridgeMatches["org.mpris.MediaPlayer2.mpd"].bridgeOwner === ":1.44") {{
        root.settleTicks += 1
        if (root.settleTicks < 6) return  // Wait past bridgeC's 300ms delay to ensure obsolete result never lands
        report.step6State = card.mprisCorrelationState
        report.step6Keys = card.sourceRows.map(function(r) {{ return r.key }})
        report.step6Match = backend.verifiedBridgeMatches["org.mpris.MediaPlayer2.mpd"].match
        report.step6Owner = backend.verifiedBridgeMatches["org.mpris.MediaPlayer2.mpd"].bridgeOwner
        report.step6GenUnchanged = (backend.connectionGeneration === root.initialGen)
        // Step 7: Bridge disappears while Corner remains connected -> cache & latch MUST clear immediately
        root.currentPlayers = []
        root.step = 7
        return
      }}
      if (root.step === 7) {{
        report.afterDisappearKeys = card.sourceRows.map(function(r) {{ return r.key }})
        report.afterDisappearCacheKeys = Object.keys(backend.verifiedBridgeMatches || ({{}}))
        report.afterDisappearLatchNull = (card.mprisCorrelationLatch === null)
        report.afterDisappearSuppressed = card.suppressedMprisKey
        report.afterDisappearGenUnchanged = (backend.connectionGeneration === root.initialGen)
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 12000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, error: "Timeout at step " + root.step, state: card.mprisCorrelationState, matches: backend.verifiedBridgeMatches, report: report }}))
      Qt.quit()
    }}
  }}
}}
"""
                res, stdout, stderr = _run_qs(qml, stage_full_bar=True)
                _assert_clean_qml_logs(self, stdout, stderr)
                self.assertTrue(res["ok"], res)
                rep = res["report"]
                self.assertEqual(rep["step0State"], "matched")
                self.assertEqual(rep["step0Keys"], ["corner.mpd.local"])
                self.assertEqual(rep["step0Owner"], ":1.11")
                self.assertTrue(rep["afterTrackSkewCacheIntact"])
                self.assertEqual(rep["afterTrackAlignState"], "matched")
                self.assertEqual(rep["afterTrackAlignKeys"], ["corner.mpd.local"])
                self.assertEqual(rep["afterSwapImmediateState"], "ambiguous")
                self.assertEqual(rep["afterSwapImmediateSuppressed"], "")
                self.assertTrue(rep["step2GenUnchanged"])
                self.assertEqual(rep["step2State"], "unmatched")
                self.assertEqual(rep["step2Keys"], ["org.mpris.MediaPlayer2.mpd", "corner.mpd.local"])
                self.assertEqual(rep["step2Owner"], ":1.22")
                self.assertTrue(rep["step6GenUnchanged"])
                self.assertEqual(rep["step6State"], "ambiguous")
                self.assertEqual(rep["step6Match"], "ambiguous")
                self.assertEqual(rep["step6Owner"], ":1.44")
                self.assertEqual(rep["step6Keys"], ["org.mpris.MediaPlayer2.mpd", "corner.mpd.local"])
                self.assertTrue(rep["afterDisappearGenUnchanged"])
                self.assertEqual(rep["afterDisappearKeys"], ["corner.mpd.local"])
                self.assertEqual(rep["afterDisappearCacheKeys"], [])
                self.assertTrue(rep["afterDisappearLatchNull"])
                self.assertEqual(rep["afterDisappearSuppressed"], "")
                with open(probe_log, "r", encoding="utf-8") as fh:
                    probes = [ln.strip() for ln in fh if ln.strip()]
                # Strictly 4 lifecycle-driven probes (bridgeA, bridgeB, bridgeC, bridgeD) — zero probes on track change, zero polling!
                self.assertEqual(len(probes), 4, probes)

    @unittest.skipIf(MPD_BIN is None or shutil.which("dbus-run-session") is None, "mpd or dbus-run-session unavailable")
    def test_real_dbus_mpris_track_change_and_bridge_restart_real_mpd(self) -> None:
        """End-to-end production-API verification over isolated `dbus-run-session`:
        Uses REAL Quickshell `Mpris.players` (NO `playersOverride`, NO mocked properties),
        REAL `music/mpd_client.py call correlate_bridge` (real `busctl --user` + `/proc`
        reciprocal TCP sockets), and TWO real disposable `mpd` instances playing identical tracks:
        1. Real MPRIS service #1 connected to `mpd1` -> kernel `same_process` -> suppressed.
        2. Ordinary track transition (`mpris:trackid` + `MprisPlayer.uniqueId` increment) on
           `mpd1` & service #1 -> does NOT invalidate daemon identity or trigger another probe.
        3. Real bridge restart: service #1 exits, service #2 claims the EXACT SAME bus name
           `org.mpris.MediaPlayer2.mpd` while connected to `mpd2` (playing identical track) ->
           Quickshell destroys/recreates `MprisPlayer`, cached correlation & latch invalidate,
           fresh real `correlate_bridge` proves `mismatch`, and BOTH entries are preserved!
        """
        try:
            import gi  # noqa: F401
        except ImportError:
            self.skipTest("PyGObject (gi) unavailable")

        td1, srv1, _unix1, tcp1 = self._create_real_mpd()
        td2, srv2, _unix2, tcp2 = self._create_real_mpd()
        try:
            with mpd.MpdConnection(tcp1) as c1, mpd.MpdConnection(tcp2) as c2:
                for c in (c1, c2):
                    c.execute("stop")
                    c.execute("clear")
                    c.execute("repeat", (1,))
                    c.execute("single", (1,))
                    c.execute("addid", ("Set/A.wav",))
                    c.execute("addid", ("Set/B.wav",))
                    c.execute("play", (0,))
                st1_a = mpd.normalize_status(mpd.parse_kv_pairs(c1.execute("status")))
                song1_a = mpd.normalize_song(mpd.parse_kv_pairs(c1.execute("currentsong")))
                q1 = [mpd.normalize_song(r) for r in mpd.parse_records(c1.execute("playlistinfo"), ("file",))]
                song1_b = q1[1]

            with tempfile.TemporaryDirectory(prefix="corner-real-dbus-mpris-") as td:
                root = Path(td)
                qs_dir = root / "qs"
                runtime_dir = root / "runtime"
                home_dir = root / "home"
                runtime_dir.mkdir(parents=True)
                runtime_dir.chmod(0o700)
                home_dir.mkdir(parents=True)
                qs_dir.mkdir(parents=True)

                # Stage real Corner QML files (same as stage_full_bar)
                omarchy_shell = Path("/usr/share/omarchy/shell")
                if (omarchy_shell / "Commons").is_dir() and (omarchy_shell / "Ui").is_dir():
                    os.symlink(omarchy_shell / "Commons", qs_dir / "Commons")
                    os.symlink(omarchy_shell / "Ui", qs_dir / "Ui")
                else:
                    _stage_music_panel_qml(qs_dir)
                for item in REPO_ROOT.iterdir():
                    if item.name in (".git", "tests", "__pycache__", "Commons", "Ui", "shell.qml", "Bar.qml"):
                        continue
                    target = qs_dir / item.name
                    if not target.exists():
                        os.symlink(item, target)

                # Thin wrapper around the REAL `music/mpd_client.py` solely to count `correlate_bridge`
                # invocations without altering any correlation behavior or arguments.
                probe_count_log = root / "correlate_calls.log"
                wrapper_client = root / "counting_mpd_client.py"
                real_client = str(REPO_ROOT / "music" / "mpd_client.py")
                wrapper_client.write_text(
                    f'''#!/usr/bin/env python3
import subprocess, sys
if len(sys.argv) >= 2 and sys.argv[1] == "call" and sys.argv[-1] == "correlate_bridge":
    with open({str(probe_count_log)!r}, "a", encoding="utf-8") as fh:
        fh.write(" ".join(sys.argv[1:]) + "\\n")
raise SystemExit(subprocess.run([sys.executable, {real_client!r}] + sys.argv[1:]).returncode)
''',
                    encoding="utf-8",
                )

                marker_track = root / "do_track_change"
                marker_restart = root / "do_bridge_restart"
                qml = f"""
import QtQuick
import Quickshell
import Quickshell.Io
import "music" as Music
import "." as Corner

ShellRoot {{
  id: root

  FileView {{ id: trackM; path: "{marker_track}"; preload: false; blockLoading: false; printErrors: false }}
  FileView {{ id: restartM; path: "{marker_restart}"; preload: false; blockLoading: false; printErrors: false }}

  Music.Backend {{
    id: backend
    clientPath: "{wrapper_client}"
    endpointOverride: "tcp:127.0.0.1:{srv1.port}"
    surfacePinned: true
    activeView: "dashboard"
    teardownGraceMs: 250
  }}

  property int initialGen: -1
  property int initialUid: -1
  property string initialOwner: ""
  property int step: 0
  property var report: ({{}})

  FloatingWindow {{
    visible: true
    width: 440
    height: 160
    Corner.MediaCard {{
      id: card
      width: 408
      active: true
      showMedia: true
      musicBackend: backend
      // NO playersOverride: uses real Quickshell.Services.Mpris.Mpris.players!
    }}
  }}

  Timer {{
    interval: 80
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady && card.mprisCorrelationState === "matched") {{
        root.initialGen = backend.connectionGeneration
        let cand = card.mpdMprisCandidates.length > 0 ? card.mpdMprisCandidates[0] : null
        root.initialUid = cand ? cand.uniqueId : -1
        root.initialOwner = backend.verifiedBridgeMatches["org.mpris.MediaPlayer2.mpd"]
          ? backend.verifiedBridgeMatches["org.mpris.MediaPlayer2.mpd"].bridgeOwner : ""
        report.step0State = card.mprisCorrelationState
        report.step0Keys = card.sourceRows.map(function(r) {{ return r.key }})
        report.step0Owner = root.initialOwner
        report.step0Uid = root.initialUid
        // Trigger ordinary track change on mpd1 + real MPRIS service #1
        trackM.setText("go")
        root.step = 1
        return
      }}
      if (root.step === 1 && backend.currentSong && backend.currentSong.id === {song1_b["id"]} && card.mprisCorrelationState === "matched") {{
        let cand = card.mpdMprisCandidates.length > 0 ? card.mpdMprisCandidates[0] : null
        if (!cand || cand.uniqueId === root.initialUid) return
        report.step1UidChanged = (cand.uniqueId !== root.initialUid)
        report.step1Uid = cand.uniqueId
        report.step1State = card.mprisCorrelationState
        report.step1Keys = card.sourceRows.map(function(r) {{ return r.key }})
        report.step1OwnerSame = (backend.verifiedBridgeMatches["org.mpris.MediaPlayer2.mpd"] &&
          backend.verifiedBridgeMatches["org.mpris.MediaPlayer2.mpd"].bridgeOwner === root.initialOwner)
        // Trigger real bridge restart: stop service #1 (mpd1), start service #2 (mpd2, identical track!)
        restartM.setText("go")
        root.step = 2
        return
      }}
      if (root.step === 2 && card.mprisCorrelationState === "unmatched" &&
          backend.verifiedBridgeMatches["org.mpris.MediaPlayer2.mpd"] &&
          backend.verifiedBridgeMatches["org.mpris.MediaPlayer2.mpd"].match === "mismatch") {{
        report.step2GenUnchanged = (backend.connectionGeneration === root.initialGen)
        report.step2State = card.mprisCorrelationState
        report.step2Keys = card.sourceRows.map(function(r) {{ return r.key }})
        report.step2Owner = backend.verifiedBridgeMatches["org.mpris.MediaPlayer2.mpd"].bridgeOwner
        report.step2OwnerChanged = (report.step2Owner !== "" && report.step2Owner !== root.initialOwner)
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 15000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{
        ok: false,
        error: "Timeout at step " + root.step,
        state: card.mprisCorrelationState,
        songId: backend.currentSong ? backend.currentSong.id : -1,
        matches: backend.verifiedBridgeMatches,
        report: report
      }}))
      Qt.quit()
    }}
  }}
}}
"""
                (qs_dir / "shell.qml").write_text(qml, encoding="utf-8")

                # Driver script runs inside `dbus-run-session` so Quickshell, `busctl --user`,
                # and both real Python MPRIS services share the exact same isolated session bus!
                driver_script = root / "driver.py"
                driver_code = f'''#!/usr/bin/env python3
import os, socket, subprocess, sys, time
from pathlib import Path

MPRIS_XML = """
<node>
  <interface name="org.mpris.MediaPlayer2">
    <property name="Identity" type="s" access="read"/>
    <property name="DesktopEntry" type="s" access="read"/>
    <property name="CanQuit" type="b" access="read"/>
    <property name="CanRaise" type="b" access="read"/>
    <property name="HasTrackList" type="b" access="read"/>
  </interface>
  <interface name="org.mpris.MediaPlayer2.Player">
    <property name="PlaybackStatus" type="s" access="read"/>
    <property name="Metadata" type="a{{sv}}" access="read"/>
    <property name="Position" type="x" access="read"/>
    <property name="CanControl" type="b" access="read"/>
    <property name="CanPlay" type="b" access="read"/>
    <property name="CanPause" type="b" access="read"/>
    <property name="CanGoNext" type="b" access="read"/>
    <property name="CanGoPrevious" type="b" access="read"/>
    <property name="CanSeek" type="b" access="read"/>
  </interface>
</node>
"""

def start_mpris_bridge(mpd_port, initial_song_id, initial_title, duration_us):
    svc_code = r"""
import socket, sys
from gi.repository import Gio, GLib

mpd_port = int(sys.argv[1])
initial_song_id = int(sys.argv[2])
initial_title = sys.argv[3]
duration_us = int(sys.argv[4])
mpris_xml = sys.argv[5]

# Hold an actual ESTABLISHED loopback TCP connection to the target MPD daemon!
mpd_sock = socket.create_connection(("127.0.0.1", mpd_port), timeout=3.0)
mpd_sock.recv(128)

node = Gio.DBusNodeInfo.new_for_xml(mpris_xml)
state = {{"id": initial_song_id, "title": initial_title}}

def get_prop(conn, sender, path, iface, prop):
    if prop == "Identity": return GLib.Variant("s", "MPD")
    if prop == "DesktopEntry": return GLib.Variant("s", "mpd-mpris")
    if prop == "PlaybackStatus": return GLib.Variant("s", "Playing")
    if prop == "Position": return GLib.Variant("x", 1000000)
    if prop == "Metadata":
        return GLib.Variant("a{{sv}}", {{
            "mpris:trackid": GLib.Variant("o", "/org/mpd/Tracks/" + str(state["id"])),
            "mpris:length": GLib.Variant("x", duration_us),
            "xesam:title": GLib.Variant("s", state["title"]),
        }})
    if prop in ("CanControl", "CanPlay", "CanPause", "CanGoNext", "CanGoPrevious", "CanSeek"):
        return GLib.Variant("b", True)
    return GLib.Variant("b", False)

conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
for inf in node.interfaces:
    conn.register_object("/org/mpris/MediaPlayer2", inf, None, get_prop, None)

loop = GLib.MainLoop()
def on_acquired(c, name):
    print("READY:" + c.get_unique_name(), flush=True)
def on_lost(c, name):
    loop.quit()
Gio.bus_own_name_on_connection(conn, "org.mpris.MediaPlayer2.mpd", Gio.BusNameOwnerFlags.NONE, on_acquired, on_lost)

def on_stdin(chan, cond):
    line = sys.stdin.readline().strip()
    if line.startswith("TRACK:"):
        _, sid, title = line.split(":", 2)
        state["id"] = int(sid)
        state["title"] = title
        conn.emit_signal(
            None, "/org/mpris/MediaPlayer2", "org.freedesktop.DBus.Properties", "PropertiesChanged",
            GLib.Variant("(sa{{sv}}as)", ("org.mpris.MediaPlayer2.Player", {{"Metadata": get_prop(conn, "", "", "", "Metadata")}}, []))
        )
        print("UPDATED", flush=True)
    elif line == "QUIT":
        loop.quit()
        return False
    return True

GLib.io_add_watch(sys.stdin, GLib.IO_IN, on_stdin)
try:
    loop.run()
finally:
    mpd_sock.close()
"""
    p = subprocess.Popen(
        [sys.executable, "-c", svc_code, str(mpd_port), str(initial_song_id), str(initial_title), str(duration_us), MPRIS_XML],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    ready = p.stdout.readline().strip()
    if not ready.startswith("READY:"):
        raise RuntimeError("MPRIS bridge failed to start: " + repr(ready))
    return p

dur_us = int(round({float(st1_a["duration"])} * 1_000_000))
svc1 = start_mpris_bridge({srv1.port}, {song1_a["id"]}, {song1_a["uri"]!r}, dur_us)
svc2 = None

env = os.environ.copy()
env["QT_QPA_PLATFORM"] = "offscreen"
env["QT_QPA_PLATFORMTHEME"] = ""
env["XDG_RUNTIME_DIR"] = {str(runtime_dir)!r}
env["HOME"] = {str(home_dir)!r}
env["XDG_CONFIG_HOME"] = {str(home_dir / ".config")!r}
env["XDG_CACHE_HOME"] = {str(home_dir / ".cache")!r}
env["QML2_IMPORT_PATH"] = {str(qs_dir)!r}
env.pop("MPD_HOST", None)
env.pop("MPD_PORT", None)

qs = subprocess.Popen([{QUICKSHELL_BIN!r}, "-p", {str(qs_dir / "shell.qml")!r}, "--no-duplicate"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
did_track = False
did_restart = False
marker_track = Path({str(marker_track)!r})
marker_restart = Path({str(marker_restart)!r})
deadline = time.monotonic() + 18.0
try:
    while qs.poll() is None and time.monotonic() < deadline:
        if not did_track and marker_track.exists():
            did_track = True
            # Advance real mpd1 to Set/B.wav AND emit PropertiesChanged on real MPRIS svc1
            with socket.create_connection(("127.0.0.1", {srv1.port}), timeout=3.0) as c:
                c.recv(128)
                c.sendall(b"playid {song1_b["id"]}\\n")
                c.recv(128)
            svc1.stdin.write("TRACK:{song1_b["id"]}:{song1_b["uri"]}\\n")
            svc1.stdin.flush()
            svc1.stdout.readline()
        if not did_restart and marker_restart.exists():
            did_restart = True
            # Stop real MPRIS svc1 (disconnect from D-Bus), then start svc2 connected to mpd2!
            svc1.stdin.write("QUIT\\n")
            svc1.stdin.flush()
            svc1.wait(timeout=3.0)
            # Advance mpd2 to Set/B.wav too so both daemons are playing the IDENTICAL track!
            with socket.create_connection(("127.0.0.1", {srv2.port}), timeout=3.0) as c:
                c.recv(128)
                c.sendall(b"play 1\\n")
                c.recv(128)
            time.sleep(0.15)
            svc2 = start_mpris_bridge({srv2.port}, {song1_b["id"]}, {song1_b["uri"]!r}, dur_us)
        time.sleep(0.05)
    out, err = qs.communicate(timeout=5.0)
    sys.stdout.write(out)
    sys.stderr.write(err)
    raise SystemExit(qs.returncode)
finally:
    for p in (svc1, svc2):
        if p is not None and p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(timeout=2.0)
'''
                driver_script.write_text(driver_code, encoding="utf-8")

                proc = subprocess.run(
                    ["dbus-run-session", "--", sys.executable, str(driver_script)],
                    capture_output=True,
                    text=True,
                    timeout=25.0,
                )
                result = None
                for line in (proc.stdout + "\n" + proc.stderr).splitlines():
                    if "M4_RESULT:" in line:
                        raw = line.split("M4_RESULT:", 1)[1].strip()
                        if raw.endswith('"'):
                            raw = raw[:-1]
                        result = json.loads(raw)
                self.assertIsNotNone(result, f"Real D-Bus Quickshell harness failed (rc={proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
                _assert_clean_qml_logs(self, proc.stdout, proc.stderr)
                self.assertTrue(result["ok"], result)
                rep = result["report"]
                self.assertEqual(rep["step0State"], "matched")
                self.assertEqual(rep["step0Keys"], ["corner.mpd.local"])
                self.assertTrue(rep["step0Owner"].startswith(":"), rep)
                self.assertTrue(rep["step1UidChanged"], rep)
                self.assertEqual(rep["step1State"], "matched")
                self.assertEqual(rep["step1Keys"], ["corner.mpd.local"])
                self.assertTrue(rep["step1OwnerSame"], rep)
                self.assertTrue(rep["step2GenUnchanged"], rep)
                self.assertEqual(rep["step2State"], "unmatched")
                self.assertEqual(rep["step2Keys"], ["org.mpris.MediaPlayer2.mpd", "corner.mpd.local"])
                self.assertTrue(rep["step2OwnerChanged"], rep)
                # Strictly 2 real correlate_bridge calls total (service #1 start + service #2 restart);
                # ZERO calls triggered by the ordinary track change!
                calls = [ln.strip() for ln in probe_count_log.read_text(encoding="utf-8").splitlines() if ln.strip()]
                self.assertEqual(len(calls), 2, calls)
        finally:
            srv1.stop()
            srv2.stop()
            td1.cleanup()
            td2.cleanup()


if __name__ == "__main__":
    unittest.main()
