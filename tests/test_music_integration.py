#!/usr/bin/env python3
"""Headless Quickshell integration tests for Corner v1.3.0 M2:
music/Backend.qml, MediaCard.qml native MPD integration, evidence-based
mpd-mpris deduplication, bidirectional handoff, hit-target separation,
generation invalidation, reconciliation, and unpin teardown.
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


def _stage_corner_qml(qs_dir: Path) -> None:
    """Copy minimal Corner QML/JS files and qs.Commons/qs.Ui stubs into qs_dir."""
    (qs_dir / "Commons").mkdir(parents=True, exist_ok=True)
    (qs_dir / "Ui").mkdir(parents=True, exist_ok=True)
    (qs_dir / "music").mkdir(parents=True, exist_ok=True)

    (qs_dir / "Commons" / "qmldir").write_text(
        "singleton Color 1.0 Color.qml\nsingleton Util 1.0 Util.qml\n",
        encoding="utf-8",
    )
    (qs_dir / "Commons" / "Color.qml").write_text(
        "pragma Singleton\nimport QtQuick\nQtObject { readonly property color urgent: '#ff4545' }\n",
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
        "import QtQuick\nItem { property string text: '' }\n",
        encoding="utf-8",
    )

    for rel in (
        "BoundedProcess.qml",
        "MediaCard.qml",
        "MediaModel.js",
        "media_artwork.py",
        "music/Backend.qml",
        "music/Model.js",
        "music/mpd_client.py",
        "music/mpd_ops.py",
    ):
        shutil.copy2(REPO_ROOT / rel, qs_dir / rel)


def _run_quickshell_harness(
    qml_body: str,
    timeout: float = 25.0,
    extra_env: dict | None = None,
    stage_full_bar: bool = False,
    return_logs: bool = False,
):
    with tempfile.TemporaryDirectory(prefix="corner-music-qs-") as td:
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
                _stage_corner_qml(qs_dir)
            for item in REPO_ROOT.iterdir():
                if item.name in (".git", "tests", "__pycache__", "Commons", "Ui", "shell.qml", "Bar.qml"):
                    continue
                target = qs_dir / item.name
                if not target.exists():
                    os.symlink(item, target)
            # Adapt only the Wayland layer-shell PanelWindow container to FloatingWindow
            # for QT_QPA_PLATFORM=offscreen while keeping all Bar.qml bindings,
            # mpdBackend, MediaCard, IpcHandler, and scopes completely verbatim.
            bar_src = (REPO_ROOT / "Bar.qml").read_text(encoding="utf-8")
            bar_lines = []
            for ln in bar_src.splitlines():
                stripped = ln.strip()
                if stripped == "PanelWindow {":
                    bar_lines.append(ln.replace("PanelWindow {", "FloatingWindow { visible: true; width: 640; height: 480"))
                elif stripped.startswith(("WlrLayershell.", "exclusionMode:", "mask:", "screen: scope.modelData", "anchors { top: true; bottom: true; left: true; right: true }")):
                    continue
                else:
                    bar_lines.append(ln)
            (qs_dir / "Bar.qml").write_text("\n".join(bar_lines) + "\n", encoding="utf-8")
        else:
            _stage_corner_qml(qs_dir)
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
        combined = proc.stdout + "\n" + proc.stderr
        result_line = None
        for line in combined.splitlines():
            idx = line.find("RESULT_JSON:")
            if idx >= 0:
                result_line = line[idx + len("RESULT_JSON:") :].strip()
        if result_line is None:
            raise AssertionError(
                f"Harness did not emit RESULT_JSON (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        parsed = json.loads(result_line)
        return (parsed, combined) if return_logs else parsed


def _count_mpd_client_procs_for_endpoint(endpoint_id: str) -> int:
    res = subprocess.run(["ps", "-eo", "args="], capture_output=True, text=True, check=False)
    count = 0
    for line in res.stdout.splitlines():
        if "mpd_client.py" in line and endpoint_id in line:
            count += 1
    return count


@unittest.skipUnless(QUICKSHELL_BIN, "quickshell binary not found")
class MusicM2IntegrationTest(unittest.TestCase):
    @unittest.skipUnless(MPD_BIN, "mpd binary not found")
    def test_real_mpd_backend_playback_sync_and_unpin_teardown(self) -> None:
        with tempfile.TemporaryDirectory(prefix="corner-m2-real-") as td:
            port = _find_free_loopback_port()
            d = DisposableMpd(td, port)
            d.prepare()
            # Replace with 6-second silent WAVs so playback and seek have plenty of headroom.
            _write_silent_wav(os.path.join(d.music_dir, "AlbumA", "01-alpha.wav"), duration_sec=6.0)
            _write_silent_wav(os.path.join(d.music_dir, "AlbumA", "02-beta.wav"), duration_sec=6.0)
            d.start()
            ep_id = f"tcp:127.0.0.1:{port}"
            try:
                with mpd.connect_discovered(endpoint_id=ep_id) as conn:
                    conn.execute("update")
                    for _ in range(30):
                        st = mpd.parse_kv_pairs(conn.execute("status"))
                        if "updating_db" not in st:
                            break
                        time.sleep(0.05)

                # Start Quickshell harness; external script populates queue once empty-queue state is verified.
                qml = f"""
import QtQuick
import Quickshell
import "." as Corner
import "music" as MusicPanel
import "MediaModel.js" as MediaModel

