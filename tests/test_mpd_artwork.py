#!/usr/bin/env python3
"""Comprehensive automated test suite for Corner v1.3.0 M7: MPD Binary Artwork Integration.

Covers:
1. Valid multi-chunk binary retrieval (`binarylimit 65536`, `readpicture`, `albumart` fallback).
2. Malformed framing, inconsistent sizes, oversized payloads (> 2 MiB), interrupted transfers,
   and transfer deadlines.
3. Endpoint, authentication/password redaction, capability, and generation safeguards.
4. Corrupt images, SVG rejection, pixel bombs, and PNG/JPEG/WebP/GIF thumbnail decoding.
5. Independent MPD (`128` files / `16 MiB`) vs MPRIS (`32` files / `4 MiB`) cache bounds,
   freshness (`mtime`) vs LRU (`atime`), symlink protection, and concurrent cache operations.
6. Cancellation & zero orphan decoder processes (including `SIGTERM`-ignoring decoder groups).
7. Offscreen Quickshell integration with production `MediaCard.qml`, `music/NowPlaying.qml`,
   `music/Panel.qml`, `music/LibraryView.qml`, and `music/Backend.qml`:
   - Visible-only Albums grid retrieval (off-screen `cacheBuffer` delegates excluded).
   - Request deduplication, max-2 concurrency limit, and current-playback prioritization.
   - Per-session negative caching (no retry storms) and `database` idle invalidation.
   - Stale-result rejection (track, endpoint, generation, navigation) and poisoned cache-path rejection.
   - Navigation cancellation, unpin/destruction cancellation, and zero leftover processes/sockets.
   - Real disposable MPD `0.25` end-to-end verification (`readpicture` + `albumart` + fallback glyph).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import zlib

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import media_artwork as ma  # noqa: E402
from music import mpd_client as mpd  # noqa: E402
from tests.mock_mpd import MockMpdServer  # noqa: E402
from tests.test_mpd_real import DisposableMpd, _find_free_loopback_port  # noqa: E402
from tests.test_music_panel import QUICKSHELL_BIN, MPD_BIN, _run_qs, _assert_clean_qml_logs  # noqa: E402

CLIENT_SCRIPT = str(REPO_ROOT / "music" / "mpd_client.py")
MEDIA_ART_SCRIPT = str(REPO_ROOT / "media_artwork.py")


def make_png(width: int, height: int, color: tuple[int, int, int] = (0x33, 0x77, 0xBB), noise: bool = False) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    comp = zlib.compressobj(level=1 if noise else 9)
    idat = bytearray()
    if noise:
        state = (color[0] << 16) ^ (color[1] << 8) ^ color[2] ^ 0x13572468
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
        row = b"\x00" + bytes(color) * width
        for _ in range(height):
            idat.extend(comp.compress(row))
    idat.extend(comp.flush())
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", bytes(idat)) + chunk(b"IEND", b"")


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        stat_txt = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        rparen = stat_txt.rfind(")")
        if rparen >= 0:
            state = stat_txt[rparen + 2 : rparen + 3]
            if state in ("Z", "X", "x"):
                return False
    except OSError:
        return False
    return True


def _list_mpd_client_pids(needle: str) -> list[int]:
    pids: list[int] = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        pid = int(entry)
        if pid == os.getpid():
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as fh:
                cmd = fh.read().decode("utf-8", errors="replace")
        except OSError:
            continue
        if "mpd_client.py" in cmd and needle in cmd:
            pids.append(pid)
    return pids


def _run_art_cli(args: list[str], env: dict[str, str] | None = None, timeout: float = 15.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, CLIENT_SCRIPT, "art"] + args,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        check=False,
    )


class TestMpdArtworkTransport(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.small_png = make_png(160, 160, (0x22, 0x88, 0xCC), noise=False)
        cls.large_png = make_png(220, 220, (0xAA, 0x44, 0x22), noise=True)
        cls.bomb_png = make_png(5000, 5000, (0x11, 0x22, 0x33), noise=False)
        assert len(cls.large_png) > mpd.ARTWORK_BINARY_LIMIT + 8192
        assert len(cls.large_png) < mpd.MAX_ARTWORK_BYTES
        assert len(cls.bomb_png) < mpd.MAX_ARTWORK_BYTES

    def test_multichunk_binarylimit_readpicture_and_albumart_fallback(self) -> None:
        with MockMpdServer(kind="tcp") as srv, tempfile.TemporaryDirectory(prefix="corner-m7-chunks-") as td:
            cache_dir = os.path.join(td, "mpd-art")
            srv.readpicture_map["A/embedded.flac"] = (self.large_png, "image/png")
            srv.albumart_map["A/folder.flac"] = self.large_png

            # 1. Multi-chunk `readpicture` with `binarylimit 65536`
            r1 = _run_art_cli(["--endpoint", srv.endpoint_id, "--generation", "3", "--cache-dir", cache_dir, "--uri", "A/embedded.flac"])
            self.assertEqual(r1.returncode, 0, r1.stdout)
            p1 = json.loads(r1.stdout)
            self.assertTrue(p1["ok"])
            self.assertFalse(p1["cached"])
            self.assertEqual(p1["source"], "readpicture")
            self.assertEqual(p1["connectionGeneration"], 3)
            self.assertEqual(p1["endpoint"]["id"], srv.endpoint_id)

            cmds = list(srv.received_full_commands)
            self.assertIn(("binarylimit", ["65536"]), cmds)
            rp_offsets = [int(args[1]) for cmd, args in cmds if cmd == "readpicture" and args[0] == "A/embedded.flac"]
            self.assertGreaterEqual(len(rp_offsets), 2, f"Expected multi-chunk readpicture, got offsets={rp_offsets}")
            self.assertEqual(rp_offsets[0], 0)
            self.assertEqual(rp_offsets[1], 65536)

            # Verify 128x128 PNG <= 256 KiB and 0o700 / 0o600 permissions
            self.assertEqual(stat.S_IMODE(os.stat(cache_dir).st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(os.stat(p1["path"]).st_mode), 0o600)
            raw_thumb = Path(p1["path"]).read_bytes()
            self.assertLessEqual(len(raw_thumb), ma.MAX_THUMB_BYTES)
            self.assertEqual(ma.inspect_raster_image(raw_thumb, max_dim=128, max_pixels=128 * 128), ("png", 128, 128))

            # Second identical call hits disk cache without re-invoking readpicture
            before_count = len([c for c in srv.received_commands if c == "readpicture"])
            r1_hit = _run_art_cli(["--endpoint", srv.endpoint_id, "--generation", "3", "--cache-dir", cache_dir, "--uri", "A/embedded.flac"])
            self.assertEqual(r1_hit.returncode, 0, r1_hit.stdout)
            p1_hit = json.loads(r1_hit.stdout)
            self.assertTrue(p1_hit["ok"])
            self.assertTrue(p1_hit["cached"])
            self.assertEqual(p1_hit["path"], p1["path"])
            after_count = len([c for c in srv.received_commands if c == "readpicture"])
            self.assertEqual(after_count, before_count)

            # 2. `readpicture` empty -> multi-chunk `albumart` fallback
            r2 = _run_art_cli(["--endpoint", srv.endpoint_id, "--generation", "3", "--cache-dir", cache_dir, "--uri", "A/folder.flac"])
            self.assertEqual(r2.returncode, 0, r2.stdout)
            p2 = json.loads(r2.stdout)
            self.assertTrue(p2["ok"])
            self.assertFalse(p2["cached"])
            self.assertEqual(p2["source"], "albumart")
            aa_offsets = [int(args[1]) for cmd, args in srv.received_full_commands if cmd == "albumart" and args[0] == "A/folder.flac"]
            self.assertGreaterEqual(len(aa_offsets), 2)
            self.assertEqual(aa_offsets[0], 0)
            self.assertEqual(aa_offsets[1], 65536)

            # 3. Missing in both `readpicture` and `albumart` -> `not_found`
            r3 = _run_art_cli(["--endpoint", srv.endpoint_id, "--generation", "3", "--cache-dir", cache_dir, "--uri", "A/missing.flac"])
            self.assertNotEqual(r3.returncode, 0)
            p3 = json.loads(r3.stdout)
            self.assertFalse(p3["ok"])
            self.assertEqual(p3["code"], "not_found")

    def test_malformed_framing_inconsistent_size_oversized_interrupted_and_deadline(self) -> None:
        with MockMpdServer(kind="tcp") as srv, tempfile.TemporaryDirectory(prefix="corner-m7-faults-") as td:
            cache_dir = os.path.join(td, "mpd-art")

            fault_cases = [
                ("missing_size", lambda _c, _u, _o, _l: b"binary: 4\nabcd\nOK\n", "malformed_binary_framing"),
                ("dup_size", lambda _c, _u, _o, _l: b"size: 4\nsize: 4\nbinary: 4\nabcd\nOK\n", "malformed_binary_framing"),
                ("bad_header", lambda _c, _u, _o, _l: b"bogus: 123\nsize: 4\nbinary: 4\nabcd\nOK\n", "malformed_binary_framing"),
                ("non_numeric_size", lambda _c, _u, _o, _l: b"size: abc\nbinary: 4\nabcd\nOK\n", "malformed_binary_framing"),
                ("negative_binary", lambda _c, _u, _o, _l: b"size: 4\nbinary: -1\nOK\n", "malformed_binary_framing"),
                ("missing_trailing_nl", lambda _c, _u, _o, _l: b"size: 4\nbinary: 4\nabcdXOK\n", "malformed_binary_framing"),
                ("missing_ok", lambda _c, _u, _o, _l: b"size: 4\nbinary: 4\nabcd\nNOPE\n", "malformed_binary_framing"),
                (
                    "inconsistent_declared_size",
                    lambda _c, _u, off, _l: (
                        b"size: 10\nbinary: 5\n12345\nOK\n" if off == 0 else b"size: 12\nbinary: 5\n67890\nOK\n"
                    ),
                    "inconsistent_size",
                ),
                (
                    "chunk_exceeds_declared_size",
                    lambda _c, _u, off, _l: (
                        b"size: 8\nbinary: 5\n12345\nOK\n" if off == 0 else b"size: 8\nbinary: 5\n67890\nOK\n"
                    ),
                    "inconsistent_size",
                ),
                (
                    "chunk_exceeds_binarylimit",
                    lambda _c, _u, _o, _l: b"size: 70000\nbinary: 70000\n" + (b"x" * 70000) + b"\nOK\n",
                    "chunk_too_large",
                ),
                (
                    "oversized_declared_gt_2mib",
                    lambda _c, _u, _o, _l: f"size: {mpd.MAX_ARTWORK_BYTES + 1}\nbinary: 4\nabcd\nOK\n".encode("ascii"),
                    "size_limit",
                ),
                (
                    "interrupted_mid_chunk_disconnect",
                    lambda _c, _u, _o, _l: (b"size: 100\nbinary: 50\n" + (b"x" * 10), True),
                    "incomplete_transfer",
                ),
                (
                    "interrupted_between_chunks",
                    lambda _c, _u, off, _l: b"size: 10\nbinary: 5\n12345\nOK\n" if off == 0 else b"__DISCONNECT__",
                    "disconnect",
                ),
                (
                    "premature_ok_before_complete",
                    lambda _c, _u, off, _l: b"size: 10\nbinary: 5\n12345\nOK\n" if off == 0 else b"OK\n",
                    "incomplete_transfer",
                ),
                (
                    "zero_byte_chunk_before_complete",
                    lambda _c, _u, off, _l: b"size: 10\nbinary: 5\n12345\nOK\n" if off == 0 else b"size: 10\nbinary: 0\n\nOK\n",
                    "incomplete_transfer",
                ),
            ]

            for idx, (label, hook, expected_code) in enumerate(fault_cases):
                with self.subTest(case=label):
                    srv.binary_fault_hook = hook
                    res = _run_art_cli([
                        "--endpoint", srv.endpoint_id,
                        "--generation", "1",
                        "--timeout", "2.0",
                        "--cache-dir", cache_dir,
                        "--uri", f"Fault/{idx}.flac",
                    ])
                    self.assertNotEqual(res.returncode, 0, f"{label}: unexpectedly succeeded: {res.stdout}")
                    payload = json.loads(res.stdout)
                    self.assertFalse(payload["ok"])
                    self.assertEqual(payload["code"], expected_code, f"{label}: {payload}")

            # Transfer deadline enforcement: slow multi-chunk server exceeds --timeout 0.35
            srv.binary_fault_hook = None
            srv.readpicture_map["Slow/track.flac"] = (self.large_png, "image/png")
            srv.binary_delay_sec = 0.25
            t0 = time.monotonic()
            r_to = _run_art_cli([
                "--endpoint", srv.endpoint_id,
                "--generation", "1",
                "--timeout", "0.35",
                "--cache-dir", cache_dir,
                "--uri", "Slow/track.flac",
            ])
            elapsed = time.monotonic() - t0
            srv.binary_delay_sec = 0.0
            self.assertNotEqual(r_to.returncode, 0)
            self.assertEqual(json.loads(r_to.stdout)["code"], "timeout")
            self.assertLess(elapsed, 2.0)

    def test_auth_redaction_capability_and_remote_safeguards(self) -> None:
        secret = "SuperSecretMpdArtPass987"
        with MockMpdServer(kind="tcp", password=secret) as srv, tempfile.TemporaryDirectory(prefix="corner-m7-sec-") as td:
            cache_dir = os.path.join(td, "mpd-art")
            srv.readpicture_map["Auth/01.flac"] = (self.small_png, "image/png")

            # 1. Valid password auth succeeds
            env_ok = os.environ.copy()
            env_ok["MPD_HOST"] = f"{secret}@127.0.0.1"
            env_ok["MPD_PORT"] = str(srv.port)
            r_ok = _run_art_cli(["--endpoint", srv.endpoint_id, "--generation", "2", "--cache-dir", cache_dir, "--uri", "Auth/01.flac"], env=env_ok)
            self.assertEqual(r_ok.returncode, 0, r_ok.stdout)
            self.assertNotIn(secret, r_ok.stdout)

            # 2. Wrong password fails and never leaks secret
            env_bad = os.environ.copy()
            env_bad["MPD_HOST"] = f"{secret}WRONG@127.0.0.1"
            env_bad["MPD_PORT"] = str(srv.port)
            r_bad = _run_art_cli(["--endpoint", srv.endpoint_id, "--generation", "2", "--cache-dir", cache_dir, "--uri", "Auth/01.flac"], env=env_bad)
            self.assertNotEqual(r_bad.returncode, 0)
            self.assertNotIn(secret, r_bad.stdout)
            self.assertNotIn(secret, r_bad.stderr)

            # 3. Remote MPD_HOST fails closed
            env_rem = os.environ.copy()
            env_rem["MPD_HOST"] = "192.0.2.55"
            r_rem = _run_art_cli(["--cache-dir", cache_dir, "--uri", "Auth/01.flac"], env=env_rem)
            self.assertNotEqual(r_rem.returncode, 0)
            self.assertEqual(json.loads(r_rem.stdout)["code"], "remote_rejected")

            # 4. Control character injection in --uri rejected fail-closed
            r_inj = _run_art_cli(["--endpoint", srv.endpoint_id, "--generation", "2", "--cache-dir", cache_dir, "--uri", "Auth/01.flac\nclose"])
            self.assertNotEqual(r_inj.returncode, 0)
            self.assertEqual(json.loads(r_inj.stdout)["code"], "invalid_argument")

        # 5. Server without readpicture or albumart capability fails closed with `unsupported`
        with MockMpdServer(kind="tcp", commands=["commands", "status", "currentsong", "close"]) as srv_noart, \
             tempfile.TemporaryDirectory(prefix="corner-m7-nocap-") as td:
            r_nocap = _run_art_cli([
                "--endpoint", srv_noart.endpoint_id,
                "--generation", "1",
                "--cache-dir", os.path.join(td, "mpd-art"),
                "--uri", "A/01.flac",
            ])
            self.assertNotEqual(r_nocap.returncode, 0)
            self.assertEqual(json.loads(r_nocap.stdout)["code"], "unsupported")
            self.assertNotIn("readpicture", srv_noart.received_commands)
            self.assertNotIn("albumart", srv_noart.received_commands)

    def test_corrupt_svg_pixel_bomb_and_raster_formats(self) -> None:
        with MockMpdServer(kind="tcp") as srv, tempfile.TemporaryDirectory(prefix="corner-m7-img-") as td:
            cache_dir = os.path.join(td, "mpd-art")

            # Malicious / corrupt inputs
            srv.readpicture_map["Bad/svg.flac"] = (b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="100" height="100"/></svg>', "image/svg+xml")
            srv.readpicture_map["Bad/bomb.flac"] = (self.bomb_png, "image/png")
            srv.readpicture_map["Bad/corrupt_png.flac"] = (b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, "image/png")
            srv.readpicture_map["Bad/garbage.flac"] = (b"not a raster image at all 1234567890", "application/octet-stream")

            for uri, expected_codes in [
                ("Bad/svg.flac", ("unsupported_format",)),
                ("Bad/bomb.flac", ("dimensions_exceeded",)),
                ("Bad/corrupt_png.flac", ("invalid_png", "decode_failed")),
                ("Bad/garbage.flac", ("unsupported_format",)),
            ]:
                r = _run_art_cli(["--endpoint", srv.endpoint_id, "--generation", "1", "--cache-dir", cache_dir, "--uri", uri])
                self.assertNotEqual(r.returncode, 0, f"{uri}: {r.stdout}")
                self.assertIn(json.loads(r.stdout)["code"], expected_codes)

            # Valid formats: PNG, JPEG, WebP, GIF
            png_file = Path(td) / "src.png"
            png_file.write_bytes(self.small_png)
            formats: dict[str, bytes] = {"png": self.small_png}
            if shutil.which("magick"):
                for fmt, ext in [("jpeg", "jpg"), ("webp", "webp"), ("gif", "gif")]:
                    dst = Path(td) / f"src.{ext}"
                    subprocess.run(["magick", str(png_file), f"{fmt}:{dst}"], check=True)
                    formats[fmt] = dst.read_bytes()

            for fmt, blob in formats.items():
                uri = f"Good/{fmt}.flac"
                srv.readpicture_map[uri] = (blob, f"image/{fmt}")
                r = _run_art_cli(["--endpoint", srv.endpoint_id, "--generation", "1", "--cache-dir", cache_dir, "--uri", uri])
                self.assertEqual(r.returncode, 0, f"{fmt}: {r.stdout}")
                p = json.loads(r.stdout)
                self.assertTrue(p["ok"])
                raw_t = Path(p["path"]).read_bytes()
                self.assertLessEqual(len(raw_t), ma.MAX_THUMB_BYTES)
                self.assertEqual(ma.inspect_raster_image(raw_t, max_dim=128, max_pixels=128 * 128), ("png", 128, 128))

    def test_independent_mpd_mpris_cache_limits_lru_symlink_and_concurrency(self) -> None:
        with tempfile.TemporaryDirectory(prefix="corner-m7-cache-") as td:
            root = Path(td)
            mpd_cache = root / "omarchy-corner" / "mpd-art"
            mpris_cache = root / "omarchy-corner" / "media-art"
            mpd_cache.mkdir(parents=True, mode=0o700)
            mpris_cache.mkdir(parents=True, mode=0o700)

            thumb_png = make_png(128, 128, (0x44, 0x55, 0x66))
            now = time.time()

            # Seed 135 entries into MPD cache and 40 into MPRIS cache
            for i in range(135):
                name = f"{i:064x}.png"
                p = mpd_cache / name
                p.write_bytes(thumb_png)
                os.chmod(p, 0o600)
                ts = now - (1000 - i)
                os.utime(p, (ts, ts))

            for i in range(40):
                name = f"{(0xA000 + i):064x}.png"
                p = mpris_cache / name
                p.write_bytes(thumb_png)
                os.chmod(p, 0o600)
                ts = now - (1000 - i)
                os.utime(p, (ts, ts))

            # Prune MPD cache with MPD limits (128 / 16 MiB): MPRIS cache stays untouched (still 40)!
            ma.prune_cache(str(mpd_cache), max_files=ma.MPD_MAX_CACHE_FILES, max_bytes=ma.MPD_MAX_CACHE_TOTAL_BYTES)
            mpd_files = sorted(p.name for p in mpd_cache.iterdir() if ma.SAFE_CACHE_NAME_RE.match(p.name))
            mpris_files_before = sorted(p.name for p in mpris_cache.iterdir() if ma.SAFE_CACHE_NAME_RE.match(p.name))
            self.assertEqual(len(mpd_files), 128)
            self.assertEqual(len(mpris_files_before), 40)
            # Oldest 7 MPD entries evicted, newest 128 preserved
            self.assertNotIn(f"{0:064x}.png", mpd_files)
            self.assertIn(f"{134:064x}.png", mpd_files)

            # Prune MPRIS cache with default MPRIS limits (32 / 4 MiB): MPD cache stays at 128!
            ma.prune_cache(str(mpris_cache))
            mpris_files_after = sorted(p.name for p in mpris_cache.iterdir() if ma.SAFE_CACHE_NAME_RE.match(p.name))
            mpd_files_after = sorted(p.name for p in mpd_cache.iterdir() if ma.SAFE_CACHE_NAME_RE.match(p.name))
            self.assertEqual(len(mpris_files_after), 32)
            self.assertEqual(len(mpd_files_after), 128)

            # Byte-cap enforcement: total bytes never exceed max_bytes
            byte_cap_dir = root / "byte-cap"
            byte_cap_dir.mkdir(mode=0o700)
            big_thumb = make_png(128, 128, (0x11, 0x99, 0x33), noise=True)
            for i in range(10):
                p = byte_cap_dir / f"{i:064x}.png"
                p.write_bytes(big_thumb)
                os.chmod(p, 0o600)
                os.utime(p, (now - (20 - i), now - (20 - i)))
            max_two_bytes = len(big_thumb) * 2 + 10
            ma.prune_cache(str(byte_cap_dir), max_files=128, max_bytes=max_two_bytes)
            kept = [p for p in byte_cap_dir.iterdir() if ma.SAFE_CACHE_NAME_RE.match(p.name)]
            self.assertEqual(len(kept), 2)
            self.assertLessEqual(sum(p.stat().st_size for p in kept), max_two_bytes)

            # Freshness (mtime) vs LRU (atime) separation in lookup_cached_thumbnail
            fresh_dir = root / "fresh-cache"
            res_fresh = ma.decode_and_cache_bytes(
                self.small_png,
                cache_key="mpd:unix:/tmp/x:track1.flac",
                cache_dir=str(fresh_dir),
                max_files=ma.MPD_MAX_CACHE_FILES,
                max_bytes=ma.MPD_MAX_CACHE_TOTAL_BYTES,
            )
            fp = Path(res_fresh["path"])
            six_days_ns = int((time.time() - 6 * 86400) * 1e9)
            os.utime(fp, ns=(six_days_ns, six_days_ns))
            hit = ma.lookup_cached_thumbnail(str(fresh_dir), "mpd:unix:/tmp/x:track1.flac")
            self.assertIsNotNone(hit)
            st_after = fp.stat()
            self.assertEqual(st_after.st_mtime_ns, six_days_ns)
            self.assertGreater(st_after.st_atime_ns, six_days_ns)
            # Expired mtime (> 7 days) misses even with fresh atime
            eight_days_ns = int((time.time() - 8 * 86400) * 1e9)
            os.utime(fp, ns=(time.time_ns(), eight_days_ns))
            self.assertIsNone(ma.lookup_cached_thumbnail(str(fresh_dir), "mpd:unix:/tmp/x:track1.flac"))

            # Symlinked cache directory rejected fail-closed
            real_target = root / "real-target"
            real_target.mkdir(mode=0o700)
            symlink_cache = root / "symlink-cache"
            symlink_cache.symlink_to(real_target)
            with self.assertRaises(ma.ArtworkError) as ctx_sym:
                ma._ensure_cache_dir(str(symlink_cache))
            self.assertEqual(ctx_sym.exception.reason, "unsafe_cache_dir")

            # Concurrent writers stress test: 12 processes writing simultaneously with max_files=6
            conc_dir = root / "concurrent-cache"
            conc_dir.mkdir(mode=0o700)
            src_png_path = root / "conc_src.png"
            src_png_path.write_bytes(self.small_png)
            worker_code = (
                "import sys; sys.path.insert(0, sys.argv[1]); import media_artwork as ma; "
                "raw = open(sys.argv[2], 'rb').read(); "
                "res = ma.decode_and_cache_bytes(raw, cache_key=sys.argv[3], cache_dir=sys.argv[4], max_files=6, max_bytes=16*1024*1024); "
                "assert res['ok']"
            )
            procs = [
                subprocess.Popen(
                    [sys.executable, "-c", worker_code, str(REPO_ROOT), str(src_png_path), f"mpd:ep:track-{i}", str(conc_dir)],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                for i in range(12)
            ]
            try:
                for p in procs:
                    out, err = p.communicate(timeout=20.0)
                    self.assertEqual(p.returncode, 0, f"Concurrent worker failed: out={out} err={err}")
            finally:
                for p in procs:
                    if p.poll() is None:
                        p.kill()
                        p.wait(timeout=2.0)

            final_thumbs = [p for p in conc_dir.iterdir() if ma.SAFE_CACHE_NAME_RE.match(p.name)]
            work_left = [p for p in conc_dir.iterdir() if p.name.startswith(".work-")]
            self.assertLessEqual(len(final_thumbs), 6, f"Concurrent writers violated max_files=6: {len(final_thumbs)}")
            self.assertGreaterEqual(len(final_thumbs), 1)
            self.assertEqual(work_left, [])
            for p in final_thumbs:
                self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)

    def test_sigterm_during_stubborn_decoder_kills_entire_process_group_zero_orphans(self) -> None:
        with MockMpdServer(kind="tcp") as srv, tempfile.TemporaryDirectory(prefix="corner-m7-orphan-") as td:
            root = Path(td)
            cache_dir = root / "mpd-art"
            srv.readpicture_map["Slow/decode.flac"] = (self.small_png, "image/png")

            fake_bin = root / "fake-bin"
            fake_bin.mkdir()
            pid_file = root / "decoder_pids.txt"
            fake_magick = fake_bin / "magick"
            # Stubborn decoder that ignores SIGTERM AND spawns a background grandchild
            fake_magick.write_text(
                f"#!/bin/sh\n"
                f"trap '' TERM\n"
                f"sleep 30 &\n"
                f"child=$!\n"
                f"printf '%s %s\\n' \"$$\" \"$child\" > {pid_file}\n"
                f"wait \"$child\"\n",
                encoding="utf-8",
            )
            fake_magick.chmod(0o755)
            env = os.environ.copy()
            env["PATH"] = f"{fake_bin}:{env.get('PATH', '/usr/bin:/bin')}"

            proc = subprocess.Popen(
                [
                    sys.executable, CLIENT_SCRIPT, "art",
                    "--endpoint", srv.endpoint_id,
                    "--generation", "1",
                    "--cache-dir", str(cache_dir),
                    "--decoder", "magick",
                    "--uri", "Slow/decode.flac",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
            )
            pids: list[int] = []
            try:
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    if pid_file.exists():
                        txt = pid_file.read_text(encoding="utf-8").strip()
                        parts = txt.split()
                        if len(parts) == 2 and all(x.isdigit() for x in parts):
                            pids = [int(parts[0]), int(parts[1])]
                            break
                    time.sleep(0.02)
                self.assertEqual(len(pids), 2, "Stubborn fake decoder did not start")

                t0 = time.monotonic()
                proc.send_signal(signal.SIGTERM)
                out, _err = proc.communicate(timeout=4.0)
                elapsed = time.monotonic() - t0
                self.assertNotEqual(proc.returncode, 0)
                self.assertLess(elapsed, 2.0)
                self.assertEqual(json.loads(out)["code"], "cancelled")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2.0)
                for p in pids:
                    if _pid_alive(p):
                        try:
                            os.kill(p, signal.SIGKILL)
                        except OSError:
                            pass

            # Brief settle for kernel reaping, then confirm BOTH decoder and grandchild are dead
            time.sleep(0.1)
            for p in pids:
                self.assertFalse(_pid_alive(p), f"Orphan decoder descendant pid={p} survived SIGTERM")
            work_left = [p for p in cache_dir.iterdir() if p.name.startswith(".work-")] if cache_dir.exists() else []
            self.assertEqual(work_left, [])

    def test_mid_transfer_ack50_does_not_fallback_to_albumart_or_reset_budget(self) -> None:
        with MockMpdServer(kind="tcp") as srv, tempfile.TemporaryDirectory(prefix="corner-m7-ack50-") as td:
            cache_dir = os.path.join(td, "mpd-art")
            # Both readpicture (faulty mid-transfer) and albumart (valid cover) exist for same URI.
            srv.albumart_map["MidAck/track.flac"] = self.small_png

            chunk0 = self.large_png[:65536]
            total_decl = len(self.large_png)

            def _mid_ack_hook(cmd: str, uri: str, offset: int, _limit: int):
                if cmd == "readpicture" and uri == "MidAck/track.flac":
                    if offset == 0:
                        return f"size: {total_decl}\ntype: image/png\nbinary: {len(chunk0)}\n".encode("ascii") + chunk0 + b"\nOK\n"
                    return b"ACK [50@0] {readpicture} No file exists\n"
                return None

            srv.binary_fault_hook = _mid_ack_hook
            r = _run_art_cli([
                "--endpoint", srv.endpoint_id,
                "--generation", "4",
                "--cache-dir", cache_dir,
                "--uri", "MidAck/track.flac",
            ])
            self.assertNotEqual(r.returncode, 0, f"Mid-transfer ACK 50 must fail closed: {r.stdout}")
            payload = json.loads(r.stdout)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["code"], "incomplete_transfer")
            self.assertNotIn("albumart", srv.received_commands, "Must NOT fall back to albumart after receiving partial readpicture bytes")

            # Contrast: legitimate pre-payload ACK 50 at offset 0 (0 bytes received) MUST still fall back to albumart!
            srv.received_commands.clear()
            srv.albumart_map["PreAck/track.flac"] = self.small_png

            def _pre_ack_hook(cmd: str, uri: str, offset: int, _limit: int):
                if cmd == "readpicture" and uri == "PreAck/track.flac" and offset == 0:
                    return b"ACK [50@0] {readpicture} No file exists\n"
                return None

            srv.binary_fault_hook = _pre_ack_hook
            r_pre = _run_art_cli([
                "--endpoint", srv.endpoint_id,
                "--generation", "4",
                "--cache-dir", cache_dir,
                "--uri", "PreAck/track.flac",
            ])
            self.assertEqual(r_pre.returncode, 0, r_pre.stdout)
            p_pre = json.loads(r_pre.stdout)
            self.assertTrue(p_pre["ok"])
            self.assertEqual(p_pre["source"], "albumart")
            self.assertIn("albumart", srv.received_commands)

    def test_cache_review_hardening_fd_utime_lock_timeout_cancel_ancestor_symlink_and_scan_limit(self) -> None:
        import fcntl
        from unittest import mock

        with tempfile.TemporaryDirectory(prefix="corner-m7-cache-hard-") as td:
            root = Path(td)

            # 1. Concurrent cache hit MUST NOT roll back mtime of a newly replaced thumbnail.
            race_cache = root / "race-cache"
            res_old = ma.decode_and_cache_bytes(
                self.small_png,
                cache_key="mpd:ep:race-track",
                cache_dir=str(race_cache),
                max_files=ma.MPD_MAX_CACHE_FILES,
                max_bytes=ma.MPD_MAX_CACHE_TOTAL_BYTES,
            )
            final_path = Path(res_old["path"])
            old_mtime_ns = int((time.time() - 5 * 86400) * 1e9)
            os.utime(final_path, ns=(old_mtime_ns, old_mtime_ns))

            new_thumb_tmp = root / "replacement.png"
            new_thumb_tmp.write_bytes(make_png(128, 128, (0xEE, 0x22, 0x11)))
            os.chmod(new_thumb_tmp, 0o600)
            new_mtime_ns = time.time_ns()
            os.utime(new_thumb_tmp, ns=(new_mtime_ns, new_mtime_ns))
            replaced_ino = new_thumb_tmp.stat().st_ino

            orig_touch = ma._touch_lru_atime
            replaced_during_hit = {"done": False}

            def _interleaved_touch(fd_or_path, st_obj):
                # Simulate another writer atomically replacing final_path BEFORE this reader touches atime!
                if not replaced_during_hit["done"]:
                    replaced_during_hit["done"] = True
                    os.replace(new_thumb_tmp, final_path)
                return orig_touch(fd_or_path, st_obj)

            with mock.patch.object(ma, "_touch_lru_atime", side_effect=_interleaved_touch):
                hit = ma.lookup_cached_thumbnail(str(race_cache), "mpd:ep:race-track")
            self.assertIsNotNone(hit)
            self.assertTrue(replaced_during_hit["done"])
            st_new = final_path.stat()
            self.assertEqual(st_new.st_ino, replaced_ino)
            self.assertEqual(
                st_new.st_mtime_ns,
                new_mtime_ns,
                "Concurrent cache hit corrupted freshness mtime of atomically replaced thumbnail!",
            )

            # 2. Bounded lock acquisition (times out cleanly) & cancellation-aware lock acquisition.
            lock_cache = root / "lock-cache"
            ma._ensure_cache_dir(str(lock_cache))
            lock_file = lock_cache / ma.CACHE_LOCK_FILENAME
            holder_fd = os.open(str(lock_file), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            try:
                fcntl.flock(holder_fd, fcntl.LOCK_EX)

                # 2a. Timeout bound
                t0 = time.monotonic()
                with self.assertRaises(ma.ArtworkError) as ctx_to:
                    with ma._cache_lock(str(lock_cache), timeout_seconds=0.15):
                        pass
                self.assertEqual(ctx_to.exception.reason, "cache_lock_timeout")
                self.assertLess(time.monotonic() - t0, 1.0)

                # 2b. Cancellation wakeup via cancel_state + wakeup pipe
                rfd, wfd = os.pipe()
                os.set_blocking(rfd, False)
                os.set_blocking(wfd, False)
                cancel_state = {"signum": 0}
                import threading

                def _trigger_cancel():
                    time.sleep(0.08)
                    cancel_state["signum"] = signal.SIGTERM
                    os.write(wfd, b"\x01")

                th = threading.Thread(target=_trigger_cancel, daemon=True)
                th.start()
                t1 = time.monotonic()
                try:
                    with self.assertRaises(ma.ArtworkError) as ctx_can:
                        with ma._cache_lock(
                            str(lock_cache),
                            timeout_seconds=5.0,
                            cancel_state=cancel_state,
                            cancel_fd=rfd,
                        ):
                            pass
                    self.assertEqual(ctx_can.exception.reason, "cancelled")
                    self.assertLess(time.monotonic() - t1, 1.0)
                finally:
                    th.join(timeout=2.0)
                    os.close(rfd)
                    os.close(wfd)
            finally:
                fcntl.flock(holder_fd, fcntl.LOCK_UN)
                os.close(holder_fd)

            # 3. Ancestor-directory symlink protection (both existing and non-existent target leaf).
            real_parent = root / "real-parent"
            real_parent.mkdir(mode=0o700)
            sym_parent = root / "sym-parent"
            sym_parent.symlink_to(real_parent)
            target_under_sym = sym_parent / "mpd-art"
            with self.assertRaises(ma.ArtworkError) as ctx_anc1:
                ma._ensure_cache_dir(str(target_under_sym))
            self.assertEqual(ctx_anc1.exception.reason, "unsafe_cache_dir")
            self.assertFalse((real_parent / "mpd-art").exists(), "Must not create directory through symlinked ancestor")

            # Even when the leaf directory already exists inside real_parent, accessing it via sym_parent must fail!
            (real_parent / "mpd-art").mkdir(mode=0o700)
            with self.assertRaises(ma.ArtworkError) as ctx_anc2:
                ma.lookup_cached_thumbnail(str(target_under_sym), "mpd:ep:x")
            self.assertEqual(ctx_anc2.exception.reason, "unsafe_cache_dir")
            with self.assertRaises(ma.ArtworkError) as ctx_anc3:
                ma.decode_and_cache_bytes(self.small_png, "mpd:ep:x", str(target_under_sym))
            self.assertEqual(ctx_anc3.exception.reason, "unsafe_cache_dir")

            # 4. Bounded directory scan truncation MUST fail closed instead of silently reporting success.
            scan_cache = root / "scan-cache"
            scan_cache.mkdir(mode=0o700)
            thumb = make_png(128, 128, (0x11, 0x22, 0x33))
            for i in range(15):
                p = scan_cache / f"{i:064x}.png"
                p.write_bytes(thumb)
                os.chmod(p, 0o600)
            with self.assertRaises(ma.ArtworkError) as ctx_scan:
                ma.prune_cache(str(scan_cache), max_files=5, max_bytes=16 * 1024 * 1024, max_scan_entries=10)
            self.assertEqual(ctx_scan.exception.reason, "cache_limit_unverifiable")

            # And decode_and_cache_bytes fails closed (does not return ok) when prune_cache raises.
            with mock.patch.object(ma, "prune_cache", side_effect=ma.ArtworkError("cache_limit_unverifiable")):
                with self.assertRaises(ma.ArtworkError) as ctx_commit:
                    ma.decode_and_cache_bytes(self.small_png, "mpd:ep:fail-prune", str(scan_cache))
                self.assertEqual(ctx_commit.exception.reason, "cache_limit_unverifiable")
                new_file = scan_cache / ma.cache_key_filename("mpd:ep:fail-prune")
                self.assertFalse(new_file.exists(), "Failed prune commit should roll back freshly written thumbnail")


@unittest.skipIf(QUICKSHELL_BIN is None, "quickshell not installed")
class TestMpdArtworkQuickshell(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.png_a = make_png(160, 160, (0x20, 0x80, 0xCC))
        cls.png_b = make_png(160, 160, (0xCC, 0x50, 0x20))
        cls.png_c = make_png(160, 160, (0x30, 0xB0, 0x50))

    def test_visible_only_dedup_concurrency_priority_negative_cache_and_db_invalidation(self) -> None:
        with MockMpdServer(kind="tcp") as srv, tempfile.TemporaryDirectory(prefix="corner-m7-qs1-") as td:
            cache_dir = os.path.join(td, "mpd-art")
            tracks = []
            # 24 albums; Albums 00..05 have art, Album 06 has NO art (negative cache), Albums 07..23 have art
            for i in range(24):
                alb = f"Album {i:02d}"
                uri = f"Lib/{alb}/01.flac"
                tracks.append({
                    "file": uri,
                    "Title": f"Track {i:02d}",
                    "Artist": f"Artist {i:02d}",
                    "AlbumArtist": f"Artist {i:02d}",
                    "Album": alb,
                    "Genre": "Rock",
                    "Track": "1",
                    "duration": "180.0",
                })
                if i != 6:
                    srv.readpicture_map[uri] = (self.png_a if i % 2 == 0 else self.png_b, "image/png")

            # Current playing track (separate URI)
            cur_uri = "Current/now.flac"
            tracks.append({
                "file": cur_uri,
                "Title": "Priority Now Song",
                "Artist": "Now Artist",
                "AlbumArtist": "Now Artist",
                "Album": "Now Album",
                "Genre": "Rock",
                "Track": "1",
                "duration": "200.0",
            })
            srv.readpicture_map[cur_uri] = (self.png_c, "image/png")
            srv.library = tracks
            srv.queue = [(1, cur_uri)]
            srv.status_map["state"] = "stop"
            srv.status_map["playlistlength"] = "1"
            srv.current_song = {}
            srv.binary_delay_sec = 0.08
            srv.auto_idle_on_mutations = True

            trigger_file = Path(td) / "trigger.txt"
            qml = f"""
