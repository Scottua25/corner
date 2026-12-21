import http.server
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import socketserver
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "media_artwork.py"

spec = importlib.util.spec_from_file_location("corner_media_artwork", HELPER)
art = importlib.util.module_from_spec(spec)
spec.loader.exec_module(art)


def make_png(width, height, color=(0x22, 0x66, 0xAA)):
    def chunk(tag, data):
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    row = b"\x00" + bytes(color) * width
    comp = zlib.compressobj(level=9)
    idat = bytearray()
    for _ in range(height):
        idat.extend(comp.compress(row))
    idat.extend(comp.flush())
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", bytes(idat)) + chunk(b"IEND", b"")


def make_rgba_png(width, height, color=(0x22, 0x66, 0xAA, 0xCC)):
    def chunk(tag, data):
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    row = b"\x00" + bytes(color) * width
    comp = zlib.compressobj(level=9)
    idat = bytearray()
    for _ in range(height):
        idat.extend(comp.compress(row))
    idat.extend(comp.flush())
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", bytes(idat)) + chunk(b"IEND", b"")


def make_gif_header(width, height):
    return b"GIF89a" + struct.pack("<HH", width, height) + b"\x00\x00\x00;"


def make_webp_vp8x_header(width, height):
    w = width - 1
    h = height - 1
    payload = (
        b"\x00\x00\x00\x00"
        + bytes((w & 0xFF, (w >> 8) & 0xFF, (w >> 16) & 0xFF))
        + bytes((h & 0xFF, (h >> 8) & 0xFF, (h >> 16) & 0xFF))
    )
    return b"RIFF" + struct.pack("<I", 4 + 8 + len(payload)) + b"WEBP" + b"VP8X" + struct.pack("<I", len(payload)) + payload


def make_jpeg_sof0_header(width, height):
    # Minimal SOI + SOF0 marker header for dimension pre-check tests.
    sof_body = struct.pack(">BHHB", 8, height, width, 3) + b"\x01\x11\x00\x02\x11\x00\x03\x11\x00"
    return b"\xff\xd8\xff\xc0" + struct.pack(">H", len(sof_body) + 2) + sof_body + b"\xff\xd9"


class _ArtworkTestServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        exc_type = sys.exc_info()[0]
        if exc_type in (ConnectionResetError, BrokenPipeError):
            return
        super().handle_error(request, client_address)


class MediaArtworkHelperTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.valid_png = make_png(240, 160, (0x33, 0x88, 0xCC))
        cls.valid_png_alt = make_png(200, 200, (0xCC, 0x44, 0x22))
        cls.bomb_png = make_png(5000, 5000, (0x11, 0x22, 0x33))
        assert len(cls.bomb_png) < art.MAX_ARTWORK_BYTES

    def _run_helper(self, args, timeout=15, env=None):
        return subprocess.run(
            [sys.executable, str(HELPER)] + args,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            check=False,
        )

    def test_url_validation_rules(self):
        self.assertEqual(art.validate_artwork_url("https://cdn.example.invalid/art.jpg")[0], "remote")
        self.assertEqual(art.validate_artwork_url("file:///tmp/Album%20Art/cover.png"), ("file", "/tmp/Album Art/cover.png"))
        self.assertEqual(art.validate_artwork_url("file:///tmp/Album Art/cover.png"), ("file", "/tmp/Album Art/cover.png"))

        for bad in [
            "",
            "http://example.invalid/a.png",
            "http://127.0.0.1:8080/a.png",
            "https://user:pass@example.invalid/a.png",
            "https://example.invalid/a.png\nHeader: x",
            "https://example.invalid/a b.png",
            "https://example.invalid/" + "a" * 2100,
            "file://remote-host/share/cover.png",
            "file://relative/path.png",
            "data:image/png;base64,AAAA",
            "javascript:alert(1)",
            "ftp://example.invalid/cover.png",
        ]:
            with self.assertRaises(art.ArtworkError, msg=f"Should reject {bad!r}"):
                art.validate_artwork_url(bad)

        # Loopback HTTP is only allowed with explicit test-only flag.
        self.assertEqual(art.validate_artwork_url("http://127.0.0.1:8080/a.png", allow_loopback_http=True)[0], "remote")
        with self.assertRaises(art.ArtworkError):
            art.validate_artwork_url("http://example.invalid/a.png", allow_loopback_http=True)

    def test_header_inspection_rejects_bombs_and_non_raster_formats(self):
        self.assertEqual(art.inspect_raster_image(self.valid_png), ("png", 240, 160))
        with self.assertRaises(art.ArtworkError) as ctx:
            art.inspect_raster_image(self.bomb_png)
        self.assertEqual(ctx.exception.reason, "dimensions_exceeded")

        with self.assertRaises(art.ArtworkError) as ctx_gif:
            art.inspect_raster_image(make_gif_header(5000, 100))
        self.assertEqual(ctx_gif.exception.reason, "dimensions_exceeded")

        with self.assertRaises(art.ArtworkError) as ctx_webp:
            art.inspect_raster_image(make_webp_vp8x_header(4097, 100))
        self.assertEqual(ctx_webp.exception.reason, "dimensions_exceeded")

        with self.assertRaises(art.ArtworkError) as ctx_jpg:
            art.inspect_raster_image(make_jpeg_sof0_header(5000, 5000))
        self.assertEqual(ctx_jpg.exception.reason, "dimensions_exceeded")

        for non_raster in [
            b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="10" height="10"/></svg>',
            b"<html><body>404</body></html>",
            b"not an image at all",
            b"\x89PNG\r\n\x1a\n" + b"\x00" * 40,
        ]:
            with self.assertRaises(art.ArtworkError):
                art.inspect_raster_image(non_raster)

    def test_decoders_produce_bounded_thumbnails_across_formats(self):
        decoders = [d for d in ("magick", "ffmpeg") if shutil.which(d)]
        self.assertTrue(decoders, "Expected magick or ffmpeg to be installed")
        with tempfile.TemporaryDirectory(prefix="corner-art-fmts-") as td:
            root = Path(td)
            sources = {}
            png_src = root / "cover.png"
            png_src.write_bytes(self.valid_png)
            sources["png"] = png_src
            if shutil.which("magick"):
                for fmt, ext in [("jpeg", "jpg"), ("webp", "webp"), ("gif", "gif")]:
                    dst = root / f"cover.{ext}"
                    subprocess.run(["magick", str(png_src), f"{fmt}:{dst}"], check=True)
                    sources[fmt] = dst
                # Multi-frame animated GIF must thumbnail cleanly from frame 0.
                anim = root / "anim.gif"
                subprocess.run(["magick", str(png_src), str(png_src), f"gif:{anim}"], check=True)
                sources["anim_gif"] = anim

            for dec in decoders:
                for label, src_path in sources.items():
                    cache_dir = root / f"cache-{dec}-{label}"
                    res = self._run_helper([
                        "fetch", "--cache-dir", str(cache_dir), "--decoder", dec, "--", f"file://{src_path}",
                    ])
                    self.assertEqual(res.returncode, 0, f"{dec}/{label}: {res.stdout} {res.stderr}")
                    payload = json.loads(res.stdout)
                    self.assertTrue(payload["ok"])
                    thumb = Path(payload["path"])
                    self.assertTrue(thumb.is_file())
                    self.assertEqual(stat.S_IMODE(thumb.stat().st_mode), 0o600)
                    fmt, w, h = art.inspect_raster_image(thumb.read_bytes(), max_dim=art.THUMBNAIL_SIZE, max_pixels=art.THUMBNAIL_SIZE ** 2)
                    self.assertEqual((fmt, w, h), ("png", art.THUMBNAIL_SIZE, art.THUMBNAIL_SIZE))

    def test_decoder_defense_in_depth_rejects_bomb_even_if_precheck_bypassed(self):
        decoders = [d for d in ("magick", "ffmpeg") if shutil.which(d)]
        self.assertTrue(decoders)
        with tempfile.TemporaryDirectory(prefix="corner-art-bomb-") as td:
            for dec in decoders + ["auto"]:
                work = Path(td) / f"w-{dec}"
                work.mkdir()
                with self.assertRaises(art.ArtworkError):
                    art._decode_thumbnail_isolated(self.bomb_png, "png", str(work), decoder_pref=dec)

    def test_high_res_2560_and_4096_jpeg_and_rgba_png_limits_and_fallback(self):
        has_magick = shutil.which("magick") is not None
        has_ffmpeg = shutil.which("ffmpeg") is not None
        self.assertTrue(has_magick or has_ffmpeg, "Expected magick or ffmpeg to be installed")

        # Verify preserved input caps and updated Q16-HDRI ImageMagick resource limits.
        self.assertEqual(art.MAX_IMAGE_DIM, 4096)
        self.assertEqual(art.MAX_IMAGE_PIXELS, 16_777_216)
        self.assertEqual(art.MAX_ARTWORK_BYTES, 2 * 1024 * 1024)
        self.assertEqual(art.MAGICK_MEMORY_LIMIT, "256MiB")
        self.assertEqual(art.MAGICK_MAP_LIMIT, "256MiB")
        self.assertEqual(art.MAGICK_AREA_LIMIT, 16_777_217)
        self.assertEqual(art.MAGICK_RLIMIT_AS_BYTES, 640 * 1024 * 1024)
        magick_cmd, magick_as = art._build_decoder_command("magick", "/usr/bin/magick", "png", cpu_limit_seconds=3)
        self.assertEqual(magick_as, 640 * 1024 * 1024)
        self.assertEqual(magick_cmd[magick_cmd.index("memory") + 1], "256MiB")
        self.assertEqual(magick_cmd[magick_cmd.index("map") + 1], "256MiB")
        self.assertEqual(magick_cmd[magick_cmd.index("disk") + 1], "0")
        self.assertEqual(magick_cmd[magick_cmd.index("width") + 1], "4096")
        self.assertEqual(magick_cmd[magick_cmd.index("height") + 1], "4096")
        self.assertEqual(magick_cmd[magick_cmd.index("area") + 1], "16777217")
        self.assertEqual(magick_cmd[magick_cmd.index("time") + 1], "3")

        with tempfile.TemporaryDirectory(prefix="corner-art-hires-") as td:
            root = Path(td)
            rgba_2560 = root / "rgba_2560.png"
            rgba_2560.write_bytes(make_rgba_png(2560, 2560))
            rgba_4096 = root / "rgba_4096.png"
            rgba_4096.write_bytes(make_rgba_png(4096, 4096))
            self.assertLess(rgba_2560.stat().st_size, art.MAX_ARTWORK_BYTES)
            self.assertLess(rgba_4096.stat().st_size, art.MAX_ARTWORK_BYTES)

            # Oversized RGBA PNG (4096x4097 = 16,781,312 px) must still be rejected pre-decode.
            oversize_rgba = root / "rgba_4096x4097.png"
            oversize_rgba.write_bytes(make_rgba_png(4096, 4097))
            r_over = self._run_helper(["fetch", "--cache-dir", str(root / "cache-over"), "--", f"file://{oversize_rgba}"])
            self.assertNotEqual(r_over.returncode, 0)
            self.assertEqual(json.loads(r_over.stdout)["reason"], "dimensions_exceeded")

            jpegs = {}
            if has_magick:
                for dim in (2560, 4096):
                    jpg = root / f"cover_{dim}.jpg"
                    subprocess.run(["magick", "-size", f"{dim}x{dim}", "xc:#336699", str(jpg)], check=True)
                    self.assertLess(jpg.stat().st_size, art.MAX_ARTWORK_BYTES)
                    jpegs[dim] = jpg

            def assert_decodes(src_path, dec_pref, tag):
                cache_dir = root / f"cache-{tag}-{dec_pref}"
                res = self._run_helper(["fetch", "--cache-dir", str(cache_dir), "--decoder", dec_pref, "--", f"file://{src_path}"])
                self.assertEqual(res.returncode, 0, f"{tag}/{dec_pref}: {res.stdout} {res.stderr}")
                payload = json.loads(res.stdout)
                self.assertTrue(payload["ok"])
                thumb = Path(payload["path"])
                self.assertTrue(thumb.is_file())
                self.assertEqual(stat.S_IMODE(thumb.stat().st_mode), 0o600)
                fmt, w, h = art.inspect_raster_image(thumb.read_bytes(), max_dim=art.THUMBNAIL_SIZE, max_pixels=art.THUMBNAIL_SIZE ** 2)
                self.assertEqual((fmt, w, h), ("png", art.THUMBNAIL_SIZE, art.THUMBNAIL_SIZE))

            # 2560x2560 RGBA PNG and JPEG must decode directly with ImageMagick as well as auto.
            if has_magick:
                assert_decodes(rgba_2560, "magick", "rgba2560")
                assert_decodes(jpegs[2560], "magick", "jpg2560")
                assert_decodes(jpegs[4096], "magick", "jpg4096")
            if has_ffmpeg:
                assert_decodes(rgba_2560, "ffmpeg", "rgba2560")
                assert_decodes(rgba_4096, "ffmpeg", "rgba4096")
                if 2560 in jpegs:
                    assert_decodes(jpegs[2560], "ffmpeg", "jpg2560")
                    assert_decodes(jpegs[4096], "ffmpeg", "jpg4096")

            # In auto mode, all four high-resolution valid inputs must succeed (with 4096x4096 RGBA PNG
            # transparently exercising bounded FFmpeg fallback when Q16-HDRI magick hits its 256 MiB cap).
            assert_decodes(rgba_2560, "auto", "rgba2560")
            if has_ffmpeg:
                assert_decodes(rgba_4096, "auto", "rgba4096")
            if 2560 in jpegs:
                assert_decodes(jpegs[2560], "auto", "jpg2560")
                assert_decodes(jpegs[4096], "auto", "jpg4096")

    def test_decoder_fallback_deadline_and_no_fallback_on_cancel(self):
        real_ffmpeg = shutil.which("ffmpeg")
        if not real_ffmpeg:
            self.skipTest("ffmpeg unavailable")

        with tempfile.TemporaryDirectory(prefix="corner-art-fb-") as td:
            root = Path(td)
            src = root / "valid.png"
            src.write_bytes(self.valid_png)

            # 1. Failing magick (leaving corrupt output.png) falls back cleanly to ffmpeg in auto mode,
            #    but explicit --decoder magick does NOT fall back.
            bin_fail = root / "bin-fail"
            bin_fail.mkdir()
            magick_calls = root / "magick_calls.log"
            ffmpeg_calls = root / "ffmpeg_calls.log"
            fake_magick = bin_fail / "magick"
            fake_magick.write_text(
                f"#!/bin/sh\necho called >> {magick_calls}\nprintf 'corrupt' > output.png\nexit 1\n",
                encoding="utf-8",
            )
            fake_magick.chmod(0o755)
            wrap_ffmpeg = bin_fail / "ffmpeg"
            wrap_ffmpeg.write_text(
                f"#!/bin/sh\necho called >> {ffmpeg_calls}\nexec {real_ffmpeg} \"$@\"\n",
                encoding="utf-8",
            )
            wrap_ffmpeg.chmod(0o755)
            env_fail = os.environ.copy()
            env_fail["PATH"] = f"{bin_fail}:{env_fail.get('PATH', '/usr/bin:/bin')}"

            r_explicit = self._run_helper(
                ["fetch", "--cache-dir", str(root / "cache-explicit"), "--decoder", "magick", "--", f"file://{src}"],
                env=env_fail,
            )
            self.assertNotEqual(r_explicit.returncode, 0)
            self.assertEqual(json.loads(r_explicit.stdout)["reason"], "decode_failed")
            self.assertTrue(magick_calls.exists())
            self.assertFalse(ffmpeg_calls.exists())

            r_auto = self._run_helper(
                ["fetch", "--cache-dir", str(root / "cache-auto"), "--decoder", "auto", "--", f"file://{src}"],
                env=env_fail,
            )
            self.assertEqual(r_auto.returncode, 0, r_auto.stdout)
            payload = json.loads(r_auto.stdout)
            self.assertTrue(payload["ok"])
            self.assertTrue(ffmpeg_calls.exists())
            thumb = Path(payload["path"])
            fmt, w, h = art.inspect_raster_image(thumb.read_bytes(), max_dim=art.THUMBNAIL_SIZE, max_pixels=art.THUMBNAIL_SIZE ** 2)
            self.assertEqual((fmt, w, h), ("png", art.THUMBNAIL_SIZE, art.THUMBNAIL_SIZE))

            # 2. Cancellation (SIGTERM during primary magick) MUST NOT trigger ffmpeg fallback
            #    and must leave no .work-* directories behind.
            bin_slow = root / "bin-slow"
            bin_slow.mkdir()
            started_marker = root / "magick_started"
            cancel_ffmpeg_marker = root / "ffmpeg_should_not_run"
            slow_magick = bin_slow / "magick"
            slow_magick.write_text(
                f"#!/bin/sh\necho started > {started_marker}\nsleep 10\nexit 1\n",
                encoding="utf-8",
            )
            slow_magick.chmod(0o755)
            sentinel_ffmpeg = bin_slow / "ffmpeg"
            sentinel_ffmpeg.write_text(
                f"#!/bin/sh\necho ran > {cancel_ffmpeg_marker}\nexit 0\n",
                encoding="utf-8",
            )
            sentinel_ffmpeg.chmod(0o755)
            env_slow = os.environ.copy()
            env_slow["PATH"] = f"{bin_slow}:{env_slow.get('PATH', '/usr/bin:/bin')}"

            cache_cancel = root / "cache-cancel"
            with subprocess.Popen(
                [sys.executable, str(HELPER), "fetch", "--cache-dir", str(cache_cancel), "--decoder", "auto", "--", f"file://{src}"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env_slow,
            ) as proc:
                deadline = time.monotonic() + 3.0
                while not started_marker.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(started_marker.exists(), "slow magick did not start")
                proc.send_signal(signal.SIGTERM)
                out_text, _err_text = proc.communicate(timeout=4)
                self.assertNotEqual(proc.returncode, 0)
                self.assertEqual(json.loads(out_text)["reason"], "cancelled")

            self.assertFalse(cancel_ffmpeg_marker.exists(), "ffmpeg fallback must not run after cancellation")
            work_left = [p for p in cache_cancel.iterdir() if p.name.startswith(".work-")]
            self.assertEqual(work_left, [])

            # 3. Overall decoding deadline: primary consuming the full deadline fails with
            #    decode_timeout without spawning fallback.
            from unittest import mock
            work_deadline = root / "work-deadline"
            work_deadline.mkdir()
            t0 = time.monotonic()
            with mock.patch.object(art, "_select_decoders", return_value=[("magick", str(slow_magick)), ("ffmpeg", str(sentinel_ffmpeg))]):
                with self.assertRaises(art.ArtworkError) as ctx:
                    art._decode_thumbnail_isolated(self.valid_png, "png", str(work_deadline), decoder_pref="auto", timeout_seconds=0.45)
            elapsed = time.monotonic() - t0
            self.assertEqual(ctx.exception.reason, "decode_timeout")
            self.assertLess(elapsed, 2.5)
            self.assertFalse(cancel_ffmpeg_marker.exists(), "ffmpeg fallback must not run after overall deadline expires")

    def test_local_file_edge_cases_fifo_oversize_spaces_overwrite_and_missing_decoder(self):
        with tempfile.TemporaryDirectory(prefix="corner-art-local-") as td:
            root = Path(td)
            cache = root / "cache"

            # FIFO must fail immediately without blocking.
            fifo = root / "blocked.png"
            os.mkfifo(fifo)
            t0 = time.monotonic()
            r_fifo = self._run_helper(["fetch", "--cache-dir", str(cache), "--", f"file://{fifo}"], timeout=5)
            self.assertLess(time.monotonic() - t0, 3.0)
            self.assertNotEqual(r_fifo.returncode, 0)
            self.assertEqual(json.loads(r_fifo.stdout)["reason"], "not_regular_file")

            # Oversized local file (> 2 MiB) rejected.
            huge = root / "huge.png"
            huge.write_bytes(self.valid_png + b"\x00" * (art.MAX_ARTWORK_BYTES + 1024))
            r_huge = self._run_helper(["fetch", "--cache-dir", str(cache), "--", f"file://{huge}"])
            self.assertNotEqual(r_huge.returncode, 0)
            self.assertEqual(json.loads(r_huge.stdout)["reason"], "size_limit")

            # Spaces in local filename + in-place overwrite produces a new cache path.
            spaced = root / "Album Cover.png"
            spaced.write_bytes(self.valid_png)
            r1 = self._run_helper(["fetch", "--cache-dir", str(cache), "--", f"file://{spaced}"])
            self.assertEqual(r1.returncode, 0, r1.stdout)
            p1 = json.loads(r1.stdout)
            self.assertTrue(p1["ok"])
            self.assertFalse(p1["cached"])

            # Second identical fetch hits cache.
            r1_hit = self._run_helper(["fetch", "--cache-dir", str(cache), "--", f"file://{spaced}"])
            self.assertEqual(r1_hit.returncode, 0)
            self.assertTrue(json.loads(r1_hit.stdout)["cached"])

            # Overwrite local file in place -> new thumbnail path.
            spaced.write_bytes(self.valid_png_alt)
            r2 = self._run_helper(["fetch", "--cache-dir", str(cache), "--", f"file://{spaced}"])
            self.assertEqual(r2.returncode, 0)
            p2 = json.loads(r2.stdout)
            self.assertTrue(p2["ok"])
            self.assertNotEqual(p1["path"], p2["path"])

            # Fail closed when no decoder is available.
            r_nodec = self._run_helper(["fetch", "--cache-dir", str(cache), "--decoder", "none", "--", f"file://{spaced}"])
            # New file so cache doesn't mask decoder check.
            fresh = root / "fresh.png"
            fresh.write_bytes(self.valid_png)
            r_nodec = self._run_helper(["fetch", "--cache-dir", str(cache), "--decoder", "none", "--", f"file://{fresh}"])
            self.assertNotEqual(r_nodec.returncode, 0)
            self.assertEqual(json.loads(r_nodec.stdout)["reason"], "no_decoder")

    def test_remote_fetch_bounds_cache_and_curl_version_gate(self):
        hits = {"valid": 0}
        valid_png = self.valid_png
        bomb_png = self.bomb_png

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                pass

            def do_GET(self):
                if self.path == "/valid.png":
                    hits["valid"] += 1
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Length", str(len(valid_png)))
                    self.end_headers()
                    self.wfile.write(valid_png)
                elif self.path == "/bomb.png":
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Length", str(len(bomb_png)))
                    self.end_headers()
                    self.wfile.write(bomb_png)
                elif self.path == "/svg.png":
                    body = b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="100" height="100"/></svg>'
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path == "/oversize-cl.png":
                    size = art.MAX_ARTWORK_BYTES + 65536
                    self.send_response(200)
                    self.send_header("Content-Length", str(size))
                    self.end_headers()
                    try:
                        chunk = b"\x00" * 65536
                        for _ in range(size // len(chunk)):
                            self.wfile.write(chunk)
                    except OSError:
                        pass
                elif self.path == "/oversize-chunked.png":
                    self.send_response(200)
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    chunk = b"A" * 65536
                    try:
                        for _ in range((art.MAX_ARTWORK_BYTES // len(chunk)) + 4):
                            self.wfile.write(f"{len(chunk):x}\r\n".encode("ascii") + chunk + b"\r\n")
                            self.wfile.flush()
                        self.wfile.write(b"0\r\n\r\n")
                    except OSError:
                        pass
                elif self.path == "/redirect-ok":
                    self.send_response(302)
                    self.send_header("Location", "/valid.png")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                elif self.path == "/redirect-3":
                    self.send_response(302)
                    self.send_header("Location", "/redirect-2")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                elif self.path == "/redirect-2":
                    self.send_response(302)
                    self.send_header("Location", "/redirect-1")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                elif self.path == "/redirect-1":
                    self.send_response(302)
                    self.send_header("Location", "/valid.png")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                elif self.path == "/redirect-4":
                    self.send_response(302)
                    self.send_header("Location", "/redirect-3")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                elif self.path == "/redirect-bomb":
                    self.send_response(302)
                    self.send_header("Location", "/bomb.png")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                elif self.path == "/redirect-file":
                    self.send_response(302)
                    self.send_header("Location", "file:///etc/passwd")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                elif self.path == "/redirect-ftp":
                    self.send_response(302)
                    self.send_header("Location", "ftp://127.0.0.1/cover.png")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                elif self.path == "/slow.png":
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(valid_png)))
                    self.end_headers()
                    try:
                        self.wfile.write(valid_png[:16])
                        self.wfile.flush()
                        time.sleep(10)
                    except OSError:
                        pass
                else:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()

        server = _ArtworkTestServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory(prefix="corner-art-http-") as td:
                root = Path(td)
                cache = root / "cache"
                base = f"http://127.0.0.1:{port}"

                # 1. Valid fetch succeeds and populates cache; second call hits cache without network.
                r1 = self._run_helper(["fetch", "--cache-dir", str(cache), "--allow-loopback-http", "--", f"{base}/valid.png"])
                self.assertEqual(r1.returncode, 0, r1.stdout)
                d1 = json.loads(r1.stdout)
                self.assertTrue(d1["ok"])
                self.assertFalse(d1["cached"])
                self.assertGreater(d1["expiresAt"], int(time.time() * 1000))
                self.assertEqual(hits["valid"], 1)

                # Separate freshness (mtime) from LRU access (atime): hitting a 6-day-old
                # entry updates atime without extending mtime or expiresAt.
                thumb_path = Path(d1["path"])
                six_days_ago_ns = int((time.time() - 6 * 86400) * 1e9)
                os.utime(thumb_path, ns=(six_days_ago_ns, six_days_ago_ns))

                r2 = self._run_helper(["fetch", "--cache-dir", str(cache), "--allow-loopback-http", "--", f"{base}/valid.png"])
                self.assertEqual(r2.returncode, 0)
                d2 = json.loads(r2.stdout)
                self.assertTrue(d2["cached"])
                self.assertEqual(d2["path"], d1["path"])
                self.assertEqual(hits["valid"], 1)
                st_after_hit = thumb_path.stat()
                self.assertEqual(st_after_hit.st_mtime_ns, six_days_ago_ns)
                self.assertGreater(st_after_hit.st_atime_ns, six_days_ago_ns)
                self.assertLess(d2["expiresAt"], int((time.time() + 2 * 86400) * 1000))

                # An entry whose creation mtime is > 7 days old MUST expire and re-fetch
                # even if it was just accessed (atime = now).
                eight_days_ago_ns = int((time.time() - 8 * 86400) * 1e9)
                os.utime(thumb_path, ns=(time.time_ns(), eight_days_ago_ns))
                r_expired = self._run_helper(["fetch", "--cache-dir", str(cache), "--allow-loopback-http", "--", f"{base}/valid.png"])
                self.assertEqual(r_expired.returncode, 0, r_expired.stdout)
                d_exp = json.loads(r_expired.stdout)
                self.assertFalse(d_exp["cached"])
                self.assertEqual(hits["valid"], 2)

                # 1b. Bounded redirects: 1-hop and 3-hop succeed; 4-hop, cross-protocol, and bomb fail closed.
                r_red1 = self._run_helper(["fetch", "--cache-dir", str(cache), "--allow-loopback-http", "--", f"{base}/redirect-ok"])
                self.assertEqual(r_red1.returncode, 0, r_red1.stdout)
                self.assertTrue(json.loads(r_red1.stdout)["ok"])

                r_red3 = self._run_helper(["fetch", "--cache-dir", str(cache), "--allow-loopback-http", "--", f"{base}/redirect-3"])
                self.assertEqual(r_red3.returncode, 0, r_red3.stdout)
                self.assertTrue(json.loads(r_red3.stdout)["ok"])

                r_red4 = self._run_helper(["fetch", "--cache-dir", str(cache), "--allow-loopback-http", "--", f"{base}/redirect-4"])
                self.assertNotEqual(r_red4.returncode, 0)

                r_red_bomb = self._run_helper(["fetch", "--cache-dir", str(cache), "--allow-loopback-http", "--", f"{base}/redirect-bomb"])
                self.assertNotEqual(r_red_bomb.returncode, 0)
                self.assertEqual(json.loads(r_red_bomb.stdout)["reason"], "dimensions_exceeded")

                r_red_ftp = self._run_helper(["fetch", "--cache-dir", str(cache), "--allow-loopback-http", "--", f"{base}/redirect-ftp"])
                self.assertNotEqual(r_red_ftp.returncode, 0)

                # 2. Decompression bomb rejected, no temp work dirs left behind.
                r_bomb = self._run_helper(["fetch", "--cache-dir", str(cache), "--allow-loopback-http", "--", f"{base}/bomb.png"])
                self.assertNotEqual(r_bomb.returncode, 0)
                self.assertEqual(json.loads(r_bomb.stdout)["reason"], "dimensions_exceeded")

                # 3. SVG disguised as .png rejected.
                r_svg = self._run_helper(["fetch", "--cache-dir", str(cache), "--allow-loopback-http", "--", f"{base}/svg.png"])
                self.assertNotEqual(r_svg.returncode, 0)
                self.assertEqual(json.loads(r_svg.stdout)["reason"], "unsupported_format")

                # 4. Oversized Content-Length and chunked transfers rejected.
                r_cl = self._run_helper(["fetch", "--cache-dir", str(cache), "--allow-loopback-http", "--", f"{base}/oversize-cl.png"])
                self.assertNotEqual(r_cl.returncode, 0)
                r_ch = self._run_helper(["fetch", "--cache-dir", str(cache), "--allow-loopback-http", "--", f"{base}/oversize-chunked.png"])
                self.assertNotEqual(r_ch.returncode, 0)

                # 5. Cross-protocol redirect to file:// rejected.
                r_red = self._run_helper(["fetch", "--cache-dir", str(cache), "--allow-loopback-http", "--", f"{base}/redirect-file"])
                self.assertNotEqual(r_red.returncode, 0)

                # 6. HTTP 404 rejected.
                r_404 = self._run_helper(["fetch", "--cache-dir", str(cache), "--allow-loopback-http", "--", f"{base}/missing.png"])
                self.assertNotEqual(r_404.returncode, 0)

                # 7. Old curl (< 8.4.0) fails closed without fetching.
                fake_curl = root / "old-curl"
                fake_curl.write_text("#!/bin/sh\necho 'curl 8.3.0 (x86_64)'\n", encoding="utf-8")
                fake_curl.chmod(0o755)
                r_old = self._run_helper([
                    "fetch", "--cache-dir", str(cache), "--curl-binary", str(fake_curl),
                    "--allow-loopback-http", "--", f"{base}/valid.png?old=1",
                ])
                self.assertNotEqual(r_old.returncode, 0)
                self.assertEqual(json.loads(r_old.stdout)["reason"], "curl_unsupported")

                # 8. Cancellation via SIGTERM stops slow curl child and cleans temp work dir.
                with subprocess.Popen(
                    [sys.executable, str(HELPER), "fetch", "--cache-dir", str(cache), "--allow-loopback-http", "--", f"{base}/slow.png"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                ) as proc:
                    time.sleep(0.35)
                    proc.send_signal(signal.SIGTERM)
                    proc.wait(timeout=4)
                work_left = [p for p in cache.iterdir() if p.name.startswith(".work-")]
                self.assertEqual(work_left, [])
        finally:
            server.shutdown()
            server.server_close()

    def test_cache_pruning_enforces_file_count_and_stale_work_cleanup(self):
        with tempfile.TemporaryDirectory(prefix="corner-art-prune-") as td:
            cache = Path(td)
            thumb = make_png(64, 64)
            now = time.time()
            for i in range(40):
                name = f"{i:064x}.png"
                p = cache / name
                p.write_bytes(thumb)
                ts = now - (100 - i)
                os.utime(p, (ts, ts))
            # Access oldest file (0) recently without altering its older mtime:
            # LRU eviction must keep it while evicting the least-recently-used (1).
            accessed_old = cache / f"{0:064x}.png"
            os.utime(accessed_old, (now - 1, now - 100))
            stale = cache / ".work-stale"
            stale.mkdir()
            (stale / "leftover.bin").write_bytes(b"x")
            os.utime(stale, (now - 3600, now - 3600))

            newest = f"{39:064x}.png"
            art.prune_cache(str(cache), keep_name=newest)
            remaining = sorted(p.name for p in cache.iterdir() if p.name.endswith(".png"))
            self.assertEqual(len(remaining), art.MAX_CACHE_FILES)
            self.assertIn(newest, remaining)
            self.assertIn(f"{0:064x}.png", remaining)
            self.assertNotIn(f"{1:064x}.png", remaining)
            self.assertFalse(stale.exists())

    def test_https_curl_command_pins_https_redirects_strictly(self):
        captured = {}
        def fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            captured["stdin_bytes"] = kwargs.get("stdin_bytes")
            return (1, b"", False, False)
        secret_url = "https://cdn.example.invalid/art.png?u=alice&t=supersecret&s=salt123"
        with tempfile.TemporaryDirectory() as td:
            dest = os.path.join(td, "out.bin")
            from unittest import mock
            with mock.patch.object(art, "_check_curl_supported", return_value="/usr/bin/curl"), \
                 mock.patch.object(art, "_run_subprocess_guarded", side_effect=fake_run):
                with self.assertRaises(art.ArtworkError):
                    art._fetch_remote_bounded(secret_url, dest, "curl", allow_loopback_http=False)
        cmd = captured["cmd"]
        self.assertEqual(cmd[1], "-q")
        self.assertIn("--location", cmd)
        self.assertEqual(cmd[cmd.index("--proto") + 1], "=https")
        self.assertEqual(cmd[cmd.index("--proto-redir") + 1], "=https")
        self.assertEqual(cmd[cmd.index("--max-redirs") + 1], str(art.CURL_MAX_REDIRS))
        self.assertEqual(cmd[cmd.index("--config") + 1], "-")
        self.assertNotIn(secret_url, cmd)
        self.assertTrue(all("supersecret" not in str(a) for a in cmd), cmd)
        self.assertEqual(captured["stdin_bytes"], f'url = "{secret_url}"\n'.encode("utf-8"))

    def test_url_stdin_keeps_credentials_out_of_python_and_curl_argv(self):
        if not shutil.which("curl"):
            self.skipTest("curl unavailable")
        valid_png = self.valid_png
        seen_paths = []

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *_args):
                pass
            def do_GET(self):
                seen_paths.append(self.path)
                self.send_response(200)
                self.send_header("Content-Length", str(len(valid_png)))
                self.end_headers()
                self.wfile.write(valid_png)

        server = _ArtworkTestServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory(prefix="corner-art-stdin-") as td:
                cache_dir = Path(td) / "cache"
                argv_log = Path(td) / "curl-argv.log"
                real_curl = shutil.which("curl")
                curl_wrap = Path(td) / "curl-wrap"
                curl_wrap.write_text(
                    f"#!/bin/sh\nprintf '%s\\n' \"$@\" >> {argv_log}\nexec {real_curl} \"$@\"\n",
                    encoding="utf-8",
                )
                curl_wrap.chmod(0o755)
                secret_url = f"http://127.0.0.1:{port}/cover.png?u=alice&t=supersecret99&s=salt42"
                proc = subprocess.run(
                    [
                        sys.executable, str(HELPER), "fetch",
                        "--cache-dir", str(cache_dir),
                        "--curl-binary", str(curl_wrap),
                        "--allow-loopback-http",
                        "--url-stdin",
                    ],
                    input=secret_url + "\n",
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                reply = json.loads(proc.stdout.strip())
                self.assertTrue(reply["ok"], reply)
                self.assertIn("/cover.png?u=alice&t=supersecret99&s=salt42", seen_paths)
                logged_curl_argv = argv_log.read_text(encoding="utf-8")
                self.assertNotIn("supersecret99", logged_curl_argv)
                self.assertNotIn("salt42", logged_curl_argv)
                self.assertNotIn("/cover.png", logged_curl_argv)
                self.assertIn("--config", logged_curl_argv)

                # Reject missing stdin and conflicting positional + --url-stdin
                empty_proc = subprocess.run(
                    [sys.executable, str(HELPER), "fetch", "--cache-dir", str(cache_dir), "--url-stdin"],
                    input="",
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
                self.assertEqual(empty_proc.returncode, 2)
                self.assertEqual(json.loads(empty_proc.stdout.strip())["reason"], "invalid_args")

                conflict_proc = subprocess.run(
                    [sys.executable, str(HELPER), "fetch", "--cache-dir", str(cache_dir), "--url-stdin", "--", secret_url],
                    input=secret_url + "\n",
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
                self.assertEqual(conflict_proc.returncode, 2)
                self.assertEqual(json.loads(conflict_proc.stdout.strip())["reason"], "invalid_args")
        finally:
            server.shutdown()
            server.server_close()


class MediaCardQuickshellIntegrationTest(unittest.TestCase):
    def test_mediacard_isolates_remote_artwork_handles_bombs_and_cancellation(self):
        if not shutil.which("quickshell"):
            self.skipTest("quickshell unavailable")

        valid_png = make_png(240, 240, (0x20, 0x90, 0x50))
        second_png = make_png(240, 240, (0x90, 0x30, 0x20))
        bomb_png = make_png(5000, 5000, (0x10, 0x20, 0x30))
        ok1_hits = {"count": 0}

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                pass

            def do_GET(self):
                if self.path == "/ok1.png":
                    ok1_hits["count"] += 1
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(valid_png)))
                    self.end_headers()
                    self.wfile.write(valid_png)
                elif self.path == "/ok2.png":
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(second_png)))
                    self.end_headers()
                    self.wfile.write(second_png)
                elif self.path == "/bomb.png":
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(bomb_png)))
                    self.end_headers()
                    self.wfile.write(bomb_png)
                elif self.path == "/slow.png":
                    time.sleep(2.5)
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(valid_png)))
                    self.end_headers()
                    try:
                        self.wfile.write(valid_png)
                    except OSError:
                        pass
                else:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()

        server = _ArtworkTestServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory(prefix="corner-mediacard-qs-") as td:
                root = Path(td)
                qs = root / "qs"
                runtime = root / "runtime"
                home_dir = root / "home"
                cache_dir = root / "art-cache"
                runtime.mkdir(parents=True)
                runtime.chmod(0o700)
                home_dir.mkdir(parents=True)
                base = f"http://127.0.0.1:{port}"
                # Build minimal qs.Commons and qs.Ui stubs so MediaCard loads standalone.
                (qs / "Commons").mkdir(parents=True)
                (qs / "Ui").mkdir(parents=True)
                (qs / "Commons" / "qmldir").write_text("singleton Color 1.0 Color.qml\nsingleton Util 1.0 Util.qml\n", encoding="utf-8")
                (qs / "Commons" / "Color.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { readonly property color urgent: '#ff4545' }\n", encoding="utf-8")
                (qs / "Commons" / "Util.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { function fileUrl(p) { return 'file://' + p } }\n", encoding="utf-8")
                (qs / "Ui" / "qmldir").write_text("SizedImage 1.0 SizedImage.qml\nPanelToolTip 1.0 PanelToolTip.qml\n", encoding="utf-8")
                (qs / "Ui" / "SizedImage.qml").write_text(
                    "import QtQuick\nImage { property string url: ''; property bool crop: false; source: url; asynchronous: false }\n",
                    encoding="utf-8",
                )
                (qs / "Ui" / "PanelToolTip.qml").write_text(
                    "import QtQuick\nItem { property string text: '' }\n",
                    encoding="utf-8",
                )
                shutil.copy2(ROOT / "MediaCard.qml", qs / "MediaCard.qml")
                shutil.copy2(ROOT / "MediaModel.js", qs / "MediaModel.js")
                (qs / "music").mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / "music" / "Model.js", qs / "music" / "Model.js")

                qml = f"""
import QtQuick
import Quickshell
import "." as Corner

ShellRoot {{
  property var out: ({{}})
  property int stage: 0

  QtObject {{
    id: fakePlayer
    property string dbusName: "org.mpris.MediaPlayer2.test"
    property string uniqueId: "test-1"
    property string identity: "TestPlayer"
    property string desktopEntry: "test"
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
    property string trackTitle: "Track 1"
    property string trackArtist: "Artist"
    property string trackArtUrl: "{base}/ok1.png"
  }}

  QtObject {{
    id: evilIconPlayer
    property string dbusName: "org.mpris.MediaPlayer2.evil"
    property string uniqueId: "evil-2"
    property string identity: "file:///tmp/evil-identity.png"
    property string desktopEntry: "file:///tmp/bomb.png"
    property bool isPlaying: false
    property int playbackState: 2
    property bool canControl: false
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
    property string trackTitle: "Other"
    property string trackArtist: "Other"
    property string trackArtUrl: ""
  }}

  Corner.MediaCard {{
    id: card
    width: 380
    active: true
    visible: true
    showMedia: true
    playersOverride: [fakePlayer, evilIconPlayer]
    artworkHelperPath: {json.dumps(str(HELPER))}
    artworkCacheDir: {json.dumps(str(cache_dir))}
    artworkAllowLoopbackHttp: true
  }}

  Timer {{
    id: driver
    interval: 1200
    running: true
    repeat: true
    onTriggered: {{
      if (stage === 0) {{
        out.ok1Url = card.resolvedArtUrl
        out.ok1Ready = card.artworkReady
        out.ok1IsLocalCache = card.resolvedArtUrl.indexOf("file://") === 0 && card.resolvedArtUrl.indexOf(".png") > 0
        // Verify untrusted MPRIS icon path in player strip never loads a file:// or / path.
        function findIconSources(item, acc) {{
          if (!item) return
          if (item.objectName === "mprisAppIcon") acc.push(String(item.source || ""))
          if (item.children) {{
            for (var i = 0; i < item.children.length; i++) findIconSources(item.children[i], acc)
          }}
        }}
        var iconSources = []
        findIconSources(card, iconSources)
        out.iconSources = iconSources
        // Verify QML in-memory cache hit preserves original expiresAt and expired entries are evicted.
        var initialExpiry = card.artworkMemCache["{base}/ok1.png"] ? card.artworkMemCache["{base}/ok1.png"].expiresAt : 0
        out.memFreshHit = card.lookupFreshArtwork("{base}/ok1.png") === card.resolvedArtUrl
        out.memExpiryUnchanged = (card.artworkMemCache["{base}/ok1.png"] ? card.artworkMemCache["{base}/ok1.png"].expiresAt : -1) === initialExpiry
        var expiredCache = Object.assign({{}}, card.artworkMemCache)
        expiredCache["{base}/ok1.png"] = {{ fileUrl: card.resolvedArtUrl, expiresAt: Date.now() - 1000 }}
        card.artworkMemCache = expiredCache
        out.memExpiredEvicted = card.lookupFreshArtwork("{base}/ok1.png") === "" && !card.artworkMemCache["{base}/ok1.png"]
        // Stage 1: switch to decompression bomb -> must fail closed and clear resolvedArtUrl.
        fakePlayer.trackTitle = "Bomb"
        fakePlayer.trackArtUrl = "{base}/bomb.png"
        stage = 1
      }} else if (stage === 1) {{
        out.bombUrl = card.resolvedArtUrl
        out.bombReady = card.artworkReady
        // Stage 2: start slow transfer then rapidly replace with ok2.png to verify cancellation + drain.
        fakePlayer.trackTitle = "Slow"
        fakePlayer.trackArtUrl = "{base}/slow.png"
        stage = 2
        quickSwitch.start()
      }} else if (stage === 2) {{
        out.ok2Url = card.resolvedArtUrl
        out.ok2Ready = card.artworkReady
        out.ok2DiffersFromOk1 = card.resolvedArtUrl !== "" && card.resolvedArtUrl !== out.ok1Url
        // Stage 3: deactivate card -> must clear resolvedArtUrl.
        card.active = false
        out.afterDeactivateUrl = card.resolvedArtUrl
        console.log("TEST_RESULT=" + JSON.stringify(out))
        Qt.quit()
      }}
    }}
  }}

  Timer {{
    id: quickSwitch
    interval: 150
    repeat: false
    onTriggered: {{
      fakePlayer.trackTitle = "Track 2"
      fakePlayer.trackArtUrl = "{base}/ok2.png"
    }}
  }}
}}
"""
                shell_qml = qs / "shell.qml"
                shell_qml.write_text(qml, encoding="utf-8")
                env = os.environ.copy()
                env["XDG_RUNTIME_DIR"] = str(runtime)
                env["HOME"] = str(home_dir)
                env["XDG_CACHE_HOME"] = str(root / "xdg-cache")
                env["QT_QPA_PLATFORM"] = "offscreen"
                env["QT_QPA_PLATFORMTHEME"] = ""
                env["NO_COLOR"] = "1"
                res = subprocess.run(
                    ["quickshell", "--no-duplicate", "-p", str(shell_qml)],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=20,
                    check=False,
                )
                result_line = None
                for line in res.stdout.splitlines():
                    idx = line.find("TEST_RESULT=")
                    if idx != -1:
                        result_line = line[idx + len("TEST_RESULT="):]
                self.assertEqual(res.returncode, 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
                self.assertIsNotNone(result_line, f"Missing TEST_RESULT\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
                out = json.loads(result_line)
                self.assertTrue(out["ok1IsLocalCache"], out)
                self.assertTrue(out["ok1Ready"], out)
                self.assertTrue(out["memFreshHit"], out)
                self.assertTrue(out["memExpiryUnchanged"], out)
                self.assertTrue(out["memExpiredEvicted"], out)
                self.assertEqual(len(out["iconSources"]), 2, out)
                self.assertEqual(out["iconSources"][1], "", out)
                self.assertEqual(out["bombUrl"], "", out)
                self.assertFalse(out["bombReady"], out)
                self.assertTrue(out["ok2DiffersFromOk1"], out)
                self.assertTrue(out["ok2Ready"], out)
                self.assertEqual(out["afterDeactivateUrl"], "", out)
        finally:
            server.shutdown()
            server.server_close()

    def test_mediacard_keeps_artwork_url_credentials_out_of_helper_and_curl_argv(self):
        if not shutil.which("quickshell") or not shutil.which("curl"):
            self.skipTest("quickshell or curl unavailable")

        valid_png = make_png(200, 200, (0x44, 0x88, 0xCC))
        seen_paths = []

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *_args):
                pass
            def do_GET(self):
                seen_paths.append(self.path)
                self.send_response(200)
                self.send_header("Content-Length", str(len(valid_png)))
                self.end_headers()
                self.wfile.write(valid_png)

        server = _ArtworkTestServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory(prefix="corner-mediacard-cred-") as td:
                root = Path(td)
                qs = root / "qs"
                qs.mkdir()
                runtime = root / "runtime"
                runtime.mkdir(mode=0o700)
                home_dir = root / "home"
                home_dir.mkdir(mode=0o700)
                cache_dir = root / "cache"

                for name in ("MediaCard.qml", "MediaModel.js"):
                    shutil.copy2(ROOT / name, qs / name)
                (qs / "music").mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / "music" / "Model.js", qs / "music" / "Model.js")

                py_argv_log = root / "py-argv.log"
                curl_argv_log = root / "curl-argv.log"
                real_curl = shutil.which("curl")
                curl_wrap = root / "curl-wrap"
                curl_wrap.write_text(
                    f"#!/bin/sh\nprintf '%s\\n' \"$@\" >> {curl_argv_log}\nexec {real_curl} \"$@\"\n",
                    encoding="utf-8",
                )
                curl_wrap.chmod(0o755)
                helper_wrap = root / "media_artwork_wrap.py"
                helper_wrap.write_text(
                    "import runpy, sys\n"
                    f"with open({str(py_argv_log)!r}, 'a', encoding='utf-8') as f:\n"
                    "    f.write(' '.join(sys.argv) + '\\n')\n"
                    f"sys.argv[0] = {str(HELPER)!r}\n"
                    f"runpy.run_path({str(HELPER)!r}, run_name='__main__')\n",
                    encoding="utf-8",
                )

                (qs / "Commons").mkdir(parents=True)
                (qs / "Ui").mkdir(parents=True)
                (qs / "Commons" / "qmldir").write_text("singleton Color 1.0 Color.qml\nsingleton Util 1.0 Util.qml\n", encoding="utf-8")
                (qs / "Commons" / "Color.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { readonly property color urgent: '#ff4545' }\n", encoding="utf-8")
                (qs / "Commons" / "Util.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { function fileUrl(p) { return 'file://' + p } }\n", encoding="utf-8")
                (qs / "Ui" / "qmldir").write_text("SizedImage 1.0 SizedImage.qml\nPanelToolTip 1.0 PanelToolTip.qml\n", encoding="utf-8")
                (qs / "Ui" / "SizedImage.qml").write_text(
                    "import QtQuick\nImage { property string url: ''; property bool crop: false; source: url; asynchronous: false }\n",
                    encoding="utf-8",
                )
                (qs / "Ui" / "PanelToolTip.qml").write_text("import QtQuick\nItem { property string text: '' }\n", encoding="utf-8")

                secret_url = f"http://127.0.0.1:{port}/feishin.png?u=feishinuser&t=feishinSecretToken&s=salt999"
                qml = f"""import QtQuick
import Quickshell
import "." as Corner

ShellRoot {{
  id: harness
  QtObject {{
    id: fakePlayer
    property string dbusName: "org.mpris.MediaPlayer2.feishin"
    property string uniqueId: "feishin-1"
    property string identity: "Feishin"
    property string desktopEntry: "feishin"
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
    property string trackTitle: "Subsonic Track"
    property string trackArtist: "Artist"
    property string trackArtUrl: {json.dumps(secret_url)}
  }}
  Corner.MediaCard {{
    id: card
    width: 408
    height: 120
    active: true
    visible: true
    playersOverride: [fakePlayer]
    artworkCacheDir: {json.dumps(str(cache_dir))}
    artworkHelperPath: {json.dumps(str(helper_wrap))}
    artworkCurlBinary: {json.dumps(str(curl_wrap))}
    artworkAllowLoopbackHttp: true
  }}
  Timer {{
    interval: 100
    repeat: true
    running: true
    property int ticks: 0
    onTriggered: {{
      ticks += 1
      if (card.resolvedArtUrl !== "" && card.artworkReady) {{
        console.log("CRED_RESULT=" + JSON.stringify({{ ok: true, resolved: card.resolvedArtUrl }}))
        Qt.quit()
      }} else if (ticks > 120) {{
        console.log("CRED_RESULT=" + JSON.stringify({{ ok: false, resolved: card.resolvedArtUrl }}))
        Qt.quit()
      }}
    }}
  }}
}}
"""
                shell_qml = qs / "shell.qml"
                shell_qml.write_text(qml, encoding="utf-8")
                env = os.environ.copy()
                env["XDG_RUNTIME_DIR"] = str(runtime)
                env["HOME"] = str(home_dir)
                env["XDG_CACHE_HOME"] = str(root / "xdg-cache")
                env["QT_QPA_PLATFORM"] = "offscreen"
                env["QT_QPA_PLATFORMTHEME"] = ""
                env["NO_COLOR"] = "1"
                res = subprocess.run(
                    ["quickshell", "--no-duplicate", "-p", str(shell_qml)],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=20,
                    check=False,
                )
                result_line = None
                for line in res.stdout.splitlines():
                    idx = line.find("CRED_RESULT=")
                    if idx != -1:
                        result_line = line[idx + len("CRED_RESULT="):]
                self.assertEqual(res.returncode, 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
                self.assertIsNotNone(result_line, f"Missing CRED_RESULT\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
                out = json.loads(result_line)
                self.assertTrue(out["ok"], out)
                self.assertIn("/feishin.png?u=feishinuser&t=feishinSecretToken&s=salt999", seen_paths)

                py_argv = py_argv_log.read_text(encoding="utf-8")
                curl_argv = curl_argv_log.read_text(encoding="utf-8")
                self.assertIn("--url-stdin", py_argv)
                self.assertNotIn("feishinSecretToken", py_argv)
                self.assertNotIn("feishinuser", py_argv)
                self.assertNotIn("/feishin.png", py_argv)
                self.assertIn("--config", curl_argv)
                self.assertNotIn("feishinSecretToken", curl_argv)
                self.assertNotIn("feishinuser", curl_argv)
                self.assertNotIn("/feishin.png", curl_argv)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
