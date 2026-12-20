#!/usr/bin/env python3
"""Headless Quickshell integration & acceptance tests for Corner v1.3.0 M6:
Stored Playlist Management (REQ-PL-01..06, Sections 4.3, 8.4, 13.1, 14).

Covers:
- Virtualized PlaylistsView browser & detail view, breadcrumbs, inline New/Rename/Delete
  confirmations, rename conflict safety (no rm+rename), and exact operational identifiers.
- Drag-and-drop & keyboard (`Shift+Up`/`Shift+Down`, `Delete`, `Backspace`) reordering and
  removal guarded by full ordered-URI fingerprint pre-flight checks, including same-count
  off-page external mutation rejection and unverifiable oversized playlist refusal.
- Add to Playlist from Library (track & container) and Global Search via inline picker,
  context invalidation, and playlistItems array release when unused.
- Play Now / Play Next / Append stored playlist preserving order & intentional duplicates,
  MPRIS playback handoff, 500-URI non-truncating cap, and reactive `stored_playlist` sync.
- Bounded session navigation restoration (`rememberPosition`), immediate array release on
  panel close, watcher teardown, and staged production `Bar.qml` with real disposable MPD.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from typing import Callable, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from music import mpd_client as mpd  # noqa: E402
from tests.mock_mpd import MockMpdServer  # noqa: E402
from tests.test_mpd_real import DisposableMpd, _find_free_loopback_port, _write_silent_wav  # noqa: E402
from tests.test_music_panel import QUICKSHELL_BIN, MPD_BIN, _run_qs, _assert_clean_qml_logs, _stage_music_panel_qml  # noqa: E402


def _run_interactive_process(
    argv: list[str],
    env: dict[str, str],
    timeout: float = 25.0,
    marker: str = "M6_RESULT:",
    on_stdout_line: Optional[Callable[[str], None]] = None,
    max_capture_bytes: int = 512 * 1024,
) -> tuple[dict, str, str]:
    """Run an interactive subprocess with safe concurrent stdout/stderr draining,
    hard wall-clock deadlines, and process-group SIGTERM->SIGKILL teardown so
    descendants holding output pipes can never stall or deadlock the test harness."""
    started = time.monotonic()
    deadline = started + max(1.0, float(timeout))
    proc = subprocess.Popen(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        start_new_session=True,
    )
    pgid = proc.pid
    assert proc.stdout is not None and proc.stderr is not None
    out_fd = proc.stdout.fileno()
    err_fd = proc.stderr.fileno()
    os.set_blocking(out_fd, False)
    os.set_blocking(err_fd, False)

    open_fds: set[int] = {out_fd, err_fd}
    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []
    out_captured = 0
    err_captured = 0
    out_line_buf = ""
    result: Optional[dict] = None
    timed_out = False

    def _drain_once(wait_sec: float) -> None:
        nonlocal out_captured, err_captured, out_line_buf, result
        if not open_fds:
            return
        try:
            ready, _, _ = select.select(list(open_fds), [], [], max(0.0, wait_sec))
        except InterruptedError:
            return
        for fd in ready:
            try:
                chunk = os.read(fd, 8192)
            except BlockingIOError:
                continue
            except OSError:
                open_fds.discard(fd)
                continue
            if not chunk:
                open_fds.discard(fd)
                continue
            if fd == out_fd:
                if out_captured < max_capture_bytes:
                    keep = chunk[: max_capture_bytes - out_captured]
                    out_chunks.append(keep)
                    out_captured += len(keep)
                out_line_buf += chunk.decode("utf-8", errors="replace")
                while "\n" in out_line_buf:
                    line, out_line_buf = out_line_buf.split("\n", 1)
                    if on_stdout_line is not None:
                        on_stdout_line(line)
                    if marker in line and result is None:
                        raw = line.split(marker, 1)[1].strip()
                        if raw.endswith('"'):
                            raw = raw[:-1]
                        result = json.loads(raw)
            else:
                if err_captured < max_capture_bytes:
                    keep = chunk[: max_capture_bytes - err_captured]
                    err_chunks.append(keep)
                    err_captured += len(keep)

    def _kill_group(sig: int) -> None:
        try:
            os.killpg(pgid, sig)
        except ProcessLookupError:
            pass
        except PermissionError:
            try:
                proc.send_signal(sig)
            except ProcessLookupError:
                pass

    try:
        while True:
            now = time.monotonic()
            if now >= deadline:
                timed_out = True
                break
            if result is not None:
                break
            if not open_fds and proc.poll() is not None:
                break
            _drain_once(min(0.15, max(0.01, deadline - now)))
            if result is None and proc.poll() is not None and not open_fds:
                break

        # Flush final buffered line if no trailing newline
        if result is None and out_line_buf:
            if on_stdout_line is not None:
                on_stdout_line(out_line_buf)
            if marker in out_line_buf:
                raw = out_line_buf.split(marker, 1)[1].strip()
                if raw.endswith('"'):
                    raw = raw[:-1]
                result = json.loads(raw)

        # Bounded graceful exit wait while continuing to drain BOTH pipes
        if proc.poll() is None and not timed_out:
            grace_end = time.monotonic() + 3.0
            while proc.poll() is None and time.monotonic() < grace_end:
                _drain_once(min(0.1, max(0.01, grace_end - time.monotonic())))
    finally:
        # Always terminate the entire process group so no descendant can hold pipes open
        _kill_group(signal.SIGTERM)
        term_end = time.monotonic() + 2.0
        while proc.poll() is None and time.monotonic() < term_end:
            _drain_once(min(0.1, max(0.01, term_end - time.monotonic())))
        if proc.poll() is None:
            _kill_group(signal.SIGKILL)
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass
        else:
            # Ensure any lingering descendants in the session are reaped/terminated
            _kill_group(signal.SIGKILL)

        # Final bounded non-blocking drain after process group exit
        drain_end = time.monotonic() + 0.15
        while open_fds and time.monotonic() < drain_end:
            _drain_once(0.02)

        try:
            proc.stdout.close()
        except OSError:
            pass
        try:
            proc.stderr.close()
        except OSError:
            pass

    stdout_text = b"".join(out_chunks).decode("utf-8", errors="replace")
    stderr_text = b"".join(err_chunks).decode("utf-8", errors="replace")
    if result is None:
        elapsed = time.monotonic() - started
        out_tail = "\n".join(stdout_text.splitlines()[-40:])
        err_tail = "\n".join(stderr_text.splitlines()[-40:])
        raise AssertionError(
            f"Interactive process failed (timed_out={timed_out}, elapsed={elapsed:.2f}s, rc={proc.returncode})\n"
            f"STDOUT tail:\n{out_tail}\nSTDERR tail:\n{err_tail}"
        )
    return result, stdout_text, stderr_text


@unittest.skipIf(QUICKSHELL_BIN is None, "quickshell not installed")
class TestMusicPlaylistsM6(unittest.TestCase):
    def test_playlists_browser_crud_inline_confirmations_rename_conflict_and_breadcrumbs(self) -> None:
        with MockMpdServer(kind="tcp", version="0.25.0") as srv:
            srv.populate_synthetic_library(40)
            unicode_pl = 'Café "Night" — テスト'
            srv.stored_playlists = {
                unicode_pl: [
                    "Rock/Guns N' Roses/Use Your Illusion/01 - Right Next Door.flac",
                    "Jazz/Miles Davis/Kind of Blue/01 - So What.flac",
                ],
                "Protected Target": [
                    "Jazz/Miles Davis/Kind of Blue/02 - Freddie Freeloader.flac",
                ],
            }

            qml = f"""
import QtQuick
import Quickshell
import "music" as Music