import QtQuick
import Quickshell
import "music" as Music

FloatingWindow {{
  id: root
  visible: true
  width: 500
  height: 620

  property int step: 0
  property var report: ({{}})
  property int settleTicks: 0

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
    mpdArtCacheDir: {json.dumps(cache_dir)}
    teardownGraceMs: 200
    defaultAlbumView: "grid"
  }}

  Music.Panel {{
    id: panel
    width: 448
    height: 540
    backend: backend
    viewActive: backend.surfacePinned && backend.activeView === "music"
    maxPanelHeight: 580
    playersOverride: []
  }}

  Timer {{
    interval: 50
    repeat: true
    running: true
    onTriggered: {{
      let grid = findByName(panel, "musicAlbumGrid")
      let nowPlaying = findByName(panel, "musicNowPlaying")

      if (root.step === 0 && backend.sessionReady) {{
        backend.setSessionTab("albums")
        root.step = 1
        return
      }}
      if (root.step === 1 && backend.libraryResultsCurrent && backend.libraryViewKind === "albums" && grid && grid.height > 0) {{
        // Wait for visible initial album tiles to settle
        if (backend.activeArtworkJobs === 0 && backend.pendingArtworkCount === 0 && backend.artworkCacheCount >= 3) {{
          root.report.initialRequestCount = backend.artworkRequestCount
          root.report.initialCacheCount = backend.artworkCacheCount
          root.report.maxConcurrent = backend.artworkMaxConcurrentObserved
          root.report.gridHeight = grid.height
          root.report.gridCellHeight = grid.cellHeight
          // Scroll to bring Album 06 (art-less) into view
          grid.contentY = grid.cellHeight * 2
          root.step = 2
        }}
        return
      }}
      if (root.step === 2) {{
        if (backend.activeArtworkJobs === 0 && backend.pendingArtworkCount === 0 && backend.artworkNegativeCacheCount >= 1) {{
          root.report.afterScrollNegCount = backend.artworkNegativeCacheCount
          root.report.afterScrollReqCount = backend.artworkRequestCount
          // Scroll away and back to Album 06 -> MUST NOT retry Album 06 (negative cache) or cached tiles!
          grid.contentY = 0
          root.step = 3
          root.settleTicks = 0
        }}
        return
      }}
      if (root.step === 3) {{
        root.settleTicks += 1
        if (root.settleTicks >= 3) {{
          grid.contentY = grid.cellHeight * 2
          root.step = 4
          root.settleTicks = 0
        }}
        return
      }}
      if (root.step === 4) {{
        root.settleTicks += 1
        if (root.settleTicks >= 5 && backend.activeArtworkJobs === 0 && backend.pendingArtworkCount === 0) {{
          root.report.afterRevisitReqCount = backend.artworkRequestCount
          // Now start playback of current track -> verify NowPlaying gets priority & loads artwork!
          backend.playQueueItem(1)
          root.step = 5
        }}
        return
      }}
      if (root.step === 5 && backend.currentSongArtworkUrl !== "" && nowPlaying && nowPlaying.artworkReady) {{
        root.report.currentArtLoaded = true
        root.report.maxConcurrentFinal = backend.artworkMaxConcurrentObserved
        // Deduplication check: calling ensureCurrentArtwork again must not spawn a new job
        let reqBefore = backend.artworkRequestCount
        backend.ensureCurrentArtwork(false)
        root.report.dedupDelta = backend.artworkRequestCount - reqBefore
        // Verify database idle event clears negative cache
        backend.updateLibrary()
        root.step = 6
        root.settleTicks = 0
        return
      }}
      if (root.step === 6) {{
        root.settleTicks += 1
        if (backend.artworkNegativeCacheCount === 0 || root.settleTicks >= 20) {{
          root.report.negCacheAfterDbIdle = backend.artworkNegativeCacheCount
          // Trigger unpin -> cancel all artwork work
          backend.surfacePinned = false
          root.step = 7
          root.settleTicks = 0
        }}
        return
      }}
      if (root.step === 7) {{
        root.settleTicks += 1
        if (root.settleTicks >= 8 && !backend.watching && backend.activeArtworkJobs === 0 && backend.pendingArtworkCount === 0) {{
          root.report.unpinnedActiveJobs = backend.activeArtworkJobs
          root.report.unpinnedPending = backend.pendingArtworkCount
          root.report.retainedCacheCount = backend.artworkCacheCount
          console.log("M4_RESULT:" + JSON.stringify(root.report))
          Qt.quit()
        }}
      }}
    }}
  }}
}}
"""
            rep, out, err = _run_qs(qml, timeout=25.0)
            _assert_clean_qml_logs(self, out, err)

            # Visible-only: initial viewport fits <= 6-9 tiles, definitely NOT all 24 albums!
            self.assertLessEqual(rep["initialRequestCount"], 9, f"Off-screen albums were fetched upfront: {rep}")
            self.assertGreaterEqual(rep["initialCacheCount"], 3)
            # Max-2 concurrency strictly honored
            self.assertLessEqual(rep["maxConcurrent"], 2)
            self.assertLessEqual(rep["maxConcurrentFinal"], 2)
            # Negative caching prevented retry storm on revisit
            self.assertGreaterEqual(rep["afterScrollNegCount"], 1)
            self.assertEqual(rep["afterRevisitReqCount"], rep["afterScrollReqCount"], f"Retry storm detected: {rep}")
            # Current playback artwork loaded & deduplicated, database idle clears negative cache
            self.assertTrue(rep["currentArtLoaded"])
            self.assertEqual(rep["dedupDelta"], 0)
            self.assertEqual(rep["negCacheAfterDbIdle"], 0)
            # Unpinned state clean and bounded
            self.assertEqual(rep["unpinnedActiveJobs"], 0)
            self.assertEqual(rep["unpinnedPending"], 0)
            self.assertLessEqual(rep["retainedCacheCount"], 128)
            # Verify off-screen Album 20..23 were NEVER requested from mock MPD!
            fetched_uris = {args[0] for cmd, args in srv.received_full_commands if cmd == "readpicture" and args}
            for offscreen_i in range(18, 24):
                self.assertNotIn(f"Lib/Album {offscreen_i:02d}/01.flac", fetched_uris)
            self.assertEqual(_list_mpd_client_pids(srv.endpoint_id), [])

    def test_stale_rejection_poisoned_path_navigation_cancel_and_unpin_teardown(self) -> None:
        with MockMpdServer(kind="tcp") as srv, tempfile.TemporaryDirectory(prefix="corner-m7-qs2-") as td:
            root = Path(td)
            cache_dir = root / "mpd-art"
            cache_dir.mkdir(mode=0o700)

            tracks = []
            for i in range(6):
                uri = f"Nav/Album {i}/01.flac"
                tracks.append({
                    "file": uri,
                    "Title": f"Song {i}",
                    "Artist": f"Artist {i}",
                    "AlbumArtist": f"Artist {i}",
                    "Album": f"Album {i}",
                    "Genre": "Rock",
                    "Track": "1",
                    "duration": "180.0",
                })
                srv.readpicture_map[uri] = (self.png_a, "image/png")
            srv.library = tracks
            srv.queue = [(1, "Nav/Album 0/01.flac"), (2, "Nav/Album 1/01.flac")]
            srv.status_map["state"] = "play"
            srv.status_map["song"] = "0"
            srv.status_map["songid"] = "1"
            srv.status_map["playlistlength"] = "2"
            srv.current_song = {"file": "Nav/Album 0/01.flac", "Title": "Song 0", "Artist": "Artist 0", "Album": "Album 0", "Id": "1", "Pos": "0", "duration": "180.0"}

            # Wrapper around mpd_client.py that injects a poisoned path for Album 0 and passes everything else through
            wrapper = root / "mpd_client_wrapper.py"
            wrapper.write_text(
                f"#!/usr/bin/env python3\n"
                f"import json, os, subprocess, sys\n"
                f"if len(sys.argv) >= 2 and sys.argv[1] == 'art' and '--uri-stdin' in sys.argv:\n"
                f"    assert 'Nav/Album 0/01.flac' not in sys.argv\n"
                f"    raw_line = sys.stdin.readline()\n"
                f"    payload = json.loads(raw_line) if raw_line.strip() else {{}}\n"
                f"    if payload.get('uri') == 'Nav/Album 0/01.flac':\n"
                f"        gen = 0\n"
                f"        ep = ''\n"
                f"        for i, a in enumerate(sys.argv):\n"
                f"            if a == '--generation' and i + 1 < len(sys.argv): gen = int(sys.argv[i+1])\n"
                f"            if a == '--endpoint' and i + 1 < len(sys.argv): ep = sys.argv[i+1]\n"
                f"        out = {{'ok': True, 'path': '/tmp/evil/' + ('a' * 64) + '.png', 'endpoint': {{'id': ep, 'kind': 'tcp', 'label': ep}}, 'connectionGeneration': gen}}\n"
                f"        sys.stdout.write(json.dumps(out) + '\\n')\n"
                f"        sys.stdout.flush()\n"
                f"        sys.exit(0)\n"
                f"    p = subprocess.run([sys.executable, {json.dumps(CLIENT_SCRIPT)}] + sys.argv[1:], input=raw_line, text=True)\n"
                f"    sys.exit(p.returncode)\n"
                f"os.execv(sys.executable, [sys.executable, {json.dumps(CLIENT_SCRIPT)}] + sys.argv[1:])\n",
                encoding="utf-8",
            )
            wrapper.chmod(0o755)
            srv.binary_delay_sec = 0.2
            srv.auto_idle_on_mutations = True

            qml = f"""