ShellRoot {{
  property var out: ({{}})
  property int stage: 0

  MusicPanel.Backend {{
    id: backend
    enabled: true
    surfacePinned: false
    endpointOverride: "{ep_id}"
    teardownGraceMs: 250
    backoffScheduleMs: [150, 300]
  }}

  FloatingWindow {{
    visible: true
    width: 420
    height: 140
    Corner.MediaCard {{
      id: card
      width: 408
      active: backend.surfacePinned
      showMedia: true
      musicBackend: backend
      playersOverride: []
    }}
  }}

  Timer {{
    interval: 60
    repeat: true
    running: true
    onTriggered: {{
      if (stage === 0) {{
        out.initialWatching = backend.watching
        out.initialConnected = backend.connected
        out.initialVisible = card.visible
        backend.surfacePinned = true
        stage = 1
      }} else if (stage === 1 && backend.connected) {{
        out.connectedEndpoint = backend.endpointId
        out.gen1 = backend.connectionGeneration
        out.emptyVisible = card.visible
        out.emptySelected = card.isNativeMpdSelected
        out.emptyTitle = card.player ? card.player.trackTitle : ""
        out.emptyArtist = card.player ? card.player.trackArtist : ""
        // Populate queue via backend's internal _enqueueCommand (or addid) for deterministic test sequencing
        backend._enqueueCommand("add1", ["add", "AlbumA/01-alpha.wav"])
        backend._enqueueCommand("add2", ["add", "AlbumA/02-beta.wav"])
        stage = 2
      }} else if (stage === 2 && backend.status.playlistLength === 2) {{
        out.stoppedArtist = card.player ? card.player.trackArtist : ""
        card.togglePlayback()
        stage = 3
      }} else if (stage === 3 && backend.status.state === "play" && backend.currentSong.title === "01-alpha") {{
        out.playingTitle = card.player ? card.player.trackTitle : ""
        out.playingState = backend.status.state
        MediaModel.perform(card.player, "next")
        stage = 4
      }} else if (stage === 4 && backend.currentSong.title === "02-beta") {{
        out.nextTitle = card.player ? card.player.trackTitle : ""
        MediaModel.perform(card.player, "previous")
        stage = 5
      }} else if (stage === 5 && backend.currentSong.title === "01-alpha") {{
        out.prevTitle = card.player ? card.player.trackTitle : ""
        MediaModel.seek(card.player, 0.5)
        stage = 6
      }} else if (stage === 6 && backend.status.elapsed >= 2.0) {{
        out.seekedElapsed = backend.status.elapsed
        card.togglePlayback()
        stage = 7
      }} else if (stage === 7 && backend.status.state === "pause") {{
        out.pausedState = backend.status.state
        backend.surfacePinned = false
        stage = 8
      }} else if (stage === 8 && !backend.watching && !backend.connected) {{
        out.afterUnpinWatching = backend.watching
        out.afterUnpinConnected = backend.connected
        out.genAfterUnpin = backend.connectionGeneration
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
      out.lastError = backend.lastError
      out.state = backend.status.state
      out.playlistLength = backend.status.playlistLength
      console.log("RESULT_JSON:" + JSON.stringify(out))
      Qt.quit()
    }}
  }}
}}
"""
                res = _run_quickshell_harness(qml, timeout=20.0)
                self.assertNotIn("timeoutStage", res, f"Harness timed out: {res}")
                self.assertFalse(res["initialWatching"])
                self.assertFalse(res["initialConnected"])
                self.assertFalse(res["initialVisible"])
                self.assertEqual(res["connectedEndpoint"], ep_id)
                self.assertGreaterEqual(res["gen1"], 1)
                self.assertTrue(res["emptyVisible"])
                self.assertTrue(res["emptySelected"])
                self.assertEqual(res["emptyTitle"], "Music Player Daemon")
                self.assertEqual(res["emptyArtist"], "Queue is empty · Open library")
                self.assertEqual(res["stoppedArtist"], "Stopped · 2 in queue")
                self.assertEqual(res["playingTitle"], "01-alpha")
                self.assertEqual(res["playingState"], "play")
                self.assertEqual(res["nextTitle"], "02-beta")
                self.assertEqual(res["prevTitle"], "01-alpha")
                self.assertGreaterEqual(res["seekedElapsed"], 2.0)
                self.assertEqual(res["pausedState"], "pause")
                self.assertFalse(res["afterUnpinWatching"])
                self.assertFalse(res["afterUnpinConnected"])
                self.assertGreater(res["genAfterUnpin"], res["gen1"])
                time.sleep(0.2)
                self.assertEqual(_count_mpd_client_procs_for_endpoint(ep_id), 0)
            finally:
                d.stop()

    @unittest.skipUnless(MPD_BIN, "mpd binary not found")
    def test_mpris_correlation_two_independent_real_mpds_and_handoff(self) -> None:
        with tempfile.TemporaryDirectory(prefix="corner-m2-dual-") as td:
            port_a = _find_free_loopback_port()
            port_b = _find_free_loopback_port()
            dir_a = os.path.join(td, "a")
            dir_b = os.path.join(td, "b")
            d_a = DisposableMpd(dir_a, port_a)
            d_b = DisposableMpd(dir_b, port_b)
            d_a.prepare()
            d_b.prepare()
            _write_silent_wav(os.path.join(d_a.music_dir, "AlbumA", "01-alpha.wav"), duration_sec=10.0)
            _write_silent_wav(os.path.join(d_b.music_dir, "AlbumA", "01-alpha.wav"), duration_sec=10.0)
            d_a.start()
            d_b.start()
            ep_a = f"tcp:127.0.0.1:{port_a}"
            ep_b = f"tcp:127.0.0.1:{port_b}"
            try:
                for ep in (ep_a, ep_b):
                    with mpd.connect_discovered(endpoint_id=ep) as conn:
                        conn.execute("update")
                        for _ in range(30):
                            if "updating_db" not in mpd.parse_kv_pairs(conn.execute("status")):
                                break
                            time.sleep(0.05)
                        conn.execute("add", ["AlbumA/01-alpha.wav"])
                        conn.execute("play", ["0"])

                qml = f"""
import QtQuick
import Quickshell
import "." as Corner
import "music" as MusicPanel

ShellRoot {{
  property var out: ({{}})
  property int stage: 0
  property int spotifyPauses: 0
  property int bridgePauses: 0

  MusicPanel.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    endpointOverride: "{ep_a}"
    teardownGraceMs: 100
  }}

  QtObject {{
    id: bridgeSameEp
    property string dbusName: "org.mpris.MediaPlayer2.mpd.instance1"
    property string uniqueId: dbusName
    property string identity: "MPD on 127.0.0.1:{port_a}"
    property string desktopEntry: "mpd-mpris"
    property bool isPlaying: true
    property int playbackState: 1
    property bool canControl: true
    property bool canPlay: true
    property bool canPause: true
    property bool canTogglePlaying: true
    property bool canGoNext: true
    property bool canGoPrevious: true
    property bool canSeek: true
    property bool canRaise: false
    property bool positionSupported: true
    property bool lengthSupported: true
    property real position: backend.interpolatedElapsed
    property real length: 10.0
    property string trackTitle: "AlbumA/01-alpha.wav"
    property string trackArtist: "unknown artist"
    property string trackAlbum: ""
    property string trackArtUrl: ""
    property var metadata: ({{ "mpris:trackid": "/org/mpd/Tracks/1" }})
    function pause() {{ bridgePauses += 1; isPlaying = false; playbackState = 2 }}
    function play() {{ isPlaying = true; playbackState = 1 }}
  }}

  QtObject {{
    id: bridgeOtherEp
    property string dbusName: "org.mpris.MediaPlayer2.mpd.instance2"
    property string uniqueId: dbusName
    property string identity: "MPD on 127.0.0.1:{port_b}"
    property string desktopEntry: "mpd-mpris"
    property bool isPlaying: true
    property int playbackState: 1
    property bool canControl: true
    property bool canPlay: true
    property bool canPause: true
    property bool canTogglePlaying: true
    property bool canGoNext: true
    property bool canGoPrevious: true
    property bool canSeek: true
    property bool canRaise: false
    property bool positionSupported: true
    property bool lengthSupported: true
    property real position: backend.interpolatedElapsed
    property real length: 10.0
    property string trackTitle: "AlbumA/01-alpha.wav"
    property string trackArtist: "unknown artist"
    property string trackAlbum: ""
    property string trackArtUrl: ""
    property var metadata: ({{ "mpris:trackid": "/org/mpd/Tracks/1" }})
    function pause() {{ bridgePauses += 1; isPlaying = false; playbackState = 2 }}
    function play() {{ isPlaying = true; playbackState = 1 }}
  }}

  QtObject {{
    id: bridgeGeneric
    property string dbusName: "org.mpris.MediaPlayer2.mpdris2"
    property string uniqueId: dbusName
    property string identity: "Music Player Daemon"
    property string desktopEntry: "mpdris2"
    property bool isPlaying: true
    property int playbackState: 1
    property bool canControl: true
    property bool canPlay: true
    property bool canPause: true
    property bool canTogglePlaying: true
    property bool canGoNext: true
    property bool canGoPrevious: true
    property bool canSeek: true
    property bool canRaise: false
    property bool positionSupported: true
    property bool lengthSupported: true
    property real position: backend.interpolatedElapsed
    property real length: 10.0
    property string trackTitle: "AlbumA/01-alpha.wav"
    property string trackArtist: "unknown artist"
    property string trackAlbum: ""
    property string trackArtUrl: ""
    property var metadata: ({{ "mpris:trackid": "/org/mpd/Tracks/1" }})
    function pause() {{ bridgePauses += 1; isPlaying = false; playbackState = 2 }}
    function play() {{ isPlaying = true; playbackState = 1 }}
  }}

  QtObject {{
    id: spotify
    property string dbusName: "org.mpris.MediaPlayer2.spotify"
    property string uniqueId: dbusName
    property string identity: "Spotify"
    property string desktopEntry: "spotify"
    property bool isPlaying: true
    property int playbackState: 1
    property bool canControl: true
    property bool canPlay: true
    property bool canPause: true
    property bool canTogglePlaying: true
    property bool canGoNext: true
    property bool canGoPrevious: true
    property bool canSeek: false
    property bool canRaise: false
    property bool positionSupported: false
    property bool lengthSupported: false
    property real position: 0
    property real length: 0
    property string trackTitle: "Other Song"
    property string trackArtist: "Other Artist"
    property string trackAlbum: ""
    property string trackArtUrl: ""
    property var metadata: ({{}})
    function pause() {{ spotifyPauses += 1; isPlaying = false; playbackState = 2 }}
    function play() {{ isPlaying = true; playbackState = 1 }}
  }}

  Corner.MediaCard {{
    id: card
    width: 408
    active: true
    showMedia: true
    musicBackend: backend
    playersOverride: [bridgeSameEp]
  }}

  Timer {{
    interval: 60
    repeat: true
    running: true
    onTriggered: {{
      if (stage === 0 && backend.connected && backend.status.state === "play") {{
        card.refreshMprisCorrelation()
        out.matchedState = card.mprisCorrelationState
        out.matchedSources = card.sources.length
        // Switch to independent MPD_B bridge playing identical track/timing
        card.playersOverride = [bridgeOtherEp]
        card.refreshMprisCorrelation()
        out.unmatchedState = card.mprisCorrelationState
        out.unmatchedSources = card.sources.length
        // Switch to generic bridge without endpoint + Spotify; pause native MPD first
        backend.pause()
        stage = 1
      }} else if (stage === 1 && backend.status.state === "pause") {{
        card.playersOverride = [bridgeGeneric, spotify]
        card.refreshMprisCorrelation()
        out.ambiguousState = card.mprisCorrelationState
        out.ambiguousSources = card.sources.length
        // Select native MPD and press Play: MUST pause Spotify, MUST NOT pause bridgeGeneric!
        card.selectedKey = "corner.mpd.local"
        card.togglePlayback()
        stage = 2
      }} else if (stage === 2 && backend.status.state === "play") {{
        out.handoffToMpdSpotifyPauses = spotifyPauses
        out.handoffToMpdBridgePauses = bridgePauses
        // Now switch to Spotify and press Play: MUST pause native MPD!
        card.selectedKey = "org.mpris.MediaPlayer2.spotify"
        card.togglePlayback()
        stage = 3
      }} else if (stage === 3 && backend.status.state === "pause" && spotify.isPlaying) {{
        out.handoffToSpotifyMpdState = backend.status.state
        out.handoffToSpotifyPlaying = spotify.isPlaying
        // Disable native MPD -> bridgeGeneric must remain visible and correlation state disabled
        backend.enabled = false
        card.refreshMprisCorrelation()
        out.disabledState = card.mprisCorrelationState
        out.disabledSources = card.sources.length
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
      out.mpdState = backend.status.state
      console.log("RESULT_JSON:" + JSON.stringify(out))
      Qt.quit()
    }}
  }}
}}
"""
                res = _run_quickshell_harness(qml, timeout=20.0)
                self.assertNotIn("timeoutStage", res, f"Harness timed out: {res}")
                self.assertEqual(res["matchedState"], "matched")
                self.assertEqual(res["matchedSources"], 1)
                self.assertEqual(res["unmatchedState"], "unmatched")
                self.assertEqual(res["unmatchedSources"], 2)
                self.assertEqual(res["ambiguousState"], "ambiguous")
                self.assertEqual(res["ambiguousSources"], 3)
                self.assertEqual(res["handoffToMpdSpotifyPauses"], 1)
                self.assertEqual(res["handoffToMpdBridgePauses"], 0)
                self.assertEqual(res["handoffToSpotifyMpdState"], "pause")
                self.assertTrue(res["handoffToSpotifyPlaying"])
                self.assertEqual(res["disabledState"], "disabled")
                self.assertEqual(res["disabledSources"], 2)
            finally:
                d_a.stop()
                d_b.stop()

    def test_mediacard_hit_target_separation_and_card_action(self) -> None:
        qml = """
import QtQuick
import Quickshell
import "." as Corner

ShellRoot {
  property var out: ({})
  property int openMusicCount: 0

  QtObject {
    id: fakeMpdAdapter
    property bool isNativeMpd: true
    property string uniqueId: "corner:mpd:local"
    property string dbusName: "corner.mpd.local"
    property string identity: "MPD"
    property string desktopEntry: "mpd"
    property bool isPlaying: false
    property int playbackState: 0
    property bool canControl: true
    property bool canPlay: false
    property bool canPause: false
    property bool canTogglePlaying: false
    property bool canGoNext: false
    property bool canGoPrevious: false
    property bool canSeek: false
    property bool canRaise: false
    property bool positionSupported: false
    property bool lengthSupported: false
    property real position: 0
    property real length: 0
    property string trackTitle: "Music Player Daemon"
    property string trackArtist: "Queue is empty · Open library"
    property string trackAlbum: ""
    property string trackArtUrl: ""
  }

  QtObject {
    id: fakeBackend
    property bool enabled: true
    property bool connected: true
    property string endpointId: "tcp:127.0.0.1:6600"
    property int connectionGeneration: 1
    property int stateRevision: 1
    property var status: ({ connected: true, state: "stop", playlistLength: 0, songId: -1, elapsed: 0, duration: 0 })
    property var currentSong: ({ id: -1, uri: "", title: "", artist: "", album: "" })
    property var playerAdapter: fakeMpdAdapter
  }

  QtObject {
    id: fakeSpotify
    property bool isNativeMpd: false
    property string uniqueId: "org.mpris.MediaPlayer2.spotify"
    property string dbusName: "org.mpris.MediaPlayer2.spotify"
    property string identity: "Spotify"
    property string desktopEntry: "spotify"
    property bool isPlaying: true
    property int playbackState: 1
    property bool canControl: true
    property bool canPlay: true
    property bool canPause: true
    property bool canTogglePlaying: true
    property bool canGoNext: true
    property bool canGoPrevious: true
    property bool canSeek: false
    property bool canRaise: false
    property bool positionSupported: false
    property bool lengthSupported: false
    property real position: 0
    property real length: 0
    property string trackTitle: "Song"
    property string trackArtist: "Artist"
    property string trackAlbum: ""
    property string trackArtUrl: ""
  }

  Corner.MediaCard {
    id: card
    width: 408
    active: true
    showMedia: true
    musicBackend: fakeBackend
    musicCardAction: "panel"
    playersOverride: []
    onOpenMusicRequested: openMusicCount += 1
  }

  function findByName(item, name) {
    if (!item) return null
    if (item.objectName === name) return item
    var kids = item.children || []
    for (var i = 0; i < kids.length; i++) {
      var found = findByName(kids[i], name)
      if (found) return found
    }
    return null
  }

  Component.onCompleted: {
    Qt.callLater(function() {
      var bodyMouse = findByName(card, "mediaCardBodyMouse")
      var artMouse = findByName(card, "mediaArtworkMouse")
      var prevBtn = findByName(card, "mediaPrevBtn")
      var seekArea = findByName(card, "mediaSeekArea")

      out.mpdCanActivateCard = card.canActivateMpdCard
      out.mpdCanActivateArtwork = card.canActivateArtwork
      out.bodyMouseEnabled = bodyMouse ? bodyMouse.enabled : false
      out.artMouseEnabled = artMouse ? artMouse.enabled : false
      // Interactive controls remain enabled at Item level so disabled clicks are absorbed, not passed to cardBodyMouse.
      out.prevBtnItemEnabled = prevBtn ? prevBtn.enabled : false
      out.prevBtnActionEnabled = prevBtn ? prevBtn.actionEnabled : true
      out.seekAreaEnabled = seekArea ? seekArea.enabled : false

      // Simulate body click & artwork click on native MPD
      bodyMouse.clicked(null)
      artMouse.clicked(null)
      out.openCountAfterPanelClicks = openMusicCount

      // Switch musicCardAction to "none": both card body and artwork must be non-interactive
      card.musicCardAction = "none"
      out.noneCanActivateCard = card.canActivateMpdCard
      out.noneCanActivateArtwork = card.canActivateArtwork

      // Switch to non-MPD player (Spotify): card body click must be disabled
      card.musicCardAction = "panel"
      card.playersOverride = [fakeSpotify]
      out.spotifySelected = !card.isNativeMpdSelected
      out.spotifyCanActivateCard = card.canActivateMpdCard
      out.spotifyBodyMouseEnabled = bodyMouse ? bodyMouse.enabled : true

      console.log("RESULT_JSON:" + JSON.stringify(out))
      Qt.quit()
    })
  }
}
"""
        res = _run_quickshell_harness(qml, timeout=15.0)
        self.assertTrue(res["mpdCanActivateCard"])
        self.assertTrue(res["mpdCanActivateArtwork"])
        self.assertTrue(res["bodyMouseEnabled"])
        self.assertTrue(res["artMouseEnabled"])
        self.assertTrue(res["prevBtnItemEnabled"])
        self.assertFalse(res["prevBtnActionEnabled"])
        self.assertTrue(res["seekAreaEnabled"])
        self.assertEqual(res["openCountAfterPanelClicks"], 2)
        self.assertFalse(res["noneCanActivateCard"])
        self.assertFalse(res["noneCanActivateArtwork"])
        self.assertTrue(res["spotifySelected"])
        self.assertFalse(res["spotifyCanActivateCard"])
        self.assertFalse(res["spotifyBodyMouseEnabled"])

    def test_generation_invalidation_uncertain_reconcile_and_reconnect_backoff(self) -> None:
        dropped_once = {"done": False}

        def custom_pause(cmd_name, cmd_args, srv):
            if cmd_name == "pause" and not dropped_once["done"]:
                dropped_once["done"] = True
                srv.status_map["state"] = "pause"
                srv.status_map["elapsed"] = "15.0"
                # Return None? No, MockMpdServer checks disconnect_on_cmd before custom_handler;
                # instead we let disconnect_on_cmd drop the socket after updating state via custom_handler?
                # Even cleaner: raise BrokenPipeError inside custom_handler so the connection closes mid-RPC!
                raise BrokenPipeError("Simulated drop after state mutation")
            return None

        server = MockMpdServer(kind="tcp", custom_handler=custom_pause)
        server.start()
        ep_id = server.endpoint_id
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
    endpointOverride: "{ep_id}"
    teardownGraceMs: 100
    backoffScheduleMs: [120, 240]
    onActionCompleted: function(ok, outcome, actionName, errorText) {{
      if (actionName === "pause") {{
        out.pauseOk = ok
        out.pauseOutcome = outcome
      }}
    }}
  }}

  Timer {{
    interval: 60
    repeat: true
    running: true
    onTriggered: {{
      if (stage === 0 && backend.connected && backend.status.state === "play") {{
        out.genInitial = backend.connectionGeneration
        backend.pause()
        stage = 1
      }} else if (stage === 1 && backend.status.state === "pause" && out.pauseOutcome === "unknown") {{
        out.reconciledState = backend.status.state
        out.reconciledElapsed = backend.status.elapsed
        // Enqueue a stale mutation manually with an older generation and verify it is dropped
        backend.actionQueue = [{{ actionName: "staleStop", mpdArgs: ["stop"], endpointId: backend.endpointId, generation: backend.connectionGeneration - 1 }}]
        backend._drainActionQueue()
        out.queueAfterStaleDrain = backend.queuedActionCount
        out.stateAfterStaleDrain = backend.status.state
        // Force disconnect by dropping watcher and verify automatic reconnect advances generation
        backend._stopWatchNow()
        backend._invalidateSession(false, "Simulated drop")
        backend._scheduleReconnect()
        stage = 2
      }} else if (stage === 2 && backend.connected && backend.connectionGeneration > out.genInitial) {{
        out.reconnected = true
        out.genReconnected = backend.connectionGeneration
        backend.surfacePinned = false
        stage = 3
      }} else if (stage === 3 && !backend.watching && !backend.connected) {{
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
      out.connected = backend.connected
      out.state = backend.status.state
      out.lastError = backend.lastError
      console.log("RESULT_JSON:" + JSON.stringify(out))
      Qt.quit()
    }}
  }}
}}
"""
            res = _run_quickshell_harness(qml, timeout=20.0)
            self.assertNotIn("timeoutStage", res, f"Harness timed out: {res}")
            self.assertFalse(res["pauseOk"])
            self.assertEqual(res["pauseOutcome"], "unknown")
            self.assertEqual(res["reconciledState"], "pause")
            self.assertGreaterEqual(res["reconciledElapsed"], 15.0)
            self.assertEqual(res["queueAfterStaleDrain"], 0)
            self.assertEqual(res["stateAfterStaleDrain"], "pause")
            self.assertTrue(res["reconnected"])
            self.assertGreater(res["genReconnected"], res["genInitial"])
        finally:
            server.stop()

    @unittest.skipUnless(MPD_BIN, "mpd binary not found")
    def test_automatic_reconnection_on_daemon_restart_and_initial_unavailable(self) -> None:
        """Finding 1: Verify production automatic reconnect without manual recovery calls
        when MPD is initially unavailable and when a running MPD stops and restarts."""
        with tempfile.TemporaryDirectory(prefix="corner-m2-reconn-") as td:
            port = _find_free_loopback_port()
            ep_id = f"tcp:127.0.0.1:{port}"
            d = DisposableMpd(td, port)
            d.prepare()
            marker_dir = Path(td) / "markers"
            marker_dir.mkdir()
            stage1_file = marker_dir / "stage1_unavailable"
            stage2_file = marker_dir / "stage2_connected"
            stage3_file = marker_dir / "stage3_disconnected"

            qml = f"""
import QtQuick
import Quickshell
import Quickshell.Io
import "music" as MusicPanel

ShellRoot {{
  property var out: ({{}})
  property int stage: 0

  MusicPanel.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    endpointOverride: "{ep_id}"
    teardownGraceMs: 100
    backoffScheduleMs: [120, 200, 300]
  }}

  Process {{
    id: touchProc
    running: false
  }}

  Timer {{
    interval: 60
    repeat: true
    running: true
    onTriggered: {{
      if (stage === 0 && !backend.connected && backend.reconnectAttempt >= 1) {{
        out.initiallyUnavailable = !backend.connected
        out.initialReconnectAttempts = backend.reconnectAttempt
        touchProc.command = ["touch", "{stage1_file}"]
        touchProc.running = true
        stage = 1
      }} else if (stage === 1 && backend.connected) {{
        out.connectedAfterStart = true
        out.genFirstConnect = backend.connectionGeneration
        touchProc.command = ["touch", "{stage2_file}"]
        touchProc.running = true
        stage = 2
      }} else if (stage === 2 && !backend.connected) {{
        out.disconnectedOnStop = true
        out.genAfterStop = backend.connectionGeneration
        touchProc.command = ["touch", "{stage3_file}"]
        touchProc.running = true
        stage = 3
      }} else if (stage === 3 && backend.connected && backend.connectionGeneration > out.genFirstConnect) {{
        out.reconnectedAfterRestart = true
        out.genAfterRestart = backend.connectionGeneration
        backend.surfacePinned = false
        stage = 4
      }} else if (stage === 4 && !backend.watching && !backend.connected) {{
        console.log("RESULT_JSON:" + JSON.stringify(out))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 18000
    running: true
    onTriggered: {{
      out.timeoutStage = stage
      out.connected = backend.connected
      out.watching = backend.watching
      out.reconnectAttempt = backend.reconnectAttempt
      out.lastError = backend.lastError
      console.log("RESULT_JSON:" + JSON.stringify(out))
      Qt.quit()
    }}
  }}
}}
"""
            # Run Quickshell in a background thread so the test can start, stop, and restart real MPD.
            import threading

            holder: dict = {}

            def run_qs() -> None:
                try:
                    holder["res"] = _run_quickshell_harness(qml, timeout=22.0)
                except Exception as exc:
                    holder["err"] = exc

            t = threading.Thread(target=run_qs, daemon=True)
            t.start()
            try:
                deadline = time.monotonic() + 10.0
                while not stage1_file.exists() and time.monotonic() < deadline and t.is_alive():
                    time.sleep(0.05)
                self.assertTrue(stage1_file.exists(), "Backend did not observe initial unavailable state")

                # Start real MPD -> backend must auto-connect via backoff without manual calls
                d.start()
                deadline = time.monotonic() + 10.0
                while not stage2_file.exists() and time.monotonic() < deadline and t.is_alive():
                    time.sleep(0.05)
                self.assertTrue(stage2_file.exists(), "Backend did not auto-connect when MPD became available")

                # Stop real MPD -> backend must detect genuine disconnect
                d.stop()
                deadline = time.monotonic() + 10.0
                while not stage3_file.exists() and time.monotonic() < deadline and t.is_alive():
                    time.sleep(0.05)
                self.assertTrue(stage3_file.exists(), "Backend did not detect MPD daemon stop")

                # Restart real MPD -> backend must auto-reconnect without manual calls
                d.start()
                t.join(timeout=15.0)
            finally:
                d.stop()

            self.assertNotIn("err", holder, f"Harness raised: {holder.get('err')}")
            res = holder["res"]
            self.assertNotIn("timeoutStage", res, f"Harness timed out: {res}")
            self.assertTrue(res["initiallyUnavailable"])
            self.assertTrue(res["connectedAfterStart"])
            self.assertTrue(res["disconnectedOnStop"])
            self.assertTrue(res["reconnectedAfterRestart"])
            self.assertGreater(res["genAfterRestart"], res["genFirstConnect"])

    @unittest.skipUnless(MPD_BIN, "mpd binary not found")
    def test_production_bar_music_backend_binding_and_no_binding_loops(self) -> None:
        """Finding 2: Stage actual production Bar.qml, verify zero Binding loop warnings,
        and confirm MediaCard receives the singleton mpdBackend and exposes native MPD."""
        with tempfile.TemporaryDirectory(prefix="corner-m2-bar-") as td:
            port = _find_free_loopback_port()
            d = DisposableMpd(td, port)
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
      if (stage === 0 && bar.scopes.length > 0) {
        let sc = bar.scopes[0]
        out.hasMediaCard = !!sc.media
        out.mediaBackendBound = !!(sc.media && sc.media.musicBackend)
        sc.pinned = true
        stage = 1
      } else if (stage === 1 && bar.scopes.length > 0) {
        let sc = bar.scopes[0]
        let mb = sc.media ? sc.media.musicBackend : null
        if (mb && mb.connected) {
          out.mpdConnected = mb.connected
          out.mpdAvailable = mb.available
          out.mpdState = mb.status.state
          out.playerIsNativeMpd = !!(sc.media.player && sc.media.player.isNativeMpd)
          out.playerTitle = sc.media.player ? sc.media.player.trackTitle : ""
          sc.pinned = false
          console.log("RESULT_JSON:" + JSON.stringify(out))
          Qt.quit()
        }
      }
    }
  }

  Timer {
    interval: 15000
    running: true
    onTriggered: {
      out.timeoutStage = stage
      out.scopesCount = bar.scopes.length
      if (bar.scopes.length > 0 && bar.scopes[0].media) {
        out.mediaBackendBound = !!bar.scopes[0].media.musicBackend
      }
      console.log("RESULT_JSON:" + JSON.stringify(out))
      Qt.quit()
    }
  }
}
"""
                res, logs = _run_quickshell_harness(
                    qml,
                    timeout=20.0,
                    extra_env={"MPD_HOST": "127.0.0.1", "MPD_PORT": str(port)},
                    stage_full_bar=True,
                    return_logs=True,
                )
                self.assertNotIn("timeoutStage", res, f"Bar harness timed out: {res}\nLOGS:\n{logs}")
                self.assertNotIn("Binding loop", logs, f"Binding loop detected in production Bar.qml:\n{logs}")
                self.assertTrue(res["hasMediaCard"])
                self.assertTrue(res["mediaBackendBound"])
                self.assertTrue(res["mpdConnected"])
                self.assertTrue(res["mpdAvailable"])
                self.assertEqual(res["mpdState"], "stop")
                self.assertTrue(res["playerIsNativeMpd"])
                self.assertEqual(res["playerTitle"], "Music Player Daemon")
            finally:
                d.stop()

    @unittest.skipUnless(MPD_BIN, "mpd binary not found")
    def test_mpris_correlation_sustained_playback_unselected_bridge_and_divergence(self) -> None:
        """Finding 3: Verify interpolated timing during sustained playback without MPD events,
        pause/resume, seeking, bridge disappearance/reappearance, and reactive reevaluation
        when the bridge is NOT currently selected."""
        with tempfile.TemporaryDirectory(prefix="corner-m2-timing-") as td:
            port = _find_free_loopback_port()
            d = DisposableMpd(td, port)
            d.prepare()
            _write_silent_wav(os.path.join(d.music_dir, "AlbumA", "01-alpha.wav"), duration_sec=15.0)
            d.start()
            ep_id = f"tcp:127.0.0.1:{port}"
            try:
                with mpd.connect_discovered(endpoint_id=ep_id) as conn:
                    conn.execute("update")
                    for _ in range(30):
                        if "updating_db" not in mpd.parse_kv_pairs(conn.execute("status")):
                            break
                        time.sleep(0.05)
                    conn.execute("add", ["AlbumA/01-alpha.wav"])
                    conn.execute("play", ["0"])

                qml = f"""