FloatingWindow {{
  id: root
  visible: true
  width: 520
  height: 660

  property int step: 0
  property var report: ({{}})
  property var lastMutation: null

  function findByName(item, target) {{
    if (!item) return null
    if (item.objectName === target) return item
    let kids = item.children || []
    for (let i = 0; i < kids.length; i++) {{
      let hit = findByName(kids[i], target)
      if (hit) return hit
    }}
    return null
  }}

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    endpointOverride: {json.dumps(srv.endpoint_id)}
    teardownGraceMs: 200
    onPlaylistMutationCompleted: function(ok, actionName, playlistName, errorText) {{
      root.lastMutation = {{ ok: ok, action: actionName, name: playlistName, error: errorText }}
    }}
  }}

  Music.Panel {{
    id: panel
    width: 448
    height: 600
    backend: backend
    viewActive: backend.surfacePinned && backend.activeView === "music"
    maxPanelHeight: 620
    playersOverride: []
  }}

  Timer {{
    interval: 40
    repeat: true
    running: true
    onTriggered: {{
      let plView = findByName(panel, "musicPlaylistsView")
      if (root.step === 0 && backend.sessionReady && !backend.queueLoading) {{
        backend.setSessionTab("playlists")
        root.step = 1
        return
      }}
      if (root.step === 1 && backend.playlistListCurrent && backend.playlistItems.length === 2) {{
        report.playlistsViewVisible = !!(plView && plView.visible)
        report.initialNames = backend.playlistItems.map(function(x) {{ return x.name }})
        // Validate inline New Playlist form rejects invalid names & creates valid empty playlist
        panel.openNewPlaylistForm()
        panel.newPlaylistDraft = "bad/name"
        report.invalidSlashBlocked = !panel.newPlaylistValidation.valid
        panel.newPlaylistDraft = ".."
        report.invalidDotDotBlocked = !panel.newPlaylistValidation.valid
        panel.newPlaylistDraft = "Road Trip"
        report.validNameAccepted = panel.newPlaylistValidation.valid
        root.lastMutation = null
        panel.submitNewPlaylist()
        root.step = 2
        return
      }}
      if (root.step === 2 && root.lastMutation && root.lastMutation.action === "playlist_create") {{
        report.createOk = root.lastMutation.ok
        report.newBarClosedOnOk = !panel.newPlaylistOpen
        root.step = 3
        return
      }}
      if (root.step === 3 && backend.playlistListCurrent && backend.playlistItems.length === 3) {{
        report.afterCreateNames = backend.playlistItems.map(function(x) {{ return x.name }})
        // Open Unicode playlist detail view
        backend.openPlaylist({json.dumps(unicode_pl)}, {json.dumps(unicode_pl)})
        root.step = 4
        return
      }}
      if (root.step === 4 && backend.playlistDetailCurrent && backend.playlistDetailName === {json.dumps(unicode_pl)}) {{
        report.detailTrackCount = backend.playlistTracks.length
        report.detailVerifiable = backend.playlistDetailVerifiable
        report.breadcrumbLen = backend.sessionBreadcrumbStack.length
        // Attempt rename onto existing "Protected Target" -> MUST fail & keep form open
        panel.openRenamePlaylistForm({json.dumps(unicode_pl)}, {json.dumps(unicode_pl)})
        panel.renameDraft = "Protected Target"
        root.lastMutation = null
        panel.submitRenamePlaylist()
        root.step = 5
        return
      }}
      if (root.step === 5 && root.lastMutation && root.lastMutation.action === "playlist_rename") {{
        report.conflictRejected = !root.lastMutation.ok
        report.conflictMsg = root.lastMutation.error
        report.renameStillOpenOnConflict = panel.renamePlaylistOpen
        // Now rename to unique name -> succeeds and updates active breadcrumb
        panel.renameDraft = "Renamed Café"
        root.lastMutation = null
        panel.submitRenamePlaylist()
        root.step = 6
        return
      }}
      if (root.step === 6 && root.lastMutation && root.lastMutation.action === "playlist_rename" && root.lastMutation.ok) {{
        report.renameOk = true
        report.renameBarClosedOnOk = !panel.renamePlaylistOpen
        root.step = 7
        return
      }}
      if (root.step === 7 && backend.playlistDetailCurrent && backend.activePlaylistName === "Renamed Café") {{
        report.breadcrumbUpdatedToRenamed = backend.activePlaylistName
        // Inline delete confirmation: cancel first -> must NOT delete
        panel.openDeletePlaylistConfirm("Renamed Café", "Renamed Café")
        report.deleteConfirmVisible = panel.deletePlaylistConfirmOpen
        panel.closeInlineForms()
        report.afterCancelStillInDetail = backend.activePlaylistName === "Renamed Café"
        // Now confirm delete -> executes rm and returns to Playlists root
        panel.openDeletePlaylistConfirm("Renamed Café", "Renamed Café")
        root.lastMutation = null
        panel.confirmDeletePlaylist()
        root.step = 8
        return
      }}
      if (root.step === 8 && root.lastMutation && root.lastMutation.action === "playlist_delete" && root.lastMutation.ok) {{
        report.deleteOk = true
        root.step = 9
        return
      }}
      if (root.step === 9 && backend.activePlaylistName === "" && backend.playlistListCurrent && backend.playlistItems.length === 2) {{
        report.returnedToRootAfterDelete = true
        report.finalNames = backend.playlistItems.map(function(x) {{ return x.name }})
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 15000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, timeoutStep: root.step, report: root.report, mut: root.lastMutation, err: backend.queueNotice }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, stdout, stderr = _run_qs(qml, timeout=22.0)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res.get("ok"), f"M6 CRUD test failed: {res}")
            rep = res["report"]
            self.assertTrue(rep["playlistsViewVisible"])
            self.assertIn(unicode_pl, rep["initialNames"])
            self.assertTrue(rep["invalidSlashBlocked"])
            self.assertTrue(rep["invalidDotDotBlocked"])
            self.assertTrue(rep["validNameAccepted"])
            self.assertTrue(rep["createOk"])
            self.assertTrue(rep["newBarClosedOnOk"])
            self.assertIn("Road Trip", rep["afterCreateNames"])
            self.assertEqual(rep["detailTrackCount"], 2)
            self.assertTrue(rep["detailVerifiable"])
            self.assertEqual(rep["breadcrumbLen"], 1)
            self.assertTrue(rep["conflictRejected"])
            self.assertIn("already exists", rep["conflictMsg"].lower())
            self.assertTrue(rep["renameStillOpenOnConflict"])
            self.assertTrue(rep["renameOk"])
            self.assertTrue(rep["renameBarClosedOnOk"])
            self.assertEqual(rep["breadcrumbUpdatedToRenamed"], "Renamed Café")
            self.assertTrue(rep["deleteConfirmVisible"])
            self.assertTrue(rep["afterCancelStillInDetail"])
            self.assertTrue(rep["deleteOk"])
            self.assertTrue(rep["returnedToRootAfterDelete"])
            self.assertEqual(rep["finalNames"], ["Protected Target", "Road Trip"])
            # Protected Target MUST remain untouched!
            self.assertEqual(
                srv.stored_playlists["Protected Target"],
                ["Jazz/Miles Davis/Kind of Blue/02 - Freddie Freeloader.flac"],
            )

    def test_drag_keyboard_reorder_remove_stale_guard_and_unverifiable_limit(self) -> None:
        with MockMpdServer(kind="tcp", version="0.25.0") as srv:
            entries = [f"dir/song_{i:02d}.flac" for i in range(12)]
            entries[1] = "dir/dup.flac"
            entries[3] = "dir/dup.flac"
            srv.stored_playlists["Editable"] = list(entries)
            srv.stored_playlists["TooLarge"] = [f"dir/big_{i:02d}.flac" for i in range(25)]

            # Inject an off-page external mutation right before the pre-flight listplaylist inside playlist_move_entry
            stale_hook = {"armed": False, "seen_reads": 0}
            def _hook(cmd: str, args: list[str], s: MockMpdServer):
                if stale_hook["armed"] and cmd == "listplaylist" and args and args[0] == "Editable":
                    stale_hook["seen_reads"] += 1
                    # 1st read is op_playlist_tracks; 2nd read is pre-flight inside op_playlist_move_entry!
                    if stale_hook["seen_reads"] == 2:
                        s.stored_playlists["Editable"][11] = "dir/external_offpage_edit.flac"
                return None

            srv.custom_handler = _hook

            qml = f"""
import QtQuick
import Quickshell
import "music" as Music

FloatingWindow {{
  id: root
  visible: true
  width: 520
  height: 660

  property int step: 0
  property var report: ({{}})
  property var lastMutation: null

  function findByName(item, target) {{
    if (!item) return null
    if (item.objectName === target) return item
    let kids = item.children || []
    for (let i = 0; i < kids.length; i++) {{
      let hit = findByName(kids[i], target)
      if (hit) return hit
    }}
    return null
  }}

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    endpointOverride: {json.dumps(srv.endpoint_id)}
    playlistPageSize: 6
    maxPlaylistVerifyEntries: 20
    teardownGraceMs: 200
    onPlaylistMutationCompleted: function(ok, actionName, playlistName, errorText) {{
      root.lastMutation = {{ ok: ok, action: actionName, name: playlistName, error: errorText }}
    }}
  }}

  Music.Panel {{
    id: panel
    width: 448
    height: 600
    backend: backend
    viewActive: backend.surfacePinned && backend.activeView === "music"
    maxPanelHeight: 620
    playersOverride: []
  }}

  Timer {{
    interval: 40
    repeat: true
    running: true
    onTriggered: {{
      let plView = findByName(panel, "musicPlaylistsView")
      if (root.step === 0 && backend.sessionReady && !backend.queueLoading) {{
        backend.openPlaylist("Editable", "Editable")
        root.step = 1
        return
      }}
      if (root.step === 1 && backend.playlistDetailCurrent && backend.playlistTracks.length === 6) {{
        report.initialOrder = backend.playlistTracks.map(function(x) {{ return x.uri }})
        // 1. Pointer drag-and-drop reorder: move index 2 -> 0
        root.lastMutation = null
        report.dragStarted = plView.commitDragReorder(2, 0)
        root.step = 2
        return
      }}
      if (root.step === 2 && root.lastMutation && root.lastMutation.action === "playlist_move_entry" && root.lastMutation.ok) {{
        root.step = 3
        return
      }}
      if (root.step === 3 && backend.playlistDetailCurrent && backend.playlistTracks[0].uri === "dir/song_02.flac") {{
        report.afterDragOrder = backend.playlistTracks.map(function(x) {{ return x.uri }})
        // 2. Keyboard reorder: select index 0, Shift+Down -> moves 0 -> 1
        plView.selectedIndex = 0
        root.lastMutation = null
        let evDown = {{ key: Qt.Key_Down, modifiers: Qt.ShiftModifier, accepted: false }}
        plView.handleKeyEvent(evDown)
        report.kbdMoveAccepted = evDown.accepted
        root.step = 4
        return
      }}
      if (root.step === 4 && root.lastMutation && root.lastMutation.action === "playlist_move_entry" && root.lastMutation.ok) {{
        root.step = 5
        return
      }}
      if (root.step === 5 && backend.playlistDetailCurrent && backend.playlistTracks[1].uri === "dir/song_02.flac") {{
        report.afterKbdOrder = backend.playlistTracks.map(function(x) {{ return x.uri }})
        // 3. Keyboard Delete removes entry at index 1
        plView.selectedIndex = 1
        root.lastMutation = null
        let evDel = {{ key: Qt.Key_Delete, modifiers: Qt.NoModifier, accepted: false }}
        plView.handleKeyEvent(evDel)
        report.kbdDelAccepted = evDel.accepted
        root.step = 6
        return
      }}
      if (root.step === 6 && root.lastMutation && root.lastMutation.action === "playlist_remove_entry" && root.lastMutation.ok) {{
        root.step = 7
        return
      }}
      if (root.step === 7 && backend.playlistDetailCurrent && backend.playlistDetailTotalLength === 11) {{
        report.afterDelTotal = backend.playlistDetailTotalLength
        // 4. Oversized playlist exceeding maxPlaylistVerifyEntries (25 > 20) -> unverifiable & edits disabled
        backend.openPlaylist("TooLarge", "TooLarge")
        root.step = 8
        return
      }}
      if (root.step === 8 && backend.playlistDetailCurrent && backend.playlistDetailName === "TooLarge") {{
        report.tooLargeVerifiable = backend.playlistDetailVerifiable
        report.tooLargeCanReorder = plView.canReorderEntries
        report.tooLargeCanRemove = plView.canRemoveEntries
        report.tooLargeReason = backend.playlistDetailEditDisabledReason
        // Backspace navigates back to Playlists root
        let evBack = {{ key: Qt.Key_Backspace, modifiers: Qt.NoModifier, accepted: false }}
        plView.handleKeyEvent(evBack)
        report.backspaceAccepted = evBack.accepted
        root.step = 9
        return
      }}
      if (root.step === 9 && backend.activePlaylistName === "" && backend.playlistListCurrent) {{
        report.backToRootOk = true
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 15000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, timeoutStep: root.step, report: root.report, mut: root.lastMutation, err: backend.queueNotice }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, stdout, stderr = _run_qs(qml, timeout=22.0)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res.get("ok"), f"M6 reorder/unverifiable test failed: {res}")
            rep = res["report"]
            self.assertTrue(rep["dragStarted"])
            self.assertEqual(rep["afterDragOrder"][0], "dir/song_02.flac")
            self.assertTrue(rep["kbdMoveAccepted"])
            self.assertEqual(rep["afterKbdOrder"][1], "dir/song_02.flac")
            self.assertTrue(rep["kbdDelAccepted"])
            self.assertEqual(rep["afterDelTotal"], 11)
            self.assertFalse(rep["tooLargeVerifiable"])
            self.assertFalse(rep["tooLargeCanReorder"])
            self.assertFalse(rep["tooLargeCanRemove"])
            self.assertTrue(bool(rep["tooLargeReason"]))
            self.assertTrue(rep["backspaceAccepted"])
            self.assertTrue(rep["backToRootOk"])

            # Now test stale off-page edit rejection end-to-end through Backend.qml
            stale_hook["armed"] = True
            stale_hook["seen_reads"] = 0
            qml_stale = f"""
import QtQuick
import Quickshell
import "music" as Music

FloatingWindow {{
  id: root
  visible: true
  width: 520
  height: 660

  property int step: 0
  property var report: ({{}})
  property var lastMutation: null

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    endpointOverride: {json.dumps(srv.endpoint_id)}
    playlistPageSize: 6
    teardownGraceMs: 200
    onPlaylistMutationCompleted: function(ok, actionName, playlistName, errorText) {{
      root.lastMutation = {{ ok: ok, action: actionName, name: playlistName, error: errorText }}
    }}
  }}

  Timer {{
    interval: 40
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady && !backend.queueLoading) {{
        backend.openPlaylist("Editable", "Editable")
        root.step = 1
        return
      }}
      if (root.step === 1 && backend.playlistDetailCurrent && backend.playlistTracks.length === 6) {{
        report.fpBefore = backend.playlistDetailFingerprint
        root.lastMutation = null
        // Pre-flight listplaylist triggers our server hook mutating off-page index 11 -> MUST reject stale!
        backend.movePlaylistEntry("Editable", 0, 1, backend.playlistDetailFingerprint, backend.playlistDetailContext)
        root.step = 2
        return
      }}
      if (root.step === 2 && root.lastMutation && root.lastMutation.action === "playlist_move_entry") {{
        report.staleRejected = !root.lastMutation.ok
        report.staleError = root.lastMutation.error
        root.step = 3
        return
      }}
      if (root.step === 3 && backend.playlistDetailCurrent && backend.playlistDetailFingerprint !== report.fpBefore) {{
        report.refreshedNewFp = true
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 12000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, timeoutStep: root.step, report: root.report, mut: root.lastMutation }}))
      Qt.quit()
    }}
  }}
}}
"""
            # Ensure Editable has 12 entries so index 11 exists
            srv.stored_playlists["Editable"].append("dir/extra_11.flac")
            res2, stdout2, stderr2 = _run_qs(qml_stale, timeout=18.0)
            _assert_clean_qml_logs(self, stdout2, stderr2)
            self.assertTrue(res2.get("ok"), f"M6 stale test failed: {res2}")
            self.assertTrue(res2["report"]["staleRejected"])
            self.assertIn("changed externally", res2["report"]["staleError"].lower())
            self.assertTrue(res2["report"]["refreshedNewFp"])

    def test_add_to_playlist_from_library_and_search_picker_lifecycle_and_context_invalidation(self) -> None:
        with MockMpdServer(kind="tcp", version="0.25.0") as srv:
            srv.populate_synthetic_library(550)
            srv.stored_playlists = {"Favorites": ["Rock/Guns N' Roses/Use Your Illusion/01 - Right Next Door.flac"]}

            qml = f"""