import QtQuick
import Quickshell
import "music" as Music

FloatingWindow {{
  id: root
  visible: true
  width: 500
  height: 600

  property int step: 0
  property int ticks: 0
  property var report: ({{}})

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    clientPath: {json.dumps(str(wrapper))}
    endpointOverride: {json.dumps(srv.endpoint_id)}
    mpdArtCacheDir: {json.dumps(str(cache_dir))}
    teardownGraceMs: 200
    defaultAlbumView: "grid"
  }}

  Music.Panel {{
    id: panel
    width: 448
    height: 540
    backend: backend
    viewActive: backend.surfacePinned && backend.activeView === "music"
    maxPanelHeight: 580
    playersOverride: []
  }}

  Timer {{
    interval: 50
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady && backend.artworkRejectedPathCount >= 1) {{
        // 1. Poisoned cache path for Song 0 was strictly rejected and never passed to Qt Image!
        root.report.poisonRejected = backend.artworkRejectedPathCount
        root.report.poisonUrlEmpty = (backend.currentSongArtworkUrl === "")
        // 2. Switch to Albums grid, let album fetches start, then immediately navigate away to Artists (navigation cancel!)
        backend.setSessionTab("albums")
        root.step = 1
        return
      }}
      if (root.step === 1 && backend.libraryResultsCurrent && backend.activeArtworkJobs > 0) {{
        backend.setSessionTab("artists")
        root.step = 2
        root.ticks = 0
        return
      }}
      if (root.step === 2) {{
        root.ticks += 1
        if (root.ticks >= 4 && backend.activeArtworkJobs === 0 && backend.pendingArtworkCount === 0) {{
          root.report.navCancelClearedPending = (backend.pendingArtworkCount === 0)
          // 3. Switch to Song 1 (real valid artwork), then confirm valid artwork loads
          backend.playQueueItem(2)
          root.step = 3
        }}
        return
      }}
      if (root.step === 3 && backend.currentSong.id === 2 && backend.currentSongArtworkUrl !== "") {{
        root.report.validSong1UrlLoaded = true
        // 4. Unpin and verify clean teardown
        backend.surfacePinned = false
        root.step = 4
        root.ticks = 0
        return
      }}
      if (root.step === 4) {{
        root.ticks += 1
        if (root.ticks >= 8 && !backend.watching && backend.activeArtworkJobs === 0 && backend.pendingArtworkCount === 0) {{
          root.report.teardownClean = true
          console.log("M4_RESULT:" + JSON.stringify(root.report))
          Qt.quit()
        }}
      }}
    }}
  }}
}}
"""
            rep, out, err = _run_qs(qml, timeout=25.0)
            _assert_clean_qml_logs(self, out, err)

            self.assertGreaterEqual(rep["poisonRejected"], 1)
            self.assertTrue(rep["poisonUrlEmpty"])
            self.assertTrue(rep["navCancelClearedPending"])
            self.assertTrue(rep["validSong1UrlLoaded"])
            self.assertTrue(rep["teardownClean"])
            self.assertEqual(_list_mpd_client_pids(srv.endpoint_id), [])

    def test_priority_preemption_stale_track_rejection_and_zero_sockets(self) -> None:
        with MockMpdServer(kind="tcp") as srv, tempfile.TemporaryDirectory(prefix="corner-m7-qs-prio-") as td:
            root = Path(td)
            cache_dir = root / "mpd-art"
            cache_dir.mkdir(mode=0o700)

            tracks = []
            for i in range(6):
                uri = f"Prio/Alb{i}/01.flac"
                tracks.append({
                    "file": uri,
                    "Title": f"AlbTrack {i}",
                    "Artist": f"Art {i}",
                    "AlbumArtist": f"Art {i}",
                    "Album": f"PrioAlbum {i}",
                    "Genre": "Rock",
                    "Track": "1",
                    "duration": "180.0",
                })
                srv.readpicture_map[uri] = (self.png_a, "image/png")

            tracks.append({"file": "Prio/CurA.flac", "Title": "Cur A", "Artist": "Now", "AlbumArtist": "Now", "Album": "NowA", "Genre": "Rock", "Track": "1", "duration": "180.0"})
            tracks.append({"file": "Prio/CurB.flac", "Title": "Cur B", "Artist": "Now", "AlbumArtist": "Now", "Album": "NowB", "Genre": "Rock", "Track": "1", "duration": "180.0"})
            srv.readpicture_map["Prio/CurA.flac"] = (self.png_b, "image/png")
            srv.readpicture_map["Prio/CurB.flac"] = (self.png_c, "image/png")
            srv.library = tracks
            srv.queue = [(10, "Prio/CurA.flac"), (11, "Prio/CurB.flac")]
            srv.status_map["state"] = "stop"
            srv.status_map["playlistlength"] = "2"
            srv.current_song = {}
            srv.auto_idle_on_mutations = True

            # Wrapper delays album artwork by 0.6s and CurA by 0.5s, while CurB returns fast;
            # verifies CurA preempts busy album slots AND switching CurA -> CurB rejects stale CurA!
            wrapper = root / "prio_wrapper.py"
            wrapper.write_text(
                f"#!/usr/bin/env python3\n"
                f"import os, sys, time\n"
                f"if len(sys.argv) >= 2 and sys.argv[1] == 'art':\n"
                f"    if '--album' in sys.argv:\n"
                f"        time.sleep(0.55)\n"
                f"    elif 'Prio/CurA.flac' in sys.argv:\n"
                f"        time.sleep(0.45)\n"
                f"os.execv(sys.executable, [sys.executable, {json.dumps(CLIENT_SCRIPT)}] + sys.argv[1:])\n",
                encoding="utf-8",
            )
            wrapper.chmod(0o755)

            qml = f"""
