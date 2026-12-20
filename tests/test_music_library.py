#!/usr/bin/env python3
"""Headless Quickshell integration & acceptance tests for Corner v1.3.0 M5:
Library Browsing (Artists with AlbumArtist->Artist fallback, Albums List & Grid,
Folders, Genres), Breadcrumb navigation & session position retention,
Debounced global server-side search with filter chips & click-to-jump,
Bounded pagination & non-windowed overflow disclosure,
Single & multi-track Play Now / Play Next / Append with M2 handoff & 500-URI
non-truncating rejection, database idle refresh, immediate array release on close,
and staged full Bar.qml verification against real disposable MPD 0.25.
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
from tests.test_mpd_real import DisposableMpd, _find_free_loopback_port  # noqa: E402
from tests.test_music_panel import QUICKSHELL_BIN, MPD_BIN, _run_qs, _assert_clean_qml_logs  # noqa: E402


def _write_tagged_flac(path: Path, tags: dict[str, str]) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise unittest.SkipTest("ffmpeg required to generate tagged FLAC fixtures")
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg, "-y", "-loglevel", "error",
        "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono",
        "-t", "0.5",
    ]
    for k, v in tags.items():
        cmd.extend(["-metadata", f"{k}={v}"])
    cmd.append(str(path))
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10.0)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {proc.stderr}")


@unittest.skipIf(QUICKSHELL_BIN is None, "quickshell not installed")
class TestMusicLibraryM5(unittest.TestCase):
    def test_synthetic_5200_track_library_all_tabs_breadcrumbs_albums_grid_and_pagination(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            stats = srv.populate_synthetic_library(5200)
            self.assertGreaterEqual(stats["totalTracks"], 5200)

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

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    endpointOverride: {json.dumps(srv.endpoint_id)}
    teardownGraceMs: 250
    rememberPosition: true
    defaultAlbumView: "grid"
    libraryPageSize: 50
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
      let libView = findByName(panel, "musicLibraryView")
      let playlistsView = findByName(panel, "musicPlaylistsView")

      if (root.step === 0 && backend.sessionReady && !backend.queueLoading) {{
        // Step 0 -> switch to Artists tab
        backend.setSessionTab("artists")
        root.step = 1
        return
      }}

      if (root.step === 1 && !backend.libraryLoading && backend.libraryViewKind === "artists" && backend.libraryItems.length > 0) {{
        let names = backend.libraryItems.map(function(x) {{ return x.name }})
        report.artistsCount = names.length
        report.hasMiles = names.indexOf("Miles Davis") >= 0
        report.hasGnr = names.indexOf("Guns N' Roses") >= 0
        report.hasVarious = names.indexOf("Various Artists") >= 0
        // Drill into Miles Davis
        let miles = backend.libraryItems.filter(function(x) {{ return x.name === "Miles Davis" }})[0]
        panel.handleOpenLibraryItem(miles)
        root.step = 2
        return
      }}

      if (root.step === 2 && !backend.libraryLoading && backend.libraryViewKind === "albums" && backend.sessionBreadcrumbStack.length === 1) {{
        report.milesAllTracksFirst = backend.libraryItems.length > 0 && backend.libraryItems[0].kind === "all_tracks"
        report.milesAlbums = backend.libraryItems.filter(function(x) {{ return x.kind === "album" }}).map(function(x) {{ return x.name }})
        // Drill into Kind of Blue
        let kob = backend.libraryItems.filter(function(x) {{ return x.kind === "album" && x.name === "Kind of Blue" }})[0]
        panel.handleOpenLibraryItem(kob)
        root.step = 3
        return
      }}

      if (root.step === 3 && !backend.libraryLoading && backend.libraryViewKind === "tracks" && backend.sessionBreadcrumbStack.length === 2) {{
        report.kobTracks = backend.libraryItems.map(function(x) {{ return x.title }})
        // Click breadcrumb root (depth 0) -> returns to Artists root
        backend.navigateBreadcrumbTo(0)
        root.step = 4
        return
      }}

      if (root.step === 4 && !backend.libraryLoading && backend.libraryViewKind === "artists" && backend.sessionBreadcrumbStack.length === 0) {{
        report.returnedToArtistsRoot = true
        // Switch to Albums tab -> should default to Grid layout (music.albumView = "grid")
        backend.setSessionTab("albums")
        root.step = 5
        return
      }}

      if (root.step === 5 && !backend.libraryLoading && backend.libraryViewKind === "albums" && backend.libraryItems.length > 0) {{
        report.albumsCount = backend.libraryItems.length
        report.albumsInitialGrid = libView.useAlbumGrid
        let gridObj = findByName(libView, "musicAlbumGrid")
        report.gridVisible = !!(gridObj && gridObj.visible)
        // Toggle to List layout
        backend.setSessionAlbumLayout("list")
        report.albumsAfterToggleList = !libView.useAlbumGrid
        // Drill into Use Your Illusion "I" (quoted album name!)
        let uyi = backend.libraryItems.filter(function(x) {{ return x.name === 'Use Your Illusion "I"' }})[0]
        panel.handleOpenLibraryItem(uyi)
        root.step = 6
        return
      }}

      if (root.step === 6 && !backend.libraryLoading && backend.libraryViewKind === "tracks" && backend.sessionBreadcrumbStack.length === 1) {{
        report.uyiTracks = backend.libraryItems.map(function(x) {{ return x.title }})
        // Switch to Folders tab
        backend.setSessionTab("folders")
        root.step = 7
        return
      }}

      if (root.step === 7 && !backend.libraryLoading && backend.libraryViewKind === "folders" && backend.libraryItems.length > 0) {{
        let fNames = backend.libraryItems.map(function(x) {{ return x.name }})
        report.foldersHasRock = fNames.indexOf("Rock") >= 0
        report.foldersSkipsPlaylist = fNames.indexOf("Favorites") < 0
        let rockDir = backend.libraryItems.filter(function(x) {{ return x.kind === "folder" && x.name === "Rock" }})[0]
        panel.handleOpenLibraryItem(rockDir)
        root.step = 8
        return
      }}

      if (root.step === 8 && !backend.libraryLoading && backend.sessionBreadcrumbStack.length === 1 && backend.libraryItems.length > 0) {{
        let gnrDir = backend.libraryItems.filter(function(x) {{ return x.kind === "folder" && x.name === "Guns N' Roses" }})[0]
        report.rockHasGnrFolder = !!gnrDir
        // Switch to Genres tab -> Jazz -> All tracks -> test pagination!
        backend.setSessionTab("genres")
        root.step = 9
        return
      }}

      if (root.step === 9 && !backend.libraryLoading && backend.libraryViewKind === "genres" && backend.libraryItems.length > 0) {{
        let jazz = backend.libraryItems.filter(function(x) {{ return x.name === "Jazz" }})[0]
        report.genresHasJazz = !!jazz
        panel.handleOpenLibraryItem(jazz)
        root.step = 10
        return
      }}

      if (root.step === 10 && !backend.libraryLoading && backend.libraryViewKind === "albums" && backend.sessionBreadcrumbStack.length === 1) {{
        let allRow = backend.libraryItems[0]
        panel.handleOpenLibraryItem(allRow)
        root.step = 11
        return
      }}

      if (root.step === 11 && !backend.libraryLoading && backend.libraryViewKind === "tracks" && backend.libraryStart === 0 && backend.libraryItems.length === 50) {{
        report.jazzPage1Count = backend.libraryItems.length
        report.jazzPage1HasMore = backend.libraryHasMore
        report.jazzPage1FirstUri = backend.libraryItems[0].uri
        backend.fetchLibraryNextPage()
        root.step = 12
        return
      }}

      if (root.step === 12 && !backend.libraryLoading && backend.libraryStart === 50 && backend.libraryItems.length === 50) {{
        report.jazzPage2Count = backend.libraryItems.length
        report.jazzPage2FirstUri = backend.libraryItems[0].uri
        // Verify Playlists tab renders PlaylistsView (M6)
        backend.setSessionTab("playlists")
        report.playlistsViewVisible = !!(playlistsView && playlistsView.visible)
        // Return to Genres and retain position across close
        backend.setSessionTab("genres")
        root.step = 13
        return
      }}

      if (root.step === 13 && !backend.libraryLoading && backend.libraryViewKind === "genres" && backend.libraryItems.length > 0) {{
        backend.setSessionScrollOffset("genres", 72)
        // Close Music panel -> large library arrays MUST release immediately, session retained
        backend.surfacePinned = false
        report.afterCloseLibraryLen = backend.libraryItems.length
        report.afterCloseTabRemembered = backend.sessionActiveTab
        report.afterCloseLayoutRemembered = backend.effectiveAlbumLayoutMode
        report.afterCloseScrollRemembered = backend.sessionScrollOffsets.genres
        root.step = 14
        return
      }}

      if (root.step === 14 && !backend.watching) {{
        report.watcherStoppedAfterGrace = !backend.watching
        backend.rememberPosition = false
        report.afterForgetTab = backend.sessionActiveTab
        report.afterForgetLayout = backend.effectiveAlbumLayoutMode
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 18000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, timeoutStep: root.step, report: root.report, tab: backend.sessionActiveTab, vk: backend.libraryViewKind, len: backend.libraryItems.length, err: backend.libraryError }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, stdout, stderr = _run_qs(qml, timeout=25.0)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res.get("ok"), f"M5 panel browse test failed: {res}")
            rep = res["report"]
            self.assertGreater(rep["artistsCount"], 150)
            self.assertTrue(rep["hasMiles"])
            self.assertTrue(rep["hasGnr"])
            self.assertTrue(rep["hasVarious"])
            self.assertTrue(rep["milesAllTracksFirst"])
            self.assertEqual(rep["milesAlbums"], ["Kind of Blue"])
            self.assertEqual(rep["kobTracks"], ["So What", "Freddie Freeloader"])
            self.assertTrue(rep["returnedToArtistsRoot"])
            self.assertGreater(rep["albumsCount"], 300)
            self.assertTrue(rep["albumsInitialGrid"])
            self.assertTrue(rep["gridVisible"])
            self.assertTrue(rep["albumsAfterToggleList"])
            self.assertEqual(rep["uyiTracks"], ["Right Next Door to Hell", "Dust N' Bones"])
            self.assertTrue(rep["foldersHasRock"])
            self.assertTrue(rep["foldersSkipsPlaylist"])
            self.assertTrue(rep["rockHasGnrFolder"])
            self.assertTrue(rep["genresHasJazz"])
            self.assertEqual(rep["jazzPage1Count"], 50)
            self.assertTrue(rep["jazzPage1HasMore"])
            self.assertEqual(rep["jazzPage2Count"], 50)
            self.assertNotEqual(rep["jazzPage1FirstUri"], rep["jazzPage2FirstUri"])
            self.assertTrue(rep["playlistsViewVisible"])
            self.assertEqual(rep["afterCloseLibraryLen"], 0)
            self.assertEqual(rep["afterCloseTabRemembered"], "genres")
            self.assertEqual(rep["afterCloseLayoutRemembered"], "list")
            self.assertEqual(rep["afterCloseScrollRemembered"], 72)
            self.assertTrue(rep["watcherStoppedAfterGrace"])
            self.assertEqual(rep["afterForgetTab"], "queue")
            self.assertEqual(rep["afterForgetLayout"], "grid")

    def test_debounced_global_search_filters_jump_overflow_and_database_idle_refresh(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            srv.populate_synthetic_library(5200)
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
  property int searchHits: 0
  property int revBeforeDb: 0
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

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    endpointOverride: {json.dumps(srv.endpoint_id)}
    teardownGraceMs: 250
    maxNonWindowedItems: 30
    onSearchUpdated: function(q, n) {{ root.searchHits += 1 }}
  }}

  Music.Panel {{
    id: panel
    width: 448
    height: 600
    backend: backend
    viewActive: backend.surfacePinned && backend.activeView === "music"
    maxPanelHeight: 620
    searchDebounceMs: 120
    playersOverride: []
  }}

  Timer {{
    interval: 35
    repeat: true
    running: true
    onTriggered: {{
      let libView = findByName(panel, "musicLibraryView")
      let overflowBanner = findByName(libView, "libraryOverflowBanner")
      let filterRow = findByName(libView, "searchFilterRow")

      if (root.step === 0 && backend.sessionReady && !backend.queueLoading) {{
        // Trigger non-windowed item cap overflow on Artists (30 cap vs 200+ artists)
        backend.setSessionTab("artists")
        root.step = 1
        return
      }}

      if (root.step === 1 && !backend.libraryLoading && backend.libraryItems.length === 30) {{
        report.overflowTruncated = backend.libraryTruncated
        report.overflowBannerVisible = !!(overflowBanner && overflowBanner.visible)
        report.overflowWarning = backend.libraryWarning
        // Rapid typing should debounce into ONE server-side search query ("miles")
        backend.setSessionSearchQuery("m")
        backend.setSessionSearchQuery("mi")
        backend.setSessionSearchQuery("miles")
        root.step = 2
        return
      }}

      if (root.step === 2 && !backend.searchLoading && backend.searchExecutedQuery === "miles" && backend.searchTracks.length > 0) {{
        report.searchCallsCoalesced = root.searchHits
        report.searchTracksCount = backend.searchTracks.length
        report.searchArtistsNames = backend.searchArtists.map(function(x) {{ return x.name }})
        report.searchAlbumsNames = backend.searchAlbums.map(function(x) {{ return x.name }})
        report.searchFilterRowVisible = !!(filterRow && filterRow.visible)

        // Verify filter chips switch effectiveItems cleanly
        libView.searchFilter = "tracks"
        report.filterTracksCount = libView.effectiveItems.length
        libView.searchFilter = "albums"
        report.filterAlbumsCount = libView.effectiveItems.length
        libView.searchFilter = "artists"
        report.filterArtistsCount = libView.effectiveItems.length
        libView.searchFilter = "all"

        // Clear search restores underlying tab cleanly
        backend.setSessionSearchQuery("")
        report.afterClearSearchTracksLen = backend.searchTracks.length
        report.afterClearTab = backend.sessionActiveTab
        // Re-search "guns n'" and test click-to-jump into Artist breadcrumb
        backend.setSessionSearchQuery("guns n'")
        root.step = 3
        return
      }}

      if (root.step === 3 && !backend.searchLoading && backend.searchExecutedQuery === "guns n'" && backend.searchArtists.length > 0) {{
        let gnrArtist = backend.searchArtists[0]
        panel.handleJumpFromSearch(gnrArtist)
        root.step = 4
        return
      }}

      if (root.step === 4 && !backend.libraryLoading && backend.sessionSearchQuery === "" && backend.sessionActiveTab === "artists" && backend.sessionBreadcrumbStack.length === 1) {{
        report.jumpedArtistCrumb = backend.sessionBreadcrumbStack[0].label
        report.jumpedAlbums = backend.libraryItems.filter(function(x) {{ return x.kind === "album" }}).map(function(x) {{ return x.name }})
        // Close panel -> search + library arrays released
        backend.surfacePinned = false
        report.closedLibLen = backend.libraryItems.length
        report.closedSearchLen = backend.searchTracks.length
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 16000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, timeoutStep: root.step, report: root.report, sQ: backend.searchExecutedQuery, sErr: backend.searchError }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, stdout, stderr = _run_qs(qml, timeout=22.0)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res.get("ok"), f"M5 search/overflow test failed: {res}")
            rep = res["report"]
            self.assertTrue(rep["overflowTruncated"])
            self.assertTrue(rep["overflowBannerVisible"])
            self.assertIn("display cap", rep["overflowWarning"].lower())
            self.assertEqual(rep["searchCallsCoalesced"], 1)
            self.assertEqual(rep["searchTracksCount"], 3)
            self.assertIn("Miles Davis", rep["searchArtistsNames"])
            self.assertIn("Kind of Blue", rep["searchAlbumsNames"])
            self.assertTrue(rep["searchFilterRowVisible"])
            self.assertEqual(rep["filterTracksCount"], 3)
            self.assertGreaterEqual(rep["filterAlbumsCount"], 1)
            self.assertGreaterEqual(rep["filterArtistsCount"], 1)
            self.assertEqual(rep["afterClearSearchTracksLen"], 0)
            self.assertEqual(rep["afterClearTab"], "artists")
            self.assertEqual(rep["jumpedArtistCrumb"], "Guns N' Roses")
            self.assertEqual(rep["jumpedAlbums"], ['Use Your Illusion "I"'])
            self.assertEqual(rep["closedLibLen"], 0)
            self.assertEqual(rep["closedSearchLen"], 0)

            # Verify server received exactly 1 search for "miles" (debounced) + 1 for "guns n'"
            search_cmds = [args for cmd, args in srv.received_full_commands if cmd == "search"]
            self.assertEqual(len(search_cmds), 2, f"Expected 2 debounced search RPCs, got: {search_cmds}")

    def test_library_play_now_handoff_and_500_uri_rejection(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            srv.populate_synthetic_library(5200)
            srv.queue = [(10, "A.flac"), (11, "B.flac")]
            srv.next_song_id = 12
            srv.status_map.update({
                "state": "play", "song": "0", "songid": "10",
                "playlist": "4", "playlistlength": "2",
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
  property var pausedTargets: []
  property var lastAction: null
  property var report: ({{}})

  property var mockSpotify: QtObject {{
    property string dbusName: "org.mpris.MediaPlayer2.spotify"
    property string identity: "Spotify"
    property bool isPlaying: true
    property bool canControl: true
    property bool canPause: true
    function pause() {{
      root.pausedTargets = root.pausedTargets.concat(["spotify"])
      isPlaying = false
    }}
  }}

  property var mockAmbigBridge: QtObject {{
    property string dbusName: "org.mpris.MediaPlayer2.mpd"
    property string identity: "MPD on localhost:6600"
    property bool isPlaying: true
    property bool canControl: true
    property bool canPause: true
    function pause() {{
      root.pausedTargets = root.pausedTargets.concat(["ambig_mpd"])
      isPlaying = false
    }}
  }}

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    endpointOverride: {json.dumps(srv.endpoint_id)}
    teardownGraceMs: 250
    onActionCompleted: function(ok, outcome, actionName, errorText) {{
      root.lastAction = {{ ok: ok, outcome: outcome, actionName: actionName, errorText: errorText }}
    }}
  }}

  Music.Panel {{
    id: panel
    width: 448
    height: 600
    backend: backend
    viewActive: backend.surfacePinned && backend.activeView === "music"
    maxPanelHeight: 620
    playersOverride: [root.mockSpotify, root.mockAmbigBridge]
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

      if (root.step === 1 && !backend.libraryLoading && backend.libraryItems.length > 0) {{
        // Trigger container Play Now with M2 handoff (should pause Spotify, NOT ambiguous MPD bridge!)
        root.lastAction = null
        panel.playContainerNowWithHandoff({{
          kind: "album",
          album: 'Use Your Illusion "I"',
          albumArtist: "Guns N' Roses",
          artistMode: "albumartist"
        }})
        root.step = 2
        return
      }}

      if (root.step === 2 && root.lastAction !== null && !backend.actionBusy) {{
        report.containerPlayNowOk = root.lastAction.ok
        report.pausedTargets = root.pausedTargets
        // Now attempt Append on Massive Artist (520 tracks > 500 cap): MUST reject without truncating!
        root.lastAction = null
        backend.appendContainerToQueue({{
          kind: "artist",
          artist: "Massive Artist",
          artistMode: "albumartist"
        }})
        root.step = 3
        return
      }}

      if (root.step === 3 && root.lastAction !== null && !backend.actionBusy) {{
        report.oversizedOk = root.lastAction.ok
        report.oversizedError = root.lastAction.errorText
        report.bannerText = panel.bannerText
        report.bannerIsError = panel.bannerIsError
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 15000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, timeoutStep: root.step, report: root.report, lastAction: root.lastAction }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, stdout, stderr = _run_qs(qml, timeout=22.0)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res.get("ok"), f"M5 handoff/500-limit test failed: {res}")
            rep = res["report"]
            self.assertTrue(rep["containerPlayNowOk"])
            self.assertEqual(rep["pausedTargets"], ["spotify"])
            self.assertEqual([u for _sid, u in srv.queue], [
                "A.flac",
                "Rock/Guns N' Roses/Use Your Illusion/01 - Right Next Door.flac",
                "Rock/Guns N' Roses/Use Your Illusion/02 - Dust N' Bones.flac",
                "B.flac",
            ])
            self.assertFalse(rep["oversizedOk"])
            self.assertIn("500", rep["oversizedError"])
            self.assertTrue(rep["bannerIsError"])
            self.assertIn("500", rep["bannerText"])

    @unittest.skipIf(MPD_BIN is None, "mpd binary not installed")
    def test_staged_full_bar_with_real_disposable_mpd_m5_library_and_search(self) -> None:
        with tempfile.TemporaryDirectory(prefix="corner-m5-real-bar-") as td:
            port = _find_free_loopback_port()
            mpd_srv = DisposableMpd(td, port)
            mpd_srv.prepare()
            _write_tagged_flac(
                Path(mpd_srv.music_dir) / "Rock" / "Guns N' Roses" / "01-right.flac",
                {
                    "title": "Right Next Door",
                    "artist": "Guns N' Roses",
                    "album_artist": "Guns N' Roses",
                    "album": 'Use Your Illusion "I"',
                    "genre": "Rock",
                    "track": "1",
                },
            )
            _write_tagged_flac(
                Path(mpd_srv.music_dir) / "Jazz" / "Miles Davis" / "01-so-what.flac",
                {
                    "title": "So What",
                    "artist": "Miles Davis",
                    "album": "Kind of Blue",
                    "genre": "Jazz",
                    "track": "1",
                },
            )
            mpd_srv.start()
            self.addCleanup(mpd_srv.stop)

            ep_id = f"unix:{mpd_srv.unix_socket}"
            with mpd.connect_discovered(endpoint_id=ep_id) as conn:
                conn.execute("update", ())
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    st = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status", ())))
                    if st["updatingDb"] == 0:
                        check = mpd.op_browse(conn, tab="artists")
                        if any(x["name"] == "Miles Davis" for x in check["browse"]["items"]):
                            break
                    time.sleep(0.05)

            qml = f"""