import QtQuick
import Quickshell
import "music" as Music

FloatingWindow {{
  id: root
  visible: true
  width: 520
  height: 660

  property int step: 0
  property var report: ({{}})
  property var lastMutation: null
  property var capturedStaleOrigin: null

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    endpointOverride: {json.dumps(srv.endpoint_id)}
    teardownGraceMs: 200
    onPlaylistMutationCompleted: function(ok, actionName, playlistName, errorText) {{
      root.lastMutation = {{ ok: ok, action: actionName, name: playlistName, error: errorText }}
    }}
  }}

  Music.Panel {{
    id: panel
    width: 448
    height: 600
    backend: backend
    viewActive: backend.surfacePinned && backend.activeView === "music"
    maxPanelHeight: 620
    searchDebounceMs: 30
    playersOverride: []
  }}

  Timer {{
    interval: 40
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady && !backend.queueLoading) {{
        backend.setSessionTab("albums")
        root.step = 1
        return
      }}
      if (root.step === 1 && backend.libraryResultsCurrent && backend.libraryItems.length > 0) {{
        // Find Guns N' Roses album and open inline Add to Playlist picker
        let targetAlb = null
        for (let i = 0; i < backend.libraryItems.length; i++) {{
          if (backend.libraryItems[i].value === 'Use Your Illusion "I"') {{
            targetAlb = backend.libraryItems[i]
            break
          }}
        }}
        let origin = {{
          kind: "library",
          endpointId: backend.endpointId,
          generation: backend.connectionGeneration,
          contextKey: backend.libraryResultContextKey
        }}
        root.capturedStaleOrigin = origin
        panel.openAddToPlaylistPicker(
          null,
          {{ kind: "album", album: targetAlb.value, albumArtist: targetAlb.artist, artistMode: targetAlb.artistMode }},
          targetAlb.displayName,
          origin
        )
        root.step = 2
        return
      }}
      if (root.step === 2 && panel.addToPlaylistOpen && backend.playlistListCurrent && backend.playlistItems.length === 1) {{
        report.pickerLoadedExisting = backend.playlistItems[0].name
        root.lastMutation = null
        panel.submitAddToPlaylist("Favorites", false)
        root.step = 3
        return
      }}
      if (root.step === 3 && root.lastMutation && root.lastMutation.action === "playlist_add") {{
        report.libContainerAddOk = root.lastMutation.ok
        report.pickerClosedAfterAdd = !panel.addToPlaylistOpen
        report.playlistArrayReleasedAfterPicker = backend.playlistItems.length === 0
        // Now search and add a track to a brand-new playlist inline
        backend.setSessionSearchQuery("So What")
        root.step = 4
        return
      }}
      if (root.step === 4 && backend.searchResultsCurrent && backend.searchTracks.length > 0) {{
        // Attempt stale library origin -> MUST be rejected immediately!
        report.staleOriginRejected = !backend.addTracksToPlaylist("Favorites", ["x.flac"], false, root.capturedStaleOrigin)
        let tr = backend.searchTracks[0]
        let sOrigin = {{
          kind: "search",
          endpointId: backend.endpointId,
          generation: backend.connectionGeneration,
          contextKey: backend.searchResultContextKey
        }}
        panel.openAddToPlaylistPicker([tr.uri], null, tr.title, sOrigin)
        report.searchPickerOpen = panel.addToPlaylistOpen
        root.lastMutation = null
        panel.submitAddToPlaylist("Jazz Picks", true)
        root.step = 5
        return
      }}
      if (root.step === 5 && root.lastMutation && root.lastMutation.action === "playlist_add") {{
        report.searchCreateAddOk = root.lastMutation.ok
        // Test oversized container (>500 tracks) rejected without silent truncation
        backend.setSessionSearchQuery("")
        backend.setSessionTab("artists")
        root.step = 6
        return
      }}
      if (root.step === 6 && backend.libraryResultsCurrent && backend.libraryItems.length > 0) {{
        // Verify changing tab while picker open closes picker & releases playlistItems
        let origin2 = {{
          kind: "library",
          endpointId: backend.endpointId,
          generation: backend.connectionGeneration,
          contextKey: backend.libraryResultContextKey
        }}
        panel.openAddToPlaylistPicker(
          null,
          {{ kind: "artist", artist: "Massive Artist", artistMode: "albumartist" }},
          "Massive Artist",
          origin2
        )
        root.lastMutation = null
        panel.submitAddToPlaylist("Favorites", false)
        root.step = 7
        return
      }}
      if (root.step === 7 && root.lastMutation && root.lastMutation.action === "playlist_add") {{
        report.oversizedRejected = !root.lastMutation.ok
        report.oversizedError = root.lastMutation.error
        backend.setSessionTab("queue")
        report.pickerClosedOnTabSwitch = !panel.addToPlaylistOpen
        report.playlistListReleasedOnTabSwitch = backend.playlistItems.length === 0
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 15000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, timeoutStep: root.step, report: root.report, mut: root.lastMutation }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, stdout, stderr = _run_qs(qml, timeout=22.0)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res.get("ok"), f"M6 Add to Playlist test failed: {res}")
            rep = res["report"]
            self.assertEqual(rep["pickerLoadedExisting"], "Favorites")
            self.assertTrue(rep["libContainerAddOk"])
            self.assertTrue(rep["pickerClosedAfterAdd"])
            self.assertTrue(rep["playlistArrayReleasedAfterPicker"])
            self.assertTrue(rep["staleOriginRejected"])
            self.assertTrue(rep["searchPickerOpen"])
            self.assertTrue(rep["searchCreateAddOk"])
            self.assertTrue(rep["oversizedRejected"])
            self.assertIn("500", rep["oversizedError"])
            self.assertTrue(rep["pickerClosedOnTabSwitch"])
            self.assertTrue(rep["playlistListReleasedOnTabSwitch"])
            # Verify Favorites has initial 1 + 2 GNR album tracks (unchanged by rejected 520-track Massive Artist!)
            self.assertEqual(len(srv.stored_playlists["Favorites"]), 3)
            self.assertEqual(srv.stored_playlists["Jazz Picks"], ["Jazz/Miles Davis/Kind of Blue/01 - So What.flac"])

    def test_play_playlist_duplicates_handoff_external_sync_and_session_lifecycle(self) -> None:
        with MockMpdServer(kind="tcp", version="0.25.0") as srv:
            srv.queue = [(10, "A.flac"), (11, "B.flac")]
            srv.status_map.update({"state": "play", "song": "0", "songid": "10", "playlist": "5", "playlistlength": "2"})
            srv.stored_playlists = {
                "DupMix": ["X1.flac", "X2.flac", "X1.flac"],
                "Paged": [f"dir/p_{i:02d}.flac" for i in range(45)],
                "WatchMe": ["W1.flac", "W2.flac"],
            }

            qml = f"""
import QtQuick
import Quickshell
import "music" as Music

FloatingWindow {{
  id: root
  visible: true
  width: 520
  height: 660

  property int step: 0
  property var report: ({{}})
  property bool otherPaused: false
  property bool bridgePaused: false

  QtObject {{
    id: audaciousPlayer
    property string dbusName: "org.mpris.MediaPlayer2.audacious"
    property string uniqueId: "audacious"
    property string identity: "Audacious"
    property bool isPlaying: !root.otherPaused
    property bool canControl: true
    property bool canPause: true
    function pause() {{ root.otherPaused = true }}
  }}

  QtObject {{
    id: ambiguousMpdBridge
    property string dbusName: "org.mpris.MediaPlayer2.mpd"
    property string uniqueId: "mpd-bridge"
    property string identity: "MPD"
    property bool isPlaying: true
    property bool canControl: true
    property bool canPause: true
    function pause() {{ root.bridgePaused = true }}
  }}

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    endpointOverride: {json.dumps(srv.endpoint_id)}
    playlistPageSize: 20
    rememberPosition: true
    teardownGraceMs: 250
  }}

  Music.Panel {{
    id: panel
    width: 448
    height: 600
    backend: backend
    viewActive: backend.surfacePinned && backend.activeView === "music"
    maxPanelHeight: 620
    playersOverride: [audaciousPlayer, ambiguousMpdBridge]
  }}

  Timer {{
    interval: 40
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady && !backend.queueLoading) {{
        backend.setSessionTab("playlists")
        root.step = 1
        return
      }}
      if (root.step === 1 && backend.playlistListCurrent && backend.playlistItems.length === 3) {{
        // 1. Play Now DupMix via handoff -> pauses Audacious, never pauses ambiguous MPD bridge!
        let origin = {{
          kind: "playlist_list",
          endpointId: backend.endpointId,
          generation: backend.connectionGeneration,
          contextKey: backend.playlistListContextKey
        }}
        panel.playContainerNowWithHandoff({{ kind: "playlist", playlistName: "DupMix" }}, undefined, origin)
        root.step = 2
        return
      }}
      if (root.step === 2 && !backend.actionBusy && root.otherPaused) {{
        report.otherPaused = root.otherPaused
        report.bridgeUntouched = !root.bridgePaused
        // 2. Open Paged playlist -> go to page 2 (start=20) -> remember scroll=80 -> close panel
        backend.openPlaylist("Paged", "Paged")
        root.step = 3
        return
      }}
      if (root.step === 3 && backend.playlistDetailCurrent && backend.playlistDetailStart === 0 && backend.playlistDetailHasMore) {{
        backend.fetchPlaylistNextPage()
        root.step = 4
        return
      }}
      if (root.step === 4 && backend.playlistDetailCurrent && backend.playlistDetailStart === 20) {{
        backend.setSessionScrollOffset("playlists", 80)
        // Close Music panel -> arrays release immediately, session retained
        backend.surfacePinned = false
        report.closedPlaylistItemsLen = backend.playlistItems.length
        report.closedPlaylistTracksLen = backend.playlistTracks.length
        report.retainedTab = backend.sessionActiveTab
        report.retainedPageStart = backend.sessionPageStartFor("playlists")
        report.retainedScroll = backend.sessionScrollOffsets.playlists
        root.step = 5
        return
      }}
      if (root.step === 5 && !backend.watching) {{
        report.watcherStopped = !backend.watching
        // Re-open Music panel -> restores Paged playlist at page 2 (start=20)!
        backend.surfacePinned = true
        root.step = 6
        return
      }}
      if (root.step === 6 && backend.playlistDetailCurrent && backend.activePlaylistName === "Paged" && backend.playlistDetailStart === 20) {{
        report.restoredPageStart = backend.playlistDetailStart
        report.restoredFirstUri = backend.playlistTracks[0].uri
        // Open WatchMe for external stored_playlist sync check
        backend.openPlaylist("WatchMe", "WatchMe")
        root.step = 7
        return
      }}
      if (root.step === 7 && backend.playlistDetailCurrent && backend.activePlaylistName === "WatchMe" && backend.playlistTracks.length === 2) {{
        console.log("M6_READY_FOR_EXT_SYNC")
        root.step = 8
        return
      }}
      if (root.step === 8 && backend.playlistDetailCurrent && backend.activePlaylistName === "WatchMe" && backend.playlistTracks.length === 3) {{
        report.extSyncAddedThird = backend.playlistTracks[2].uri
        console.log("M6_READY_FOR_EXT_DELETE")
        root.step = 9
        return
      }}
      if (root.step === 9 && backend.activePlaylistName === "" && backend.playlistListCurrent && backend.playlistItems.length === 2) {{
        report.extDeleteReturnedToRoot = true
        // Close with rememberPosition = false -> resets navigation
        backend.rememberPosition = false
        backend.surfacePinned = false
        report.forgetTab = backend.sessionActiveTab
        report.forgetBreadcrumbs = backend.sessionBreadcrumbStack.length
        console.log("M6_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 18000
    running: true
    onTriggered: {{
      console.log("M6_RESULT:" + JSON.stringify({{ ok: false, timeoutStep: root.step, report: root.report, tab: backend.sessionActiveTab, activePl: backend.activePlaylistName, tracksLen: backend.playlistTracks.length }}))
      Qt.quit()
    }}
  }}
}}
"""
            with tempfile.TemporaryDirectory(prefix="corner-m6-sync-") as td:
                root_dir = Path(td)
                qs_dir = root_dir / "qs"
                runtime_dir = root_dir / "runtime"
                home_dir = root_dir / "home"
                runtime_dir.mkdir(parents=True)
                runtime_dir.chmod(0o700)
                home_dir.mkdir(parents=True)
                _stage_music_panel_qml(qs_dir)
                qml_path = qs_dir / "shell.qml"
                qml_path.write_text(qml, encoding="utf-8")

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

                def _on_line(line: str) -> None:
                    if "M6_READY_FOR_EXT_SYNC" in line:
                        srv.stored_playlists["WatchMe"].append("W3_ext.flac")
                        srv.push_idle_event(["stored_playlist"])
                    elif "M6_READY_FOR_EXT_DELETE" in line:
                        del srv.stored_playlists["WatchMe"]
                        srv.push_idle_event(["stored_playlist"])

                result, stdout_text, stderr = _run_interactive_process(
                    [QUICKSHELL_BIN, "-p", str(qml_path), "--no-duplicate"],
                    env=env,
                    timeout=25.0,
                    marker="M6_RESULT:",
                    on_stdout_line=_on_line,
                )

            _assert_clean_qml_logs(self, stdout_text, stderr)
            self.assertTrue(result.get("ok"), f"M6 sync/lifecycle test failed: {result}")
            rep = result["report"]
            self.assertTrue(rep["otherPaused"])
            self.assertTrue(rep["bridgeUntouched"])
            self.assertEqual([u for _sid, u in srv.queue], ["A.flac", "X1.flac", "X2.flac", "X1.flac", "B.flac"])
            self.assertEqual(rep["closedPlaylistItemsLen"], 0)
            self.assertEqual(rep["closedPlaylistTracksLen"], 0)
            self.assertEqual(rep["retainedTab"], "playlists")
            self.assertEqual(rep["retainedPageStart"], 20)
            self.assertEqual(rep["retainedScroll"], 80)
            self.assertTrue(rep["watcherStopped"])
            self.assertEqual(rep["restoredPageStart"], 20)
            self.assertEqual(rep["restoredFirstUri"], "dir/p_20.flac")
            self.assertEqual(rep["extSyncAddedThird"], "W3_ext.flac")
            self.assertTrue(rep["extDeleteReturnedToRoot"])
            self.assertEqual(rep["forgetTab"], "queue")
            self.assertEqual(rep["forgetBreadcrumbs"], 0)

    @unittest.skipIf(MPD_BIN is None, "mpd not installed")
    def test_staged_production_bar_playlists_with_real_disposable_mpd(self) -> None:
        """Load full production Panel + PlaylistsView + Backend against a real disposable MPD 0.25.0."""
        with tempfile.TemporaryDirectory(prefix="corner-m6-real-qs-") as td:
            port = _find_free_loopback_port()
            mpd_srv = DisposableMpd(td, port)
            mpd_srv.prepare()
            mpd_srv.start()
            try:
                _write_silent_wav(os.path.join(mpd_srv.music_dir, "AlbumB", "01-gamma.wav"))
                ep_id = f"unix:{mpd_srv.unix_socket}"
                with mpd.connect_discovered(endpoint_id=ep_id) as conn:
                    conn.execute("update", ())
                    deadline = time.monotonic() + 5.0
                    while time.monotonic() < deadline:
                        st = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status", ())))
                        if st["updatingDb"] == 0:
                            chk = mpd.parse_list_values(conn.execute("find", ("(file != '')",)), "file")
                            if len(chk) >= 3:
                                break
                        time.sleep(0.05)

                qml = f"""
import QtQuick
import Quickshell
import "music" as Music

FloatingWindow {{
  id: root
  visible: true
  width: 520
  height: 660

  property int step: 0
  property var report: ({{}})
  property var lastMutation: null

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    endpointOverride: {json.dumps(ep_id)}
    teardownGraceMs: 200
    onPlaylistMutationCompleted: function(ok, actionName, playlistName, errorText) {{
      root.lastMutation = {{ ok: ok, action: actionName, name: playlistName, error: errorText }}
    }}
  }}

  Music.Panel {{
    id: panel
    width: 448
    height: 600
    backend: backend
    viewActive: backend.surfacePinned && backend.activeView === "music"
    maxPanelHeight: 620
    playersOverride: []
  }}

  Timer {{
    interval: 50
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady && !backend.queueLoading) {{
        backend.setSessionTab("playlists")
        root.step = 1
        return
      }}
      if (root.step === 1 && backend.playlistListCurrent) {{
        report.initialCount = backend.playlistItems.length
        root.lastMutation = null
        backend.createPlaylist("Real M6 Mix")
        root.step = 2
        return
      }}
      if (root.step === 2 && root.lastMutation && root.lastMutation.action === "playlist_create" && root.lastMutation.ok) {{
        root.lastMutation = null
        backend.addTracksToPlaylist("Real M6 Mix", ["AlbumA/01-alpha.wav", "AlbumA/02-beta.wav", "AlbumA/01-alpha.wav"], false)
        root.step = 3
        return
      }}
      if (root.step === 3 && root.lastMutation && root.lastMutation.action === "playlist_add" && root.lastMutation.ok) {{
        backend.openPlaylist("Real M6 Mix", "Real M6 Mix")
        root.step = 4
        return
      }}
      if (root.step === 4 && backend.playlistDetailCurrent && backend.playlistTracks.length === 3) {{
        report.realTracks = backend.playlistTracks.map(function(x) {{ return x.uri }})
        report.realVerifiable = backend.playlistDetailVerifiable
        root.lastMutation = null
        backend.movePlaylistEntry("Real M6 Mix", 1, 0, backend.playlistDetailFingerprint, backend.playlistDetailContext)
        root.step = 5
        return
      }}
      if (root.step === 5 && root.lastMutation && root.lastMutation.action === "playlist_move_entry" && root.lastMutation.ok) {{
        root.step = 6
        return
      }}
      if (root.step === 6 && backend.playlistDetailCurrent && backend.playlistTracks[0].uri === "AlbumA/02-beta.wav") {{
        report.realAfterMove = backend.playlistTracks.map(function(x) {{ return x.uri }})
        backend.surfacePinned = false
        root.step = 7
        return
      }}
      if (root.step === 7 && !backend.watching) {{
        report.realTeardownClean = !backend.watching && backend.playlistTracks.length === 0
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 18000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, timeoutStep: root.step, report: root.report, mut: root.lastMutation, err: backend.queueNotice }}))
      Qt.quit()
    }}
  }}
}}
"""
                res, stdout, stderr = _run_qs(qml, timeout=25.0, stage_full_bar=True)
                _assert_clean_qml_logs(self, stdout, stderr)
                self.assertTrue(res.get("ok"), f"Real MPD Quickshell M6 test failed: {res}")
                rep = res["report"]
                self.assertEqual(rep["initialCount"], 0)
                self.assertEqual(rep["realTracks"], ["AlbumA/01-alpha.wav", "AlbumA/02-beta.wav", "AlbumA/01-alpha.wav"])
                self.assertTrue(rep["realVerifiable"])
                self.assertEqual(rep["realAfterMove"], ["AlbumA/02-beta.wav", "AlbumA/01-alpha.wav", "AlbumA/01-alpha.wav"])
                self.assertTrue(rep["realTeardownClean"])
            finally:
                mpd_srv.stop()

    def test_delayed_query_and_superseded_handoff_rejected(self) -> None:
        """Delayed playlist query responses and superseded handoff callbacks MUST NOT target stale contexts."""
        delay_state = {"slow_pl": "SlowPL"}
        def _delay_hook(cmd: str, args: list[str], _s: MockMpdServer):
            if cmd == "listplaylistinfo" and args and args[0] == delay_state["slow_pl"]:
                time.sleep(0.35)
            return None

        with MockMpdServer(kind="tcp", version="0.25.0", custom_handler=_delay_hook) as srv:
            srv.stored_playlists = {
                "SlowPL": ["slow_track.flac"],
                "FastPL": ["fast_track.flac"],
            }
            srv.queue = [(10, "A.flac")]
            srv.status_map.update({"state": "play", "song": "0", "songid": "10", "playlist": "1", "playlistlength": "1"})

            qml = f"""
import QtQuick
import Quickshell
import "music" as Music

FloatingWindow {{
  id: root
  visible: true
  width: 520
  height: 660

  property int step: 0
  property var report: ({{}})
  property bool slowPlayerPlaying: true
  property bool slowPauseCalled: false

  QtObject {{
    id: slowOtherPlayer
    property string dbusName: "org.mpris.MediaPlayer2.vlc"
    property string uniqueId: "vlc"
    property string identity: "VLC"
    property bool isPlaying: root.slowPlayerPlaying
    property bool canControl: true
    property bool canPause: true
    function pause() {{ root.slowPauseCalled = true }}
  }}

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    endpointOverride: {json.dumps(srv.endpoint_id)}
    teardownGraceMs: 200
  }}

  Music.Panel {{
    id: panel
    width: 448
    height: 600
    backend: backend
    viewActive: backend.surfacePinned && backend.activeView === "music"
    maxPanelHeight: 620
    playersOverride: [slowOtherPlayer]
  }}

  Timer {{
    interval: 40
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady && !backend.queueLoading) {{
        // 1. Open SlowPL (delayed 350ms), then immediately switch to FastPL -> SlowPL response MUST be dropped!
        backend.openPlaylist("SlowPL", "SlowPL")
        backend.openPlaylist("FastPL", "FastPL")
        root.step = 1
        return
      }}
      if (root.step === 1 && backend.playlistDetailCurrent && backend.playlistDetailName === "FastPL") {{
        report.fastLoadedFirst = backend.playlistTracks[0].uri
        // 2. Start handoff play on FastPL while VLC stays playing, then switch away to Queue BEFORE VLC pauses!
        let origin = {{
          kind: "playlist_breadcrumb",
          endpointId: backend.endpointId,
          generation: backend.connectionGeneration,
          contextKey: backend.currentPlaylistDetailContextKey
        }}
        panel.playContainerNowWithHandoff({{ kind: "playlist", playlistName: "FastPL" }}, undefined, origin)
        backend.setSessionTab("queue")
        root.step = 2
        return
      }}
      if (root.step === 2) {{
        // Now VLC finally pauses after tab has already changed -> handoff callback MUST NOT enqueue FastPL!
        root.slowPlayerPlaying = false
        root.step = 3
        return
      }}
      if (root.step === 3 && !panel.activeHandoff && !backend.actionBusy) {{
        // Wait briefly to confirm delayed SlowPL never overwrote anything and FastPL was never enqueued
        root.step = 4
        waitCheck.start()
      }}
    }}
  }}

  Timer {{
    id: waitCheck
    interval: 450
    repeat: false
    onTriggered: {{
      report.finalTab = backend.sessionActiveTab
      report.playlistDetailStillEmpty = backend.playlistTracks.length === 0
      report.slowPauseCalled = root.slowPauseCalled
      console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: root.report }}))
      Qt.quit()
    }}
  }}

  Timer {{
    interval: 15000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, timeoutStep: root.step, report: root.report }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, stdout, stderr = _run_qs(qml, timeout=22.0)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res.get("ok"), f"Delayed/handoff test failed: {res}")
            rep = res["report"]
            self.assertEqual(rep["fastLoadedFirst"], "fast_track.flac")
            self.assertEqual(rep["finalTab"], "queue")
            self.assertTrue(rep["playlistDetailStillEmpty"])
            self.assertTrue(rep["slowPauseCalled"])
            # Queue MUST remain untouched (`["A.flac"]`) because handoff callback was superseded!
            self.assertEqual([u for _sid, u in srv.queue], ["A.flac"])

    def test_add_to_deleted_existing_playlist_rejected_in_quickshell(self) -> None:
        """Finding 2 end-to-end: Add to Existing Playlist rejects externally deleted destination & refreshes picker."""
        with MockMpdServer(kind="tcp", version="0.25.0") as srv:
            srv.populate_synthetic_library(20)
            srv.stored_playlists = {"Doomed": ["a.flac"], "Survivor": ["b.flac"]}

            # Delete "Doomed" externally right after the picker loads it
            deleted = {"done": False}
            def _delete_after_list(cmd: str, _args: list[str], s: MockMpdServer):
                if cmd == "listplaylists" and not deleted["done"]:
                    deleted["done"] = True
                    # Let this first listplaylists return both, then test deletes "Doomed" before add
                return None

            srv.custom_handler = _delete_after_list

            qml = f"""
import QtQuick
import Quickshell
import "music" as Music

FloatingWindow {{
  id: root
  visible: true
  width: 520
  height: 660

  property int step: 0
  property var report: ({{}})
  property var lastMutation: null

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    endpointOverride: {json.dumps(srv.endpoint_id)}
    teardownGraceMs: 200
    onPlaylistMutationCompleted: function(ok, actionName, playlistName, errorText) {{
      root.lastMutation = {{ ok: ok, action: actionName, name: playlistName, error: errorText }}
    }}
  }}

  Music.Panel {{
    id: panel
    width: 448
    height: 600
    backend: backend
    viewActive: backend.surfacePinned && backend.activeView === "music"
    maxPanelHeight: 620
    playersOverride: []
  }}

  Timer {{
    interval: 40
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady && !backend.queueLoading) {{
        backend.setSessionTab("albums")
        root.step = 1
        return
      }}
      if (root.step === 1 && backend.libraryResultsCurrent && backend.libraryItems.length > 0) {{
        let origin = {{
          kind: "library",
          endpointId: backend.endpointId,
          generation: backend.connectionGeneration,
          contextKey: backend.libraryResultContextKey
        }}
        panel.openAddToPlaylistPicker(["t1.flac"], null, "Track 1", origin)
        root.step = 2
        return
      }}
      if (root.step === 2 && panel.addToPlaylistOpen && backend.playlistListCurrent && backend.playlistItems.length === 2) {{
        console.log("M6_DELETE_DOOMED_NOW")
        root.step = 3
        return
      }}
      if (root.step === 4 && root.lastMutation && root.lastMutation.action === "playlist_add") {{
        report.deletedAddRejected = !root.lastMutation.ok
        report.deletedAddError = root.lastMutation.error
        root.step = 5
        return
      }}
      if (root.step === 5 && backend.playlistListCurrent && backend.playlistItems.length === 1) {{
        report.pickerRefreshedNames = backend.playlistItems.map(function(x) {{ return x.name }})
        console.log("M6_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    id: delayedSubmit
    interval: 120
    repeat: false
    onTriggered: {{
      root.lastMutation = null
      panel.submitAddToPlaylist("Doomed", false)
      root.step = 4
    }}
  }}

  Timer {{
    interval: 15000
    running: true
    onTriggered: {{
      console.log("M6_RESULT:" + JSON.stringify({{ ok: false, timeoutStep: root.step, report: root.report, mut: root.lastMutation }}))
      Qt.quit()
    }}
  }}
}}
"""
            # Trigger delayedSubmit right after step 3 sets up the delete
            qml = qml.replace('root.step = 3\n        return', 'root.step = 3\n        delayedSubmit.start()\n        return')
            with tempfile.TemporaryDirectory(prefix="corner-m6-del-") as td:
                root_dir = Path(td)
                qs_dir = root_dir / "qs"
                runtime_dir = root_dir / "runtime"
                home_dir = root_dir / "home"
                runtime_dir.mkdir(parents=True)
                runtime_dir.chmod(0o700)
                home_dir.mkdir(parents=True)
                _stage_music_panel_qml(qs_dir)
                qml_path = qs_dir / "shell.qml"
                qml_path.write_text(qml, encoding="utf-8")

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

                def _on_line(line: str) -> None:
                    if "M6_DELETE_DOOMED_NOW" in line:
                        srv.stored_playlists.pop("Doomed", None)

                result, stdout_text, stderr = _run_interactive_process(
                    [QUICKSHELL_BIN, "-p", str(qml_path), "--no-duplicate"],
                    env=env,
                    timeout=20.0,
                    marker="M6_RESULT:",
                    on_stdout_line=_on_line,
                )

            _assert_clean_qml_logs(self, stdout_text, stderr)
            self.assertTrue(result.get("ok"), f"Deleted-destination test failed: {result}")
            rep = result["report"]
            self.assertTrue(rep["deletedAddRejected"])
            self.assertIn("no longer exists", rep["deletedAddError"].lower())
            self.assertEqual(rep["pickerRefreshedNames"], ["Survivor"])
            self.assertNotIn("Doomed", srv.stored_playlists)

    def test_interactive_harness_drains_large_stderr_kills_descendants_and_diagnoses_timeouts(self) -> None:
        """Finding 3: Verify `_run_interactive_process` drains >256 KiB stderr concurrently,
        terminates descendants holding open output pipes, and reports actionable diagnostics on timeout."""
        # 1. Large stderr (>256 KiB, exceeding 64 KiB Linux pipe buffer) + background descendant holding stdout/stderr open
        with tempfile.TemporaryDirectory(prefix="corner-m6-harness-") as td:
            pid_file = Path(td) / "descendant.pid"
            script = (
                "import os, subprocess, sys\n"
                f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                f"open({str(pid_file)!r}, 'w').write(str(p.pid))\n"
                "sys.stderr.write(('E' * 4095 + '\\n') * 70)\n"
                "sys.stderr.flush()\n"
                "print('M6_RESULT:{\"ok\":true,\"bytes\":286720}', flush=True)\n"
            )
            res, _out, err = _run_interactive_process(
                [sys.executable, "-c", script],
                env=os.environ.copy(),
                timeout=8.0,
                marker="M6_RESULT:",
            )
            self.assertTrue(res.get("ok"))
            self.assertGreater(len(err), 65536)
            desc_pid = int(pid_file.read_text(encoding="utf-8").strip())
            # Descendant holding pipes open MUST have been terminated by process-group cleanup!
            # (In PID-namespace sandboxes, a terminated reparented child may briefly remain as
            # zombie state 'Z' with all FDs closed; treat both absent and 'Z' as terminated.)
            deadline = time.monotonic() + 2.0
            alive = True
            while time.monotonic() < deadline:
                try:
                    stat_text = Path(f"/proc/{desc_pid}/stat").read_text(encoding="utf-8")
                    # Process state char immediately follows the last ')' of comm
                    rp = stat_text.rfind(")")
                    state_ch = stat_text[rp + 2 : rp + 3] if rp >= 0 else ""
                    if state_ch == "Z":
                        alive = False
                        break
                    time.sleep(0.05)
                except FileNotFoundError:
                    alive = False
                    break
            self.assertFalse(alive, f"Descendant PID {desc_pid} survived harness teardown")

        # 2. Timeout produces actionable diagnostic message with stdout/stderr tails
        stall_script = (
            "import sys, time\n"
            "print('DIAG_STDOUT_MARKER', flush=True)\n"
            "print('DIAG_STDERR_MARKER', file=sys.stderr, flush=True)\n"
            "time.sleep(30)\n"
        )
        with self.assertRaises(AssertionError) as ctx:
            _run_interactive_process(
                [sys.executable, "-c", stall_script],
                env=os.environ.copy(),
                timeout=1.2,
                marker="M6_RESULT:",
            )
        msg = str(ctx.exception)
        self.assertIn("timed_out=True", msg)
        self.assertIn("DIAG_STDOUT_MARKER", msg)
        self.assertIn("DIAG_STDERR_MARKER", msg)

    def test_bottom_reserved_notification_area_and_action_tooltips(self) -> None:
        """M6 interactive-acceptance refinements:
        1. Operation notification area sits at the bottom of the Music panel with fixed reserved height
           so appearing/disappearing short or wrapped notices cause zero layout shift.
        2. Consistent hover tooltips reusing Corner's Ui.PanelToolTip (400 ms delay) are wired on all
           track and collection action buttons across Queue, Library (list & album grid), Search,
           and Playlists (root list & detail view), plus Now Playing transport controls.
        """
        with MockMpdServer(kind="tcp", version="0.25.0") as srv:
            srv.populate_synthetic_library(12)
            u1 = srv.library[0]["file"]
            u2 = srv.library[1]["file"]
            srv.queue = [(10, u1), (11, u2)]
            srv.stored_playlists = {"MyMix": [u1, u2]}
            srv.status_map.update({
                "state": "pause",
                "song": "0",
                "songid": "10",
                "playlist": "1",
                "playlistlength": "2",
                "elapsed": "12.000",
                "duration": "180.000",
            })

            qml = f"""
import QtQuick
import Quickshell
import "music" as Music

FloatingWindow {{
  id: root
  visible: true
  width: 520
  height: 660

  property int step: 0
  property var report: ({{}})

  function findByName(item, target) {{
    if (!item) return null
    if (item.objectName === target) return item
    let kids = item.children || []
    for (let i = 0; i < kids.length; i++) {{
      let hit = findByName(kids[i], target)
      if (hit) return hit
    }}
    return null
  }}

  function findAllByName(item, target, acc) {{
    if (!acc) acc = []
    if (!item) return acc
    if (item.objectName === target) acc.push(item)
    let kids = item.children || []
    for (let i = 0; i < kids.length; i++) {{
      findAllByName(kids[i], target, acc)
    }}
    return acc
  }}

  function tipInfo(btn) {{
    if (!btn) return null
    let lists = [btn.children || [], btn.resources || []]
    for (let l = 0; l < lists.length; l++) {{
      let arr = lists[l]
      for (let i = 0; i < arr.length; i++) {{
        let o = arr[i]
        if (o && o.objectName === "actionToolTip") {{
          return {{ text: String(o.text || ""), delay: Number(o.delay) }}
        }}
      }}
    }}
    return null
  }}

  function firstTip(scopeItem, objName) {{
    let hits = findAllByName(scopeItem, objName)
    for (let i = 0; i < hits.length; i++) {{
      let info = tipInfo(hits[i])
      if (info) return info
    }}
    return null
  }}

  function layoutSnapshot() {{
    let np = findByName(panel, "musicNowPlaying")
    let ca = findByName(panel, "musicContentArea")
    let fb = findByName(panel, "musicFooterBar")
    let slot = findByName(panel, "musicFeedbackSlot")
    let ban = findByName(panel, "musicFeedbackBanner")
    let badge = findByName(panel, "musicStatusBadge")
    let badgeText = findByName(panel, "musicStatusBadgeText")
    let badgeTip = findByName(panel, "musicStatusBadgeToolTip")
    return {{
      nowPlayingY: np ? np.mapToItem(panel, 0, 0).y : -1,
      contentY: ca ? ca.mapToItem(panel, 0, 0).y : -1,
      contentH: ca ? ca.height : -1,
      footerY: fb ? fb.mapToItem(panel, 0, 0).y : -1,
      footerH: fb ? fb.height : -1,
      slotY: slot ? slot.mapToItem(panel, 0, 0).y : -1,
      slotH: slot ? slot.height : -1,
      bannerVisible: ban ? ban.visible : false,
      bannerH: ban ? ban.height : -1,
      badgeText: badgeText ? String(badgeText.text || "") : "",
      badgeTooltip: badgeTip ? String(badgeTip.text || "") : "",
      badgeW: badge ? badge.width : -1
    }}
  }}

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    endpointOverride: {json.dumps(srv.endpoint_id)}
    teardownGraceMs: 250
  }}

  Music.Panel {{
    id: panel
    width: 448
    height: 600
    backend: backend
    viewActive: backend.surfacePinned && backend.activeView === "music"
    maxPanelHeight: 620
    playersOverride: []
  }}

  Timer {{
    interval: 50
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady && !backend.queueLoading && backend.queueItems.length === 2) {{
        // 1. Capture baseline layout with no notification active
        root.report.layoutEmpty = root.layoutSnapshot()
        // Trigger a short notice
        backend.setQueueNotice("Added 1 track to queue", false)
        root.step = 1
        return
      }}

      if (root.step === 1) {{
        root.report.layoutShort = root.layoutSnapshot()
        // Trigger a long wrapping error notice
        backend.setQueueNotice("Selection has 520 tracks (maximum 500 per action). Narrow your selection and try again.", true)
        root.step = 2
        return
      }}

      if (root.step === 2) {{
        root.report.layoutLong = root.layoutSnapshot()
        panel.dismissBanner()
        root.step = 3
        return
      }}

      if (root.step === 3) {{
        root.report.layoutAfterDismiss = root.layoutSnapshot()
        // Capture Queue & NowPlaying tooltips
        root.report.tipsQueue = {{
          drag: root.firstTip(panel, "queueDragHandle"),
          remove: root.firstTip(panel, "queueRemoveBtn"),
          saveQueue: root.firstTip(panel, "footerSaveQueueBtn"),
          clearQueue: root.firstTip(panel, "footerClearQueueBtn"),
          shuffle: root.firstTip(panel, "nowPlayingShuffleBtn"),
          prev: root.firstTip(panel, "nowPlayingPrevBtn"),
          playPause: root.firstTip(panel, "nowPlayingPlayPauseBtn"),
          next: root.firstTip(panel, "nowPlayingNextBtn"),
          repeat: root.firstTip(panel, "nowPlayingRepeatBtn")
        }}
        // Switch to Albums tab in list mode
        backend.setSessionTab("albums")
        backend.setSessionAlbumLayout("list")
        root.step = 4
        return
      }}

      if (root.step === 4 && backend.sessionActiveTab === "albums" && backend.libraryResultsCurrent && backend.libraryItems.length > 0) {{
        let listBtn = findByName(panel, "musicAlbumListBtn")
        let gridBtn = findByName(panel, "musicAlbumGridBtn")
        root.report.albumToggleListMode = {{
          listSelected: listBtn ? !!listBtn.selected : false,
          gridSelected: gridBtn ? !!gridBtn.selected : false,
          listTip: root.firstTip(panel, "musicAlbumListBtn"),
          gridTip: root.firstTip(panel, "musicAlbumGridBtn")
        }}
        root.report.tipsLibraryList = {{
          playNow: root.firstTip(panel, "libraryItemPlayNow"),
          playNext: root.firstTip(panel, "libraryItemPlayNext"),
          append: root.firstTip(panel, "libraryItemAppend"),
          addPl: root.firstTip(panel, "libraryItemAddPlaylist")
        }}
        // Switch to Album Grid mode
        backend.setSessionAlbumLayout("grid")
        root.step = 5
        return
      }}

      if (root.step === 5 && panel.albumLayoutMode === "grid") {{
        root.report.tipsAlbumGrid = {{
          playNow: root.firstTip(panel, "albumGridPlayNow"),
          playNext: root.firstTip(panel, "albumGridPlayNext"),
          append: root.firstTip(panel, "albumGridAppend"),
          addPl: root.firstTip(panel, "albumGridAddPlaylist")
        }}
        // Open Album Alpha to inspect context-bar container tooltips
        panel.handleOpenLibraryItem(backend.libraryItems[0])
        root.step = 6
        return
      }}

      if (root.step === 6 && backend.sessionBreadcrumbStack.length === 1 && backend.libraryResultsCurrent && backend.libraryItems.length > 0) {{
        root.report.tipsContainerBar = {{
          playAll: root.firstTip(panel, "containerPlayAllBtn"),
          appendAll: root.firstTip(panel, "containerAppendAllBtn"),
          addAllPl: root.firstTip(panel, "containerAddToPlaylistBtn")
        }}
        // Run Global Search
        backend.setSessionSearchQuery("Track")
        backend.fetchSearch("Track", 0)
        root.step = 7
        return
      }}

      if (root.step === 7 && backend.searchResultsCurrent && backend.searchTracks.length > 0) {{
        root.report.tipsSearch = {{
          playNow: root.firstTip(panel, "libraryItemPlayNow"),
          playNext: root.firstTip(panel, "libraryItemPlayNext"),
          append: root.firstTip(panel, "libraryItemAppend"),
          addPl: root.firstTip(panel, "libraryItemAddPlaylist")
        }}
        // Clear search and switch to Playlists tab
        backend.setSessionSearchQuery("")
        backend.setSessionTab("playlists")
        root.step = 8
        return
      }}

      if (root.step === 8 && backend.sessionActiveTab === "playlists" && backend.playlistListCurrent && backend.playlistItems.length > 0) {{
        root.report.tipsPlaylistList = {{
          playNow: root.firstTip(panel, "playlistPlayNowBtn"),
          playNext: root.firstTip(panel, "playlistPlayNextBtn"),
          append: root.firstTip(panel, "playlistAppendBtn"),
          rename: root.firstTip(panel, "playlistRenameBtn"),
          del: root.firstTip(panel, "playlistDeleteBtn")
        }}
        backend.openPlaylist("MyMix", "MyMix")
        root.step = 9
        return
      }}

      if (root.step === 9 && backend.activePlaylistName === "MyMix" && backend.playlistDetailCurrent && backend.playlistTracks.length === 2) {{
        root.report.tipsPlaylistDetail = {{
          drag: root.firstTip(panel, "playlistDragHandle"),
          playNext: root.firstTip(panel, "playlistTrackPlayNext"),
          append: root.firstTip(panel, "playlistTrackAppend"),
          remove: root.firstTip(panel, "playlistTrackRemoveBtn"),
          playAll: root.firstTip(panel, "playlistPlayAllBtn"),
          appendAll: root.firstTip(panel, "playlistAppendAllBtn"),
          footerPlayNext: root.firstTip(panel, "footerPlaylistPlayNextBtn"),
          footerRename: root.firstTip(panel, "footerRenamePlaylistBtn"),
          footerDelete: root.firstTip(panel, "footerDeletePlaylistBtn")
        }}
        // Verify M8 header badge states when disabled
        backend.enabled = false
        root.step = 10
        return
      }}

      if (root.step === 10 && !backend.enabled) {{
        let badgeText = findByName(panel, "musicStatusBadgeText")
        let badgeTip = findByName(panel, "musicStatusBadgeToolTip")
        root.report.badgeDisabledText = badgeText ? String(badgeText.text || "") : ""
        root.report.badgeDisabledTooltip = badgeTip ? String(badgeTip.text || "") : ""
        root.step = 11
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: root.report }}))
        Qt.quit()
      }}
    }}
  }}
}}
"""
            res, stdout, stderr = _run_qs(qml, timeout=25.0)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res.get("ok"), f"Tooltip & bottom-slot test failed: {res}")
            rep = res["report"]

            # 1. Verify tightened bottom placement, header status badge & zero layout shift across empty -> short -> long -> dismissed
            l_empty = rep["layoutEmpty"]
            l_short = rep["layoutShort"]
            l_long = rep["layoutLong"]
            l_after = rep["layoutAfterDismiss"]
            self.assertGreater(l_empty["slotY"], l_empty["footerY"], f"Notification slot must be below footer: {l_empty}")
            self.assertEqual(l_empty["footerH"], 28)
            self.assertEqual(l_empty["slotH"], 24)
            self.assertEqual(l_empty["slotY"] - (l_empty["footerY"] + l_empty["footerH"]), 4)
            self.assertEqual(l_empty["badgeText"], "MPD")
            self.assertIn("Connected", l_empty["badgeTooltip"])
            self.assertEqual(rep["badgeDisabledText"], "MPD Off")
            self.assertIn("turned off", rep["badgeDisabledTooltip"])
            self.assertFalse(l_empty["bannerVisible"])
            self.assertTrue(l_short["bannerVisible"])
            self.assertTrue(l_long["bannerVisible"])
            self.assertFalse(l_after["bannerVisible"])
            for snap_name, snap in [("short", l_short), ("long", l_long), ("afterDismiss", l_after)]:
                for key in ("nowPlayingY", "contentY", "contentH", "footerY", "footerH", "slotY", "slotH"):
                    self.assertEqual(
                        snap[key],
                        l_empty[key],
                        f"Layout shifted on {snap_name} for {key}: {snap[key]} != {l_empty[key]}",
                    )

            # 1b. Verify M8 segmented Albums List/Grid icon toggle selected state & tooltips
            tog = rep["albumToggleListMode"]
            self.assertTrue(tog["listSelected"])
            self.assertFalse(tog["gridSelected"])
            self.assertIsNotNone(tog["listTip"])
            self.assertEqual(tog["listTip"]["text"], "List View")
            self.assertEqual(tog["listTip"]["delay"], 400)
            self.assertIsNotNone(tog["gridTip"])
            self.assertEqual(tog["gridTip"]["text"], "Grid View")
            self.assertEqual(tog["gridTip"]["delay"], 400)

            # 2. Verify consistent tooltip terminology & Corner 400 ms hover delay
            def _assert_tip(group: dict, key: str, expected_text: str) -> None:
                info = group.get(key)
                self.assertIsNotNone(info, f"Missing PanelToolTip for {key} in {group}")
                self.assertEqual(info["text"], expected_text, f"Unexpected tooltip for {key}: {info}")
                self.assertEqual(info["delay"], 400, f"Expected Corner 400ms delay for {key}: {info}")

            _assert_tip(rep["tipsQueue"], "drag", "Drag to Reorder")
            _assert_tip(rep["tipsQueue"], "remove", "Remove")
            _assert_tip(rep["tipsQueue"], "saveQueue", "Save Queue as Playlist")
            _assert_tip(rep["tipsQueue"], "clearQueue", "Clear Queue")
            _assert_tip(rep["tipsQueue"], "shuffle", "Enable Shuffle")
            _assert_tip(rep["tipsQueue"], "prev", "Previous Track")
            _assert_tip(rep["tipsQueue"], "playPause", "Play")
            _assert_tip(rep["tipsQueue"], "next", "Next Track")
            _assert_tip(rep["tipsQueue"], "repeat", "Enable Repeat")

            for group_name in ("tipsLibraryList", "tipsAlbumGrid", "tipsSearch"):
                _assert_tip(rep[group_name], "playNow", "Play Now")
                _assert_tip(rep[group_name], "playNext", "Play Next")
                _assert_tip(rep[group_name], "append", "Append to Queue")
                _assert_tip(rep[group_name], "addPl", "Add to Playlist")

            _assert_tip(rep["tipsContainerBar"], "playAll", "Play Now")
            _assert_tip(rep["tipsContainerBar"], "appendAll", "Append to Queue")
            _assert_tip(rep["tipsContainerBar"], "addAllPl", "Add to Playlist")

            _assert_tip(rep["tipsPlaylistList"], "playNow", "Play Now")
            _assert_tip(rep["tipsPlaylistList"], "playNext", "Play Next")
            _assert_tip(rep["tipsPlaylistList"], "append", "Append to Queue")
            _assert_tip(rep["tipsPlaylistList"], "rename", "Rename Playlist")
            _assert_tip(rep["tipsPlaylistList"], "del", "Delete Playlist")

            _assert_tip(rep["tipsPlaylistDetail"], "drag", "Drag to Reorder")
            _assert_tip(rep["tipsPlaylistDetail"], "playNext", "Play Next")
            _assert_tip(rep["tipsPlaylistDetail"], "append", "Append to Queue")
            _assert_tip(rep["tipsPlaylistDetail"], "remove", "Remove")
            _assert_tip(rep["tipsPlaylistDetail"], "playAll", "Play Now")
            _assert_tip(rep["tipsPlaylistDetail"], "appendAll", "Append to Queue")
            _assert_tip(rep["tipsPlaylistDetail"], "footerPlayNext", "Play Next")
            _assert_tip(rep["tipsPlaylistDetail"], "footerRename", "Rename Playlist")
            _assert_tip(rep["tipsPlaylistDetail"], "footerDelete", "Delete Playlist")


if __name__ == "__main__":
    unittest.main()
