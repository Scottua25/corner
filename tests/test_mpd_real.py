#!/usr/bin/env python3
"""Disposable, completely isolated real-MPD integration tests (M1).

Spawns a temporary `mpd --no-daemon <temp_mpd.conf>` with isolated music,
playlist, database, state, Unix socket, ephemeral loopback TCP port, and
`type "null"` audio outputs. Never touches the user's real MPD service,
configuration, library, queue, playlists, or audio devices.
"""

from __future__ import annotations

import json
import os
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import wave

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from music import mpd_client as mpd  # noqa: E402

CLIENT_SCRIPT = os.path.join(REPO_ROOT, "music", "mpd_client.py")
MPD_BINARY = shutil.which("mpd")


def _readline_with_timeout(proc: subprocess.Popen[str], timeout: float = 5.0) -> str:
    assert proc.stdout is not None
    fd = proc.stdout.fileno()
    deadline = time.monotonic() + timeout
    buf = bytearray()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"Timed out waiting for subprocess stdout line after {timeout}s")
        ready, _, _ = select.select([fd], [], [], remaining)
        if not ready:
            continue
        ch = os.read(fd, 1)
        if not ch:
            return buf.decode("utf-8", errors="replace")
        buf.extend(ch)
        if ch == b"\n":
            return buf.decode("utf-8", errors="replace")


def _find_free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _write_silent_wav(path: str, duration_sec: float = 0.5, sample_rate: int = 8000) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    nframes = int(duration_sec * sample_rate)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * nframes)


class DisposableMpd:
    """Context manager running an isolated real `mpd --no-daemon` instance."""

    def __init__(self, temp_dir: str, port: int) -> None:
        self.temp_dir = temp_dir
        self.port = port
        self.music_dir = os.path.join(temp_dir, "music")
        self.playlist_dir = os.path.join(temp_dir, "playlists")
        self.db_file = os.path.join(temp_dir, "database")
        self.state_file = os.path.join(temp_dir, "state")
        self.pid_file = os.path.join(temp_dir, "mpd.pid")
        self.log_file = os.path.join(temp_dir, "mpd.log")
        self.unix_socket = os.path.join(temp_dir, "mpd.sock")
        self.conf_path = os.path.join(temp_dir, "mpd.conf")
        self.proc: subprocess.Popen[str] | None = None

    def prepare(self) -> None:
        os.makedirs(self.music_dir, exist_ok=True)
        os.makedirs(self.playlist_dir, exist_ok=True)
        _write_silent_wav(os.path.join(self.music_dir, "AlbumA", "01-alpha.wav"))
        _write_silent_wav(os.path.join(self.music_dir, "AlbumA", "02-beta.wav"))
        conf = f'''
music_directory "{self.music_dir}"
playlist_directory "{self.playlist_dir}"
db_file "{self.db_file}"
state_file "{self.state_file}"
pid_file "{self.pid_file}"
log_file "{self.log_file}"
bind_to_address "{self.unix_socket}"
bind_to_address "127.0.0.1"
port "{self.port}"
auto_update "no"

audio_output {{
    type "null"
    name "Null Software"
    mixer_type "software"
}}

audio_output {{
    type "null"
    name "Null BitPerfect"
    mixer_type "none"
    enabled "no"
}}
'''
        with open(self.conf_path, "w", encoding="utf-8") as fh:
            fh.write(conf.strip() + "\n")

    def start(self) -> None:
        assert MPD_BINARY is not None
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": self.temp_dir,
            "XDG_CONFIG_HOME": os.path.join(self.temp_dir, "xdg-config"),
            "XDG_STATE_HOME": os.path.join(self.temp_dir, "xdg-state"),
            "XDG_CACHE_HOME": os.path.join(self.temp_dir, "xdg-cache"),
            "XDG_RUNTIME_DIR": os.path.join(self.temp_dir, "xdg-runtime"),
        }
        os.makedirs(env["XDG_RUNTIME_DIR"], mode=0o700, exist_ok=True)
        self.proc = subprocess.Popen(
            [MPD_BINARY, "--no-daemon", self.conf_path],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                stderr = self.proc.stderr.read() if self.proc.stderr else ""
                raise RuntimeError(f"Disposable mpd exited early ({self.proc.returncode}): {stderr}")
            if os.path.exists(self.unix_socket):
                try:
                    ep = mpd.parse_mpd_host(self.unix_socket)
                    with mpd.MpdConnection(ep, connect_timeout=0.5) as conn:
                        conn.execute("status")
                    return
                except mpd.MpdError:
                    pass
            time.sleep(0.05)
        raise RuntimeError("Timed out waiting for disposable mpd to listen")

    def stop(self) -> None:
        if self.proc is not None:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=2.0)
            if self.proc.stderr is not None:
                self.proc.stderr.close()
            self.proc = None