import QtQuick
import Quickshell
import "." as Corner

ShellRoot {{
  id: harness
  property int step: 0
  property var report: ({{}})

  Corner.Bar {{
    id: bar
  }}

  Timer {{
    interval: 50
    repeat: true
    running: true
    onTriggered: {{
      if (!bar.scopes || bar.scopes.length === 0) return
      let sc = bar.scopes[0]
      let mb = sc.musicBackend
      if (!mb) return

      if (harness.step === 0) {{
        mb.teardownGraceMs = 250
        sc.pinned = true
        sc.view = "music"
        harness.step = 1
        return
      }}

      let mv = sc.music
      if (harness.step === 1 && mv && Math.round(mv.width) === 448 && mb.sessionReady && !mb.queueLoading) {{
        report.panelWidth = Math.round(mv.width)
        mb.setSessionTab("artists")
        harness.step = 2
        return
      }}

      if (harness.step === 2 && !mb.libraryLoading && mb.libraryViewKind === "artists" && mb.libraryItems.length > 0) {{
        report.realArtists = mb.libraryItems.map(function(x) {{ return x.name }})
        mb.setSessionSearchQuery("guns n'")
        harness.step = 3
        return
      }}

      if (harness.step === 3 && !mb.searchLoading && mb.searchExecutedQuery === "guns n'" && mb.searchTracks.length > 0) {{
        report.realSearchTrack = mb.searchTracks[0].title
        mb.playNow([mb.searchTracks[0].uri])
        harness.step = 4
        return
      }}

      if (harness.step === 4 && !mb.actionBusy && mb.status.state === "play" && mb.currentSong.title === "Right Next Door") {{
        report.playingTitle = mb.currentSong.title
        report.playingState = mb.status.state
        // Unpin surface -> arrays release immediately & watcher tears down after grace
        sc.pinned = false
        report.afterUnpinLibLen = mb.libraryItems.length
        report.afterUnpinSearchLen = mb.searchTracks.length
        harness.step = 5
        return
      }}

      if (harness.step === 5 && !mb.watching) {{
        report.watcherStopped = !mb.watching
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 18000
    running: true
    onTriggered: {{
      let sc = bar.scopes && bar.scopes.length > 0 ? bar.scopes[0] : null
      let mb = sc ? sc.musicBackend : null
      console.log("M4_RESULT:" + JSON.stringify({{
        ok: false,
        timeoutStep: harness.step,
        report: harness.report,
        ready: mb ? mb.sessionReady : false,
        state: mb && mb.status ? mb.status.state : "",
        song: mb && mb.currentSong ? mb.currentSong.title : "",
        sQ: mb ? mb.searchExecutedQuery : "",
        sErr: mb ? mb.searchError : "",
        lErr: mb ? mb.libraryError : ""
      }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, stdout, stderr = _run_qs(
                qml,
                timeout=25.0,
                stage_full_bar=True,
                extra_env={"MPD_HOST": mpd_srv.unix_socket},
            )
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res.get("ok"), f"Staged full Bar M5 real-MPD test failed: {res}")
            rep = res["report"]
            self.assertEqual(rep["panelWidth"], 448)
            self.assertIn("Guns N' Roses", rep["realArtists"])
            self.assertIn("Miles Davis", rep["realArtists"])
            self.assertEqual(rep["realSearchTrack"], "Right Next Door")
            self.assertEqual(rep["playingTitle"], "Right Next Door")
            self.assertEqual(rep["playingState"], "play")
            self.assertEqual(rep["afterUnpinLibLen"], 0)
            self.assertEqual(rep["afterUnpinSearchLen"], 0)
            self.assertTrue(rep["watcherStopped"])

    def test_database_idle_event_refreshes_active_library_view(self) -> None:
        import threading

        with MockMpdServer(kind="tcp") as srv:
            srv.populate_synthetic_library(120)

            # Background thread waits for watcher idle, adds a new artist to library, and pushes `database` idle event
            def _push_db_update() -> None:
                deadline = time.monotonic() + 10.0
                while time.monotonic() < deadline:
                    if any(c == "list" for c in srv.received_commands):
                        break
                    time.sleep(0.05)
                time.sleep(0.25)
                with srv._lock:
                    srv.library.append({
                        "file": "Synth/New Band/Fresh EP/01 - Dawn.flac",
                        "Title": "Dawn",
                        "Artist": "New Band",
                        "AlbumArtist": "New Band",
                        "Album": "Fresh EP",
                        "Genre": "Electronic",
                        "Track": "1",
                        "duration": "210.0",
                    })
                srv.push_idle_event(["database"])

            updater = threading.Thread(target=_push_db_update, daemon=True)
            updater.start()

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
  property int rev1: 0
  property var report: ({{}})

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    endpointOverride: {json.dumps(srv.endpoint_id)}
    teardownGraceMs: 250
  }}

  Timer {{
    interval: 40
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady && !backend.queueLoading) {{
        backend.setSessionTab("artists")
        root.step = 1
        return
      }}
      if (root.step === 1 && !backend.libraryLoading && backend.libraryViewKind === "artists" && backend.libraryItems.length > 0) {{
        root.rev1 = backend.libraryRevision
        report.initiallyHasNewBand = backend.libraryItems.some(function(x) {{ return x.name === "New Band" }})
        root.step = 2
        return
      }}
      if (root.step === 2 && !backend.libraryLoading && backend.libraryRevision > root.rev1) {{
        report.afterDbEventHasNewBand = backend.libraryItems.some(function(x) {{ return x.name === "New Band" }})
        report.revBefore = root.rev1
        report.revAfter = backend.libraryRevision
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 12000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, timeoutStep: root.step, report: root.report, rev: backend.libraryRevision }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, stdout, stderr = _run_qs(qml, timeout=18.0)
            updater.join(timeout=3.0)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res.get("ok"), f"Database idle refresh test failed: {res}")
            rep = res["report"]
            self.assertFalse(rep["initiallyHasNewBand"])
            self.assertTrue(rep["afterDbEventHasNewBand"])
            self.assertGreater(rep["revAfter"], rep["revBefore"])

    def test_finding2_stale_results_invalidated_during_debounce_navigation_and_delayed_responses(self) -> None:
        """Finding 2: Stale library & search results must be invalidated immediately during
        debounce/navigation/pending queries, bound to originating context, never inherit a
        newer parent context, and only retain LKG on safe same-context refreshes."""
        fail_state = {"fail_rock_refresh": False, "fail_next_genre_root": False}

        def _custom(cmd: str, args: list[str], srv: MockMpdServer):
            if cmd == "list":
                if fail_state["fail_rock_refresh"] and any("Rock" in a for a in args):
                    fail_state["fail_rock_refresh"] = False
                    fail_state["fail_next_genre_root"] = True
                    return (False, ["Transient MPD browse error"])
                if fail_state["fail_next_genre_root"] and args == ["genre"]:
                    fail_state["fail_next_genre_root"] = False
                    return (False, ["Transient MPD browse error"])
            return None

        with MockMpdServer(kind="tcp", command_delay=0.06, custom_handler=_custom) as srv:
            srv.populate_synthetic_library(180)
            import threading

            def _inject_failures() -> None:
                deadline = time.monotonic() + 12.0
                while time.monotonic() < deadline:
                    rock_hits = [args for c, args in srv.received_full_commands if c == "list" and any("Rock" in a for a in args)]
                    if rock_hits:
                        break
                    time.sleep(0.03)
                time.sleep(0.2)
                # 1. Fail same-context `database` idle refresh on Genres -> Rock (LKG Rock albums MUST remain)
                # 2. Deterministically fail the next `list genre` on navigateBreadcrumbTo(0) (stale Rock MUST be cleared)
                fail_state["fail_rock_refresh"] = True
                srv.push_idle_event(["database"])

            inj_thread = threading.Thread(target=_inject_failures, daemon=True)
            inj_thread.start()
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
  property var staleSearchArtist: null
  property var staleSearchOrigin: null
  property var staleJazzAlbum: null
  property var staleJazzOrigin: null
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
    searchDebounceMs: 250
    playersOverride: []
  }}

  Timer {{
    interval: 35
    repeat: true
    running: true
    onTriggered: {{
      let libView = findByName(panel, "musicLibraryView")

      if (root.step === 0 && backend.sessionReady && !backend.queueLoading) {{
        // 1. Run search "miles"
        backend.setSessionSearchQuery("miles")
        root.step = 1
        return
      }}

      if (root.step === 1 && backend.searchResultsCurrent && backend.searchArtists.length > 0) {{
        root.staleSearchArtist = backend.searchArtists[0]
        root.staleSearchOrigin = {{
          kind: "search",
          endpointId: backend.endpointId,
          generation: backend.connectionGeneration,
          contextKey: backend.searchResultContextKey
        }}
        // Change search query to "guns" -> MUST immediately invalidate during 250ms debounce!
        backend.setSessionSearchQuery("guns")
        report.duringDebounceSearchLen = backend.searchTracks.length
        report.duringDebounceSearchCurrent = backend.searchResultsCurrent
        report.duringDebounceEffectiveLen = libView.effectiveItems.length
        report.duringDebouncePendingFlag = panel.searchDebouncePending
        // Attempt stale jump & stale container play during debounce -> MUST be rejected!
        panel.handleJumpFromSearch(root.staleSearchArtist)
        report.staleJumpRejected = (backend.sessionSearchQuery === "guns")
        report.staleSearchPlayRejected = !backend.playContainerNow(
          {{ kind: "artist", artist: "Miles Davis", artistMode: "dec06" }},
          undefined,
          root.staleSearchOrigin
        )
        root.step = 2
        return
      }}

      if (root.step === 2 && backend.searchResultsCurrent && backend.searchExecutedQuery === "guns") {{
        report.afterGunsQuery = backend.searchExecutedQuery
        report.staleSearchPlayStillRejected = !backend.playContainerNow(
          {{ kind: "artist", artist: "Miles Davis", artistMode: "dec06" }},
          undefined,
          root.staleSearchOrigin
        )
        // Clear search and browse Genres -> Jazz
        backend.setSessionSearchQuery("")
        backend.setSessionTab("genres")
        root.step = 3
        return
      }}

      if (root.step === 3 && backend.libraryResultsCurrent && backend.libraryViewKind === "genres") {{
        let jazz = backend.libraryItems.filter(function(x) {{ return x.value === "Jazz" }})[0]
        panel.handleOpenLibraryItem(jazz)
        root.step = 4
        return
      }}

      if (root.step === 4 && backend.libraryResultsCurrent && backend.libraryViewKind === "albums" && backend.sessionBreadcrumbStack.length === 1) {{
        let kob = backend.libraryItems.filter(function(x) {{ return x.kind === "album" && x.value === "Kind of Blue" }})[0]
        root.staleJazzAlbum = kob
        root.staleJazzOrigin = {{
          kind: "library",
          endpointId: backend.endpointId,
          generation: backend.connectionGeneration,
          contextKey: backend.libraryResultContextKey
        }}
        // Rapidly switch breadcrumb up -> push Rock before Jazz actions!
        backend.navigateBreadcrumbTo(0)
        report.afterNavUpImmediateLibLen = backend.libraryItems.length
        report.afterNavUpImmediateCurrent = backend.libraryResultsCurrent
        // Stale Jazz album MUST NOT be actionable or inherit a newer parent context!
        report.staleJazzSpecIsNull = (libView.containerSpecForItem(root.staleJazzAlbum) === null)
        report.staleJazzAppendRejected = !backend.appendContainerToQueue(
          {{ kind: "album", album: "Kind of Blue", albumArtist: "Miles Davis", genre: "Jazz" }},
          root.staleJazzOrigin
        )
        root.step = 5
        return
      }}

      if (root.step === 5 && backend.libraryResultsCurrent && backend.libraryViewKind === "genres") {{
        let rock = backend.libraryItems.filter(function(x) {{ return x.value === "Rock" }})[0]
        panel.handleOpenLibraryItem(rock)
        root.step = 6
        return
      }}

      if (root.step === 6 && backend.libraryResultsCurrent && backend.libraryViewKind === "albums" && backend.sessionBreadcrumbStack[0].value === "Rock") {{
        // Even now while Rock is current, staleJazzAlbum MUST NOT inherit Rock or remain actionable!
        report.staleJazzUnderRockSpecNull = (libView.containerSpecForItem(root.staleJazzAlbum) === null)
        panel.handleOpenLibraryItem(root.staleJazzAlbum)
        report.staleJazzOpenUnderRockIgnored = (backend.sessionBreadcrumbStack.length === 1 && backend.sessionBreadcrumbStack[0].value === "Rock")
        // Verify Rock album's own containerSpec uses frozen Rock parent context
        let rockAlb = backend.libraryItems.filter(function(x) {{ return x.kind === "album" }})[0]
        let rockSpec = libView.containerSpecForItem(rockAlb)
        report.rockAlbGenre = rockSpec ? rockSpec.genre : ""
        report.rockCountBeforeDbErr = backend.libraryItems.length
        root.step = 7
        return
      }}

      if (root.step === 7 && !backend.libraryLoading && backend.libraryError !== "") {{
        // Same-context `database` idle refresh failed -> LKG Rock items MUST safely remain visible with error!
        report.sameCtxErrText = backend.libraryError
        report.sameCtxLkgPreserved = (backend.libraryItems.length === report.rockCountBeforeDbErr && backend.libraryResultsCurrent)
        // Now navigate up to Genres root (which will fail on next `list`!) -> MUST NOT keep stale Rock items!
        backend.navigateBreadcrumbTo(0)
        root.step = 8
        return
      }}

      if (root.step === 8 && !backend.libraryLoading && backend.libraryError !== "") {{
        report.newCtxErrText = backend.libraryError
        report.newCtxStaleCleared = (backend.libraryItems.length === 0 && !backend.libraryResultsCurrent && libView.effectiveItems.length === 0)
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 18000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, timeoutStep: root.step, report: root.report, sQ: backend.searchExecutedQuery, lCur: backend.libraryResultsCurrent, sCur: backend.searchResultsCurrent, lErr: backend.libraryError }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, stdout, stderr = _run_qs(qml, timeout=24.0)
            inj_thread.join(timeout=3.0)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res.get("ok"), f"Finding 2 stale-results test failed: {res}")
            rep = res["report"]
            self.assertEqual(rep["duringDebounceSearchLen"], 0)
            self.assertFalse(rep["duringDebounceSearchCurrent"])
            self.assertEqual(rep["duringDebounceEffectiveLen"], 0)
            self.assertTrue(rep["duringDebouncePendingFlag"])
            self.assertTrue(rep["staleJumpRejected"])
            self.assertTrue(rep["staleSearchPlayRejected"])
            self.assertEqual(rep["afterGunsQuery"], "guns")
            self.assertTrue(rep["staleSearchPlayStillRejected"])
            self.assertEqual(rep["afterNavUpImmediateLibLen"], 0)
            self.assertFalse(rep["afterNavUpImmediateCurrent"])
            self.assertTrue(rep["staleJazzSpecIsNull"])
            self.assertTrue(rep["staleJazzAppendRejected"])
            self.assertTrue(rep["staleJazzUnderRockSpecNull"])
            self.assertTrue(rep["staleJazzOpenUnderRockIgnored"])
            self.assertEqual(rep["rockAlbGenre"], "Rock")
            self.assertIn("Transient", rep["sameCtxErrText"])
            self.assertTrue(rep["sameCtxLkgPreserved"])
            self.assertIn("Transient", rep["newCtxErrText"])
            self.assertTrue(rep["newCtxStaleCleared"])
            # Confirm zero `addid` mutations slipped through from any stale action!
            self.assertNotIn("addid", srv.received_commands)

    def test_finding3_exact_long_shared_prefix_identifiers_in_quickshell(self) -> None:
        """Finding 3: Two distinct >280-char Unicode/quoted albums sharing identical
        260-char truncated display prefixes must drill down and play independently."""
        with MockMpdServer(kind="tcp") as srv:
            shared = "Symphony No. 9 'Choral' \"Live\" — Café René " + ("Z" * 235)
            alb1 = shared + " [Vol 1]"
            alb2 = shared + " [Vol 2]"
            art = "Orchester 'München' \"Live\" " + ("Q" * 240)
            srv.library = [
                {
                    "file": "Classical/Vol1/01.flac",
                    "Title": "Vol 1 Track",
                    "Artist": art,
                    "AlbumArtist": art,
                    "Album": alb1,
                    "Genre": "Classical",
                    "Track": "1",
                    "duration": "300.0",
                },
                {
                    "file": "Classical/Vol2/01.flac",
                    "Title": "Vol 2 Track",
                    "Artist": art,
                    "AlbumArtist": art,
                    "Album": alb2,
                    "Genre": "Classical",
                    "Track": "1",
                    "duration": "320.0",
                },
            ]
            srv.queue = []
            srv.status_map.update({"state": "stop", "playlist": "1", "playlistlength": "0"})
            srv.status_map.pop("song", None)
            srv.status_map.pop("songid", None)
            srv.current_song = {}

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
  property var lastAction: null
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

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    endpointOverride: {json.dumps(srv.endpoint_id)}
    teardownGraceMs: 250
    onActionCompleted: function(ok, outcome, actionName, errorText) {{
      root.lastAction = {{ ok: ok, outcome: outcome, actionName: actionName, errorText: errorText }}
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
      let libView = findByName(panel, "musicLibraryView")

      if (root.step === 0 && backend.sessionReady && !backend.queueLoading) {{
        backend.setSessionTab("albums")
        root.step = 1
        return
      }}

      if (root.step === 1 && backend.libraryResultsCurrent && backend.libraryItems.length === 2) {{
        let it1 = backend.libraryItems[0]
        let it2 = backend.libraryItems[1]
        report.displayNamesEqual = (it1.displayName === it2.displayName)
        report.displayNameBounded = (it1.displayName.length === 256)
        report.valuesDistinct = (it1.value !== it2.value)
        report.value2EndsWithVol2 = it2.value.indexOf("[Vol 2]") > 250
        // Drill into Vol 2 -> must resolve ONLY Vol 2 Track!
        panel.handleOpenLibraryItem(it2)
        root.step = 2
        return
      }}

      if (root.step === 2 && backend.libraryResultsCurrent && backend.libraryViewKind === "tracks") {{
        report.vol2Tracks = backend.libraryItems.map(function(x) {{ return x.uri }})
        // Play container from breadcrumb (Play All on Vol 2)
        root.lastAction = null
        panel.playContainerNowWithHandoff(panel.activeContainerSpec)
        root.step = 3
        return
      }}

      if (root.step === 3 && root.lastAction !== null && !backend.actionBusy) {{
        report.playVol2Ok = root.lastAction.ok
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 14000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, timeoutStep: root.step, report: root.report, err: backend.libraryError }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, stdout, stderr = _run_qs(qml, timeout=20.0)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res.get("ok"), f"Finding 3 Quickshell long-ID test failed: {res}")
            rep = res["report"]
            self.assertTrue(rep["displayNamesEqual"])
            self.assertTrue(rep["displayNameBounded"])
            self.assertTrue(rep["valuesDistinct"])
            self.assertTrue(rep["value2EndsWithVol2"])
            self.assertEqual(rep["vol2Tracks"], ["Classical/Vol2/01.flac"])
            self.assertTrue(rep["playVol2Ok"])
            self.assertEqual([u for _sid, u in srv.queue], ["Classical/Vol2/01.flac"])

    def test_finding4_remembered_pagination_and_scroll_position_across_close_reopen(self) -> None:
        """Finding 4: Closing & reopening the panel with rememberPosition=true must restore
        the exact remembered page BEFORE applying the remembered scroll offset across Library,
        Search, and Queue, while still releasing large arrays immediately on close, and
        honoring rememberPosition=false."""
        with MockMpdServer(kind="tcp") as srv:
            srv.populate_synthetic_library(1200)
            # Preload 120 queue tracks so Queue also spans multiple 50-item pages
            srv.queue = [(100 + i, f"Track/{i:03d}.flac") for i in range(120)]
            srv.next_song_id = 300
            srv.status_map.update({
                "state": "stop", "playlist": "2", "playlistlength": "120",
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

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    endpointOverride: {json.dumps(srv.endpoint_id)}
    teardownGraceMs: 2000
    rememberPosition: true
    queuePageSize: 50
    libraryPageSize: 50
  }}

  Music.Panel {{
    id: panel
    width: 448
    height: 600
    backend: backend
    viewActive: backend.surfacePinned && backend.activeView === "music"
    maxPanelHeight: 620
    searchDebounceMs: 60
    playersOverride: []
  }}

  Timer {{
    interval: 45
    repeat: true
    running: true
    onTriggered: {{
      let qView = findByName(panel, "musicQueueView")
      let libView = findByName(panel, "musicLibraryView")

      // --- Part A: Queue page 2 + scroll restore across close/reopen ---
      if (root.step === 0 && backend.sessionReady && backend.queueItems.length === 50 && backend.queueStart === 0) {{
        backend.fetchQueueNextPage()
        root.step = 1
        return
      }}

      if (root.step === 1 && !backend.queueLoading && backend.queueStart === 50 && backend.queueItems.length === 50) {{
        backend.setSessionScrollOffset("queue", 160)
        // Close panel -> arrays MUST release immediately, sessionPageStarts.queue stays 50!
        backend.surfacePinned = false
        report.queueCloseArrayLen = backend.queueItems.length
        report.queueCloseSavedStart = backend.sessionPageStartFor("queue")
        report.queueCloseSavedScroll = backend.sessionScrollOffsets.queue
        // Reopen within grace period -> must fetch page 50 and restore scroll ~160!
        backend.surfacePinned = true
        root.step = 2
        return
      }}

      if (root.step === 2 && !backend.queueLoading && backend.queueStart === 50 && backend.queueItems.length === 50 && !qView.pendingScrollRestore) {{
        report.queueRestoredStart = backend.queueStart
        report.queueRestoredScrollY = Math.round(qView.listContentY)

        // --- Part B: Library (Genres -> Jazz -> All tracks) page 2 + scroll restore ---
        backend.setSessionTab("genres")
        root.step = 3
        return
      }}

      if (root.step === 3 && backend.libraryResultsCurrent && backend.libraryViewKind === "genres") {{
        let jazz = backend.libraryItems.filter(function(x) {{ return x.value === "Jazz" }})[0]
        panel.handleOpenLibraryItem(jazz)
        root.step = 4
        return
      }}

      if (root.step === 4 && backend.libraryResultsCurrent && backend.libraryViewKind === "albums") {{
        panel.handleOpenLibraryItem(backend.libraryItems[0]) // All tracks
        root.step = 5
        return
      }}

      if (root.step === 5 && backend.libraryResultsCurrent && backend.libraryViewKind === "tracks" && backend.libraryStart === 0) {{
        backend.fetchLibraryNextPage()
        root.step = 6
        return
      }}

      if (root.step === 6 && backend.libraryResultsCurrent && backend.libraryStart === 50 && backend.libraryItems.length === 50) {{
        backend.setSessionScrollOffset("genres", 180)
        backend.surfacePinned = false
        report.libCloseArrayLen = backend.libraryItems.length
        report.libCloseSavedStart = backend.sessionPageStartFor("genres")
        backend.surfacePinned = true
        root.step = 7
        return
      }}

      if (root.step === 7 && backend.libraryResultsCurrent && backend.libraryStart === 50 && backend.libraryItems.length === 50 && !libView.pendingScrollRestore) {{
        report.libRestoredStart = backend.libraryStart
        report.libRestoredScrollY = Math.round(libView.listContentY)

        // --- Part C: Search page 2 + scroll restore ---
        backend.setSessionSearchQuery("Song")
        root.step = 8
        return
      }}

      if (root.step === 8 && backend.searchResultsCurrent && backend.searchStart === 0 && backend.searchHasMore) {{
        backend.fetchSearchNextPage()
        root.step = 9
        return
      }}

      if (root.step === 9 && backend.searchResultsCurrent && backend.searchStart === 50 && backend.searchTracks.length === 50) {{
        backend.setSessionScrollOffset("search", 200)
        backend.surfacePinned = false
        report.searchCloseArrayLen = backend.searchTracks.length
        report.searchCloseSavedStart = backend.sessionPageStartFor("search")
        backend.surfacePinned = true
        root.step = 10
        return
      }}

      if (root.step === 10 && backend.searchResultsCurrent && backend.searchStart === 50 && backend.searchTracks.length === 50 && !libView.pendingScrollRestore) {{
        report.searchRestoredStart = backend.searchStart
        report.searchRestoredScrollY = Math.round(libView.listContentY)

        // --- Part D: rememberPosition = false resets pageStarts, scrollOffsets, tab, breadcrumbs, search ---
        backend.rememberPosition = false
        backend.surfacePinned = false
        report.forgetTab = backend.sessionActiveTab
        report.forgetSearch = backend.sessionSearchQuery
        report.forgetQueueStart = backend.sessionPageStartFor("queue")
        report.forgetGenresStart = backend.sessionPageStartFor("genres")
        report.forgetSearchStart = backend.sessionPageStartFor("search")
        report.forgetScrollKeys = Object.keys(backend.sessionScrollOffsets || ({{}}))
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 20000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, timeoutStep: root.step, report: root.report, qStart: backend.queueStart, lStart: backend.libraryStart, sStart: backend.searchStart }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, stdout, stderr = _run_qs(qml, timeout=26.0)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res.get("ok"), f"Finding 4 pagination/scroll restore test failed: {res}")
            rep = res["report"]
            self.assertEqual(rep["queueCloseArrayLen"], 0)
            self.assertEqual(rep["queueCloseSavedStart"], 50)
            self.assertEqual(rep["queueCloseSavedScroll"], 160)
            self.assertEqual(rep["queueRestoredStart"], 50)
            self.assertGreaterEqual(rep["queueRestoredScrollY"], 150)

            self.assertEqual(rep["libCloseArrayLen"], 0)
            self.assertEqual(rep["libCloseSavedStart"], 50)
            self.assertEqual(rep["libRestoredStart"], 50)
            self.assertGreaterEqual(rep["libRestoredScrollY"], 170)

            self.assertEqual(rep["searchCloseArrayLen"], 0)
            self.assertEqual(rep["searchCloseSavedStart"], 50)
            self.assertEqual(rep["searchRestoredStart"], 50)
            self.assertGreaterEqual(rep["searchRestoredScrollY"], 190)

            self.assertEqual(rep["forgetTab"], "queue")
            self.assertEqual(rep["forgetSearch"], "")
            self.assertEqual(rep["forgetQueueStart"], 0)
            self.assertEqual(rep["forgetGenresStart"], 0)
            self.assertEqual(rep["forgetSearchStart"], 0)
            self.assertEqual(rep["forgetScrollKeys"], [])

    def test_rereview_artistless_album_search_drilldown_and_container_play(self) -> None:
        """Re-review Issue 1 end-to-end in Quickshell: untagged album sharing title with
        tagged albums browses, jumps from search, and plays strictly the untagged track."""
        with MockMpdServer(kind="tcp") as srv:
            srv.native_albumartist_fallback = False
            srv.library = [
                {
                    "file": "Hits/queen.flac",
                    "Title": "Bohemian Rhapsody",
                    "Artist": "Queen",
                    "AlbumArtist": "Queen",
                    "Album": "Greatest Hits",
                    "Genre": "Rock",
                    "Track": "1",
                    "duration": "355.0",
                },
                {
                    "file": "Hits/untagged.flac",
                    "Title": "Mystery Track",
                    "Artist": "",
                    "AlbumArtist": "",
                    "Album": "Greatest Hits",
                    "Genre": "Rock",
                    "Track": "1",
                    "duration": "180.0",
                },
            ]
            srv.queue = []
            srv.status_map.update({"state": "stop", "playlist": "1", "playlistlength": "0"})
            srv.status_map.pop("song", None)
            srv.status_map.pop("songid", None)
            srv.current_song = {}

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
  property var lastAction: null
  property var report: ({{}})

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    endpointOverride: {json.dumps(srv.endpoint_id)}
    teardownGraceMs: 250
    onActionCompleted: function(ok, outcome, actionName, errorText) {{
      root.lastAction = {{ ok: ok, outcome: outcome, actionName: actionName, errorText: errorText }}
    }}
  }}

  Music.Panel {{
    id: panel
    width: 448
    height: 600
    backend: backend
    viewActive: backend.surfacePinned && backend.activeView === "music"
    maxPanelHeight: 620
    searchDebounceMs: 40
    playersOverride: []
  }}

  Timer {{
    interval: 40
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady && !backend.queueLoading) {{
        backend.setSessionSearchQuery("greatest hits")
        root.step = 1
        return
      }}

      if (root.step === 1 && backend.searchResultsCurrent && backend.searchAlbums.length === 2) {{
        let untagged = backend.searchAlbums.filter(function(a) {{ return a.artist === "" }})[0]
        report.searchUntaggedMode = untagged ? untagged.artistMode : ""
        // Jump from search into the artist-less Greatest Hits album
        panel.handleJumpFromSearch(untagged)
        root.step = 2
        return
      }}

      if (root.step === 2 && backend.libraryResultsCurrent && backend.libraryViewKind === "tracks") {{
        report.drilledUris = backend.libraryItems.map(function(x) {{ return x.uri }})
        // Play container from breadcrumb (must play ONLY Hits/untagged.flac!)
        root.lastAction = null
        panel.playContainerNowWithHandoff(panel.activeContainerSpec)
        root.step = 3
        return
      }}

      if (root.step === 3 && root.lastAction !== null && !backend.actionBusy) {{
        report.playUntaggedOk = root.lastAction.ok
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 14000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, timeoutStep: root.step, report: root.report, lErr: backend.libraryError }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, stdout, stderr = _run_qs(qml, timeout=20.0)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res.get("ok"), f"Artist-less album Quickshell test failed: {res}")
            rep = res["report"]
            self.assertEqual(rep["searchUntaggedMode"], "untagged")
            self.assertEqual(rep["drilledUris"], ["Hits/untagged.flac"])
            self.assertTrue(rep["playUntaggedOk"])
            self.assertEqual([u for _sid, u in srv.queue], ["Hits/untagged.flac"])

    def test_empty_page_recovery_preserves_count_unavailable_warning_without_page0_reset(self) -> None:
        """Explicit count_unavailable/truncation empty pages must preserve their warning
        and offset without triggering an automatic page-zero reset, while ordinary
        shrunk-library empty pages still recover cleanly to page 0."""
        deny_count_flag = {"deny": True}

        def _custom(cmd: str, _args: list[str], _srv: MockMpdServer):
            if cmd == "count" and deny_count_flag["deny"]:
                return (False, ['you don\'t have permission for "count"'])
            return None

        with MockMpdServer(kind="tcp", custom_handler=_custom) as srv:
            srv.native_albumartist_fallback = False
            srv.library = [
                {
                    "file": "Mixed/E1.flac",
                    "Title": "Explicit One",
                    "Artist": "MixedArtist",
                    "AlbumArtist": "MixedArtist",
                    "Album": "Alb1",
                    "Genre": "Jazz",
                    "Track": "1",
                    "duration": "120.0",
                },
                {
                    "file": "Mixed/F1.flac",
                    "Title": "Fallback One",
                    "Artist": "MixedArtist",
                    "AlbumArtist": "",
                    "Album": "Alb2",
                    "Genre": "Jazz",
                    "Track": "1",
                    "duration": "120.0",
                },
            ]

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
  property int revCount: 0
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

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    endpointOverride: {json.dumps(srv.endpoint_id)}
    teardownGraceMs: 250
    onLibraryUpdated: function(tab, vk, cnt) {{ root.revCount += 1 }}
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
      let libView = findByName(panel, "musicLibraryView")
      let banner = findByName(libView, "libraryOverflowBanner")

      if (root.step === 0 && backend.sessionReady && !backend.queueLoading) {{
        // Jump to MixedArtist -> All tracks (dec06) and request start=70000 (> 2^16 probe horizon) with count denied!
        backend.sessionActiveTab = "artists"
        backend.setSessionBreadcrumbs([
          {{ kind: "artist", value: "MixedArtist", label: "MixedArtist", artistMode: "dec06" }},
          {{ kind: "all_tracks", value: "all", label: "All tracks" }}
        ])
        backend.fetchLibraryView(70000, 50)
        root.step = 1
        return
      }}

      if (root.step === 1 && !backend.libraryLoading && backend.libraryResultsCurrent) {{
        report.countUnavailStart = backend.libraryStart
        report.countUnavailTruncated = backend.libraryTruncated
        report.countUnavailWarning = backend.libraryWarning
        report.countUnavailItemsLen = backend.libraryItems.length
        report.countUnavailBannerVisible = !!(banner && banner.visible)
        report.countUnavailRevCount = root.revCount
        // Now test an ordinary non-truncated out-of-range page (start=50 on a 2-track album with albumartist mode)
        // -> MUST auto-recover cleanly to page 0!
        backend.setSessionBreadcrumbs([
          {{ kind: "artist", value: "MixedArtist", label: "MixedArtist", artistMode: "albumartist" }},
          {{ kind: "all_tracks", value: "all", label: "All tracks" }}
        ])
        backend.fetchLibraryView(50, 50)
        root.step = 2
        return
      }}

      if (root.step === 2 && !backend.libraryLoading && backend.libraryResultsCurrent && backend.libraryStart === 0 && backend.libraryItems.length === 1) {{
        report.shrunkRecoveredStart = backend.libraryStart
        report.shrunkRecoveredCount = backend.libraryItems.length
        report.shrunkRecoveredTruncated = backend.libraryTruncated
        console.log("M4_RESULT:" + JSON.stringify({{ ok: true, report: report }}))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    interval: 14000
    running: true
    onTriggered: {{
      console.log("M4_RESULT:" + JSON.stringify({{ ok: false, timeoutStep: root.step, report: root.report, lStart: backend.libraryStart, lTrunc: backend.libraryTruncated, lWarn: backend.libraryWarning }}))
      Qt.quit()
    }}
  }}
}}
"""
            res, stdout, stderr = _run_qs(qml, timeout=20.0)
            _assert_clean_qml_logs(self, stdout, stderr)
            self.assertTrue(res.get("ok"), f"Empty-page recovery guard test failed: {res}")
            rep = res["report"]
            self.assertEqual(rep["countUnavailStart"], 70000)
            self.assertTrue(rep["countUnavailTruncated"])
            self.assertIn("count", rep["countUnavailWarning"].lower())
            self.assertEqual(rep["countUnavailItemsLen"], 0)
            self.assertTrue(rep["countUnavailBannerVisible"])
            self.assertEqual(rep["countUnavailRevCount"], 1)
            self.assertEqual(rep["shrunkRecoveredStart"], 0)
            self.assertEqual(rep["shrunkRecoveredCount"], 1)
            self.assertFalse(rep["shrunkRecoveredTruncated"])


if __name__ == "__main__":
    unittest.main()