import QtQuick
import Quickshell
import "music" as Music

FloatingWindow {{
  id: root
  visible: true
  width: 500
  height: 600

  property int step: 0
  property int ticks: 0
  property var report: ({{}})

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    clientPath: {json.dumps(str(wrapper))}
    endpointOverride: {json.dumps(srv.endpoint_id)}
    mpdArtCacheDir: {json.dumps(str(cache_dir))}
    teardownGraceMs: 200
    defaultAlbumView: "grid"
  }}

  Music.Panel {{
    id: panel
    width: 448
    height: 540
    backend: backend
    viewActive: backend.surfacePinned && backend.activeView === "music"
    maxPanelHeight: 580
    playersOverride: []
  }}

  Timer {{
    interval: 40
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady) {{
        backend.setSessionTab("albums")
        root.step = 1
        return
      }}
      if (root.step === 1 && backend.libraryResultsCurrent && backend.activeArtworkJobs === 2 && backend.pendingArtworkCount > 0) {{
        // Both slots are busy with slow albums; start CurA -> must preempt & prioritize current track!
        root.report.maxConcurrentBeforePrio = backend.artworkMaxConcurrentObserved
        backend.playQueueItem(10)
        root.step = 2
        return
      }}
      if (root.step === 2 && backend.currentSong.id === 10 && backend.currentArtworkLoading) {{
        // CurA is now actively running ahead of pending albums! Switch immediately to CurB -> CurA must be cancelled/rejected!
        root.report.curAPreemptedAlbums = true
        backend.playQueueItem(11)
        root.step = 3
        return
      }}
      if (root.step === 3 && backend.currentSong.id === 11 && backend.currentSongArtworkUrl !== "") {{
        root.report.curBLoaded = true
        root.report.curBUrl = backend.currentSongArtworkUrl
        root.report.maxConcurrentOverall = backend.artworkMaxConcurrentObserved
        // Wait briefly to confirm stale CurA never overwrites CurB
        root.ticks += 1
        if (root.ticks >= 8) {{
          root.report.curBStillCurrent = (backend.currentSongArtworkUrl === root.report.curBUrl)
          // Unpin -> confirm zero active jobs, zero pending, zero open MPD sockets after teardown
          backend.surfacePinned = false
          root.step = 4
          root.ticks = 0
        }}
        return
      }}
      if (root.step === 4) {{
        root.ticks += 1
        if (root.ticks >= 8 && !backend.watching && backend.activeArtworkJobs === 0 && backend.pendingArtworkCount === 0) {{
          root.report.unpinnedClean = true
          console.log("M4_RESULT:" + JSON.stringify(root.report))
          Qt.quit()
        }}
      }}
    }}
  }}
}}
"""
            rep, out, err = _run_qs(qml, timeout=25.0)
            _assert_clean_qml_logs(self, out, err)
            self.assertTrue(rep["curAPreemptedAlbums"])
            self.assertTrue(rep["curBLoaded"])
            self.assertTrue(rep["curBStillCurrent"])
            self.assertLessEqual(rep["maxConcurrentOverall"], 2)
            self.assertTrue(rep["unpinnedClean"])
            self.assertEqual(_list_mpd_client_pids(srv.endpoint_id), [])
            # Verify zero open MPD sockets remain on mock server
            deadline = time.monotonic() + 1.0
            while srv._client_socks and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertEqual(len(srv._client_socks), 0, "Expected zero open MPD sockets after teardown grace")

    @unittest.skipIf(MPD_BIN is None or shutil.which("ffmpeg") is None, "mpd and ffmpeg required")
    def test_real_mpd_production_mediacard_nowplaying_and_albums_grid(self) -> None:
        with tempfile.TemporaryDirectory(prefix="corner-m7-qs-real-") as td:
            port = _find_free_loopback_port()
            srv = DisposableMpd(td, port)
            self.addCleanup(srv.stop)
            srv.prepare()

            # Create 3 real FLAC albums: embedded cover, folder cover.png, and no artwork
            emb_png = os.path.join(td, "emb.png")
            Path(emb_png).write_bytes(self.png_a)
            ffmpeg = shutil.which("ffmpeg")
            assert ffmpeg is not None

            def _mk_flac(rel: str, tags: dict[str, str], cover: str | None = None) -> None:
                dest = os.path.join(srv.music_dir, rel)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                cmd = [ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-t", "3.0", "-i", "anullsrc=r=8000:cl=mono"]
                if cover is not None:
                    cmd.extend(["-i", cover, "-map", "0:a", "-map", "1:v", "-c:a", "flac", "-c:v", "copy", "-disposition:v", "attached_pic"])
                else:
                    cmd.extend(["-c:a", "flac"])
                for k, v in tags.items():
                    cmd.extend(["-metadata", f"{k}={v}"])
                cmd.append(dest)
                subprocess.run(cmd, check=True, timeout=10.0)

            _mk_flac("A1/01.flac", {"TITLE": "Embedded Track", "ARTIST": "Art1", "ALBUMARTIST": "Art1", "ALBUM": "Alb1 Embedded"}, cover=emb_png)
            os.makedirs(os.path.join(srv.music_dir, "A2"), exist_ok=True)
            Path(os.path.join(srv.music_dir, "A2", "cover.png")).write_bytes(self.png_b)
            _mk_flac("A2/01.flac", {"TITLE": "Folder Track", "ARTIST": "Art2", "ALBUMARTIST": "Art2", "ALBUM": "Alb2 Folder"}, cover=None)
            _mk_flac("A3/01.flac", {"TITLE": "Plain Track", "ARTIST": "Art3", "ALBUMARTIST": "Art3", "ALBUM": "Alb3 Plain"}, cover=None)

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
                conn.execute("clear")
                id1 = int(mpd.parse_kv_pairs(conn.execute("addid", ("A1/01.flac",)))["Id"])
                id2 = int(mpd.parse_kv_pairs(conn.execute("addid", ("A2/01.flac",)))["Id"])
                id3 = int(mpd.parse_kv_pairs(conn.execute("addid", ("A3/01.flac",)))["Id"])
                conn.execute("playid", (id1,))

            mpd_cache_dir = os.path.join(td, "mpd-art")
            mpris_cache_dir = os.path.join(td, "media-art")

            qml = f"""