@unittest.skipIf(MPD_BINARY is None, "mpd binary not installed")
class TestRealMpdM1(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="corner-mpd-real-")
        self.addCleanup(self._td.cleanup)
        self.port = _find_free_loopback_port()
        self.mpd_srv = DisposableMpd(self._td.name, self.port)
        self.addCleanup(self.mpd_srv.stop)
        self.mpd_srv.prepare()
        self.mpd_srv.start()

    def _wait_db_ready(self, ep: mpd.Endpoint, timeout: float = 5.0) -> None:
        with mpd.MpdConnection(ep) as conn:
            conn.execute("update")
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                st = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))
                if st["updatingDb"] == 0:
                    return
                time.sleep(0.05)
        raise AssertionError(f"Timed out waiting for disposable MPD database update after {timeout}s")

    def test_unix_socket_and_loopback_tcp_and_capabilities(self) -> None:
        unix_ep = mpd.parse_mpd_host(self.mpd_srv.unix_socket)
        tcp_ep = mpd.parse_mpd_host("127.0.0.1", str(self.port))

        for ep in (unix_ep, tcp_ep):
            with mpd.MpdConnection(ep) as conn:
                self.assertGreaterEqual(conn.protocol_version, (0, 23, 0))
                caps = conn.probe_capabilities()
                self.assertTrue(caps["capabilities"]["addid"])
                self.assertTrue(caps["capabilities"]["playid"])
                self.assertTrue(caps["capabilities"]["moveid"])
                self.assertTrue(caps["capabilities"]["deleteid"])
                self.assertTrue(caps["capabilities"]["prioid"])
                self.assertTrue(caps["capabilities"]["outputs"])
                self.assertTrue(caps["capabilities"]["readpicture"])
                self.assertTrue(caps["capabilities"]["albumart"])
                outputs = mpd.normalize_outputs(conn.execute("outputs"))
                names = [o["name"] for o in outputs]
                self.assertIn("Null Software", names)
                self.assertIn("Null BitPerfect", names)

    def test_real_mpd_non_transactional_partial_command_list(self) -> None:
        ep = mpd.parse_mpd_host(self.mpd_srv.unix_socket)
        self._wait_db_ready(ep)
        with mpd.MpdConnection(ep) as conn:
            conn.execute("clear")
            res = conn.execute_batch([
                ("addid", ("AlbumA/01-alpha.wav",)),
                ("addid", ("AlbumA/does-not-exist.wav",)),
                ("addid", ("AlbumA/02-beta.wav",)),
            ])
            self.assertFalse(res["ok"])
            self.assertEqual(res["outcome"], "partial")
            self.assertEqual(res["completedCount"], 1)
            self.assertEqual(res["failedIndex"], 1)
            self.assertFalse(res["retrySafe"])

            # Authoritative queue confirms first addid stayed committed (not rolled back)
            st = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))
            self.assertEqual(st["playlistLength"], 1)

    def test_real_mpd_watch_external_sync_disconnect_reconnect_and_sigterm(self) -> None:
        unix_id = f"unix:{self.mpd_srv.unix_socket}"
        proc = subprocess.Popen(
            [sys.executable, CLIENT_SCRIPT, "watch", "--endpoint", unix_id, "--generation", "1"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            snap = json.loads(_readline_with_timeout(proc, 5.0))
            self.assertEqual(snap["type"], "snapshot")
            self.assertEqual(snap["endpoint"]["id"], unix_id)
            self.assertEqual(snap["connectionGeneration"], 1)

            # Mutate via an independent second client connection over loopback TCP
            tcp_ep = mpd.parse_mpd_host("127.0.0.1", str(self.port))
            with mpd.MpdConnection(tcp_ep) as ext:
                ext.execute("random", (1,))

            changed = json.loads(_readline_with_timeout(proc, 5.0))
            self.assertEqual(changed["type"], "changed")
            self.assertIn("options", changed["subsystems"])
            self.assertTrue(changed["status"]["random"])

            # Terminate real mpd -> watch emits disconnected and exits cleanly
            self.mpd_srv.stop()
            disc = json.loads(_readline_with_timeout(proc, 5.0))
            self.assertEqual(disc["type"], "disconnected")
            rc = proc.wait(timeout=3.0)
            self.assertEqual(rc, 1)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=2.0)
            if proc.stdout is not None:
                proc.stdout.close()
            if proc.stderr is not None:
                proc.stderr.close()

        # Restart disposable real mpd and verify reconnection + clean SIGTERM teardown
        self.mpd_srv.start()
        proc2 = subprocess.Popen(
            [sys.executable, CLIENT_SCRIPT, "watch", "--endpoint", unix_id, "--generation", "2"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            snap2 = json.loads(_readline_with_timeout(proc2, 5.0))
            self.assertEqual(snap2["type"], "snapshot")
            self.assertEqual(snap2["connectionGeneration"], 2)

            t0 = time.monotonic()
            proc2.send_signal(signal.SIGTERM)
            rc2 = proc2.wait(timeout=2.0)
            self.assertEqual(rc2, 0)
            self.assertLess(time.monotonic() - t0, 1.5)
        finally:
            if proc2.poll() is None:
                proc2.kill()
                proc2.wait(timeout=2.0)
            if proc2.stdout is not None:
                proc2.stdout.close()
            if proc2.stderr is not None:
                proc2.stderr.close()


@unittest.skipIf(MPD_BINARY is None, "mpd binary not installed")
class TestRealMpdM4(unittest.TestCase):
    """Real disposable MPD 0.25 verification of all M4 queue, playback-mode,
    prioid, stale-revision, external-client sync, and safe save semantics."""

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="corner-mpd-real-m4-")
        self.addCleanup(self._td.cleanup)
        self.port = _find_free_loopback_port()
        self.mpd_srv = DisposableMpd(self._td.name, self.port)
        self.addCleanup(self.mpd_srv.stop)
        self.mpd_srv.prepare()
        for name in ("A.wav", "B.wav", "C.wav", "D.wav", "X.wav", "X1.wav", "X2.wav", "X3.wav"):
            _write_silent_wav(os.path.join(self.mpd_srv.music_dir, "Queue", name), duration_sec=3.0)
        for name in ("short_A.wav", "short_B.wav", "short_C.wav", "short_X.wav"):
            _write_silent_wav(os.path.join(self.mpd_srv.music_dir, "Short", name), duration_sec=0.35)
        self.mpd_srv.start()
        self.unix_ep = mpd.parse_mpd_host(self.mpd_srv.unix_socket)
        self.tcp_ep = mpd.parse_mpd_host("127.0.0.1", str(self.port))
        with mpd.MpdConnection(self.unix_ep) as conn:
            conn.execute("update")
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                st = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))
                if st["updatingDb"] == 0:
                    break
                time.sleep(0.05)

    def _queue_uris(self, conn: mpd.MpdConnection) -> list[str]:
        return [mpd.normalize_song(r)["uri"] for r in mpd.parse_records(conn.execute("playlistinfo"), ("file",))]

    def _queue_songs(self, conn: mpd.MpdConnection) -> list[dict]:
        return [mpd.normalize_song(r) for r in mpd.parse_records(conn.execute("playlistinfo"), ("file",))]

    def _reset_abcd(self, conn: mpd.MpdConnection, prefix: str = "Queue") -> dict[str, int]:
        conn.execute("stop")
        conn.execute("clear")
        conn.execute("random", (0,))
        conn.execute("repeat", (0,))
        conn.execute("single", (0,))
        conn.execute("consume", (0,))
        ids: dict[str, int] = {}
        names = ("A.wav", "B.wav", "C.wav", "D.wav") if prefix == "Queue" else ("short_A.wav", "short_B.wav", "short_C.wav")
        for nm in names:
            uri = f"{prefix}/{nm}"
            ids[nm] = int(mpd.parse_kv_pairs(conn.execute("addid", (uri,)))["Id"])
        return ids

    def test_all_ten_play_now_scenarios_and_actual_sequential_advancement(self) -> None:
        with mpd.MpdConnection(self.unix_ep) as conn:
            # Scenario 1: Playing, single track [A*, B, C, D] -> Play Now X -> [A, X*, B, C, D]
            ids = self._reset_abcd(conn)
            conn.execute("playid", (ids["A.wav"],))
            res1 = mpd.op_play_now(conn, ["Queue/X.wav"], None, ids["A.wav"], "play", 5.0, mpd.DEFAULT_MAX_RESPONSE_BYTES)
            self.assertTrue(res1["ok"])
            self.assertEqual(self._queue_uris(conn), ["Queue/A.wav", "Queue/X.wav", "Queue/B.wav", "Queue/C.wav", "Queue/D.wav"])
            st1 = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))
            self.assertEqual(st1["state"], "play")
            self.assertEqual(st1["songId"], res1["insertedIds"][0])

            # Actual natural sequential advancement on short tracks: A* -> Play Now X -> X finishes -> B plays!
            s_ids = self._reset_abcd(conn, prefix="Short")
            conn.execute("playid", (s_ids["short_A.wav"],))
            res_adv = mpd.op_play_now(conn, ["Short/short_X.wav"], None, s_ids["short_A.wav"], "play", 5.0, mpd.DEFAULT_MAX_RESPONSE_BYTES)
            self.assertTrue(res_adv["ok"])
            self.assertEqual(self._queue_uris(conn), ["Short/short_A.wav", "Short/short_X.wav", "Short/short_B.wav", "Short/short_C.wav"])
            deadline = time.monotonic() + 3.0
            advanced_to_b = False
            while time.monotonic() < deadline:
                cur = mpd.normalize_song(mpd.parse_kv_pairs(conn.execute("currentsong")))
                if cur and cur["uri"] == "Short/short_B.wav":
                    advanced_to_b = True
                    break
                time.sleep(0.05)
            self.assertTrue(advanced_to_b, "Expected real MPD to advance naturally from X to B")

            # Scenario 2: Paused, single track [A(paused), B, C, D] -> Play Now X -> [A, X*, B, C, D] playing
            ids = self._reset_abcd(conn)
            conn.execute("playid", (ids["A.wav"],))
            conn.execute("pause", (1,))
            res2 = mpd.op_play_now(conn, ["Queue/X.wav"], None, ids["A.wav"], "pause", 5.0, mpd.DEFAULT_MAX_RESPONSE_BYTES)
            self.assertTrue(res2["ok"])
            self.assertEqual(self._queue_uris(conn), ["Queue/A.wav", "Queue/X.wav", "Queue/B.wav", "Queue/C.wav", "Queue/D.wav"])
            st2 = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))
            self.assertEqual(st2["state"], "play")
            self.assertEqual(st2["songId"], res2["insertedIds"][0])

            # Scenario 3: Stopped, non-empty queue [A, B, C, D] -> Play Now X -> [X*, A, B, C, D]
            ids = self._reset_abcd(conn)
            res3 = mpd.op_play_now(conn, ["Queue/X.wav"], None, -1, "stop", 5.0, mpd.DEFAULT_MAX_RESPONSE_BYTES)
            self.assertTrue(res3["ok"])
            self.assertEqual(self._queue_uris(conn), ["Queue/X.wav", "Queue/A.wav", "Queue/B.wav", "Queue/C.wav", "Queue/D.wav"])
            st3 = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))
            self.assertEqual(st3["state"], "play")
            self.assertEqual(st3["songPos"], 0)

            # Scenario 4: Empty queue [] -> Play Now X -> [X*]
            conn.execute("stop")
            conn.execute("clear")
            res4 = mpd.op_play_now(conn, ["Queue/X.wav"], None, -1, "stop", 5.0, mpd.DEFAULT_MAX_RESPONSE_BYTES)
            self.assertTrue(res4["ok"])
            self.assertEqual(self._queue_uris(conn), ["Queue/X.wav"])
            st4 = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))
            self.assertEqual(st4["state"], "play")

            # Scenario 5: Multi-track selection [A*, B, C, D] -> Play Now [X1, X2, X3] -> [A, X1*, X2, X3, B, C, D]
            ids = self._reset_abcd(conn)
            conn.execute("playid", (ids["A.wav"],))
            res5 = mpd.op_play_now(
                conn,
                ["Queue/X1.wav", "Queue/X2.wav", "Queue/X3.wav"],
                None,
                ids["A.wav"],
                "play",
                5.0,
                mpd.DEFAULT_MAX_RESPONSE_BYTES,
            )
            self.assertTrue(res5["ok"])
            self.assertEqual(
                self._queue_uris(conn),
                ["Queue/A.wav", "Queue/X1.wav", "Queue/X2.wav", "Queue/X3.wav", "Queue/B.wav", "Queue/C.wav", "Queue/D.wav"],
            )
            st5 = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))
            self.assertEqual(st5["songId"], res5["insertedIds"][0])
            conn.execute("next")
            self.assertEqual(mpd.normalize_song(mpd.parse_kv_pairs(conn.execute("currentsong")))["uri"], "Queue/X2.wav")
            conn.execute("next")
            self.assertEqual(mpd.normalize_song(mpd.parse_kv_pairs(conn.execute("currentsong")))["uri"], "Queue/X3.wav")
            conn.execute("next")
            self.assertEqual(mpd.normalize_song(mpd.parse_kv_pairs(conn.execute("currentsong")))["uri"], "Queue/B.wav")

            # Scenario 6: Track already in Queue (playid without duplicate insertion)
            ids = self._reset_abcd(conn)
            conn.execute("playid", (ids["A.wav"],))
            conn.execute("playid", (ids["C.wav"],))
            self.assertEqual(self._queue_uris(conn), ["Queue/A.wav", "Queue/B.wav", "Queue/C.wav", "Queue/D.wav"])
            st6 = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))
            self.assertEqual(st6["songId"], ids["C.wav"])

            # Scenario 7: repeat = 1 preserved and wraps X -> B -> C -> D -> A -> X
            ids = self._reset_abcd(conn)
            conn.execute("repeat", (1,))
            conn.execute("playid", (ids["A.wav"],))
            res7 = mpd.op_play_now(conn, ["Queue/X.wav"], None, ids["A.wav"], "play", 5.0, mpd.DEFAULT_MAX_RESPONSE_BYTES)
            self.assertTrue(res7["ok"])
            st7 = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))
            self.assertTrue(st7["repeat"])
            visited = [mpd.normalize_song(mpd.parse_kv_pairs(conn.execute("currentsong")))["uri"]]
            for _ in range(5):
                conn.execute("next")
                visited.append(mpd.normalize_song(mpd.parse_kv_pairs(conn.execute("currentsong")))["uri"])
            self.assertEqual(visited, ["Queue/X.wav", "Queue/B.wav", "Queue/C.wav", "Queue/D.wav", "Queue/A.wav", "Queue/X.wav"])

            # Scenario 8: random = 1 preserved, X plays immediately
            ids = self._reset_abcd(conn)
            conn.execute("random", (1,))
            conn.execute("playid", (ids["A.wav"],))
            res8 = mpd.op_play_now(conn, ["Queue/X.wav"], None, ids["A.wav"], "play", 5.0, mpd.DEFAULT_MAX_RESPONSE_BYTES)
            self.assertTrue(res8["ok"])
            st8 = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))
            self.assertTrue(st8["random"])
            self.assertEqual(st8["songId"], res8["insertedIds"][0])

            # Scenario 9: single = 1 (and oneshot) preserved by Play Now.
            # Real MPD 0.25 behavior (documented discrepancy vs Spec Sec 8.1 #9 wording "or stops"):
            # - single=1, repeat=0 with a following track B pauses at B (elapsed=0) rather than entering state=stop.
            # - single=1, repeat=1 repeats X continuously.
            # - single=oneshot, repeat=0 pauses at B and resets single to "0".
            s_ids = self._reset_abcd(conn, prefix="Short")
            conn.execute("single", (1,))
            conn.execute("playid", (s_ids["short_A.wav"],))
            res9 = mpd.op_play_now(conn, ["Short/short_X.wav"], None, s_ids["short_A.wav"], "play", 5.0, mpd.DEFAULT_MAX_RESPONSE_BYTES)
            self.assertTrue(res9["ok"])
            st9 = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))
            self.assertEqual(st9["single"], "1")
            deadline = time.monotonic() + 3.0
            paused_on_b = False
            while time.monotonic() < deadline:
                cur_st = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))
                if cur_st["state"] == "pause" and cur_st["songId"] == s_ids["short_B.wav"]:
                    paused_on_b = True
                    break
                time.sleep(0.05)
            self.assertTrue(paused_on_b, "Expected real MPD 0.25 with single=1 repeat=0 to pause on B after X finishes")

            # single=1, repeat=1 repeats X
            s_ids9r = self._reset_abcd(conn, prefix="Short")
            conn.execute("single", (1,))
            conn.execute("repeat", (1,))
            conn.execute("playid", (s_ids9r["short_A.wav"],))
            res9r = mpd.op_play_now(conn, ["Short/short_X.wav"], None, s_ids9r["short_A.wav"], "play", 5.0, mpd.DEFAULT_MAX_RESPONSE_BYTES)
            self.assertTrue(res9r["ok"])
            time.sleep(0.6)
            st9r = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))
            self.assertEqual(st9r["state"], "play")
            self.assertEqual(st9r["songId"], res9r["insertedIds"][0])
            self.assertEqual(st9r["single"], "1")
            self.assertTrue(st9r["repeat"])

            # single=oneshot, repeat=0 pauses at B and resets single to "0"
            s_ids9o = self._reset_abcd(conn, prefix="Short")
            conn.execute("single", ("oneshot",))
            conn.execute("playid", (s_ids9o["short_A.wav"],))
            res9o = mpd.op_play_now(conn, ["Short/short_X.wav"], None, s_ids9o["short_A.wav"], "play", 5.0, mpd.DEFAULT_MAX_RESPONSE_BYTES)
            self.assertTrue(res9o["ok"])
            deadline = time.monotonic() + 3.0
            oneshot_done = False
            while time.monotonic() < deadline:
                cur_st = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))
                if cur_st["state"] == "pause" and cur_st["single"] == "0":
                    oneshot_done = True
                    break
                time.sleep(0.05)
            self.assertTrue(oneshot_done, "Expected real MPD 0.25 single=oneshot to pause and reset single to 0")

            # Scenario 10: consume = 1 preserved; A remains (interrupted), X consumed on finish
            s_ids = self._reset_abcd(conn, prefix="Short")
            conn.execute("consume", (1,))
            conn.execute("playid", (s_ids["short_A.wav"],))
            res10 = mpd.op_play_now(conn, ["Short/short_X.wav"], None, s_ids["short_A.wav"], "play", 5.0, mpd.DEFAULT_MAX_RESPONSE_BYTES)
            self.assertTrue(res10["ok"])
            st10 = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))
            self.assertEqual(st10["consume"], "1")
            # A remains right after interruption
            self.assertIn("Short/short_A.wav", self._queue_uris(conn))
            deadline = time.monotonic() + 3.0
            consumed_x = False
            while time.monotonic() < deadline:
                uris_now = self._queue_uris(conn)
                if "Short/short_X.wav" not in uris_now:
                    consumed_x = True
                    break
                time.sleep(0.05)
            self.assertTrue(consumed_x, "Expected real MPD with consume=1 to consume X after finish")
            self.assertIn("Short/short_A.wav", self._queue_uris(conn))

    def test_play_next_prioid_shuffle_ceiling_and_append_real_mpd(self) -> None:
        with mpd.MpdConnection(self.unix_ep) as conn:
            # Play Next under random=1 preserves existing track priority (10) and orders X1->X2 ahead of it
            ids = self._reset_abcd(conn)
            conn.execute("random", (1,))
            conn.execute("repeat", (1,))
            conn.execute("prioid", (10, ids["B.wav"]))
            conn.execute("playid", (ids["A.wav"],))

            res = mpd.op_play_next(
                conn,
                ["Queue/X1.wav", "Queue/X2.wav"],
                None,
                ids["A.wav"],
                "play",
                5.0,
                mpd.DEFAULT_MAX_RESPONSE_BYTES,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["assignedPriorities"], [12, 11])
            self.assertFalse(res["priorityCeilingReached"])

            prio_map = {s["uri"]: s["prio"] for s in self._queue_songs(conn)}
            self.assertEqual(prio_map["Queue/B.wav"], 10)  # existing priority preserved unmodified!
            self.assertEqual(prio_map["Queue/X1.wav"], 12)
            self.assertEqual(prio_map["Queue/X2.wav"], 11)

            # Real MPD plays X1 -> X2 -> B in exact priority order and resets priorities to 0 on play
            conn.execute("next")
            self.assertEqual(mpd.normalize_song(mpd.parse_kv_pairs(conn.execute("currentsong")))["uri"], "Queue/X1.wav")
            conn.execute("next")
            self.assertEqual(mpd.normalize_song(mpd.parse_kv_pairs(conn.execute("currentsong")))["uri"], "Queue/X2.wav")
            conn.execute("next")
            self.assertEqual(mpd.normalize_song(mpd.parse_kv_pairs(conn.execute("currentsong")))["uri"], "Queue/B.wav")
            prio_after = {s["uri"]: s["prio"] for s in self._queue_songs(conn)}
            self.assertEqual(prio_after["Queue/X1.wav"], 0)
            self.assertEqual(prio_after["Queue/X2.wav"], 0)
            self.assertEqual(prio_after["Queue/B.wav"], 0)

            # Priority 255 ceiling disclosure without mutating existing priority-255 track
            ids2 = self._reset_abcd(conn)
            conn.execute("random", (1,))
            conn.execute("prioid", (255, ids2["C.wav"]))
            conn.execute("playid", (ids2["A.wav"],))
            res_ceil = mpd.op_play_next(
                conn,
                ["Queue/X1.wav", "Queue/X2.wav"],
                None,
                ids2["A.wav"],
                "play",
                5.0,
                mpd.DEFAULT_MAX_RESPONSE_BYTES,
            )
            self.assertTrue(res_ceil["ok"])
            self.assertTrue(res_ceil["priorityCeilingReached"])
            self.assertEqual(res_ceil["assignedPriorities"], [255, 255])
            prio_ceil = {s["uri"]: s["prio"] for s in self._queue_songs(conn)}
            self.assertEqual(prio_ceil["Queue/C.wav"], 255)  # untouched!

            # Append single and multi-track without interrupting playback
            cur_before = mpd.normalize_song(mpd.parse_kv_pairs(conn.execute("currentsong")))
            res_app = mpd.op_append(conn, ["Queue/X.wav", "Queue/X3.wav"], 5.0, mpd.DEFAULT_MAX_RESPONSE_BYTES)
            self.assertTrue(res_app["ok"])
            self.assertEqual(len(res_app["insertedIds"]), 2)
            self.assertEqual(self._queue_uris(conn)[-2:], ["Queue/X.wav", "Queue/X3.wav"])
            cur_after = mpd.normalize_song(mpd.parse_kv_pairs(conn.execute("currentsong")))
            self.assertEqual(cur_after["id"], cur_before["id"])

    def test_reorder_stale_guard_deleteid_save_replace_and_external_sync_real_mpd(self) -> None:
        with mpd.MpdConnection(self.unix_ep) as conn:
            ids = self._reset_abcd(conn)
            st0 = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))
            ver0 = st0["playlistVersion"]

            # Valid moveid reorder: move D (pos 3) to pos 1 -> [A, D, B, C]
            res_mv = mpd.op_reorder(conn, ids["D.wav"], 1, ver0, 5.0)
            self.assertTrue(res_mv["ok"])
            self.assertEqual(self._queue_uris(conn), ["Queue/A.wav", "Queue/D.wav", "Queue/B.wav", "Queue/C.wav"])

            # Independent external client mutates queue over TCP -> stale reorder aborts conservatively!
            ver1 = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))["playlistVersion"]
            with mpd.MpdConnection(self.tcp_ep) as ext:
                ext.execute("addid", ("Queue/X.wav",))

            res_stale = mpd.op_reorder(conn, ids["B.wav"], 0, ver1, 5.0)
            self.assertFalse(res_stale["ok"])
            self.assertEqual(res_stale["code"], "stale_queue")
            # Queue order preserved as modified by external client
            self.assertEqual(self._queue_uris(conn), ["Queue/A.wav", "Queue/D.wav", "Queue/B.wav", "Queue/C.wav", "Queue/X.wav"])

            # Stable-ID deleteid removes D cleanly
            conn.execute("deleteid", (ids["D.wav"],))
            self.assertEqual(self._queue_uris(conn), ["Queue/A.wav", "Queue/B.wav", "Queue/C.wav", "Queue/X.wav"])

            # Safe native save create -> conflict -> native save replace on real MPD 0.25
            res_save1 = mpd.op_save_queue(conn, "M4Mix", False, 5.0)
            self.assertTrue(res_save1["ok"])
            self.assertFalse(res_save1["replaced"])

            conn.execute("deleteid", (ids["C.wav"],))
            res_conflict = mpd.op_save_queue(conn, "M4Mix", False, 5.0)
            self.assertFalse(res_conflict["ok"])
            self.assertEqual(res_conflict["code"], "playlist_exists")
            self.assertTrue(res_conflict["canReplace"])

            res_replace = mpd.op_save_queue(conn, "M4Mix", True, 5.0)
            self.assertTrue(res_replace["ok"])
            self.assertTrue(res_replace["replaced"])
            saved_uris = mpd.parse_list_values(conn.execute("listplaylist", ("M4Mix",)), "file")
            self.assertEqual(saved_uris, ["Queue/A.wav", "Queue/B.wav", "Queue/X.wav"])

    def test_kernel_bridge_correlation_same_and_distinct_real_mpd(self) -> None:
        # 1. Real TCP client socket connected to self.mpd_srv correlates as same_process
        #    against both TCP and cross-transport Unix endpoints of the same MPD daemon.
        with socket.create_connection(("127.0.0.1", self.mpd_srv.port), timeout=3.0) as tcp_cli:
            tcp_cli.recv(128)
            res_tcp = mpd.op_correlate_bridge(
                self.tcp_ep,
                "org.mpris.MediaPlayer2.mpd",
                pid_resolver=lambda _n, _t: os.getpid(),
            )
            self.assertTrue(res_tcp["ok"])
            self.assertEqual(res_tcp["bridgeMatch"], "same_process")

            res_cross_unix = mpd.op_correlate_bridge(
                self.unix_ep,
                "org.mpris.MediaPlayer2.mpd",
                pid_resolver=lambda _n, _t: os.getpid(),
            )
            self.assertTrue(res_cross_unix["ok"])
            self.assertEqual(res_cross_unix["bridgeMatch"], "same_process")

        # 2. Real Unix client socket connected to self.mpd_srv correlates as same_process
        #    against both Unix and TCP endpoints of the same MPD daemon.
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as unix_cli:
            unix_cli.settimeout(3.0)
            unix_cli.connect(self.mpd_srv.unix_socket)
            unix_cli.recv(128)
            res_unix = mpd.op_correlate_bridge(
                self.unix_ep,
                "org.mpris.MediaPlayer2.mpd",
                pid_resolver=lambda _n, _t: os.getpid(),
            )
            self.assertTrue(res_unix["ok"])
            self.assertEqual(res_unix["bridgeMatch"], "same_process")

            res_cross_tcp = mpd.op_correlate_bridge(
                self.tcp_ep,
                "org.mpris.MediaPlayer2.mpd",
                pid_resolver=lambda _n, _t: os.getpid(),
            )
            self.assertTrue(res_cross_tcp["ok"])
            self.assertEqual(res_cross_tcp["bridgeMatch"], "same_process")

        # 3. Independent second real MPD process on another port playing the EXACT SAME track -> mismatch!
        other_port = _find_free_loopback_port()
        with tempfile.TemporaryDirectory(prefix="corner-mpd-real-other-") as other_td:
            other_mpd = DisposableMpd(other_td, other_port)
            other_mpd.prepare()
            other_mpd.start()
            try:
                other_tcp_ep = mpd.parse_mpd_host("127.0.0.1", str(other_mpd.port))
                with mpd.MpdConnection(self.tcp_ep) as c1, mpd.MpdConnection(other_tcp_ep) as c2:
                    for c in (c1, c2):
                        c.execute("update")
                        deadline = time.monotonic() + 5.0
                        while time.monotonic() < deadline:
                            if mpd.normalize_status(mpd.parse_kv_pairs(c.execute("status")))["updatingDb"] == 0:
                                break
                            time.sleep(0.05)
                        c.execute("stop")
                        c.execute("clear")
                        c.execute("addid", ("AlbumA/01-alpha.wav",))
                        c.execute("play", (0,))
                    # Both daemons are actively playing identical tracks; connect bridge client ONLY to other_mpd
                    c1.close()
                    c2.close()
                with socket.create_connection(("127.0.0.1", other_mpd.port), timeout=3.0) as other_cli:
                    other_cli.recv(128)
                    res_mismatch = mpd.op_correlate_bridge(
                        self.tcp_ep,
                        "org.mpris.MediaPlayer2.mpd",
                        pid_resolver=lambda _n, _t: os.getpid(),
                    )
                    self.assertTrue(res_mismatch["ok"])
                    self.assertEqual(res_mismatch["bridgeMatch"], "mismatch")
            finally:
                other_mpd.stop()