import QtQuick
import Quickshell
import "." as Corner
import "music" as MusicPanel

ShellRoot {{
  property var out: ({{}})
  property int stage: 0
  property double startedAtMs: 0
  property bool bridgeDiverge: false

  MusicPanel.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    endpointOverride: "{ep_id}"
    teardownGraceMs: 100
  }}

  QtObject {{
    id: bridge
    property string dbusName: "org.mpris.MediaPlayer2.mpd.instance10"
    property string uniqueId: dbusName
    property string identity: "MPD on 127.0.0.1:{port}"
    property string desktopEntry: "mpd-mpris"
    property bool isPlaying: true
    property int playbackState: 1
    property bool canControl: true
    property bool canPlay: true
    property bool canPause: true
    property bool canTogglePlaying: true
    property bool canGoNext: true
    property bool canGoPrevious: true
    property bool canSeek: true
    property bool canRaise: false
    property bool positionSupported: true
    property bool lengthSupported: true
    property real position: 0
    property real length: 15.0
    property string trackTitle: "AlbumA/01-alpha.wav"
    property string trackArtist: "unknown artist"
    property string trackAlbum: ""
    property string trackArtUrl: ""
    property var metadata: ({{ "mpris:trackid": "/org/mpd/Tracks/1" }})
  }}

  QtObject {{
    id: spotify
    property string dbusName: "org.mpris.MediaPlayer2.spotify"
    property string uniqueId: dbusName
    property string identity: "Spotify"
    property string desktopEntry: "spotify"
    property bool isPlaying: true
    property int playbackState: 1
    property bool canControl: true
    property bool canPlay: true
    property bool canPause: true
    property bool canTogglePlaying: true
    property bool canGoNext: true
    property bool canGoPrevious: true
    property bool canSeek: false
    property bool canRaise: false
    property bool positionSupported: false
    property bool lengthSupported: false
    property real position: 0
    property real length: 0
    property string trackTitle: "Spotify Song"
    property string trackArtist: "Spotify Artist"
    property string trackAlbum: ""
    property string trackArtUrl: ""
    property var metadata: ({{}})
  }}

  Corner.MediaCard {{
    id: card
    width: 408
    active: true
    showMedia: true
    musicBackend: backend
    playersOverride: [spotify, bridge]
    selectedKey: spotify.dbusName
  }}

  Timer {{
    interval: 100
    repeat: true
    running: true
    onTriggered: {{
      if (backend.connected && !bridgeDiverge) {{
        bridge.position = backend.currentElapsed()
      }}
      if (stage === 0 && backend.connected && backend.status.state === "play") {{
        // Initial match while Spotify is selected (bridge is NOT selected!)
        startedAtMs = Date.now()
        out.initialMatched = card.mprisCorrelationState
        stage = 1
      }} else if (stage === 1 && Date.now() - startedAtMs >= 2600) {{
        // Sustained playback > 2.5s with NO MPD idle events: interpolated elapsed keeps match alive!
        out.sustainedElapsed = backend.currentElapsed()
        out.sustainedMatched = card.mprisCorrelationState
        // Now cause genuine divergence on the UNSELECTED bridge (no manual refresh call!)
        bridgeDiverge = true
        bridge.position = 0.0
        stage = 2
      }} else if (stage === 2) {{
        // Reactive Repeater Connections must have already broken the latch!
        out.divergedUnselectedState = card.mprisCorrelationState
        out.divergedUnselectedSources = card.sources.length
        // Re-sync bridge position -> should re-match reactively!
        bridgeDiverge = false
        bridge.position = backend.currentElapsed()
        stage = 3
      }} else if (stage === 3) {{
        out.resyncedState = card.mprisCorrelationState
        // Bridge disappearance & reappearance (new bus name while stopped) -> latch clears!
        card.playersOverride = [spotify]
        backend.stop()
        stage = 4
      }} else if (stage === 4 && backend.status.state === "stop") {{
        bridge.dbusName = "org.mpris.MediaPlayer2.mpd.instance11"
        bridge.isPlaying = false
        bridge.playbackState = 0
        card.playersOverride = [spotify, bridge]
        out.reappearedStoppedState = card.mprisCorrelationState
        backend.surfacePinned = false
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
      console.log("RESULT_JSON:" + JSON.stringify(out))
      Qt.quit()
    }}
  }}
}}
"""
                res = _run_quickshell_harness(qml, timeout=20.0)
                self.assertNotIn("timeoutStage", res, f"Harness timed out: {res}")
                self.assertEqual(res["initialMatched"], "matched")
                self.assertGreaterEqual(res["sustainedElapsed"], 2.5)
                self.assertEqual(res["sustainedMatched"], "matched")
                self.assertEqual(res["divergedUnselectedState"], "unmatched")
                self.assertEqual(res["divergedUnselectedSources"], 3)
                self.assertEqual(res["resyncedState"], "matched")
                self.assertEqual(res["reappearedStoppedState"], "ambiguous")
            finally:
                d.stop()

    @unittest.skipUnless(MPD_BIN, "mpd binary not found")
    def test_independent_ipv4_and_ipv6_same_port_localhost_ambiguity(self) -> None:
        """Finding 4: Independent IPv4 (127.0.0.1) and IPv6 (::1) MPD instances listening
        on the SAME port and playing identical tracks with a `localhost:<port>` bridge
        MUST NOT suppress the bridge (both entries preserved)."""
        import socket

        # Find a port free on both 127.0.0.1 and ::1 simultaneously.
        shared_port = 0
        for _ in range(20):
            cand = _find_free_loopback_port()
            try:
                with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as s6:
                    s6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                    s6.bind(("::1", cand))
                    shared_port = cand
                    break
            except OSError:
                continue
        if shared_port == 0:
            self.skipTest("Could not bind matching IPv4 and IPv6 loopback port")

        with tempfile.TemporaryDirectory(prefix="corner-m2-v4v6-") as td:
            dir4 = os.path.join(td, "v4")
            dir6 = os.path.join(td, "v6")
            d4 = DisposableMpd(dir4, shared_port)
            d6 = DisposableMpd(dir6, shared_port)
            d4.prepare()
            d6.prepare()
            # Rebind d6 strictly to ::1 on the exact same port!
            conf6 = Path(d6.conf_path).read_text(encoding="utf-8").replace('bind_to_address "127.0.0.1"', 'bind_to_address "::1"')
            Path(d6.conf_path).write_text(conf6, encoding="utf-8")
            _write_silent_wav(os.path.join(d4.music_dir, "AlbumA", "01-alpha.wav"), duration_sec=10.0)
            _write_silent_wav(os.path.join(d6.music_dir, "AlbumA", "01-alpha.wav"), duration_sec=10.0)
            d4.start()
            d6.start()
            ep4 = f"tcp:127.0.0.1:{shared_port}"
            ep6 = f"tcp:[::1]:{shared_port}"
            try:
                for ep in (ep4, ep6):
                    with mpd.connect_discovered(endpoint_id=ep) as conn:
                        conn.execute("update")
                        for _ in range(30):
                            if "updating_db" not in mpd.parse_kv_pairs(conn.execute("status")):
                                break
                            time.sleep(0.05)
                        conn.execute("add", ["AlbumA/01-alpha.wav"])
                        conn.execute("play", ["0"])

                qml = f"""