import QtQuick
import Quickshell
import "." as Corner
import "music" as Music

FloatingWindow {{
  id: root
  visible: true
  width: 500
  height: 640

  property int step: 0
  property int ticks: 0
  property int openMusicClicks: 0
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

  function countReadyGridImages(item) {{
    if (!item) return 0
    let count = (item.objectName === "albumGridArtworkImage" && item.status === Image.Ready) ? 1 : 0
    let kids = item.children || []
    for (let i = 0; i < kids.length; i++) count += countReadyGridImages(kids[i])
    return count
  }}

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "dashboard"
    mediaCardVisible: true
    endpointOverride: {json.dumps(ep_id)}
    mpdArtCacheDir: {json.dumps(mpd_cache_dir)}
    teardownGraceMs: 200
    defaultAlbumView: "grid"
  }}

  Corner.MediaCard {{
    id: mediaCard
    width: 440
    active: backend.surfacePinned && backend.activeView === "dashboard"
    showMedia: true
    musicBackend: backend
    musicCardAction: "panel"
    artworkCacheDir: {json.dumps(mpris_cache_dir)}
    playersOverride: []
    onOpenMusicRequested: root.openMusicClicks += 1
  }}

  Music.Panel {{
    id: panel
    y: 130
    width: 448
    height: 500
    visible: backend.activeView === "music"
    backend: backend
    viewActive: backend.surfacePinned && backend.activeView === "music"
    maxPanelHeight: 540
    playersOverride: []
  }}

  Timer {{
    interval: 50
    repeat: true
    running: true
    onTriggered: {{
      let nowPlaying = findByName(panel, "musicNowPlaying")
      let grid = findByName(panel, "musicAlbumGrid")

      if (root.step === 0 && mediaCard.isNativeMpdSelected && mediaCard.artworkReady) {{
        root.report.cardHeight = mediaCard.height
        root.report.cardEmbeddedReady = mediaCard.artworkReady
        root.report.cardEmbeddedUrl = mediaCard.displayedArtUrl
        // Verify artwork click still preserves openMusicRequested behavior
        mediaCard.activateArtwork()
        root.report.openMusicClicks = root.openMusicClicks
        // Switch to track 2 (folder cover.png -> albumart fallback)
        backend.playQueueItem({id2})
        root.step = 1
        return
      }}
      if (root.step === 1 && backend.currentSong.id === {id2} && mediaCard.artworkReady && mediaCard.displayedArtUrl !== root.report.cardEmbeddedUrl) {{
        root.report.cardFolderReady = mediaCard.artworkReady
        root.report.cardFolderUrl = mediaCard.displayedArtUrl
        // Switch to track 3 (no artwork -> fallback glyph)
        backend.playQueueItem({id3})
        root.step = 2
        root.ticks = 0
        return
      }}
      if (root.step === 2 && backend.currentSong.id === {id3} && backend.activeArtworkJobs === 0 && backend.pendingArtworkCount === 0 && backend.artworkNegativeCacheCount >= 1) {{
        root.report.cardPlainFallback = (!mediaCard.artworkReady && mediaCard.displayedArtUrl === "")
        // Open expanded Music Panel first, wait for its watcher session to be ready, then switch back to track 1
        backend.activeView = "music"
        root.step = 3
        return
      }}
      if (root.step === 3 && backend.sessionReady && backend.musicPanelOpen) {{
        backend.playQueueItem({id1})
        root.step = 4
        return
      }}
      if (root.step === 4 && backend.sessionReady && backend.currentSong.id === {id1} && nowPlaying && nowPlaying.artworkReady) {{
        root.report.nowPlayingReady = nowPlaying.artworkReady
        backend.setSessionTab("albums")
        root.step = 5
        return
      }}
      if (root.step === 5 && backend.libraryResultsCurrent && backend.libraryViewKind === "albums" && grid) {{
        let readyCount = countReadyGridImages(grid)
        if (readyCount >= 2 && backend.activeArtworkJobs === 0 && backend.pendingArtworkCount === 0) {{
          root.report.albumGridReadyImages = readyCount
          // Unpin and wait for full teardown
          backend.surfacePinned = false
          root.step = 6
          root.ticks = 0
        }}
        return
      }}
      if (root.step === 6) {{
        root.ticks += 1
        if (root.ticks >= 8 && !backend.watching && backend.activeArtworkJobs === 0 && backend.pendingArtworkCount === 0) {{
          root.report.teardownDone = true
          console.log("M4_RESULT:" + JSON.stringify(root.report))
          Qt.quit()
        }}
      }}
    }}
  }}
}}
"""
            rep, out, err = _run_qs(qml, timeout=30.0)
            _assert_clean_qml_logs(self, out, err)

            self.assertEqual(rep["cardHeight"], 120)
            self.assertTrue(rep["cardEmbeddedReady"])
            self.assertEqual(rep["openMusicClicks"], 1)
            self.assertTrue(rep["cardFolderReady"])
            self.assertNotEqual(rep["cardEmbeddedUrl"], rep["cardFolderUrl"])
            self.assertTrue(rep["cardPlainFallback"])
            self.assertTrue(rep["nowPlayingReady"])
            self.assertEqual(rep["albumGridReadyImages"], 2)
            self.assertTrue(rep["teardownDone"])

            # MPRIS cache dir remained completely independent and untouched!
            self.assertFalse(os.path.exists(mpris_cache_dir), "MPRIS cache dir should not be touched by native MPD artwork")
            # MPD cache dir contains the 2 valid 128x128 0o600 thumbnails
            mpd_thumbs = [p for p in Path(mpd_cache_dir).iterdir() if ma.SAFE_CACHE_NAME_RE.match(p.name)]
            self.assertEqual(len(mpd_thumbs), 2)
            # Zero leftover mpd_client.py processes after teardown grace
            self.assertEqual(_list_mpd_client_pids(ep_id), [])

    def test_album_completion_publishes_cached_url_to_pending_current_track(self) -> None:
        """Correction 3A: When an album fetch completes and populates the representative
        track's cache while a current-track request for that same URI is pending in the
        queue, `_drainArtworkQueue` MUST publish the validated cached URL to Now Playing
        without spawning a duplicate fetch."""
        with MockMpdServer(kind="tcp") as srv, tempfile.TemporaryDirectory(prefix="corner-m7-race3a-") as td:
            root = Path(td)
            cache_dir = root / "mpd-art"
            cache_dir.mkdir(mode=0o700)

            srv.library = [
                {"file": "Race/Alb0/01.flac", "Title": "Race Song 0", "Artist": "Art 0", "AlbumArtist": "Art 0", "Album": "RaceAlbum 0", "Genre": "Rock", "Track": "1", "duration": "180.0"},
                {"file": "Race/Alb1/01.flac", "Title": "Race Song 1", "Artist": "Art 1", "AlbumArtist": "Art 1", "Album": "RaceAlbum 1", "Genre": "Rock", "Track": "1", "duration": "180.0"},
            ]
            srv.readpicture_map["Race/Alb0/01.flac"] = (self.png_a, "image/png")
            srv.readpicture_map["Race/Alb1/01.flac"] = (self.png_b, "image/png")
            srv.queue = [(1, "Race/Alb0/01.flac")]
            srv.status_map["state"] = "stop"
            srv.status_map["playlistlength"] = "1"
            srv.current_song = {}
            srv.auto_idle_on_mutations = True

            call_log = root / "art_calls.log"
            term_recv = root / "slot1_term_recv.txt"
            wrapper = root / "race_wrapper.py"
            wrapper.write_text(
                f"#!/usr/bin/env python3\n"
                f"import os, signal, sys, time\n"
                f"if len(sys.argv) >= 2 and sys.argv[1] == 'art':\n"
                f"    with open({json.dumps(str(call_log))}, 'a', encoding='utf-8') as fh:\n"
                f"        fh.write(' '.join(sys.argv[1:]) + '\\n')\n"
                f"    if 'RaceAlbum 1' in sys.argv:\n"
                f"        def _on_term(_signum, _frame):\n"
                f"            with open({json.dumps(str(term_recv))}, 'w', encoding='utf-8') as tf:\n"
                f"                tf.write('1')\n"
                f"        signal.signal(signal.SIGTERM, _on_term)\n"
                f"        # Stay alive briefly after SIGTERM so slot 1 remains busy while slot 0 completes\n"
                f"        end = time.monotonic() + 2.0\n"
                f"        while time.monotonic() < end:\n"
                f"            time.sleep(0.05)\n"
                f"    elif 'RaceAlbum 0' in sys.argv:\n"
                f"        # Wait until slot 1 has been preempted by the pending current-track request\n"
                f"        deadline = time.monotonic() + 5.0\n"
                f"        while not os.path.exists({json.dumps(str(term_recv))}) and time.monotonic() < deadline:\n"
                f"            time.sleep(0.01)\n"
                f"os.execv(sys.executable, [sys.executable, {json.dumps(CLIENT_SCRIPT)}] + sys.argv[1:])\n",
                encoding="utf-8",
            )
            wrapper.chmod(0o755)

            qml = f"""