@unittest.skipUnless(MPD_BINARY is not None, "mpd binary not installed")
class TestRealMpdM5(unittest.TestCase):
    """Real disposable MPD 0.25 verification of M5 library browsing, search, and container actions."""

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="corner-mpd-real-m5-")
        self.addCleanup(self._td.cleanup)
        self.port = _find_free_loopback_port()
        self.mpd_srv = DisposableMpd(self._td.name, self.port)
        self.addCleanup(self.mpd_srv.stop)
        self.mpd_srv.prepare()
        self.mpd_srv.start()

    def _write_tagged_flac(self, path: str, tags: dict[str, str]) -> None:
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg is None:
            self.skipTest("ffmpeg is required to generate tagged FLAC fixtures for real-MPD M5 tests")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        cmd = [
            ffmpeg, "-y", "-loglevel", "error",
            "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono",
            "-t", "0.4",
        ]
        for k, v in tags.items():
            cmd.extend(["-metadata", f"{k}={v}"])
        cmd.append(path)
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10.0)
        self.assertEqual(proc.returncode, 0, f"ffmpeg failed: {proc.stderr}")

    def test_m5_library_browsing_search_and_container_actions_real_mpd(self) -> None:
        # Add tagged FLAC fixtures covering AlbumArtist, Artist-only fallback, compilation, quotes, folders, genres
        fixtures = [
            (
                os.path.join(self.mpd_srv.music_dir, "Rock", "Guns N' Roses", "01-right.flac"),
                {
                    "title": "Right Next Door",
                    "artist": "Guns N' Roses",
                    "album_artist": "Guns N' Roses",
                    "album": 'Use Your Illusion "I"',
                    "genre": "Rock",
                    "track": "1",
                },
            ),
            (
                os.path.join(self.mpd_srv.music_dir, "Rock", "Guns N' Roses", "02-dust.flac"),
                {
                    "title": "Dust N' Bones",
                    "artist": "Guns N' Roses",
                    "album_artist": "Guns N' Roses",
                    "album": 'Use Your Illusion "I"',
                    "genre": "Rock",
                    "track": "2",
                },
            ),
            (
                os.path.join(self.mpd_srv.music_dir, "Jazz", "Miles Davis", "01-so-what.flac"),
                {
                    "title": "So What",
                    "artist": "Miles Davis",
                    # Deliberately NO album_artist -> exercises DEC-06 Artist fallback on real MPD!
                    "album": "Kind of Blue",
                    "genre": "Jazz",
                    "track": "1",
                },
            ),
            (
                os.path.join(self.mpd_srv.music_dir, "Jazz", "Miles Davis", "02-freddie.flac"),
                {
                    "title": "Freddie Freeloader",
                    "artist": "Miles Davis",
                    "album": "Kind of Blue",
                    "genre": "Jazz",
                    "track": "2",
                },
            ),
            (
                os.path.join(self.mpd_srv.music_dir, "Compilations", "Late Night Jazz", "01-blue.flac"),
                {
                    "title": "Blue in Green",
                    "artist": "Miles Davis",
                    "album_artist": "Various Artists",
                    "album": "Late Night Jazz",
                    "genre": "Jazz",
                    "track": "1",
                },
            ),
        ]
        for fpath, tags in fixtures:
            self._write_tagged_flac(fpath, tags)

        # Create a stored playlist so we can verify Folders skips `playlist:` entries (M6 scope)
        with open(os.path.join(self.mpd_srv.playlist_dir, "StoredM6.m3u"), "w", encoding="utf-8") as pf:
            pf.write("Rock/Guns N' Roses/01-right.flac\n")

        ep_id = f"unix:{self.mpd_srv.unix_socket}"
        with mpd.connect_discovered(endpoint_id=ep_id) as conn:
            conn.execute("update", ())
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                st = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status", ())))
                if st["updatingDb"] == 0:
                    check_art = mpd.op_browse(conn, tab="artists")
                    if any(x["name"] == "Miles Davis" for x in check_art["browse"]["items"]):
                        break
                time.sleep(0.05)

            # 1. Artists tab (DEC-06: AlbumArtist with Artist fallback, compilation isolated under Various Artists)
            art_res = mpd.op_browse(conn, tab="artists")
            art_names = [x["name"] for x in art_res["browse"]["items"]]
            self.assertIn("Guns N' Roses", art_names)
            self.assertIn("Miles Davis", art_names)
            self.assertIn("Various Artists", art_names)

            miles_albs = mpd.op_browse(conn, tab="artists", artist="Miles Davis")
            self.assertEqual(miles_albs["browse"]["items"][0]["kind"], "all_tracks")
            miles_album_names = [x["name"] for x in miles_albs["browse"]["items"] if x["kind"] == "album"]
            self.assertEqual(miles_album_names, ["Kind of Blue"])

            # Quotes and apostrophes in real MPD filter query
            gnr_tracks = mpd.op_browse(
                conn, tab="artists", artist="Guns N' Roses", album='Use Your Illusion "I"'
            )
            self.assertEqual(gnr_tracks["browse"]["viewKind"], "tracks")
            self.assertEqual(len(gnr_tracks["browse"]["items"]), 2)
            self.assertEqual(
                {t["title"] for t in gnr_tracks["browse"]["items"]},
                {"Right Next Door", "Dust N' Bones"},
            )

            # 2. Albums tab
            alb_res = mpd.op_browse(conn, tab="albums")
            alb_pairs = {(a["name"], a["artist"]) for a in alb_res["browse"]["items"]}
            self.assertIn(('Use Your Illusion "I"', "Guns N' Roses"), alb_pairs)
            self.assertIn(("Kind of Blue", "Miles Davis"), alb_pairs)
            self.assertIn(("Late Night Jazz", "Various Artists"), alb_pairs)

            # 3. Folders tab -> skips StoredM6 playlist, navigates hierarchy
            root_dir = mpd.op_browse(conn, tab="folders", folder="")
            root_names = [x["name"] for x in root_dir["browse"]["items"]]
            self.assertIn("Rock", root_names)
            self.assertIn("Jazz", root_names)
            self.assertNotIn("StoredM6", root_names)

            gnr_dir = mpd.op_browse(conn, tab="folders", folder="Rock/Guns N' Roses")
            self.assertEqual(len(gnr_dir["browse"]["items"]), 2)
            self.assertTrue(all(x["kind"] == "track" for x in gnr_dir["browse"]["items"]))

            # 4. Genres tab + windowed pagination (3 Jazz tracks with limit=2 -> page 1 hasMore=True, page 2 has 1)
            gen_res = mpd.op_browse(conn, tab="genres")
            gen_names = [x["name"] for x in gen_res["browse"]["items"]]
            self.assertIn("Jazz", gen_names)
            self.assertIn("Rock", gen_names)

            jazz_p1 = mpd.op_browse(conn, tab="genres", genre="Jazz", all_tracks=True, start=0, limit=2)
            self.assertTrue(jazz_p1["browse"]["windowed"])
            self.assertEqual(len(jazz_p1["browse"]["items"]), 2)
            self.assertTrue(jazz_p1["browse"]["hasMore"])

            jazz_p2 = mpd.op_browse(conn, tab="genres", genre="Jazz", all_tracks=True, start=2, limit=2)
            self.assertEqual(len(jazz_p2["browse"]["items"]), 1)
            self.assertFalse(jazz_p2["browse"]["hasMore"])

            # 5. Global server-side search on real MPD
            s_miles = mpd.op_search(conn, raw_query="miles")
            self.assertEqual(len(s_miles["search"]["tracks"]), 3)
            self.assertIn("Miles Davis", [a["name"] for a in s_miles["search"]["artists"]])
            self.assertIn("Kind of Blue", [a["name"] for a in s_miles["search"]["albums"]])

            s_quotes = mpd.op_search(conn, raw_query="guns n'")
            self.assertEqual(len(s_quotes["search"]["tracks"]), 2)

            # 6. Multi-track container Play Now & Play Next (with random=1 prioid) on real MPD
            conn.execute("clear", ())
            conn.execute("random", ("0",))
            conn.execute("repeat", ("0",))
            conn.execute("single", ("0",))
            conn.execute("consume", ("0",))
            conn.execute("add", ("AlbumA/01-alpha.wav",))
            conn.execute("add", ("AlbumA/02-beta.wav",))
            conn.execute("play", ("0",))
            st_before = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status", ())))

            gnr_uris = mpd.resolve_container_uris(
                conn,
                container_kind="album",
                album='Use Your Illusion "I"',
                album_artist="Guns N' Roses",
            )
            self.assertEqual(len(gnr_uris), 2)
            pn_res = mpd.op_play_now(
                conn,
                uris=gnr_uris,
                expected_playlist=st_before["playlistVersion"],
                expected_song_id=st_before["songId"],
                expected_state=st_before["state"],
                timeout=5.0,
                max_bytes=mpd.DEFAULT_MAX_RESPONSE_BYTES,
            )
            self.assertTrue(pn_res["ok"])
            q_after = mpd.op_queue(conn, start=0, limit=20, timeout=5.0, max_bytes=mpd.DEFAULT_MAX_RESPONSE_BYTES)["queue"]["items"]
            self.assertEqual(
                [x["uri"] for x in q_after],
                [
                    "AlbumA/01-alpha.wav",
                    "Rock/Guns N' Roses/01-right.flac",
                    "Rock/Guns N' Roses/02-dust.flac",
                    "AlbumA/02-beta.wav",
                ],
            )
            cur_after = mpd.normalize_song(mpd.parse_kv_pairs(conn.execute("currentsong", ())))
            self.assertEqual(cur_after["uri"], "Rock/Guns N' Roses/01-right.flac")

            # Enable random=1 and Play Next a folder container -> prioid applied, random preserved
            conn.execute("random", ("1",))
            st_shuf = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status", ())))
            jazz_uris = mpd.resolve_container_uris(conn, container_kind="folder", folder="Jazz/Miles Davis")
            self.assertEqual(len(jazz_uris), 2)
            next_res = mpd.op_play_next(
                conn,
                uris=jazz_uris,
                expected_playlist=st_shuf["playlistVersion"],
                expected_song_id=st_shuf["songId"],
                expected_state=st_shuf["state"],
                timeout=5.0,
                max_bytes=mpd.DEFAULT_MAX_RESPONSE_BYTES,
            )
            self.assertTrue(next_res["ok"])
            self.assertEqual(len(next_res["assignedPriorities"]), 2)
            self.assertGreater(next_res["assignedPriorities"][0], next_res["assignedPriorities"][1])
            st_final = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status", ())))
            self.assertTrue(st_final["random"])

    def test_m5_review_finding1_and_finding3_real_mpd(self) -> None:
        """Real disposable MPD 0.25 verification for Review Findings 1 & 3:
        mixed AlbumArtist/Artist-only + compilation under dec06 search/container mode,
        plus distinct >280-char Unicode/quoted album names sharing a 260-char prefix."""
        shared_prefix = "Symphony No. 9 'Choral' \"Live\" — Café René " + ("X" * 235)
        alb1 = shared_prefix + " [Disc 1]"
        alb2 = shared_prefix + " [Disc 2]"

        fixtures = [
            (
                os.path.join(self.mpd_srv.music_dir, "Jazz", "Miles", "bitches.flac"),
                {"title": "Pharaoh's Dance", "artist": "Miles Davis", "album_artist": "Miles Davis", "album": "Bitches Brew", "genre": "Jazz"},
            ),
            (
                os.path.join(self.mpd_srv.music_dir, "Jazz", "Miles", "so-what.flac"),
                {"title": "So What", "artist": "Miles Davis", "album": "Kind of Blue", "genre": "Jazz"},
            ),
            (
                os.path.join(self.mpd_srv.music_dir, "Comp", "late.flac"),
                {"title": "Blue in Green", "artist": "Miles Davis", "album_artist": "Various Artists", "album": "Late Night Jazz", "genre": "Jazz"},
            ),
            (
                os.path.join(self.mpd_srv.music_dir, "Classical", "d1.flac"),
                {"title": "Movement I", "artist": "Philharmonie", "album_artist": "Philharmonie", "album": alb1, "genre": "Classical"},
            ),
            (
                os.path.join(self.mpd_srv.music_dir, "Classical", "d2.flac"),
                {"title": "Movement IV", "artist": "Philharmonie", "album_artist": "Philharmonie", "album": alb2, "genre": "Classical"},
            ),
        ]
        for fpath, tags in fixtures:
            self._write_tagged_flac(fpath, tags)

        ep_id = f"unix:{self.mpd_srv.unix_socket}"
        with mpd.connect_discovered(endpoint_id=ep_id) as conn:
            conn.execute("update", ())
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                st = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status", ())))
                if st["updatingDb"] == 0:
                    chk = mpd.op_browse(conn, tab="artists")
                    if any(x["value"] == "Philharmonie" for x in chk["browse"]["items"]):
                        break
                time.sleep(0.05)

            # Finding 1: Search returns artistMode='dec06'; drilling into Miles Davis with dec06
            # on real MPD 0.25 includes both explicit & fallback albums and excludes Various Artists compilation.
            s_res = mpd.op_search(conn, raw_query="so what")
            self.assertEqual(s_res["search"]["artists"][0]["value"], "Miles Davis")
            self.assertEqual(s_res["search"]["artists"][0]["artistMode"], "dec06")

            miles_albs = mpd.op_browse(conn, tab="artists", artist="Miles Davis", artist_mode="dec06")
            alb_vals = [x["value"] for x in miles_albs["browse"]["items"] if x["kind"] == "album"]
            self.assertEqual(alb_vals, ["Bitches Brew", "Kind of Blue"])

            miles_uris = mpd.resolve_container_uris(conn, container_kind="artist", artist="Miles Davis", artist_mode="dec06")
            self.assertEqual(set(miles_uris), {"Jazz/Miles/bitches.flac", "Jazz/Miles/so-what.flac"})

            # Compilation grouped under Various Artists in search
            s_comp = mpd.op_search(conn, raw_query="blue in green")
            self.assertEqual([a["value"] for a in s_comp["search"]["artists"]], ["Various Artists"])

            # Finding 3: Exact >280-char albums sharing 260-char prefix resolve independently on real MPD 0.25
            all_albs = mpd.op_browse(conn, tab="albums")["browse"]["items"]
            exact_albs = [x["value"] for x in all_albs]
            self.assertIn(alb1, exact_albs)
            self.assertIn(alb2, exact_albs)

            d2_tracks = mpd.op_browse(conn, tab="albums", album=alb2, album_artist="Philharmonie")
            self.assertEqual([t["uri"] for t in d2_tracks["browse"]["items"]], ["Classical/d2.flac"])

            d2_uris = mpd.resolve_container_uris(conn, container_kind="album", album=alb2, album_artist="Philharmonie")
            self.assertEqual(d2_uris, ["Classical/d2.flac"])

    def test_m5_rereview1_artistless_album_identity_real_mpd(self) -> None:
        """Real disposable MPD 0.25 verification for Re-review Issue 1:
        genuinely artist-less album stays independent of identically named tagged albums."""
        fixtures = [
            (
                os.path.join(self.mpd_srv.music_dir, "Hits", "queen.flac"),
                {"title": "Bohemian Rhapsody", "artist": "Queen", "album_artist": "Queen", "album": "Greatest Hits", "genre": "Rock"},
            ),
            (
                os.path.join(self.mpd_srv.music_dir, "Hits", "miles.flac"),
                {"title": "So What", "artist": "Miles Davis", "album": "Greatest Hits", "genre": "Rock"},
            ),
            (
                os.path.join(self.mpd_srv.music_dir, "Hits", "untagged.flac"),
                {"title": "Mystery Track", "album": "Greatest Hits", "genre": "Rock"},
            ),
        ]
        for fpath, tags in fixtures:
            self._write_tagged_flac(fpath, tags)

        ep_id = f"unix:{self.mpd_srv.unix_socket}"
        with mpd.connect_discovered(endpoint_id=ep_id) as conn:
            conn.execute("update", ())
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                st = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status", ())))
                if st["updatingDb"] == 0:
                    chk = mpd.op_browse(conn, tab="albums")
                    if any(x["value"] == "Greatest Hits" for x in chk["browse"]["items"]):
                        break
                time.sleep(0.05)

            albs = [x for x in mpd.op_browse(conn, tab="albums")["browse"]["items"] if x["value"] == "Greatest Hits"]
            by_artist = {a["artist"]: a for a in albs}
            self.assertEqual(set(by_artist.keys()), {"Queen", "Miles Davis", ""})
            self.assertEqual(by_artist[""]["artistMode"], "untagged")

            # Browsing & resolving untagged Greatest Hits selects ONLY Hits/untagged.flac
            untagged_tr = mpd.op_browse(conn, tab="albums", album="Greatest Hits", artist_mode="untagged")
            self.assertEqual([t["uri"] for t in untagged_tr["browse"]["items"]], ["Hits/untagged.flac"])

            untagged_uris = mpd.resolve_container_uris(conn, container_kind="album", album="Greatest Hits", artist_mode="untagged")
            self.assertEqual(untagged_uris, ["Hits/untagged.flac"])

            # Search also separates untagged vs tagged Greatest Hits
            s_res = mpd.op_search(conn, raw_query="greatest hits")
            s_by_artist = {a["artist"]: a for a in s_res["search"]["albums"]}
            self.assertEqual(set(s_by_artist.keys()), {"Queen", "Miles Davis", ""})
            self.assertEqual(s_by_artist[""]["artistMode"], "untagged")

    def test_m6_stored_playlists_crud_concurrency_duplicates_and_watch_real_mpd(self) -> None:
        """Real disposable MPD 0.25.0 M6 integration tests:
        - Empty playlist creation (both empty queue and non-empty queue preserving active queue)
        - Full CRUD (listplaylists, listplaylistinfo ranged, playlistadd with duplicates,
          playlistmove, playlistdelete, rename + real ACK [56@0] conflict preservation, rm)
        - Play Now / Play Next / Append stored playlist preserving order & duplicate entries
        - Concurrent external client mutation caught by full ordered-URI fingerprint
        - Reactive `stored_playlist` idle watcher notification on external playlist edits."""
        ep_id = f"unix:{self.mpd_srv.unix_socket}"
        t1 = "AlbumA/01-alpha.wav"
        t2 = "AlbumA/02-beta.wav"
        t3 = "AlbumB/01-gamma.wav"
        _write_silent_wav(os.path.join(self.mpd_srv.music_dir, "AlbumB", "01-gamma.wav"))

        with mpd.connect_discovered(endpoint_id=ep_id) as conn, mpd.connect_discovered(endpoint_id=ep_id) as ext_conn:
            conn.execute("update", ())
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                st = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status", ())))
                if st["updatingDb"] == 0:
                    chk = mpd.parse_list_values(conn.execute("find", ("(file != '')",)), "file")
                    if t1 in chk and t2 in chk and t3 in chk:
                        break
                time.sleep(0.05)

            # 1. Empty queue -> create empty playlist via staged temp_save_rename
            conn.execute("clear", ())
            cr1 = mpd.op_playlist_create(conn, "Empty Queue PL", timeout=5.0, max_bytes=mpd.DEFAULT_MAX_RESPONSE_BYTES)
            self.assertTrue(cr1["ok"], cr1)
            self.assertEqual(cr1["method"], "temp_save_rename")

            # 2. Non-empty queue -> create empty playlist via staged temp_seed_rename while leaving queue untouched
            conn.execute("add", (t1,))
            conn.execute("add", (t2,))
            cr2 = mpd.op_playlist_create(conn, 'Café "Mix" — テスト', timeout=5.0, max_bytes=mpd.DEFAULT_MAX_RESPONSE_BYTES)
            self.assertTrue(cr2["ok"], cr2)
            self.assertEqual(cr2["method"], "temp_seed_rename")
            # Zero leftover temporary playlists!
            all_names = [p["name"] for p in mpd.op_list_playlists(conn)["playlists"]["items"]]
            self.assertFalse(any(n.startswith(mpd.TEMP_PLAYLIST_PREFIX) for n in all_names))

            # 2b. Finding 1 & 2 real-MPD conflict & deleted-destination checks:
            # Creating empty playlist or Add-to-New against existing empty playlist MUST fail with playlist_exists & leave it untouched
            cr_dup_empty = mpd.op_playlist_create(conn, "Empty Queue PL", timeout=5.0, max_bytes=mpd.DEFAULT_MAX_RESPONSE_BYTES)
            self.assertFalse(cr_dup_empty["ok"])
            self.assertEqual(cr_dup_empty["code"], "playlist_exists")
            add_new_dup_empty = mpd.op_playlist_add(conn, "Empty Queue PL", [t1], create_new=True, timeout=5.0, max_bytes=mpd.DEFAULT_MAX_RESPONSE_BYTES)
            self.assertFalse(add_new_dup_empty["ok"])
            self.assertEqual(add_new_dup_empty["code"], "playlist_exists")
            self.assertEqual(mpd.op_playlist_tracks(conn, "Empty Queue PL")["playlistDetail"]["totalLength"], 0)

            # Add-to-New creates cleanly via temp_add_rename and leaves zero temp playlists
            add_new_ok = mpd.op_playlist_add(conn, "New From Add", [t1, t2, t1], create_new=True, timeout=5.0, max_bytes=mpd.DEFAULT_MAX_RESPONSE_BYTES)
            self.assertTrue(add_new_ok["ok"], add_new_ok)
            self.assertEqual(add_new_ok["method"], "temp_add_rename")
            self.assertEqual(mpd.resolve_playlist_uris(conn, "New From Add"), [t1, t2, t1])
            # Externally delete "New From Add" -> Add-to-Existing MUST reject with no_such_playlist & NEVER recreate it!
            ext_conn.execute("rm", ("New From Add",))
            add_del_res = mpd.op_playlist_add(conn, "New From Add", [t3], create_new=False, timeout=5.0, max_bytes=mpd.DEFAULT_MAX_RESPONSE_BYTES)
            self.assertFalse(add_del_res["ok"])
            self.assertEqual(add_del_res["code"], "no_such_playlist")
            self.assertNotIn("New From Add", [p["name"] for p in mpd.op_list_playlists(conn)["playlists"]["items"]])
            q_check = mpd.op_queue(conn, start=0, limit=10, timeout=5.0, max_bytes=mpd.DEFAULT_MAX_RESPONSE_BYTES)
            self.assertEqual([x["uri"] for x in q_check["queue"]["items"]], [t1, t2])
            det_empty = mpd.op_playlist_tracks(conn, 'Café "Mix" — テスト', start=0, limit=50)
            self.assertTrue(det_empty["ok"])
            self.assertEqual(det_empty["playlistDetail"]["totalLength"], 0)
            self.assertEqual(det_empty["playlistDetail"]["items"], [])

            # 3. Add tracks preserving exact order & intentional duplicates
            add_res = mpd.op_playlist_add(
                conn,
                raw_name='Café "Mix" — テスト',
                uris=[t1, t2, t1, t3],
                create_new=False,
                timeout=5.0,
                max_bytes=mpd.DEFAULT_MAX_RESPONSE_BYTES,
            )
            self.assertTrue(add_res["ok"], add_res)
            self.assertEqual(add_res["addedCount"], 4)

            # Inspect ranged page 0 (limit=2) -> windowed=True on real MPD 0.25, verifiable=True
            p0 = mpd.op_playlist_tracks(conn, 'Café "Mix" — テスト', start=0, limit=2)
            self.assertTrue(p0["ok"], p0)
            det0 = p0["playlistDetail"]
            self.assertTrue(det0["windowed"])
            self.assertTrue(det0["verifiable"])
            self.assertEqual(det0["totalLength"], 4)
            self.assertTrue(det0["hasMore"])
            self.assertEqual([x["uri"] for x in det0["items"]], [t1, t2])
            fp0 = det0["fingerprint"]

            # 4. Concurrent external client swaps index 2 and 3 (OUTSIDE visible page 0..1, same count!)
            ext_conn.execute("playlistmove", ('Café "Mix" — テスト', 3, 2))
            stale_mv = mpd.op_playlist_move_entry(
                conn,
                raw_name='Café "Mix" — テスト',
                from_pos=0,
                to_pos=1,
                expected_fingerprint=fp0,
                timeout=5.0,
                max_bytes=mpd.DEFAULT_MAX_RESPONSE_BYTES,
            )
            self.assertFalse(stale_mv["ok"])
            self.assertEqual(stale_mv["code"], "stale_playlist")

            # Refresh authoritative snapshot and verify valid move + delete work
            p1 = mpd.op_playlist_tracks(conn, 'Café "Mix" — テスト', start=0, limit=10)
            self.assertEqual([x["uri"] for x in p1["playlistDetail"]["items"]], [t1, t2, t3, t1])
            fp1 = p1["playlistDetail"]["fingerprint"]
            ok_mv = mpd.op_playlist_move_entry(
                conn,
                raw_name='Café "Mix" — テスト',
                from_pos=2,
                to_pos=0,
                expected_fingerprint=fp1,
                timeout=5.0,
                max_bytes=mpd.DEFAULT_MAX_RESPONSE_BYTES,
            )
            self.assertTrue(ok_mv["ok"], ok_mv)
            p2 = mpd.op_playlist_tracks(conn, 'Café "Mix" — テスト', start=0, limit=10)
            self.assertEqual([x["uri"] for x in p2["playlistDetail"]["items"]], [t3, t1, t2, t1])

            ok_del = mpd.op_playlist_remove_entry(
                conn,
                raw_name='Café "Mix" — テスト',
                pos=1,
                expected_fingerprint=p2["playlistDetail"]["fingerprint"],
                timeout=5.0,
                max_bytes=mpd.DEFAULT_MAX_RESPONSE_BYTES,
            )
            self.assertTrue(ok_del["ok"], ok_del)
            p3 = mpd.op_playlist_tracks(conn, 'Café "Mix" — テスト', start=0, limit=10)
            self.assertEqual([x["uri"] for x in p3["playlistDetail"]["items"]], [t3, t2, t1])

            # 5. Play Now stored playlist preserving exact order & duplicates
            mpd.op_playlist_add(conn, 'Café "Mix" — テスト', [t3], False, 5.0, mpd.DEFAULT_MAX_RESPONSE_BYTES)
            pl_uris = mpd.resolve_playlist_uris(conn, 'Café "Mix" — テスト')
            self.assertEqual(pl_uris, [t3, t2, t1, t3])
            conn.execute("clear", ())
            conn.execute("add", (t1,))
            conn.execute("play", ("0",))
            st_cur = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status", ())))
            pn_res = mpd.op_play_now(
                conn,
                uris=pl_uris,
                expected_playlist=st_cur["playlistVersion"],
                expected_song_id=st_cur["songId"],
                expected_state=st_cur["state"],
                timeout=5.0,
                max_bytes=mpd.DEFAULT_MAX_RESPONSE_BYTES,
            )
            self.assertTrue(pn_res["ok"], pn_res)
            q_after = mpd.op_queue(conn, start=0, limit=20, timeout=5.0, max_bytes=mpd.DEFAULT_MAX_RESPONSE_BYTES)["queue"]["items"]
            self.assertEqual([x["uri"] for x in q_after], [t1, t3, t2, t1, t3])

            # 6. Safe rename conflict rejection on real MPD 0.25 (target preserved!)
            mpd.op_playlist_add(conn, "Empty Queue PL", [t2], False, 5.0, mpd.DEFAULT_MAX_RESPONSE_BYTES)
            ren_conflict = mpd.op_playlist_rename(conn, 'Café "Mix" — テスト', "Empty Queue PL", 5.0, mpd.DEFAULT_MAX_RESPONSE_BYTES)
            self.assertFalse(ren_conflict["ok"])
            self.assertEqual(ren_conflict["code"], "playlist_exists")
            self.assertEqual(mpd.resolve_playlist_uris(conn, "Empty Queue PL"), [t2])

            # Valid rename + delete
            ren_ok = mpd.op_playlist_rename(conn, 'Café "Mix" — テスト', "Renamed Real Mix", 5.0, mpd.DEFAULT_MAX_RESPONSE_BYTES)
            self.assertTrue(ren_ok["ok"], ren_ok)
            del_ok = mpd.op_playlist_delete(conn, "Renamed Real Mix", 5.0)
            self.assertTrue(del_ok["ok"], del_ok)
            pls_final = [p["name"] for p in mpd.op_list_playlists(conn)["playlists"]["items"]]
            self.assertNotIn("Renamed Real Mix", pls_final)
            self.assertIn("Empty Queue PL", pls_final)

        # 7. Real `watch` receives `stored_playlist` idle notification when external client mutates playlists
        watch_proc = subprocess.Popen(
            [
                sys.executable,
                str(CLIENT_SCRIPT),
                "watch",
                "--endpoint",
                ep_id,
                "--generation",
                "1",
                "--subsystems",
                "stored_playlist",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            assert watch_proc.stdout is not None
            snap_line = watch_proc.stdout.readline()
            snap = json.loads(snap_line)
            self.assertEqual(snap["type"], "snapshot")

            with mpd.connect_discovered(endpoint_id=ep_id) as ext:
                ext.execute("playlistadd", ("ExternalSyncPL", t1))
                ext.execute("rm", ("ExternalSyncPL",))

            changed_line = watch_proc.stdout.readline()
            ev = json.loads(changed_line)
            self.assertEqual(ev["type"], "changed")
            self.assertIn("stored_playlist", ev["subsystems"])
        finally:
            watch_proc.terminate()
            watch_proc.wait(timeout=5.0)
            if watch_proc.stdout:
                watch_proc.stdout.close()
            if watch_proc.stderr:
                watch_proc.stderr.close()


@unittest.skipIf(MPD_BINARY is None, "mpd binary not installed")
class TestRealMpdM7(unittest.TestCase):
    """Real disposable MPD 0.25 binary artwork integration (`readpicture`, `albumart`,
    `binarylimit 65536`, multi-chunk transfer, `--album` resolution, and isolated caching)."""

    def _make_png(self, width: int, height: int, noise: bool = False) -> bytes:
        import struct as _struct
        import zlib as _zlib

        def _chunk(tag: bytes, data: bytes) -> bytes:
            body = tag + data
            return _struct.pack(">I", len(data)) + body + _struct.pack(">I", _zlib.crc32(body) & 0xFFFFFFFF)

        ihdr = _struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
        comp = _zlib.compressobj(level=1 if noise else 9)
        idat = bytearray()
        if noise:
            # Deterministic high-entropy RGB rows so the encoded PNG exceeds 65536 bytes
            # and forces multi-chunk transfer under `binarylimit 65536`.
            state = 0x12345678
            for y in range(height):
                row = bytearray(1 + width * 3)
                row[0] = 0
                for x in range(width):
                    state = (state * 1103515245 + 12345 + y) & 0x7FFFFFFF
                    off = 1 + x * 3
                    row[off] = (state >> 16) & 0xFF
                    row[off + 1] = (state >> 8) & 0xFF
                    row[off + 2] = state & 0xFF
                idat.extend(comp.compress(bytes(row)))
        else:
            row = b"\x00" + bytes((0x28, 0x6A, 0xB8)) * width
            for _ in range(height):
                idat.extend(comp.compress(row))
        idat.extend(comp.flush())
        return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", bytes(idat)) + _chunk(b"IEND", b"")

    def _write_flac(self, dest: str, tags: dict[str, str], cover_png_path: str | None = None) -> None:
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg is None:
            self.skipTest("ffmpeg required to create real MPD artwork fixtures")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        cmd = [ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-t", "0.5", "-i", "anullsrc=r=8000:cl=mono"]
        if cover_png_path is not None:
            cmd.extend(["-i", cover_png_path, "-map", "0:a", "-map", "1:v", "-c:a", "flac", "-c:v", "copy", "-disposition:v", "attached_pic"])
        else:
            cmd.extend(["-c:a", "flac"])
        for k, v in tags.items():
            cmd.extend(["-metadata", f"{k}={v}"])
        cmd.append(dest)
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15.0)
        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg failed creating {dest}: {proc.stderr}")

    def test_real_mpd_readpicture_multichunk_albumart_fallback_and_cache(self) -> None:
        import media_artwork as ma
        import stat as _stat

        with tempfile.TemporaryDirectory(prefix="corner-mpd-real-m7-") as td:
            port = _find_free_loopback_port()
            srv = DisposableMpd(td, port)
            self.addCleanup(srv.stop)
            srv.prepare()

            # 1. Embedded artwork > 65536 bytes (forces multi-chunk `readpicture` under `binarylimit 65536`)
            large_png = self._make_png(220, 220, noise=True)
            self.assertGreater(len(large_png), mpd.ARTWORK_BINARY_LIMIT + 10000)
            self.assertLess(len(large_png), mpd.MAX_ARTWORK_BYTES)
            embedded_png_file = os.path.join(td, "embedded_large.png")
            with open(embedded_png_file, "wb") as fh:
                fh.write(large_png)

            self._write_flac(
                os.path.join(srv.music_dir, "EmbeddedArtist", "EmbeddedAlbum", "01-embedded.flac"),
                {"TITLE": "Embedded Cover Track", "ARTIST": "EmbeddedArtist", "ALBUMARTIST": "EmbeddedArtist", "ALBUM": "EmbeddedAlbum"},
                cover_png_path=embedded_png_file,
            )

            # 2. Folder cover fallback (`albumart`) with NO embedded picture
            folder_png = self._make_png(180, 180, noise=False)
            folder_dir = os.path.join(srv.music_dir, "FolderArtist", "FolderAlbum")
            os.makedirs(folder_dir, exist_ok=True)
            with open(os.path.join(folder_dir, "cover.png"), "wb") as fh:
                fh.write(folder_png)
            self._write_flac(
                os.path.join(folder_dir, "01-folder.flac"),
                {"TITLE": "Folder Cover Track", "ARTIST": "FolderArtist", "ALBUMARTIST": "FolderArtist", "ALBUM": "FolderAlbum"},
                cover_png_path=None,
            )

            # 3. Track with NEITHER embedded art NOR folder cover
            self._write_flac(
                os.path.join(srv.music_dir, "PlainArtist", "PlainAlbum", "01-plain.flac"),
                {"TITLE": "No Art Track", "ARTIST": "PlainArtist", "ALBUMARTIST": "PlainArtist", "ALBUM": "PlainAlbum"},
                cover_png_path=None,
            )

            srv.start()
            ep_id = f"unix:{srv.unix_socket}"
            with mpd.connect_discovered(endpoint_id=ep_id) as conn:
                conn.execute("update")
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    st = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))
                    if st["updatingDb"] == 0:
                        break
                    time.sleep(0.05)

            cache_dir = os.path.join(td, "mpd-art-cache")

            # A. Multi-chunk embedded artwork via `readpicture`
            r1 = subprocess.run(
                [
                    sys.executable, CLIENT_SCRIPT, "art",
                    "--endpoint", ep_id,
                    "--generation", "7",
                    "--cache-dir", cache_dir,
                    "--uri", "EmbeddedArtist/EmbeddedAlbum/01-embedded.flac",
                ],
                capture_output=True,
                text=True,
                timeout=15.0,
            )
            self.assertEqual(r1.returncode, 0, f"stdout={r1.stdout} stderr={r1.stderr}")
            p1 = json.loads(r1.stdout)
            self.assertTrue(p1["ok"])
            self.assertFalse(p1["cached"])
            self.assertEqual(p1["source"], "readpicture")
            self.assertEqual(p1["connectionGeneration"], 7)
            self.assertEqual(p1["endpoint"]["id"], ep_id)
            self.assertTrue(p1["path"].startswith(cache_dir + "/"))
            self.assertEqual(_stat.S_IMODE(os.stat(cache_dir).st_mode), 0o700)
            self.assertEqual(_stat.S_IMODE(os.stat(p1["path"]).st_mode), 0o600)
            with open(p1["path"], "rb") as fh:
                thumb_bytes = fh.read()
            self.assertLessEqual(len(thumb_bytes), ma.MAX_THUMB_BYTES)
            self.assertEqual(ma.inspect_raster_image(thumb_bytes, max_dim=128, max_pixels=128 * 128), ("png", 128, 128))

            # Second identical call hits disk cache (`cached: True`)
            r1_hit = subprocess.run(
                [
                    sys.executable, CLIENT_SCRIPT, "art",
                    "--endpoint", ep_id,
                    "--generation", "7",
                    "--cache-dir", cache_dir,
                    "--uri", "EmbeddedArtist/EmbeddedAlbum/01-embedded.flac",
                ],
                capture_output=True,
                text=True,
                timeout=15.0,
            )
            self.assertEqual(r1_hit.returncode, 0, r1_hit.stdout)
            p1_hit = json.loads(r1_hit.stdout)
            self.assertTrue(p1_hit["ok"])
            self.assertTrue(p1_hit["cached"])
            self.assertEqual(p1_hit["path"], p1["path"])

            # B. Folder cover fallback via `albumart` (and resolved via `--album`)
            r2 = subprocess.run(
                [
                    sys.executable, CLIENT_SCRIPT, "art",
                    "--endpoint", ep_id,
                    "--generation", "7",
                    "--cache-dir", cache_dir,
                    "--album", "FolderAlbum",
                    "--album-artist", "FolderArtist",
                    "--artist-mode", "albumartist",
                ],
                capture_output=True,
                text=True,
                timeout=15.0,
            )
            self.assertEqual(r2.returncode, 0, f"stdout={r2.stdout} stderr={r2.stderr}")
            p2 = json.loads(r2.stdout)
            self.assertTrue(p2["ok"])
            self.assertFalse(p2["cached"])
            self.assertEqual(p2["source"], "albumart")
            self.assertEqual(p2["uri"], "FolderArtist/FolderAlbum/01-folder.flac")
            self.assertNotEqual(p2["path"], p1["path"])
            with open(p2["path"], "rb") as fh:
                thumb2 = fh.read()
            self.assertEqual(ma.inspect_raster_image(thumb2, max_dim=128, max_pixels=128 * 128), ("png", 128, 128))

            # C. Track with neither embedded nor folder art returns clean `not_found`
            r3 = subprocess.run(
                [
                    sys.executable, CLIENT_SCRIPT, "art",
                    "--endpoint", ep_id,
                    "--generation", "7",
                    "--cache-dir", cache_dir,
                    "--uri", "PlainArtist/PlainAlbum/01-plain.flac",
                ],
                capture_output=True,
                text=True,
                timeout=15.0,
            )
            self.assertNotEqual(r3.returncode, 0)
            p3 = json.loads(r3.stdout)
            self.assertFalse(p3["ok"])
            self.assertEqual(p3["code"], "not_found")


if __name__ == "__main__":
    unittest.main()