import QtQuick
import Quickshell
import "." as Corner
import "music" as MusicPanel

ShellRoot {{
  property var out: ({{}})

  MusicPanel.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    endpointOverride: "{ep4}"
    teardownGraceMs: 100
  }}

  QtObject {{
    id: bridgeLocalhost
    property string dbusName: "org.mpris.MediaPlayer2.mpd.instance99"
    property string uniqueId: dbusName
    property string identity: "MPD on localhost:{shared_port}"
    property string desktopEntry: "mpd-mpris"
    property bool isPlaying: true
    property int playbackState: 1
    property bool canControl: true
    property bool canPlay: true
    property bool canPause: true
    property bool canTogglePlaying: true
    property bool canGoNext: true
    property bool canGoPrevious: true
    property bool canSeek: true
    property bool canRaise: false
    property bool positionSupported: true
    property bool lengthSupported: true
    property real position: backend.currentElapsed()
    property real length: 10.0
    property string trackTitle: "AlbumA/01-alpha.wav"
    property string trackArtist: "unknown artist"
    property string trackAlbum: ""
    property string trackArtUrl: ""
    property var metadata: ({{ "mpris:trackid": "/org/mpd/Tracks/1" }})
  }}

  Corner.MediaCard {{
    id: card
    width: 408
    active: true
    showMedia: true
    musicBackend: backend
    playersOverride: [bridgeLocalhost]
  }}

  Timer {{
    interval: 80
    repeat: true
    running: true
    onTriggered: {{
      if (backend.connected && backend.status.state === "play") {{
        card.refreshMprisCorrelation()
        out.state = card.mprisCorrelationState
        out.sourcesCount = card.sources.length
        backend.surfacePinned = false
        console.log("RESULT_JSON:" + JSON.stringify(out))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 12000
    running: true
    onTriggered: {{
      out.timeout = true
      console.log("RESULT_JSON:" + JSON.stringify(out))
      Qt.quit()
    }}
  }}
}}
"""
                res = _run_quickshell_harness(qml, timeout=16.0)
                self.assertNotIn("timeout", res, f"Harness timed out: {res}")
                self.assertEqual(res["state"], "ambiguous")
                self.assertEqual(res["sourcesCount"], 2)
            finally:
                d4.stop()
                d6.stop()

    def test_visibility_scoped_watcher_and_subsystems(self) -> None:
        """Finding 5: Unrelated views must not run MPD watcher; dashboard vs music views
        subscribe to their scoped subsystem sets and tear down cleanly after grace."""
        server = MockMpdServer(kind="tcp")
        server.start()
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
    activeView: "weather"
    mediaCardVisible: true
    endpointOverride: "{server.endpoint_id}"
    teardownGraceMs: 200
  }}

  Timer {{
    interval: 60
    repeat: true
    running: true
    onTriggered: {{
      if (stage === 0) {{
        out.weatherDemand = backend.watchDemand
        out.weatherWatching = backend.watching
        backend.activeView = "dashboard"
        stage = 1
      }} else if (stage === 1 && backend.connected) {{
        out.dashboardSubsystems = backend.activeSubsystemsKey
        backend.activeView = "music"
        stage = 2
      }} else if (stage === 2 && backend.connected && backend.activeSubsystemsKey.indexOf("stored_playlist") >= 0) {{
        out.musicSubsystems = backend.activeSubsystemsKey
        backend.activeView = "network"
        stage = 3
      }} else if (stage === 3 && !backend.watching && !backend.connected) {{
        out.networkWatchingAfterGrace = backend.watching
        out.networkDemand = backend.watchDemand
        backend.activeView = "dashboard"
        backend.mediaCardVisible = false
        out.hiddenMediaDemand = backend.watchDemand
        console.log("RESULT_JSON:" + JSON.stringify(out))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 12000
    running: true
    onTriggered: {{
      out.timeoutStage = stage
      out.subsystems = backend.activeSubsystemsKey
      out.watching = backend.watching
      console.log("RESULT_JSON:" + JSON.stringify(out))
      Qt.quit()
    }}
  }}
}}
"""
            res = _run_quickshell_harness(qml, timeout=16.0)
            self.assertNotIn("timeoutStage", res, f"Harness timed out: {res}")
            self.assertFalse(res["weatherDemand"])
            self.assertFalse(res["weatherWatching"])
            self.assertEqual(res["dashboardSubsystems"], "player,mixer,playlist,options,update")
            self.assertEqual(res["musicSubsystems"], "player,mixer,playlist,stored_playlist,database,update,output,options")
            self.assertFalse(res["networkWatchingAfterGrace"])
            self.assertFalse(res["networkDemand"])
            self.assertFalse(res["hiddenMediaDemand"])
        finally:
            server.stop()

    def test_action_queue_drains_after_rpc_timeout_without_stranding(self) -> None:
        """Finding 6: When an RPC times out and BoundedProcess emits completed() before
        the underlying process finishes terminating, queued valid actions must drain
        and execute automatically once the process exits, without retrying the timed-out op."""
        server = MockMpdServer(kind="tcp", hang_on_cmd="pause")
        server.start()
        try:
            qml = f"""
import QtQuick
import Quickshell
import "music" as MusicPanel

ShellRoot {{
  property var out: ({{ actions: [] }})
  property int stage: 0

  MusicPanel.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "dashboard"
    endpointOverride: "{server.endpoint_id}"
    actionTimeoutMs: 400
    reconcileTimeoutMs: 2000
    teardownGraceMs: 100
    onActionCompleted: function(ok, outcome, actionName, errorText) {{
      out.actions.push({{ ok: ok, outcome: outcome, actionName: actionName }})
    }}
  }}

  Timer {{
    interval: 60
    repeat: true
    running: true
    onTriggered: {{
      if (stage === 0 && backend.connected) {{
        // Enqueue a hanging pause followed immediately by a valid next command
        backend.pause()
        backend.next()
        out.queuedImmediately = backend.queuedActionCount
        stage = 1
      }} else if (stage === 1 && out.actions.length >= 2 && !backend.actionBusy) {{
        out.finalQueued = backend.queuedActionCount
        backend.surfacePinned = false
        stage = 2
      }} else if (stage === 2 && !backend.watching && !backend.connected) {{
        console.log("RESULT_JSON:" + JSON.stringify(out))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 12000
    running: true
    onTriggered: {{
      out.timeoutStage = stage
      out.queued = backend.queuedActionCount
      out.actionBusy = backend.actionBusy
      console.log("RESULT_JSON:" + JSON.stringify(out))
      Qt.quit()
    }}
  }}
}}
"""
            res = _run_quickshell_harness(qml, timeout=16.0)
            self.assertNotIn("timeoutStage", res, f"Harness timed out (action stranded?): {res}")
            self.assertEqual(res["queuedImmediately"], 1)
            self.assertEqual(res["finalQueued"], 0)
            self.assertEqual(len(res["actions"]), 2)
            self.assertEqual(res["actions"][0]["actionName"], "pause")
            self.assertFalse(res["actions"][0]["ok"])
            self.assertEqual(res["actions"][0]["outcome"], "unknown")
            self.assertEqual(res["actions"][1]["actionName"], "next")
            self.assertTrue(res["actions"][1]["ok"])
            self.assertEqual(res["actions"][1]["outcome"], "ok")
            # Confirm pause was NOT blindly retried and next was executed!
            pause_cmds = [c for c in server.received_commands if c.startswith("pause")]
            next_cmds = [c for c in server.received_commands if c.startswith("next")]
            self.assertLessEqual(len(pause_cmds), 1)
            self.assertEqual(len(next_cmds), 1)
        finally:
            server.stop()

    def test_watcher_subscription_transition_blocks_stale_mutations(self) -> None:
        """Re-review Issue 1: Dashboard <-> Music watcher replacement invalidates session
        readiness immediately and rejects mutations until a validated snapshot arrives for
        the new connection generation."""
        server = MockMpdServer(kind="tcp")
        server.start()
        try:
            qml = f"""
import QtQuick
import Quickshell
import "music" as MusicPanel

ShellRoot {{
  property var out: ({{ actions: [] }})
  property int stage: 0

  MusicPanel.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "dashboard"
    mediaCardVisible: true
    endpointOverride: "{server.endpoint_id}"
    teardownGraceMs: 100
    onActionCompleted: function(ok, outcome, actionName, errorText) {{
      out.actions.push({{ ok: ok, outcome: outcome, actionName: actionName }})
    }}
  }}

  Timer {{
    interval: 50
    repeat: true
    running: true
    onTriggered: {{
      if (stage === 0 && backend.sessionReady) {{
        out.genDash1 = backend.connectionGeneration
        // Transition dashboard -> music and immediately attempt a mutation during watcher replacement
        backend.activeView = "music"
        out.readyDuringToMusic = backend.sessionReady
        out.connectedDuringToMusic = backend.connected
        out.rejectedDuringToMusic = !backend.next()
        stage = 1
      }} else if (stage === 1 && backend.sessionReady && backend.activeSubsystemsKey.indexOf("stored_playlist") >= 0) {{
        out.genMusic = backend.connectionGeneration
        out.acceptedOnMusic = backend.next()
        stage = 2
      }} else if (stage === 2 && out.actions.length >= 1) {{
        // Transition music -> dashboard and immediately attempt a mutation during watcher replacement
        backend.activeView = "dashboard"
        out.readyDuringToDash = backend.sessionReady
        out.connectedDuringToDash = backend.connected
        out.rejectedDuringToDash = !backend.previous()
        stage = 3
      }} else if (stage === 3 && backend.sessionReady && backend.activeSubsystemsKey === "player,mixer,playlist,options,update") {{
        out.genDash2 = backend.connectionGeneration
        out.acceptedOnDash2 = backend.previous()
        stage = 4
      }} else if (stage === 4 && out.actions.length >= 2) {{
        backend.surfacePinned = false
        stage = 5
      }} else if (stage === 5 && !backend.watching && !backend.connected) {{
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
      out.sessionReady = backend.sessionReady
      out.subsystems = backend.activeSubsystemsKey
      console.log("RESULT_JSON:" + JSON.stringify(out))
      Qt.quit()
    }}
  }}
}}
"""
            res = _run_quickshell_harness(qml, timeout=18.0)
            self.assertNotIn("timeoutStage", res, f"Harness timed out: {res}")
            self.assertFalse(res["readyDuringToMusic"])
            self.assertFalse(res["connectedDuringToMusic"])
            self.assertTrue(res["rejectedDuringToMusic"])
            self.assertGreater(res["genMusic"], res["genDash1"])
            self.assertTrue(res["acceptedOnMusic"])
            self.assertFalse(res["readyDuringToDash"])
            self.assertFalse(res["connectedDuringToDash"])
            self.assertTrue(res["rejectedDuringToDash"])
            self.assertGreater(res["genDash2"], res["genMusic"])
            self.assertTrue(res["acceptedOnDash2"])
            self.assertEqual([a["actionName"] for a in res["actions"]], ["next", "previous"])
            self.assertTrue(all(a["ok"] for a in res["actions"]))
            # Exactly one next and one previous reached the server (rejected transition ops never sent)
            self.assertEqual(len([c for c in server.received_commands if c == "next"]), 1)
            self.assertEqual(len([c for c in server.received_commands if c == "previous"]), 1)
        finally:
            server.stop()

    def test_rapid_consecutive_actions_preserve_completion_sequencing(self) -> None:
        """Re-review Issue 2: Rapid consecutive commands process each action's deferred
        completed() callback before dispatching the next action (zero dropped completions
        or overwritten activeActionMeta)."""
        server = MockMpdServer(kind="tcp")
        server.start()
        try:
            qml = f"""
import QtQuick
import Quickshell
import "music" as MusicPanel

ShellRoot {{
  property var out: ({{ completed: [] }})
  property int stage: 0

  MusicPanel.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "dashboard"
    endpointOverride: "{server.endpoint_id}"
    teardownGraceMs: 100
    onActionCompleted: function(ok, outcome, actionName, errorText) {{
      out.completed.push({{ ok: ok, outcome: outcome, actionName: actionName }})
    }}
  }}

  Timer {{
    interval: 50
    repeat: true
    running: true
    onTriggered: {{
      if (stage === 0 && backend.sessionReady) {{
        // Enqueue 4 rapid consecutive commands back-to-back
        out.enqueued1 = backend._enqueueCommand("cmd1_next", ["next"])
        out.enqueued2 = backend._enqueueCommand("cmd2_prev", ["previous"])
        out.enqueued3 = backend._enqueueCommand("cmd3_next", ["next"])
        out.enqueued4 = backend._enqueueCommand("cmd4_prev", ["previous"])
        stage = 1
      }} else if (stage === 1 && out.completed.length >= 4 && !backend.actionBusy) {{
        out.finalQueued = backend.queuedActionCount
        backend.surfacePinned = false
        stage = 2
      }} else if (stage === 2 && !backend.watching && !backend.connected) {{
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
      out.completedCount = out.completed.length
      out.queued = backend.queuedActionCount
      out.busy = backend.actionBusy
      console.log("RESULT_JSON:" + JSON.stringify(out))
      Qt.quit()
    }}
  }}
}}
"""
            res = _run_quickshell_harness(qml, timeout=18.0)
            self.assertNotIn("timeoutStage", res, f"Harness timed out: {res}")
            self.assertTrue(res["enqueued1"] and res["enqueued2"] and res["enqueued3"] and res["enqueued4"])
            self.assertEqual(res["finalQueued"], 0)
            self.assertEqual(
                [c["actionName"] for c in res["completed"]],
                ["cmd1_next", "cmd2_prev", "cmd3_next", "cmd4_prev"],
            )
            self.assertTrue(all(c["ok"] and c["outcome"] == "ok" for c in res["completed"]))
            seq = [c for c in server.received_commands if c in ("next", "previous")]
            self.assertEqual(seq, ["next", "previous", "next", "previous"])
        finally:
            server.stop()

    @unittest.skipUnless(MPD_BIN, "mpd binary not found")
    def test_external_queue_clear_returns_mediacard_to_empty_queue_state(self) -> None:
        """Re-review Issue 3: Clearing a previously populated queue through an independent
        real MPD client emits explicit null currentSong, clearing old track metadata and
        returning MediaCard to its empty-queue state."""
        import threading

        with tempfile.TemporaryDirectory(prefix="corner-m2-clear-") as td:
            port = _find_free_loopback_port()
            d = DisposableMpd(td, port)
            d.prepare()
            _write_silent_wav(os.path.join(d.music_dir, "AlbumA", "01-alpha.wav"), duration_sec=10.0)
            d.start()
            ep_id = f"tcp:127.0.0.1:{port}"
            marker = Path(td) / "ready_to_clear"
            try:
                with mpd.connect_discovered(endpoint_id=ep_id) as conn:
                    conn.execute("update")
                    for _ in range(30):
                        if "updating_db" not in mpd.parse_kv_pairs(conn.execute("status")):
                            break
                        time.sleep(0.05)
                    conn.execute("add", ["AlbumA/01-alpha.wav"])
                    conn.execute("play", ["0"])

                qml = f"""
import QtQuick
import Quickshell
import Quickshell.Io
import "." as Corner
import "music" as MusicPanel

ShellRoot {{
  property var out: ({{}})
  property int stage: 0

  MusicPanel.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "dashboard"
    endpointOverride: "{ep_id}"
    teardownGraceMs: 100
  }}

  FloatingWindow {{
    visible: true
    width: 420
    height: 140
    Corner.MediaCard {{
      id: card
      width: 408
      active: true
      showMedia: true
      musicBackend: backend
      playersOverride: []
    }}
  }}

  Process {{
    id: touchProc
    running: false
  }}

  Timer {{
    interval: 60
    repeat: true
    running: true
    onTriggered: {{
      if (stage === 0 && backend.sessionReady && backend.currentSong.id >= 0 && card.player) {{
        out.beforeSongId = backend.currentSong.id
        out.beforeTitle = card.player.trackTitle
        out.beforePlaylistLen = backend.status.playlistLength
        touchProc.command = ["touch", "{marker}"]
        touchProc.running = true
        stage = 1
      }} else if (stage === 1 && backend.status.playlistLength === 0 && backend.currentSong.id === -1) {{
        out.afterSongId = backend.currentSong.id
        out.afterTitle = card.player ? card.player.trackTitle : ""
        out.afterArtist = card.player ? card.player.trackArtist : ""
        out.afterVisible = card.visible
        backend.surfacePinned = false
        stage = 2
      }} else if (stage === 2 && !backend.watching && !backend.connected) {{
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
      out.songId = backend.currentSong.id
      out.title = card.player ? card.player.trackTitle : ""
      out.playlistLen = backend.status.playlistLength
      console.log("RESULT_JSON:" + JSON.stringify(out))
      Qt.quit()
    }}
  }}
}}
"""
                holder: dict = {}

                def run_qs() -> None:
                    try:
                        holder["res"] = _run_quickshell_harness(qml, timeout=18.0)
                    except Exception as exc:
                        holder["err"] = exc

                t = threading.Thread(target=run_qs, daemon=True)
                t.start()
                deadline = time.monotonic() + 10.0
                while not marker.exists() and time.monotonic() < deadline and t.is_alive():
                    time.sleep(0.05)
                self.assertTrue(marker.exists(), "Harness did not reach populated playing state")

                # Clear queue through an independent real MPD client
                with mpd.connect_discovered(endpoint_id=ep_id) as conn:
                    conn.execute("clear")

                t.join(timeout=12.0)
                self.assertNotIn("err", holder, f"Harness raised: {holder.get('err')}")
                res = holder["res"]
                self.assertNotIn("timeoutStage", res, f"Harness timed out (null currentSong not cleared?): {res}")
                self.assertGreaterEqual(res["beforeSongId"], 0)
                self.assertEqual(res["beforeTitle"], "01-alpha")
                self.assertEqual(res["beforePlaylistLen"], 1)
                self.assertEqual(res["afterSongId"], -1)
                self.assertEqual(res["afterTitle"], "Music Player Daemon")
                self.assertEqual(res["afterArtist"], "Queue is empty · Open library")
                self.assertTrue(res["afterVisible"])
            finally:
                d.stop()


if __name__ == "__main__":
    unittest.main()