import QtQuick
import Quickshell
import "music" as Music

FloatingWindow {{
  id: root
  visible: true
  width: 500
  height: 600

  property int step: 0
  property int ticks: 0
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
    clientPath: {json.dumps(str(wrapper))}
    endpointOverride: {json.dumps(srv.endpoint_id)}
    mpdArtCacheDir: {json.dumps(str(cache_dir))}
    teardownGraceMs: 200
    defaultAlbumView: "grid"
  }}

  Music.Panel {{
    id: panel
    width: 448
    height: 540
    backend: backend
    viewActive: backend.surfacePinned && backend.activeView === "music"
    maxPanelHeight: 580
    playersOverride: []
  }}

  Timer {{
    interval: 40
    repeat: true
    running: true
    onTriggered: {{
      let nowPlaying = findByName(panel, "musicNowPlaying")
      if (root.step === 0 && backend.sessionReady) {{
        backend.setSessionTab("albums")
        root.step = 1
        return
      }}
      if (root.step === 1 && backend.libraryResultsCurrent && backend.activeArtworkJobs === 2) {{
        // Both slots are busy (slot 0 = RaceAlbum 0, slot 1 = RaceAlbum 1).
        // Start playing Race/Alb0/01.flac so its current-track request sits pending while slot 0 completes!
        backend.playQueueItem(1)
        root.step = 2
        return
      }}
      if (root.step === 2 && backend.currentSong.id === 1 && backend.currentSongArtworkUrl !== "" && nowPlaying && nowPlaying.artworkReady) {{
        root.report.publishedUrl = backend.currentSongArtworkUrl
        root.report.nowPlayingReady = nowPlaying.artworkReady
        backend.surfacePinned = false
        root.step = 3
        root.ticks = 0
        return
      }}
      if (root.step === 3) {{
        root.ticks += 1
        if (root.ticks >= 8 && !backend.watching && backend.activeArtworkJobs === 0 && backend.pendingArtworkCount === 0) {{
          console.log("M4_RESULT:" + JSON.stringify(root.report))
          Qt.quit()
        }}
      }}
    }}
  }}
}}
"""
            rep, out, err = _run_qs(qml, timeout=25.0)
            _assert_clean_qml_logs(self, out, err)
            self.assertTrue(term_recv.exists(), "Expected slot 1 preemption before slot 0 completed")
            self.assertTrue(rep["nowPlayingReady"])
            self.assertTrue(rep["publishedUrl"].startswith("file://"))
            logged = call_log.read_text(encoding="utf-8").splitlines() if call_log.exists() else []
            uri_calls = [ln for ln in logged if "--uri Race/Alb0/01.flac" in ln]
            self.assertEqual(uri_calls, [], f"Expected pending current-track request to reuse album-populated cache without duplicate fetch, got: {logged}")

    def test_database_idle_invalidates_inflight_current_artwork(self) -> None:
        """Correction 3B: An MPD `database` idle event MUST cancel and reject any superseded
        in-flight current-track artwork fetch (preventing stale artwork or stale negative
        caching) and fetch fresh post-database artwork cleanly."""
        with MockMpdServer(kind="tcp") as srv, tempfile.TemporaryDirectory(prefix="corner-m7-db3b-") as td:
            root = Path(td)
            cache_dir = root / "mpd-art"
            cache_dir.mkdir(mode=0o700)

            srv.queue = [(1, "DbRace/01.flac")]
            srv.status_map.update({"state": "play", "song": "0", "songid": "1", "playlistlength": "1"})
            srv.current_song = {"file": "DbRace/01.flac", "Title": "DB Song", "Artist": "Art", "Album": "Alb", "Id": "1", "Pos": "0", "duration": "180.0"}
            srv.readpicture_map["DbRace/01.flac"] = (self.png_c, "image/png")
            srv.auto_idle_on_mutations = True

            # Call #1 (pre-database) sleeps 0.5s and would return `not_found` (stale);
            # Call #2 (post-database) delegates to real mpd_client.py and returns valid artwork!
            counter_file = root / "call_count.txt"
            started_file = root / "call1_started.txt"
            wrapper = root / "db_wrapper.py"
            wrapper.write_text(
                f"#!/usr/bin/env python3\n"
                f"import json, os, sys, time\n"
                f"if len(sys.argv) >= 2 and sys.argv[1] == 'art' and 'DbRace/01.flac' in sys.argv:\n"
                f"    n = 0\n"
                f"    if os.path.exists({json.dumps(str(counter_file))}):\n"
                f"        n = int(open({json.dumps(str(counter_file))}).read().strip() or '0')\n"
                f"    n += 1\n"
                f"    open({json.dumps(str(counter_file))}, 'w').write(str(n))\n"
                f"    if n == 1:\n"
                f"        open({json.dumps(str(started_file))}, 'w').write('1')\n"
                f"        time.sleep(0.6)\n"
                f"        gen = 0; ep = ''\n"
                f"        for i, a in enumerate(sys.argv):\n"
                f"            if a == '--generation' and i + 1 < len(sys.argv): gen = int(sys.argv[i+1])\n"
                f"            if a == '--endpoint' and i + 1 < len(sys.argv): ep = sys.argv[i+1]\n"
                f"        print(json.dumps({{'ok': False, 'code': 'not_found', 'reason': 'not_found', 'endpoint': {{'id': ep, 'kind': 'tcp', 'label': ep}}, 'connectionGeneration': gen}}), flush=True)\n"
                f"        sys.exit(1)\n"
                f"os.execv(sys.executable, [sys.executable, {json.dumps(CLIENT_SCRIPT)}] + sys.argv[1:])\n",
                encoding="utf-8",
            )
            wrapper.chmod(0o755)

            qml = f"""
import QtQuick
import Quickshell
import "music" as Music

FloatingWindow {{
  id: root
  visible: true
  width: 500
  height: 500

  property int step: 0
  property int ticks: 0
  property var report: ({{}})

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    clientPath: {json.dumps(str(wrapper))}
    endpointOverride: {json.dumps(srv.endpoint_id)}
    mpdArtCacheDir: {json.dumps(str(cache_dir))}
    teardownGraceMs: 200
  }}

  Timer {{
    interval: 40
    repeat: true
    running: true
    onTriggered: {{
      if (root.step === 0 && backend.sessionReady && backend.currentArtworkLoading) {{
        // Call #1 (pre-database) is in flight; trigger MPD `database` idle event!
        backend.updateLibrary()
        root.step = 1
        return
      }}
      if (root.step === 1 && backend.currentSongArtworkUrl !== "") {{
        root.report.postDbUrlLoaded = true
        root.report.negCacheCount = backend.artworkNegativeCacheCount
        root.report.reqCount = backend.artworkRequestCount
        backend.surfacePinned = false
        root.step = 2
        root.ticks = 0
        return
      }}
      if (root.step === 2) {{
        root.ticks += 1
        if (root.ticks >= 8 && !backend.watching && backend.activeArtworkJobs === 0 && backend.pendingArtworkCount === 0) {{
          console.log("M4_RESULT:" + JSON.stringify(root.report))
          Qt.quit()
        }}
      }}
    }}
  }}
}}
"""
            rep, out, err = _run_qs(qml, timeout=25.0)
            _assert_clean_qml_logs(self, out, err)
            self.assertTrue(rep["postDbUrlLoaded"])
            self.assertEqual(rep["negCacheCount"], 0, "Superseded pre-database job must not poison negative cache")
            self.assertGreaterEqual(rep["reqCount"], 2)

    def test_strict_binding_rejects_missing_zero_invalid_and_mismatched_metadata(self) -> None:
        """Correction 4: Successful artwork responses with missing, empty, zero, non-integer,
        or mismatched endpoint/connectionGeneration MUST fail closed even when the cached
        PNG path itself is completely valid."""
        with MockMpdServer(kind="tcp") as srv, tempfile.TemporaryDirectory(prefix="corner-m7-bind4-") as td:
            root = Path(td)
            cache_dir = root / "mpd-art"
            cache_dir.mkdir(mode=0o700)

            # Create a genuinely valid cached PNG inside cache_dir so ONLY binding metadata fails!
            valid_thumb_name = ("b" * 64) + ".png"
            valid_thumb_path = cache_dir / valid_thumb_name
            valid_thumb_path.write_bytes(make_png(128, 128, (0x33, 0x99, 0x55)))
            os.chmod(valid_thumb_path, 0o600)

            uris = [
                "Bind/missing_ep.flac",
                "Bind/empty_ep.flac",
                "Bind/missing_gen.flac",
                "Bind/zero_gen.flac",
                "Bind/string_gen.flac",
                "Bind/mismatched_gen.flac",
                "Bind/valid.flac",
            ]
            srv.queue = [(i + 1, u) for i, u in enumerate(uris)]
            srv.status_map.update({"state": "play", "song": "0", "songid": "1", "playlistlength": str(len(uris))})
            srv.current_song = {"file": uris[0], "Title": "T0", "Artist": "A", "Album": "Alb", "Id": "1", "Pos": "0", "duration": "180.0"}
            srv.auto_idle_on_mutations = True

            wrapper = root / "bind_wrapper.py"
            wrapper.write_text(
                f"#!/usr/bin/env python3\n"
                f"import json, os, sys\n"
                f"if len(sys.argv) >= 2 and sys.argv[1] == 'art':\n"
                f"    gen = 0; ep = ''; uri = ''\n"
                f"    for i, a in enumerate(sys.argv):\n"
                f"        if a == '--generation' and i + 1 < len(sys.argv): gen = int(sys.argv[i+1])\n"
                f"        if a == '--endpoint' and i + 1 < len(sys.argv): ep = sys.argv[i+1]\n"
                f"        if a == '--uri' and i + 1 < len(sys.argv): uri = sys.argv[i+1]\n"
                f"    if '--uri-stdin' in sys.argv:\n"
                f"        raw_line = sys.stdin.readline()\n"
                f"        uri = json.loads(raw_line).get('uri', '') if raw_line.strip() else ''\n"
                f"    ep_obj = {{'id': ep, 'kind': 'tcp', 'label': ep}}\n"
                f"    p = {json.dumps(str(valid_thumb_path))}\n"
                f"    if uri == 'Bind/missing_ep.flac':\n"
                f"        out = {{'ok': True, 'path': p, 'connectionGeneration': gen}}\n"
                f"    elif uri == 'Bind/empty_ep.flac':\n"
                f"        out = {{'ok': True, 'path': p, 'endpoint': {{}}, 'connectionGeneration': gen}}\n"
                f"    elif uri == 'Bind/missing_gen.flac':\n"
                f"        out = {{'ok': True, 'path': p, 'endpoint': ep_obj}}\n"
                f"    elif uri == 'Bind/zero_gen.flac':\n"
                f"        out = {{'ok': True, 'path': p, 'endpoint': ep_obj, 'connectionGeneration': 0}}\n"
                f"    elif uri == 'Bind/string_gen.flac':\n"
                f"        out = {{'ok': True, 'path': p, 'endpoint': ep_obj, 'connectionGeneration': str(gen)}}\n"
                f"    elif uri == 'Bind/mismatched_gen.flac':\n"
                f"        out = {{'ok': True, 'path': p, 'endpoint': ep_obj, 'connectionGeneration': gen + 99}}\n"
                f"    else:\n"
                f"        out = {{'ok': True, 'path': p, 'endpoint': ep_obj, 'connectionGeneration': gen}}\n"
                f"    print(json.dumps(out), flush=True)\n"
                f"    sys.exit(0)\n"
                f"os.execv(sys.executable, [sys.executable, {json.dumps(CLIENT_SCRIPT)}] + sys.argv[1:])\n",
                encoding="utf-8",
            )
            wrapper.chmod(0o755)

            qml = f"""
import QtQuick
import Quickshell
import "music" as Music

FloatingWindow {{
  id: root
  visible: true
  width: 480
  height: 480

  property int caseIdx: 0
  property int ticks: 0
  property var report: ({{ rejectedUrlsEmpty: [], rejectedCounts: [] }})

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    clientPath: {json.dumps(str(wrapper))}
    endpointOverride: {json.dumps(srv.endpoint_id)}
    mpdArtCacheDir: {json.dumps(str(cache_dir))}
    teardownGraceMs: 200
  }}

  Timer {{
    interval: 40
    repeat: true
    running: true
    onTriggered: {{
      if (root.caseIdx === 7) {{
        root.ticks += 1
        if (root.ticks >= 8 && !backend.watching && backend.activeArtworkJobs === 0 && backend.pendingArtworkCount === 0) {{
          console.log("M4_RESULT:" + JSON.stringify(root.report))
          Qt.quit()
        }}
        return
      }}
      if (!backend.sessionReady) return
      // Cases 0..5 are all invalid/missing/zero/mismatched bindings and MUST be rejected
      if (root.caseIdx < 6) {{
        let expectedRej = root.caseIdx + 1
        if (backend.currentSong.id === expectedRej && backend.artworkRejectedStaleCount >= expectedRej && backend.activeArtworkJobs === 0) {{
          root.report.rejectedUrlsEmpty.push(backend.currentSongArtworkUrl === "")
          root.report.rejectedCounts.push(backend.artworkRejectedStaleCount)
          root.caseIdx += 1
          backend.playQueueItem(root.caseIdx + 1)
        }}
        return
      }}
      // Case 6 is valid exact binding and MUST succeed
      if (root.caseIdx === 6 && backend.currentSong.id === 7 && backend.currentSongArtworkUrl !== "") {{
        root.report.validAccepted = true
        root.report.finalCacheCount = backend.artworkCacheCount
        backend.surfacePinned = false
        root.caseIdx = 7
        root.ticks = 0
        return
      }}
    }}
  }}
}}
"""
            rep, out, err = _run_qs(qml, timeout=25.0)
            _assert_clean_qml_logs(self, out, err)
            self.assertEqual(rep["rejectedUrlsEmpty"], [True, True, True, True, True, True])
            self.assertEqual(rep["rejectedCounts"], [1, 2, 3, 4, 5, 6])
            self.assertTrue(rep["validAccepted"])
            self.assertEqual(rep["finalCacheCount"], 1, "Rejected unbound responses must never enter artwork cache")

    def test_albums_list_artwork_thumbnails_row_height_visibility_and_toggle(self) -> None:
        """M8: Albums list view displays compact 28x28 thumbnails without increasing row height,
        strictly scopes fetches to live viewport-intersecting delegates (matching exact requested
        keys before and after deep scrolling, excluding off-screen cacheBuffer delegates),
        preserves scroll restoration without premature top-of-list fetches, exercises the actual
        segmented List/Grid toggle controls, and cancels cleanly on tab navigation."""
        with MockMpdServer(kind="tcp") as srv, tempfile.TemporaryDirectory(prefix="corner-m8-qs-alblist-") as td:
            root = Path(td)
            cache_dir = root / "mpd-art"
            cache_dir.mkdir(mode=0o700)

            tracks = []
            for i in range(42):
                uri = f"ListArt/Alb{i:02d}/01.flac"
                has_artist = (i % 3 != 1)
                tracks.append({
                    "file": uri,
                    "Title": f"Song {i:02d}",
                    "Artist": f"Artist {i:02d}" if has_artist else "",
                    "AlbumArtist": f"Artist {i:02d}" if has_artist else "",
                    "Album": f"Album {i:02d}",
                    "Genre": "Ambient",
                    "duration": "120.0",
                })
                # Album 02 intentionally has no artwork to verify fallback glyph & negative cache
                if i != 2:
                    srv.readpicture_map[uri] = (
                        make_png(64, 64, ((i * 29) % 255, (i * 53) % 255, 190)),
                        "image/png",
                    )
            srv.library = tracks
            srv.queue = [dict(tracks[0], Id="1", Pos="0")]
            srv.current_song = {}
            srv.status_map["playlistlength"] = "1"
            srv.status_map["state"] = "stop"

            qml = f"""
import QtQuick
import Quickshell
import "music" as Music

FloatingWindow {{
  id: root
  visible: true
  width: 480
  height: 540

  property int step: 0
  property int ticks: 0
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

  function collectListThumbStats(listView) {{
    let stats = {{
      readyCount: 0,
      artBoxCount: 0,
      artBoxWidths: [],
      artBoxHeights: [],
      rowHeightsWithSub: [],
      rowHeightsNoSub: [],
      visibleKeys: [],
      offscreenInstantiatedKeys: []
    }}
    if (!listView || !listView.contentItem) return stats
    let kids = listView.contentItem.children || []
    let visEntries = []
    for (let i = 0; i < kids.length; i++) {{
      let row = kids[i]
      if (!row || row.isLibraryRowDelegate !== true || !row.visible || !row.modelData || row.modelData.kind !== "album") continue
      if (row.subtitleText !== "") stats.rowHeightsWithSub.push(row.height)
      else stats.rowHeightsNoSub.push(row.height)
      let box = findByName(row, "albumListArtBox")
      if (box && box.visible) {{
        stats.artBoxCount += 1
        stats.artBoxWidths.push(box.width)
        stats.artBoxHeights.push(box.height)
      }}
      if (row.inViewport) {{
        visEntries.push({{ index: row.index, key: String(row.artKey || "") }})
        let img = findByName(row, "albumListArtworkImage")
        if (img && img.status === Image.Ready) stats.readyCount += 1
      }} else if (row.artKey) {{
        stats.offscreenInstantiatedKeys.push(String(row.artKey))
      }}
    }}
    visEntries.sort(function(a, b) {{ return a.index - b.index }})
    for (let j = 0; j < visEntries.length; j++) stats.visibleKeys.push(visEntries[j].key)
    return stats
  }}

  function allRequestedAlbumKeys() {{
    let keys = []
    let seen = ({{}})
    let posKeys = Object.keys(backend._artworkCacheMap || ({{}}))
    let negKeys = Object.keys(backend._artworkNegativeCache || ({{}}))
    for (let i = 0; i < posKeys.length; i++) {{
      if (posKeys[i].indexOf("album:") === 0 && !seen[posKeys[i]]) {{ seen[posKeys[i]] = true; keys.push(posKeys[i]) }}
    }}
    for (let j = 0; j < negKeys.length; j++) {{
      if (negKeys[j].indexOf("album:") === 0 && !seen[negKeys[j]]) {{ seen[negKeys[j]] = true; keys.push(negKeys[j]) }}
    }}
    keys.sort()
    return keys
  }}

  function countReadyGridImages(item) {{
    if (!item) return 0
    let count = (item.objectName === "albumGridArtworkImage" && item.status === Image.Ready) ? 1 : 0
    let kids = item.children || []
    for (let i = 0; i < kids.length; i++) count += countReadyGridImages(kids[i])
    return count
  }}

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    endpointOverride: {json.dumps(srv.endpoint_id)}
    mpdArtCacheDir: {json.dumps(str(cache_dir))}
    teardownGraceMs: 200
    defaultAlbumView: "list"
    rememberPosition: true
  }}

  Music.Panel {{
    id: panel
    width: 448
    height: 500
    backend: backend
    viewActive: backend.surfacePinned && backend.activeView === "music"
    maxPanelHeight: 540
    playersOverride: []
  }}

  Timer {{
    interval: 50
    repeat: true
    running: true
    onTriggered: {{
      let list = findByName(panel, "musicLibraryList")
      let grid = findByName(panel, "musicAlbumGrid")
      let listBtn = findByName(panel, "musicAlbumListBtn")
      let gridBtn = findByName(panel, "musicAlbumGridBtn")
      let listMouse = findByName(panel, "musicAlbumListMouse")
      let gridMouse = findByName(panel, "musicAlbumGridMouse")

      if (root.step === 0 && backend.sessionReady) {{
        backend.setSessionTab("albums")
        root.step = 1
        return
      }}
      // Step 1: Initial Albums list viewport -> exact key match vs visible delegates
      if (root.step === 1 && backend.libraryResultsCurrent && backend.libraryViewKind === "albums" && list && list.height > 0) {{
        let st = root.collectListThumbStats(list)
        let reqKeys = root.allRequestedAlbumKeys()
        if (st.visibleKeys.length >= 3 && backend.activeArtworkJobs === 0 && backend.pendingArtworkCount === 0 && reqKeys.length >= st.visibleKeys.length && st.readyCount >= st.visibleKeys.length - 1) {{
          root.report.initialStats = st
          root.report.initialVisibleKeys = st.visibleKeys.slice().sort()
          root.report.initialRequestedKeys = reqKeys
          root.report.initialOriginY = list.originY
          root.report.initialContentY = list.contentY
          root.report.initialReqCount = backend.artworkRequestCount
          root.report.initialNegCount = backend.artworkNegativeCacheCount
          root.report.maxConcurrent = backend.artworkMaxConcurrentObserved
          root.report.listSelectedInitially = listBtn ? !!listBtn.selected : false
          root.report.gridSelectedInitially = gridBtn ? !!gridBtn.selected : false
          // Step 2: Deep scroll via positionViewAtIndex to exercise live viewport geometry & potential nonzero originY
          list.positionViewAtIndex(35, ListView.Beginning)
          root.step = 2
          root.ticks = 0
        }}
        return
      }}
      if (root.step === 2 && list) {{
        root.ticks += 1
        let st2 = root.collectListThumbStats(list)
        let req2 = root.allRequestedAlbumKeys()
        if (root.ticks >= 4 && st2.visibleKeys.length >= 3 && backend.activeArtworkJobs === 0 && backend.pendingArtworkCount === 0 && st2.readyCount >= st2.visibleKeys.length) {{
          root.report.deepOriginY = list.originY
          root.report.deepContentY = list.contentY
          root.report.deepVisibleKeys = st2.visibleKeys.slice().sort()
          root.report.deepOffscreenCount = st2.offscreenInstantiatedKeys.length
          root.report.afterDeepRequestedKeys = req2
          root.report.afterDeepMaxConcurrent = backend.artworkMaxConcurrentObserved
          // Step 3: Close & reopen panel to verify scroll restoration (rememberPosition=true)
          backend.surfacePinned = false
          root.step = 3
          root.ticks = 0
        }}
        return
      }}
      if (root.step === 3) {{
        root.ticks += 1
        if (root.ticks >= 8 && !backend.watching && !backend.connected && backend.activeArtworkJobs === 0 && backend.pendingArtworkCount === 0) {{
          root.report.reqCountBeforeReopen = backend.artworkRequestCount
          backend.surfacePinned = true
          root.step = 4
          root.ticks = 0
        }}
        return
      }}
      if (root.step === 4 && backend.sessionReady && backend.libraryResultsCurrent && backend.libraryViewKind === "albums" && list) {{
        root.ticks += 1
        if (root.ticks >= 4 && backend.activeArtworkJobs === 0 && backend.pendingArtworkCount === 0) {{
          let stRestored = root.collectListThumbStats(list)
          root.report.restoredScrollOffset = list.contentY - list.originY
          root.report.restoredVisibleKeys = stRestored.visibleKeys.slice().sort()
          root.report.afterReopenRequestedKeys = root.allRequestedAlbumKeys()
          root.report.reqCountAfterReopen = backend.artworkRequestCount
          // Step 5: Scroll back to top and click ACTUAL segmented Grid toggle MouseArea control
          list.positionViewAtIndex(0, ListView.Beginning)
          root.step = 5
          root.ticks = 0
        }}
        return
      }}
      if (root.step === 5 && gridMouse) {{
        root.ticks += 1
        if (root.ticks >= 2) {{
          root.report.reqCountBeforeGridClick = backend.artworkRequestCount
          gridMouse.clicked(null)
          root.step = 6
          root.ticks = 0
        }}
        return
      }}
      if (root.step === 6 && backend.effectiveAlbumLayoutMode === "grid" && grid && listMouse) {{
        root.ticks += 1
        let gReady = root.countReadyGridImages(grid)
        if (root.ticks >= 3 && gReady >= 3 && backend.activeArtworkJobs === 0 && backend.pendingArtworkCount === 0) {{
          root.report.gridSelectedAfterClick = gridBtn ? !!gridBtn.selected : false
          root.report.listSelectedAfterClick = listBtn ? !!listBtn.selected : false
          root.report.gridReadyCount = gReady
          // Click ACTUAL segmented List toggle MouseArea control to return to List view
          listMouse.clicked(null)
          root.step = 7
          root.ticks = 0
        }}
        return
      }}
      if (root.step === 7 && backend.effectiveAlbumLayoutMode === "list" && list) {{
        root.ticks += 1
        if (root.ticks >= 3 && backend.activeArtworkJobs === 0 && backend.pendingArtworkCount === 0) {{
          root.report.listSelectedAfterReturnClick = listBtn ? !!listBtn.selected : false
          root.report.gridSelectedAfterReturnClick = gridBtn ? !!gridBtn.selected : false
          // Navigate away from Albums and unpin -> verify clean teardown
          backend.setSessionTab("queue")
          backend.surfacePinned = false
          root.step = 8
          root.ticks = 0
        }}
        return
      }}
      if (root.step === 8) {{
        root.ticks += 1
        if (root.ticks >= 8 && !backend.watching && backend.activeArtworkJobs === 0 && backend.pendingArtworkCount === 0) {{
          root.report.teardownClean = true
          console.log("M4_RESULT:" + JSON.stringify(root.report))
          Qt.quit()
        }}
      }}
    }}
  }}
}}
"""
            rep, out, err = _run_qs(qml, timeout=30.0)
            _assert_clean_qml_logs(self, out, err)

            st = rep["initialStats"]
            self.assertGreaterEqual(st["readyCount"], 3)
            self.assertGreaterEqual(st["artBoxCount"], 3)
            self.assertTrue(all(w == 28 for w in st["artBoxWidths"]), f"Expected 28px thumbnails: {st}")
            self.assertTrue(all(h == 28 for h in st["artBoxHeights"]), f"Expected 28px thumbnails: {st}")
            self.assertTrue(len(st["rowHeightsWithSub"]) > 0 and all(h == 40 for h in st["rowHeightsWithSub"]), f"Row height with subtitle changed: {st}")
            self.assertTrue(len(st["rowHeightsNoSub"]) > 0 and all(h == 34 for h in st["rowHeightsNoSub"]), f"Row height without subtitle changed: {st}")

            # 1. Exact requested artwork keys MUST match ONLY actually visible initial delegates (zero off-screen cacheBuffer!)
            init_vis = set(rep["initialVisibleKeys"])
            init_req = set(rep["initialRequestedKeys"])
            self.assertEqual(init_req, init_vis, f"Initial requested keys diverged from visible delegates: req={init_req} vis={init_vis}")
            self.assertLessEqual(rep["maxConcurrent"], 2)
            self.assertGreaterEqual(rep["initialNegCount"], 1, "Missing artwork album should be negatively cached")

            # 2. After deep scrolling to index 35, visible keys are disjoint from initial top viewport,
            #    and newly requested keys MUST match ONLY actually visible deep-scrolled delegates!
            deep_vis = set(rep["deepVisibleKeys"])
            after_deep_req = set(rep["afterDeepRequestedKeys"])
            self.assertTrue(init_vis.isdisjoint(deep_vis), f"Expected disjoint deep-scrolled viewport: init={init_vis} deep={deep_vis}")
            self.assertEqual(
                after_deep_req,
                init_vis | deep_vis,
                f"Deep scroll requested off-screen albums: extra={after_deep_req - (init_vis | deep_vis)} missing={(init_vis | deep_vis) - after_deep_req}",
            )
            self.assertGreater(rep["deepOffscreenCount"], 0, "Expected off-screen cacheBuffer delegates to exist and be excluded")
            self.assertLessEqual(rep["afterDeepMaxConcurrent"], 2)

            # 3. Scroll restoration on reopen restores deep offset and fetches ONLY actually visible restored albums
            #    (never premature top-of-list or off-screen cacheBuffer albums!)
            restored_vis = set(rep["restoredVisibleKeys"])
            after_reopen_req = set(rep["afterReopenRequestedKeys"])
            self.assertGreater(rep["restoredScrollOffset"], 200.0, f"Expected deep scroll restoration: {rep}")
            self.assertTrue(init_vis.isdisjoint(restored_vis), f"Expected deep restored viewport: {rep}")
            self.assertEqual(
                after_reopen_req,
                init_vis | deep_vis | restored_vis,
                f"Scroll restoration requested off-screen albums: extra={after_reopen_req - (init_vis | deep_vis | restored_vis)}",
            )

            # 3b. Cross-check server-side `readpicture` URIs: every fetched album URI must belong strictly to
            #     actually visible Albums list/grid viewports (zero off-screen cacheBuffer requests reached MPD!).
            fetched_uris = {
                cmd[1][0]
                for cmd in srv.received_full_commands
                if cmd and cmd[0] == "readpicture" and len(cmd) >= 2 and isinstance(cmd[1], list) and len(cmd[1]) >= 1
            }
            expected_album_indices = {int(k.split('"Album ')[1][:2]) for k in (after_reopen_req | init_vis | deep_vis | restored_vis)}
            # Grid view after clicking musicAlbumGridMouse at index 0 can show up to rows 0..8 (3x3 tiles)
            allowed_uris = {f"ListArt/Alb{idx:02d}/01.flac" for idx in (expected_album_indices | set(range(9)))}
            self.assertTrue(
                fetched_uris.issubset(allowed_uris),
                f"Off-screen album URIs reached MPD server: extra={fetched_uris - allowed_uris}",
            )

            # 4. Actual segmented toggle MouseArea controls switch List -> Grid -> List cleanly
            self.assertTrue(rep["listSelectedInitially"])
            self.assertFalse(rep["gridSelectedInitially"])
            self.assertTrue(rep["gridSelectedAfterClick"])
            self.assertFalse(rep["listSelectedAfterClick"])
            self.assertGreaterEqual(rep["gridReadyCount"], 3)
            self.assertTrue(rep["listSelectedAfterReturnClick"])
            self.assertFalse(rep["gridSelectedAfterReturnClick"])
            self.assertTrue(rep["teardownClean"])
            self.assertEqual(_list_mpd_client_pids(srv.endpoint_id), [])

    def test_rapid_navigation_away_from_pending_scroll_restore_does_not_suppress_artwork(self):
        """Rapid navigation away from a pending scroll restore must clear stale
        restoration state and never leave Albums artwork scheduling suppressed."""
        with tempfile.TemporaryDirectory(prefix="corner-art-rapid-nav-") as td:
            cache_dir = Path(td) / "mpd-artwork"
            srv = MockMpdServer()
            srv.start()
            self.addCleanup(srv.stop)

            cover_png = make_png(48, 48, (90, 170, 220))
            tracks = []
            for i in range(12):
                uri = f"RapidNav/Alb{i:02d}/01.flac"
                tracks.append({
                    "file": uri,
                    "Title": f"Song {i:02d}",
                    "Artist": f"Artist {i:02d}",
                    "AlbumArtist": f"Artist {i:02d}",
                    "Album": f"Album {i:02d}",
                    "Track": "1",
                    "duration": "120.0",
                })
                srv.readpicture_map[uri] = (cover_png, "image/png")
            srv.library = tracks
            srv.queue = [dict(tracks[0], Id="1", Pos="0")]
            srv.current_song = {}
            srv.status_map["playlistlength"] = "1"
            srv.status_map["state"] = "stop"

            qml = f"""
import QtQuick
import Quickshell
import "music" as Music
import "music/Model.js" as Model

FloatingWindow {{
  id: root
  visible: true
  width: 480
  height: 500
  property int step: 0
  property int ticks: 0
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

  function collectVisibleKeys(list) {{
    let keys = []
    if (!list || !list.contentItem) return keys
    let kids = list.contentItem.children || []
    let topY = list.contentY
    let botY = topY + list.height
    for (let i = 0; i < kids.length; i++) {{
      let ch = kids[i]
      if (!ch || ch.isLibraryRowDelegate !== true || !ch.visible || !ch.showAlbumThumb) continue
      if ((ch.y + ch.height) > topY && ch.y < botY) {{
        let k = Model.albumArtworkKey(ch.modelData)
        if (k) keys.push(k)
      }}
    }}
    return keys
  }}

  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    endpointOverride: {json.dumps(srv.endpoint_id)}
    mpdArtCacheDir: {json.dumps(str(cache_dir))}
    teardownGraceMs: 200
    defaultAlbumView: "list"
    rememberPosition: true
  }}

  Music.Panel {{
    id: panel
    width: 448
    height: 480
    backend: backend
    viewActive: backend.surfacePinned && backend.activeView === "music"
    maxPanelHeight: 500
    playersOverride: []
  }}

  Timer {{
    interval: 60
    repeat: true
    running: true
    onTriggered: {{
      let libView = root.findByName(panel, "musicLibraryView")
      if (root.step === 0 && backend.connected && backend.sessionReady && libView) {{
        // Start on Artists with a saved deep scroll + page 50, then rapidly navigate
        // to Albums (page 0, no saved scroll) BEFORE Artists finishes restoring.
        backend.setSessionScrollOffset("artists", 600)
        backend.setSessionPageStart("artists", 50)
        backend.setSessionTab("artists")
        libView.requestScrollRestore(600, 50, "tab:artists|bc:")
        root.report.pendingBeforeRapidNav = !!libView.pendingScrollRestore
        // Immediately switch to Albums list without waiting for Artists restore
        backend.setSessionTab("albums")
        backend.setSessionAlbumLayout("list")
        root.step = 1
        root.ticks = 0
        return
      }}
      if (root.step === 1 && backend.libraryResultsCurrent && backend.sessionActiveTab === "albums" && backend.libraryViewKind === "albums") {{
        root.ticks += 1
        let list = root.findByName(panel, "musicLibraryList")
        let vis = root.collectVisibleKeys(list)
        let ready = 0
        if (list && list.contentItem) {{
          let kids = list.contentItem.children || []
          for (let i = 0; i < kids.length; i++) {{
            let img = root.findByName(kids[i], "albumListArtworkImage")
            if (img && img.status === Image.Ready) ready += 1
          }}
        }}
        if (root.ticks >= 4 && ready >= 3 && backend.activeArtworkJobs === 0 && backend.pendingArtworkCount === 0) {{
          root.report.pendingAfterRapidNav = !!libView.pendingScrollRestore
          root.report.expectedPageAfterRapidNav = libView.expectedScrollPageStart
          root.report.visibleKeysAfterRapidNav = vis
          root.report.readyCountAfterRapidNav = ready
          // Also verify stale page-start mismatch on finished current results clears itself
          libView.requestScrollRestore(450, 999, "tab:albums|bc:")
          root.step = 2
          root.ticks = 0
        }}
        return
      }}
      if (root.step === 2) {{
        root.ticks += 1
        if (root.ticks >= 3) {{
          root.report.pendingAfterPageMismatch = !!libView.pendingScrollRestore
          backend.surfacePinned = false
          root.step = 3
          root.ticks = 0
        }}
        return
      }}
      if (root.step === 3) {{
        root.ticks += 1
        if (root.ticks >= 8 && !backend.watching && backend.activeArtworkJobs === 0) {{
          console.log("M4_RESULT:" + JSON.stringify(root.report))
          Qt.quit()
        }}
      }}
    }}
  }}
}}
"""
            rep, out, err = _run_qs(qml, timeout=25.0)
            _assert_clean_qml_logs(self, out, err)
            self.assertTrue(rep["pendingBeforeRapidNav"], "Expected pending scroll restore before rapid navigation")
            self.assertFalse(rep["pendingAfterRapidNav"], f"Stale pendingScrollRestore survived rapid tab switch: {rep}")
            self.assertEqual(rep["expectedPageAfterRapidNav"], -1)
            self.assertGreaterEqual(rep["readyCountAfterRapidNav"], 3, f"Artwork scheduling was suppressed after rapid nav: {rep}")
            self.assertFalse(rep["pendingAfterPageMismatch"], f"Out-of-range page restore stayed stuck: {rep}")
            self.assertEqual(_list_mpd_client_pids(srv.endpoint_id), [])

    def test_backend_keeps_mpd_uris_out_of_helper_argv_for_artwork_and_queue_actions(self) -> None:
        secret_uri = "https://alice:topsecret@stream.example.invalid/live/track.flac?token=secretToken42#frag"
        img_png = make_png(128, 128, (0x44, 0x77, 0xBB))
        with MockMpdServer(kind="tcp") as srv, tempfile.TemporaryDirectory(prefix="corner-mpd-stdin-qs-") as td:
            cache_dir = os.path.join(td, "mpd-art")
            os.makedirs(cache_dir, mode=0o700, exist_ok=True)
            argv_log = os.path.join(td, "mpd-client-argv.log")
            client_wrap = os.path.join(td, "mpd_client_wrap.py")
            with open(client_wrap, "w", encoding="utf-8") as f:
                f.write(
                    "import runpy, sys\n"
                    f"with open({argv_log!r}, 'a', encoding='utf-8') as lf:\n"
                    "    lf.write(' '.join(sys.argv) + '\\n')\n"
                    f"sys.path.insert(0, {os.path.dirname(CLIENT_SCRIPT)!r})\n"
                    f"sys.argv[0] = {CLIENT_SCRIPT!r}\n"
                    f"runpy.run_path({CLIENT_SCRIPT!r}, run_name='__main__')\n"
                )

            srv.queue = [(10, secret_uri)]
            srv.readpicture_map[secret_uri] = (img_png, "image/png")
            srv.status_map.update({
                "state": "play",
                "song": "0",
                "songid": "10",
                "playlist": "5",
                "playlistlength": "1",
                "elapsed": "5.0",
                "duration": "180.0",
            })
            srv.current_song = {
                "file": secret_uri,
                "Artist": "Stream Artist",
                "Album": "Stream Album",
                "Id": "10",
                "Pos": "0",
                "duration": "180.0",
            }
            srv.auto_idle_on_mutations = True

            qml = f"""
import QtQuick
import Quickshell
import "music" as Music

FloatingWindow {{
  id: root
  visible: true
  width: 480
  height: 480
  Music.Backend {{
    id: backend
    enabled: true
    surfacePinned: true
    activeView: "music"
    clientPath: {json.dumps(client_wrap)}
    endpointOverride: {json.dumps(srv.endpoint_id)}
    mpdArtCacheDir: {json.dumps(cache_dir)}
    teardownGraceMs: 200
    onActionCompleted: function(ok, outcome, actionName, errMsg) {{
      if (actionName === "append") {{
        root.report.appendOk = ok
        root.report.appendOutcome = outcome
        root.report.appendErr = errMsg
        root.done = true
        backend.surfacePinned = false
      }}
    }}
  }}
  property bool appended: false
  property bool done: false
  property var report: ({{}})
  Timer {{
    interval: 80
    repeat: true
    running: true
    property int ticks: 0
    onTriggered: {{
      ticks += 1
      if (ticks > 200) {{
        root.report.timeout = true
        root.report.lastError = backend.lastError
        root.report.actionBusy = backend.actionBusy
        root.report.watching = backend.watching
        root.report.activeArt = backend.activeArtworkJobs
        console.log("M4_RESULT:" + JSON.stringify(root.report))
        Qt.quit()
        return
      }}
      if (!root.appended && backend.sessionReady && backend.currentSongArtworkUrl !== "") {{
        root.report.title = backend.currentSong ? backend.currentSong.title : ""
        root.report.artUrl = backend.currentSongArtworkUrl
        root.appended = true
        root.report.appendRet = backend.appendToQueue([{json.dumps(secret_uri)}])
      }} else if (root.done && !backend.watching && backend.activeArtworkJobs === 0) {{
        console.log("M4_RESULT:" + JSON.stringify(root.report))
        Qt.quit()
      }}
    }}
  }}
}}
"""
            rep, out, err = _run_qs(qml, timeout=25.0)
            _assert_clean_qml_logs(self, out, err)
            self.assertFalse(rep.get("timeout"), f"Timed out: {rep}\nOUT:\n{out}\nERR:\n{err}")
            self.assertEqual(rep.get("title"), "track")
            self.assertTrue(str(rep.get("artUrl", "")).startswith("file://"), rep)
            self.assertTrue(rep.get("appendOk"), rep)
            self.assertEqual(len(srv.queue), 2, srv.queue)
            self.assertEqual(srv.queue[-1][1], secret_uri)

            logged = Path(argv_log).read_text(encoding="utf-8")
            self.assertIn("--uri-stdin", logged)
            self.assertIn("--uris-stdin", logged)
            self.assertNotIn("topsecret", logged)
            self.assertNotIn("secretToken42", logged)
            self.assertNotIn("stream.example.invalid", logged)
            self.assertEqual(_list_mpd_client_pids(srv.endpoint_id), [])


if __name__ == "__main__":
    unittest.main()
