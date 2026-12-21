#!/usr/bin/env python3
"""On-demand, isolated, resource-bounded media artwork fetcher and thumbnailer.

Fetches remote HTTPS MPRIS artwork (via curl >= 8.4.0 with --max-filesize) or
reads local regular artwork files under strict byte limits, validates raster
headers and pixel dimensions before decoding, decodes and center-crops a small
128x128 PNG thumbnail inside an isolated, resource-limited subprocess (ImageMagick
`magick` primary, `ffmpeg` fallback), and stores the result in a bounded XDG
cache directory. Exits immediately after each request (no persistent daemon).
"""

import contextlib
import ctypes
import errno
import fcntl
import hashlib
import json
import math
import os
import re
import resource
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import time
from urllib.parse import unquote, urlsplit

# Hard resource and format ceilings.
MAX_URL_LENGTH = 2048
MAX_ARTWORK_BYTES = 2 * 1024 * 1024       # 2 MiB compressed transfer / local read cap
MAX_IMAGE_DIM = 4096                      # Max source width or height in pixels
MAX_IMAGE_PIXELS = 16_777_216             # 16 MP max decoded pixel area (~64 MiB RGBA)
THUMBNAIL_SIZE = 128                      # 128x128 PNG for 56x56 card (up to >2x HiDPI)
MAX_THUMB_BYTES = 262_144                 # 256 KiB ceiling on generated thumbnail PNG
MAX_CACHE_FILES = 32
MAX_CACHE_TOTAL_BYTES = 4 * 1024 * 1024   # 4 MiB total on-disk cache cap
MPD_MAX_CACHE_FILES = 128
MPD_MAX_CACHE_TOTAL_BYTES = 16 * 1024 * 1024  # 16 MiB dedicated MPD cache cap (DEC-07)
MAX_CACHE_SCAN_ENTRIES = 256
CACHE_LOCK_FILENAME = ".cache.lock"
CACHE_LOCK_TIMEOUT_SECONDS = 3.0
REMOTE_CACHE_TTL_SECONDS = 7 * 24 * 3600  # 7 days
STALE_WORK_AGE_SECONDS = 600              # 10 minutes
READ_CHUNK_BYTES = 8192
MAX_STDOUT_BYTES = 4096

MIN_CURL_VERSION = (8, 4, 0)
CURL_VERSION_MAX_BYTES = 4096
CURL_CONNECT_TIMEOUT_SECONDS = 4
CURL_MAX_TIME_SECONDS = 8
CURL_MAX_REDIRS = 3

DECODER_TIMEOUT_SECONDS = 5.0
MIN_FALLBACK_TIMEOUT_SECONDS = 0.2
DECODER_CPU_LIMIT_SECONDS = 4
DECODER_FSIZE_LIMIT_BYTES = 1024 * 1024
DECODER_NOFILE_LIMIT = 64
MAGICK_MEMORY_LIMIT = "256MiB"
MAGICK_MAP_LIMIT = "256MiB"
# ImageMagick enforces area strictly (< limit), so +1 permits 4096x4096 (16,777,216 px)
# while width/height 4096 and pre-decode validation preserve the exact 16,777,216-pixel cap.
MAGICK_AREA_LIMIT = MAX_IMAGE_PIXELS + 1
MAGICK_RLIMIT_AS_BYTES = 640 * 1024 * 1024
FFMPEG_RLIMIT_AS_BYTES = 1024 * 1024 * 1024

ALLOWED_FORMATS = frozenset({"png", "jpeg", "webp", "gif"})
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
CURL_VERSION_RE = re.compile(r"^\s*curl\s+(\d+)\.(\d+)(?:\.(\d+))?", re.IGNORECASE)
SAFE_CACHE_NAME_RE = re.compile(r"^[0-9a-f]{64}\.png$")
JPEG_SOF_MARKERS = frozenset({
    0xC0, 0xC1, 0xC2, 0xC3,
    0xC5, 0xC6, 0xC7,
    0xC9, 0xCA, 0xCB,
    0xCD, 0xCE, 0xCF,
})
JPEG_STANDALONE_MARKERS = frozenset({0x01, 0xD0, 0xD1, 0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7, 0xD8, 0xD9})
MAX_JPEG_SEGMENTS = 512


class ArtworkError(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _xdg_cache_base():
    xdg_cache = os.environ.get("XDG_CACHE_HOME", "").strip()
    if not xdg_cache:
        home = os.environ.get("HOME", "").strip()
        if not home:
            raise ArtworkError("no_cache_dir")
        xdg_cache = os.path.join(home, ".cache")
    return xdg_cache


def _default_cache_dir():
    return os.path.join(_xdg_cache_base(), "omarchy-corner", "media-art")


def default_mpd_cache_dir():
    return os.path.join(_xdg_cache_base(), "omarchy-corner", "mpd-art")


def parse_curl_version(raw):
    match = CURL_VERSION_RE.match(str(raw or ""))
    if not match:
        return None
    major = int(match.group(1))
    minor = int(match.group(2))
    patch = int(match.group(3)) if match.group(3) is not None else 0
    return (major, minor, patch)


def is_curl_version_supported(raw):
    version = parse_curl_version(raw)
    return version is not None and version >= MIN_CURL_VERSION


def validate_artwork_url(raw_url, allow_loopback_http=False):
    """Validate and classify an MPRIS trackArtUrl.

    Returns (kind, normalized_target) where:
      - ("remote", url) for validated https:// (or loopback http:// in test mode)
      - ("file", abs_path) for validated local file:/// paths
    Raises ArtworkError on any rejected URL.
    """
    if not isinstance(raw_url, str):
        raise ArtworkError("invalid_url")
    url = raw_url.strip()
    if not url or len(url) > MAX_URL_LENGTH:
        raise ArtworkError("invalid_url")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        raise ArtworkError("invalid_url")

    lower = url.lower()
    if lower.startswith("file://"):
        if not lower.startswith("file:///"):
            # Reject remote file://host/... URLs and relative file:// paths.
            raise ArtworkError("invalid_file_url")
        try:
            parsed = urlsplit(url)
        except ValueError:
            raise ArtworkError("invalid_file_url")
        if parsed.scheme.lower() != "file" or parsed.netloc not in ("", "localhost"):
            raise ArtworkError("invalid_file_url")
        decoded_path = unquote(parsed.path)
        if not decoded_path.startswith("/") or "\x00" in decoded_path:
            raise ArtworkError("invalid_file_url")
        return "file", decoded_path

    if any(ch.isspace() for ch in url) or "\\" in url:
        raise ArtworkError("invalid_url")
    try:
        parsed = urlsplit(url)
        _ = parsed.port
    except ValueError:
        raise ArtworkError("invalid_url")

    scheme = parsed.scheme.lower()
    if not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise ArtworkError("invalid_url")
    try:
        host_ascii = parsed.hostname.rstrip(".").encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise ArtworkError("invalid_url")
    if not host_ascii:
        raise ArtworkError("invalid_url")

    if scheme == "https":
        return "remote", url
    if scheme == "http" and allow_loopback_http and host_ascii in LOOPBACK_HOSTS:
        return "remote", url
    raise ArtworkError("unsupported_scheme")


def inspect_png(data):
    if len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ArtworkError("invalid_png")
    chunk_len = struct.unpack_from(">I", data, 8)[0]
    chunk_type = data[12:16]
    if chunk_type != b"IHDR" or chunk_len != 13:
        raise ArtworkError("invalid_png")
    width, height, bit_depth, color_type, compression, flt, interlace = struct.unpack_from(">IIBBBBB", data, 16)
    if bit_depth not in (1, 2, 4, 8, 16) or color_type not in (0, 2, 3, 4, 6):
        raise ArtworkError("invalid_png")
    if compression != 0 or flt != 0 or interlace not in (0, 1):
        raise ArtworkError("invalid_png")
    return width, height


def inspect_gif(data):
    if len(data) < 10 or data[:6] not in (b"GIF87a", b"GIF89a"):
        raise ArtworkError("invalid_gif")
    width, height = struct.unpack_from("<HH", data, 6)
    return width, height


def inspect_webp(data):
    if len(data) < 30 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ArtworkError("invalid_webp")
    tag = data[12:16]
    if tag == b"VP8 ":
        if data[23:26] != b"\x9d\x01\x2a":
            raise ArtworkError("invalid_webp")
        raw_w, raw_h = struct.unpack_from("<HH", data, 26)
        return raw_w & 0x3FFF, raw_h & 0x3FFF
    if tag == b"VP8L":
        if data[20] != 0x2F:
            raise ArtworkError("invalid_webp")
        bits = struct.unpack_from("<I", data, 21)[0]
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if tag == b"VP8X":
        width = 1 + (data[24] | (data[25] << 8) | (data[26] << 16))
        height = 1 + (data[27] | (data[28] << 8) | (data[29] << 16))
        return width, height
    raise ArtworkError("invalid_webp")


def inspect_jpeg(data):
    if len(data) < 4 or data[:3] != b"\xff\xd8\xff":
        raise ArtworkError("invalid_jpeg")
    pos = 2
    size = len(data)
    segments = 0
    while pos < size and segments < MAX_JPEG_SEGMENTS:
        segments += 1
        if data[pos] != 0xFF:
            raise ArtworkError("invalid_jpeg")
        while pos < size and data[pos] == 0xFF:
            pos += 1
        if pos >= size:
            break
        marker = data[pos]
        pos += 1
        if marker in JPEG_STANDALONE_MARKERS:
            if marker == 0xD9:
                break
            continue
        if marker == 0xDA:  # Start of Scan without SOF
            break
        if pos + 2 > size:
            raise ArtworkError("invalid_jpeg")
        seg_len = struct.unpack_from(">H", data, pos)[0]
        if seg_len < 2 or pos + seg_len > size:
            raise ArtworkError("invalid_jpeg")
        if marker in JPEG_SOF_MARKERS:
            if seg_len < 7 or pos + 7 > size:
                raise ArtworkError("invalid_jpeg")
            height, width = struct.unpack_from(">HH", data, pos + 3)
            return width, height
        pos += seg_len
    raise ArtworkError("invalid_jpeg")


def inspect_raster_image(data, max_dim=MAX_IMAGE_DIM, max_pixels=MAX_IMAGE_PIXELS):
    """Validate raster magic bytes and header dimensions before decoding.

    Returns (fmt, width, height) where fmt is one of png|jpeg|webp|gif.
    Rejects SVG, XML, HTML, unknown formats, zero dimensions, and pixel bombs.
    """
    if not isinstance(data, (bytes, bytearray)) or len(data) < 10:
        raise ArtworkError("invalid_image")
    if len(data) > MAX_ARTWORK_BYTES:
        raise ArtworkError("size_limit")

    if data[:8] == b"\x89PNG\r\n\x1a\n":
        fmt = "png"
        width, height = inspect_png(data)
    elif data[:3] == b"\xff\xd8\xff":
        fmt = "jpeg"
        width, height = inspect_jpeg(data)
    elif len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        fmt = "webp"
        width, height = inspect_webp(data)
    elif data[:6] in (b"GIF87a", b"GIF89a"):
        fmt = "gif"
        width, height = inspect_gif(data)
    else:
        raise ArtworkError("unsupported_format")

    if width <= 0 or height <= 0:
        raise ArtworkError("invalid_dimensions")
    if width > max_dim or height > max_dim or (width * height) > max_pixels:
        raise ArtworkError("dimensions_exceeded")
    return fmt, width, height


def _pgroup_alive(pgid):
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _terminate_process_group(proc, wait_seconds=0.25):
    if proc is None:
        return
    pgid = proc.pid
    try:
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    except OSError:
        if proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
    if proc.poll() is None:
        try:
            proc.wait(timeout=wait_seconds)
        except subprocess.TimeoutExpired:
            pass
    if proc.poll() is None or _pgroup_alive(pgid):
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
    if proc.poll() is None:
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass


def _run_subprocess_guarded(cmd, timeout_seconds, cwd=None, env=None, preexec_fn=None, capture_stdout_limit=0, cancel_state=None, cancel_fd=-1, stdin_bytes=None):
    """Run a child in its own process group with async-signal-safe SIGTERM handling.

    Installs signal handlers BEFORE spawning so SIGTERM during startup cannot
    orphan the child process group. When `cancel_state` is provided by a caller
    managing a multi-step operation, that shared signal state is reused across
    steps so SIGTERM cannot slip between attempts. Optional `stdin_bytes` is
    written non-blockingly over a private pipe and closed immediately once sent.
    Returns (rc, stdout_bytes, timed_out, interrupted).
    """
    own_handlers = cancel_state is None
    interrupted = {"signum": 0} if own_handlers else cancel_state

    def handle_signal(signum, _frame):
        interrupted["signum"] = signum

    prev_term = None
    prev_int = None
    if own_handlers:
        prev_term = signal.signal(signal.SIGTERM, handle_signal)
        prev_int = signal.signal(signal.SIGINT, handle_signal)
    proc = None
    in_stream_closed = False
    try:
        if interrupted["signum"] != 0:
            return 128 + interrupted["signum"], b"", False, True

        popen_kwargs = {
            "stdin": subprocess.PIPE if stdin_bytes is not None else subprocess.DEVNULL,
            "stdout": subprocess.PIPE if capture_stdout_limit > 0 else subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "cwd": cwd,
            "env": env,
        }
        if preexec_fn is not None:
            popen_kwargs["preexec_fn"] = preexec_fn
        else:
            popen_kwargs["start_new_session"] = True

        proc = subprocess.Popen(cmd, **popen_kwargs)

        if interrupted["signum"] != 0:
            _terminate_process_group(proc)
            return 128 + interrupted["signum"], b"", False, True

        out_buf = bytearray()
        out_fd = None
        if proc.stdout is not None:
            out_fd = proc.stdout.fileno()
            os.set_blocking(out_fd, False)

        in_view = memoryview(stdin_bytes) if stdin_bytes is not None else None
        in_offset = 0
        in_fd = None
        if proc.stdin is not None:
            if not in_view:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
                in_stream_closed = True
            else:
                in_fd = proc.stdin.fileno()
                os.set_blocking(in_fd, False)

        deadline = time.monotonic() + max(0.0, float(timeout_seconds))
        timed_out = False
        import select
        while interrupted["signum"] == 0:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                break
            rlist = []
            wlist = []
            if out_fd is not None:
                rlist.append(out_fd)
            if cancel_fd is not None and cancel_fd >= 0:
                rlist.append(cancel_fd)
            if in_fd is not None:
                wlist.append(in_fd)
            if rlist or wlist:
                wait_slice = min(0.05 if (out_fd is None and in_fd is None) else 0.1, remaining)
                try:
                    ready_r, ready_w, _ = select.select(rlist, wlist, [], wait_slice)
                except InterruptedError:
                    continue
                if cancel_fd is not None and cancel_fd >= 0 and cancel_fd in ready_r:
                    if interrupted["signum"] != 0:
                        break
                if in_fd is not None and in_fd in ready_w:
                    try:
                        written = os.write(in_fd, in_view[in_offset:])
                        if written > 0:
                            in_offset += written
                    except BlockingIOError:
                        pass
                    except OSError:
                        in_offset = len(in_view)
                    if in_offset >= len(in_view):
                        in_fd = None
                        try:
                            proc.stdin.close()
                        except OSError:
                            pass
                        in_stream_closed = True
                if out_fd is not None and out_fd in ready_r:
                    try:
                        chunk = os.read(out_fd, 4096)
                    except BlockingIOError:
                        chunk = None
                    except OSError:
                        chunk = b""
                    if chunk == b"":
                        out_fd = None
                    elif chunk:
                        if len(out_buf) < capture_stdout_limit:
                            out_buf.extend(chunk[: capture_stdout_limit - len(out_buf)])
            else:
                if proc.poll() is not None:
                    break
                time.sleep(min(0.05, remaining))

            if proc.poll() is not None and out_fd is None and in_fd is None:
                break

        if interrupted["signum"] != 0:
            _terminate_process_group(proc)
            return 128 + interrupted["signum"], bytes(out_buf), False, True

        if timed_out:
            _terminate_process_group(proc)
            return 124, bytes(out_buf), True, False

        try:
            rc = proc.wait(timeout=max(0.05, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            _terminate_process_group(proc)
            return 124, bytes(out_buf), True, False
        return rc, bytes(out_buf), False, False
    finally:
        if own_handlers:
            signal.signal(signal.SIGTERM, prev_term)
            signal.signal(signal.SIGINT, prev_int)
        if proc is not None:
            if proc.stdin is not None and not in_stream_closed:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except OSError:
                    pass
            if proc.poll() is None or interrupted["signum"] != 0:
                _terminate_process_group(proc)
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except OSError:
                    pass


def _read_fd_bounded(fd, max_bytes):
    chunks = []
    total = 0
    while True:
        to_read = min(READ_CHUNK_BYTES, (max_bytes + 1) - total)
        if to_read <= 0:
            raise ArtworkError("size_limit")
        try:
            chunk = os.read(fd, to_read)
        except BlockingIOError:
            raise ArtworkError("read_blocked")
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise ArtworkError("size_limit")
        chunks.append(chunk)
    return b"".join(chunks)


def _read_regular_file_bounded(path, max_bytes, nofollow=True, check_owner=False, dir_fd=None):
    flags = os.O_RDONLY | os.O_NONBLOCK
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if nofollow and hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags, dir_fd=dir_fd)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ArtworkError("not_regular_file")
        if check_owner and st.st_uid != os.getuid():
            raise ArtworkError("unsafe_owner")
        return _read_fd_bounded(fd, max_bytes), st
    finally:
        os.close(fd)


def _open_cache_dir_fd(cache_dir, create=True):
    """Validate every ancestor and target path component without following symlinks.

    Returns an open O_DIRECTORY file descriptor for `cache_dir` owned by the
    current user with 0o700 permissions. Raises ArtworkError("unsafe_cache_dir")
    if any ancestor or target component is a symlink, non-directory, traversal
    segment, or has untrusted ownership.
    """
    if not isinstance(cache_dir, str) or not cache_dir or not cache_dir.startswith("/"):
        raise ArtworkError("unsafe_cache_dir")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cache_dir):
        raise ArtworkError("unsafe_cache_dir")
    raw_parts = cache_dir.split("/")
    if ".." in raw_parts or "." in raw_parts:
        raise ArtworkError("unsafe_cache_dir")
    parts = [p for p in raw_parts if p]
    if not parts:
        raise ArtworkError("unsafe_cache_dir")

    dir_flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY"):
        dir_flags |= os.O_DIRECTORY
    if hasattr(os, "O_NOFOLLOW"):
        dir_flags |= os.O_NOFOLLOW
    if hasattr(os, "O_CLOEXEC"):
        dir_flags |= os.O_CLOEXEC

    uid = os.getuid()
    try:
        cur_fd = os.open("/", dir_flags)
    except OSError:
        raise ArtworkError("unsafe_cache_dir")

    try:
        for idx, part in enumerate(parts):
            is_last = idx == (len(parts) - 1)
            next_fd = None
            created_here = False
            try:
                next_fd = os.open(part, dir_flags, dir_fd=cur_fd)
            except FileNotFoundError:
                if not create:
                    raise ArtworkError("unsafe_cache_dir")
                try:
                    os.mkdir(part, 0o700, dir_fd=cur_fd)
                    created_here = True
                except FileExistsError:
                    pass
                except OSError:
                    raise ArtworkError("unsafe_cache_dir")
                try:
                    next_fd = os.open(part, dir_flags, dir_fd=cur_fd)
                except OSError:
                    raise ArtworkError("unsafe_cache_dir")
            except OSError:
                raise ArtworkError("unsafe_cache_dir")

            try:
                st = os.fstat(next_fd)
                if not stat.S_ISDIR(st.st_mode):
                    raise ArtworkError("unsafe_cache_dir")
                if is_last or created_here:
                    if st.st_uid != uid:
                        raise ArtworkError("unsafe_cache_dir")
                    try:
                        os.fchmod(next_fd, 0o700)
                    except OSError:
                        pass
                else:
                    # Ancestor directories may be system mounts (e.g., `/`, `/home`,
                    # `/tmp` with sticky bit, including user-namespace overflow UIDs),
                    # but must never be non-sticky world-writable directories.
                    mode = stat.S_IMODE(st.st_mode)
                    if st.st_uid != uid and (mode & stat.S_IWOTH) and not (mode & stat.S_ISVTX):
                        raise ArtworkError("unsafe_cache_dir")
            except BaseException:
                os.close(next_fd)
                raise

            os.close(cur_fd)
            cur_fd = next_fd
        return cur_fd
    except BaseException:
        os.close(cur_fd)
        raise


def _ensure_cache_dir(cache_dir):
    fd = _open_cache_dir_fd(cache_dir, create=True)
    os.close(fd)


@contextlib.contextmanager
def _cache_lock(
    cache_dir,
    timeout_seconds=CACHE_LOCK_TIMEOUT_SECONDS,
    cancel_state=None,
    cancel_fd=-1,
    dir_fd=None,
):
    """Serialize atomic thumbnail commits and LRU pruning with bounded, cancel-aware locking."""
    own_dir_fd = dir_fd is None
    active_dir_fd = _open_cache_dir_fd(cache_dir, create=True) if own_dir_fd else dir_fd

    own_handlers = cancel_state is None
    active_cancel = {"signum": 0} if own_handlers else cancel_state

    def handle_signal(signum, _frame):
        active_cancel["signum"] = signum

    prev_term = None
    prev_int = None
    if own_handlers:
        prev_term = signal.signal(signal.SIGTERM, handle_signal)
        prev_int = signal.signal(signal.SIGINT, handle_signal)

    flags = os.O_CREAT | os.O_RDWR
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC

    fd = -1
    locked = False
    try:
        try:
            fd = os.open(CACHE_LOCK_FILENAME, flags, 0o600, dir_fd=active_dir_fd)
        except OSError:
            raise ArtworkError("unsafe_cache_dir")
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
            raise ArtworkError("unsafe_cache_dir")
        try:
            os.fchmod(fd, 0o600)
        except OSError:
            pass

        deadline = time.monotonic() + max(0.05, float(timeout_seconds))
        import select
        while True:
            if active_cancel["signum"] != 0:
                raise ArtworkError("cancelled")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except BlockingIOError:
                pass
            except OSError as exc:
                if exc.errno not in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                    raise ArtworkError("cache_lock_failed")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ArtworkError("cache_lock_timeout")
            wait_slice = min(0.02, remaining)
            if cancel_fd is not None and cancel_fd >= 0:
                try:
                    select.select([cancel_fd], [], [], wait_slice)
                except InterruptedError:
                    pass
            else:
                time.sleep(wait_slice)

        if active_cancel["signum"] != 0:
            raise ArtworkError("cancelled")

        yield
    finally:
        if locked and fd >= 0:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        if fd >= 0:
            os.close(fd)
        if own_handlers:
            signal.signal(signal.SIGTERM, prev_term)
            signal.signal(signal.SIGINT, prev_int)
        if own_dir_fd:
            os.close(active_dir_fd)


def _validate_thumbnail_file(path, max_age_seconds=None, touch_atime=False, dir_fd=None):
    """Verify a cached or freshly produced thumbnail is a safe small PNG.

    Freshness is determined strictly by creation time (st_mtime). When
    `touch_atime=True`, updates atime via the already-open file descriptor
    (futimens) so a concurrent atomic replacement of the path can never have
    its newer mtime overwritten by an older cache hit. Returns stat_result
    when valid, or None otherwise.
    """
    flags = os.O_RDONLY | os.O_NONBLOCK
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags, dir_fd=dir_fd)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
            return None
        try:
            raw = _read_fd_bounded(fd, MAX_THUMB_BYTES)
        except (OSError, ArtworkError):
            return None
        if not raw:
            return None
        if max_age_seconds is not None and (time.time() - st.st_mtime) > max_age_seconds:
            return None
        try:
            fmt, width, height = inspect_raster_image(raw, max_dim=THUMBNAIL_SIZE, max_pixels=THUMBNAIL_SIZE * THUMBNAIL_SIZE)
        except ArtworkError:
            return None
        if fmt != "png" or not (1 <= width <= THUMBNAIL_SIZE and 1 <= height <= THUMBNAIL_SIZE):
            return None
        if touch_atime:
            _touch_lru_atime(fd, st)
        return st
    finally:
        os.close(fd)


def _touch_lru_atime(path_or_fd, st):
    """Update LRU access time (atime) without altering creation freshness (mtime)."""
    try:
        os.utime(path_or_fd, ns=(time.time_ns(), st.st_mtime_ns))
    except OSError:
        pass


def prune_cache(
    cache_dir,
    keep_name=None,
    max_files=MAX_CACHE_FILES,
    max_bytes=MAX_CACHE_TOTAL_BYTES,
    max_scan_entries=None,
    dir_fd=None,
):
    """Enforce bounded file count, total byte size, and stale temp cleanup.

    Fails closed with ArtworkError if the bounded directory scan is truncated
    or eviction cannot establish compliance with `max_files` and `max_bytes`.
    """
    limit_files = max(1, int(max_files))
    limit_bytes = max(0, int(max_bytes))
    scan_limit = (
        max(1, int(max_scan_entries))
        if max_scan_entries is not None
        else max(MAX_CACHE_SCAN_ENTRIES, limit_files * 4)
    )
    own_dir_fd = dir_fd is None
    active_dir_fd = _open_cache_dir_fd(cache_dir, create=False) if own_dir_fd else dir_fd

    now = time.time()
    entries = []
    scanned = 0
    scan_truncated = False
    try:
        try:
            with os.scandir(active_dir_fd) as it:
                for entry in it:
                    scanned += 1
                    if scanned > scan_limit:
                        scan_truncated = True
                        break
                    name = entry.name
                    if name.startswith(".work-"):
                        try:
                            st = entry.stat(follow_symlinks=False)
                            if (now - st.st_mtime) > STALE_WORK_AGE_SECONDS:
                                if stat.S_ISDIR(st.st_mode):
                                    shutil.rmtree(name, ignore_errors=True, dir_fd=active_dir_fd)
                                else:
                                    os.unlink(name, dir_fd=active_dir_fd)
                        except OSError:
                            pass
                        continue
                    if not SAFE_CACHE_NAME_RE.match(name):
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if not stat.S_ISREG(st.st_mode):
                        continue
                    lru_ts = max(st.st_atime, st.st_mtime)
                    entries.append((lru_ts, st.st_size, name))
        except OSError:
            raise ArtworkError("cache_prune_failed")

        # Keep most recently accessed/created entries first; always retain keep_name if within byte limit.
        entries.sort(key=lambda item: (item[2] == keep_name, item[0]), reverse=True)
        kept_files = 0
        kept_bytes = 0
        unlink_failed = False
        for _lru_ts, size, name in entries:
            keep_this = (
                (name == keep_name and size <= limit_bytes)
                or (kept_files < limit_files and (kept_bytes + size) <= limit_bytes)
            )
            if keep_this:
                kept_files += 1
                kept_bytes += size
            else:
                try:
                    os.unlink(name, dir_fd=active_dir_fd)
                except FileNotFoundError:
                    pass
                except OSError:
                    unlink_failed = True

        if scan_truncated:
            raise ArtworkError("cache_limit_unverifiable")
        if unlink_failed or kept_files > limit_files or kept_bytes > limit_bytes:
            raise ArtworkError("cache_prune_failed")
    finally:
        if own_dir_fd:
            os.close(active_dir_fd)


def _check_curl_supported(curl_binary):
    bin_path = curl_binary if os.path.isabs(curl_binary) else shutil.which(curl_binary)
    if not bin_path:
        raise ArtworkError("curl_unavailable")
    rc, out, timed_out, interrupted = _run_subprocess_guarded(
        [bin_path, "-q", "--stderr", "/dev/null", "--version"],
        timeout_seconds=3.0,
        capture_stdout_limit=CURL_VERSION_MAX_BYTES,
    )
    if interrupted:
        raise ArtworkError("cancelled")
    if timed_out or rc != 0:
        raise ArtworkError("curl_unsupported")
    text = out.decode("utf-8", errors="replace")
    if not is_curl_version_supported(text):
        raise ArtworkError("curl_unsupported")
    return bin_path


def _format_curl_config_url(url):
    """Format a validated remote URL as a curl `--config -` directive.

    Keeping the URL on curl's stdin prevents authentication query parameters
    from appearing in `/proc/<pid>/cmdline`.
    """
    if not isinstance(url, str) or not url or len(url) > MAX_URL_LENGTH:
        raise ArtworkError("invalid_url")
    if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in url):
        raise ArtworkError("invalid_url")
    escaped = url.replace("\\", "\\\\").replace('"', '\\"')
    return f'url = "{escaped}"\n'.encode("utf-8")


def _fetch_remote_bounded(url, dest_path, curl_binary, allow_loopback_http=False):
    bin_path = _check_curl_supported(curl_binary)
    scheme = urlsplit(url).scheme.lower()
    proto = "=http" if (scheme == "http" and allow_loopback_http) else "=https"
    curl_stdin = _format_curl_config_url(url)
    cmd = [
        bin_path,
        "-q",
        "-g",
        "-fs",
        "--stderr", "/dev/null",
        "--location",
        "--proto", proto,
        "--proto-redir", proto,
        "--max-redirs", str(CURL_MAX_REDIRS),
        "--connect-timeout", str(CURL_CONNECT_TIMEOUT_SECONDS),
        "--max-time", str(CURL_MAX_TIME_SECONDS),
        "--max-filesize", str(MAX_ARTWORK_BYTES),
        "--output", dest_path,
        "--write-out", "%{http_code}",
        "--config", "-",
    ]
    rc, out, timed_out, interrupted = _run_subprocess_guarded(
        cmd,
        timeout_seconds=CURL_MAX_TIME_SECONDS + 2.0,
        capture_stdout_limit=64,
        stdin_bytes=curl_stdin,
    )
    if interrupted:
        raise ArtworkError("cancelled")
    if timed_out:
        raise ArtworkError("fetch_timeout")
    if rc != 0:
        raise ArtworkError("fetch_failed")
    status = out.decode("ascii", errors="replace").strip()
    if status != "200":
        raise ArtworkError("http_status")
    raw, _st = _read_regular_file_bounded(dest_path, MAX_ARTWORK_BYTES, nofollow=True, check_owner=True)
    if not raw:
        raise ArtworkError("empty_body")
    return raw


def _make_decoder_preexec(rlimit_as_bytes, cpu_limit_seconds=DECODER_CPU_LIMIT_SECONDS, parent_pid=None):
    cpu_limit = max(1, int(cpu_limit_seconds))
    expected_ppid = os.getpid() if parent_pid is None else int(parent_pid)

    def _apply():
        os.setsid()
        if sys.platform.startswith("linux"):
            try:
                # Best-effort PR_SET_PDEATHSIG(SIGKILL) so an abrupt SIGKILL of the
                # helper still terminates the isolated decoder child immediately.
                ctypes.CDLL(None).prctl(1, signal.SIGKILL, 0, 0, 0)
            except Exception:
                pass
            if os.getppid() != expected_ppid:
                os._exit(143)
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_limit, cpu_limit))
        resource.setrlimit(resource.RLIMIT_FSIZE, (DECODER_FSIZE_LIMIT_BYTES, DECODER_FSIZE_LIMIT_BYTES))
        resource.setrlimit(resource.RLIMIT_NOFILE, (DECODER_NOFILE_LIMIT, DECODER_NOFILE_LIMIT))
        resource.setrlimit(resource.RLIMIT_AS, (rlimit_as_bytes, rlimit_as_bytes))
    return _apply


def _select_decoders(preference="auto"):
    if preference == "none":
        return []
    if preference == "magick":
        p = shutil.which("magick")
        return [("magick", p)] if p else []
    if preference == "ffmpeg":
        p = shutil.which("ffmpeg")
        return [("ffmpeg", p)] if p else []
    decoders = []
    pm = shutil.which("magick")
    if pm:
        decoders.append(("magick", pm))
    pf = shutil.which("ffmpeg")
    if pf:
        decoders.append(("ffmpeg", pf))
    return decoders


def _select_decoder(preference="auto"):
    decoders = _select_decoders(preference)
    return decoders[0] if decoders else (None, None)


def _build_decoder_command(backend, bin_path, fmt, cpu_limit_seconds=DECODER_CPU_LIMIT_SECONDS):
    cpu_limit = max(1, int(cpu_limit_seconds))
    if backend == "magick":
        cmd = [
            bin_path,
            "-limit", "memory", MAGICK_MEMORY_LIMIT,
            "-limit", "map", MAGICK_MAP_LIMIT,
            "-limit", "disk", "0",
            "-limit", "width", str(MAX_IMAGE_DIM),
            "-limit", "height", str(MAX_IMAGE_DIM),
            "-limit", "area", str(MAGICK_AREA_LIMIT),
            "-limit", "time", str(cpu_limit),
            "-limit", "thread", "1",
            f"{fmt}:input.bin[0]",
            "-auto-orient",
            "-strip",
            "-thumbnail", f"{THUMBNAIL_SIZE}x{THUMBNAIL_SIZE}^",
            "-gravity", "center",
            "-extent", f"{THUMBNAIL_SIZE}x{THUMBNAIL_SIZE}",
            "png:output.png",
        ]
        return cmd, MAGICK_RLIMIT_AS_BYTES

    demux_map = {
        "png": ("png_pipe", "png"),
        "jpeg": ("mjpeg", "mjpeg"),
        "webp": ("webp_pipe", "webp"),
        "gif": ("gif", "gif"),
    }
    demux, codec = demux_map[fmt]
    cmd = [
        bin_path,
        "-nostdin",
        "-hide_banner",
        "-loglevel", "error",
        "-threads", "1",
        "-filter_threads", "1",
        "-filter_complex_threads", "1",
        "-max_pixels", str(MAX_IMAGE_PIXELS),
        "-f", demux,
        "-vcodec", codec,
        "-i", "input.bin",
        "-frames:v", "1",
        "-vf", f"scale={THUMBNAIL_SIZE}:{THUMBNAIL_SIZE}:force_original_aspect_ratio=increase,crop={THUMBNAIL_SIZE}:{THUMBNAIL_SIZE}",
        "-f", "image2",
        "-vcodec", "png",
        "-y", "output.png",
    ]
    return cmd, FFMPEG_RLIMIT_AS_BYTES


def _cleanup_decode_artifacts(work_dir, keep_name="input.bin"):
    try:
        with os.scandir(work_dir) as it:
            for entry in it:
                if entry.name == keep_name:
                    continue
                path = os.path.join(work_dir, entry.name)
                try:
                    if entry.is_dir(follow_symlinks=False):
                        shutil.rmtree(path, ignore_errors=True)
                    else:
                        os.unlink(path)
                except OSError:
                    pass
    except OSError:
        pass


def _decode_thumbnail_isolated(
    raw_bytes,
    fmt,
    work_dir,
    decoder_pref="auto",
    timeout_seconds=DECODER_TIMEOUT_SECONDS,
    cancel_state=None,
    cancel_fd=-1,
):
    if fmt not in ALLOWED_FORMATS:
        raise ArtworkError("unsupported_format")
    candidates = _select_decoders(decoder_pref)
    if not candidates:
        raise ArtworkError("no_decoder")

    in_path = os.path.join(work_dir, "input.bin")
    out_path = os.path.join(work_dir, "output.png")
    fd = os.open(in_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        view = memoryview(raw_bytes)
        written = 0
        while written < len(view):
            n = os.write(fd, view[written:])
            if n <= 0:
                raise OSError(errno.EIO, "short write")
            written += n
    finally:
        os.close(fd)

    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "LANG": "C",
        "LC_ALL": "C",
        "OMP_NUM_THREADS": "1",
        "MAGICK_TEMPORARY_PATH": work_dir,
    }

    own_handlers = cancel_state is None
    active_cancel = {"signum": 0} if own_handlers else cancel_state

    def handle_signal(signum, _frame):
        active_cancel["signum"] = signum

    prev_term = None
    prev_int = None
    if own_handlers:
        prev_term = signal.signal(signal.SIGTERM, handle_signal)
        prev_int = signal.signal(signal.SIGINT, handle_signal)
    overall_deadline = time.monotonic() + max(0.0, float(timeout_seconds))
    last_error = None
    try:
        for idx, (backend, bin_path) in enumerate(candidates):
            if active_cancel["signum"] != 0:
                raise ArtworkError("cancelled")
            remaining = overall_deadline - time.monotonic()
            if remaining <= 0 or (idx > 0 and remaining < MIN_FALLBACK_TIMEOUT_SECONDS):
                raise last_error or ArtworkError("decode_timeout")

            _cleanup_decode_artifacts(work_dir)
            cpu_limit = max(1, min(DECODER_CPU_LIMIT_SECONDS, int(math.ceil(remaining))))
            cmd, rlimit_as = _build_decoder_command(backend, bin_path, fmt, cpu_limit_seconds=cpu_limit)
            rc, _out, timed_out, interrupted = _run_subprocess_guarded(
                cmd,
                timeout_seconds=remaining,
                cwd=work_dir,
                env=env,
                preexec_fn=_make_decoder_preexec(rlimit_as, cpu_limit_seconds=cpu_limit, parent_pid=os.getpid()),
                capture_stdout_limit=0,
                cancel_state=active_cancel,
                cancel_fd=cancel_fd,
            )
            if interrupted or active_cancel["signum"] != 0:
                _cleanup_decode_artifacts(work_dir)
                raise ArtworkError("cancelled")
            if timed_out:
                _cleanup_decode_artifacts(work_dir)
                raise ArtworkError("decode_timeout")
            if rc != 0:
                _cleanup_decode_artifacts(work_dir)
                last_error = ArtworkError("decode_failed")
                continue
            if _validate_thumbnail_file(out_path) is None:
                _cleanup_decode_artifacts(work_dir)
                last_error = ArtworkError("invalid_thumbnail")
                continue
            return out_path
        raise last_error or ArtworkError("decode_failed")
    finally:
        if own_handlers:
            signal.signal(signal.SIGTERM, prev_term)
            signal.signal(signal.SIGINT, prev_int)


def _expires_at_ms(st, ttl_seconds=REMOTE_CACHE_TTL_SECONDS):
    if ttl_seconds is None or ttl_seconds <= 0:
        return 0
    created = min(st.st_mtime, time.time())
    return int((created + ttl_seconds) * 1000)


def _remote_expires_at_ms(st):
    return _expires_at_ms(st, REMOTE_CACHE_TTL_SECONDS)


def cache_key_filename(cache_key):
    digest = hashlib.sha256(str(cache_key).encode("utf-8", errors="surrogateescape")).hexdigest()
    return digest + ".png"


def lookup_cached_thumbnail(cache_dir, cache_key, max_age_seconds=REMOTE_CACHE_TTL_SECONDS):
    """Look up and validate an existing thumbnail in `cache_dir` without modifying mtime."""
    cache_fd = _open_cache_dir_fd(cache_dir, create=True)
    try:
        cache_name = cache_key_filename(cache_key)
        final_path = os.path.join(cache_dir, cache_name)
        cached_st = _validate_thumbnail_file(
            cache_name,
            max_age_seconds=max_age_seconds,
            touch_atime=True,
            dir_fd=cache_fd,
        )
        if cached_st is None:
            return None
        return {
            "ok": True,
            "path": final_path,
            "cached": True,
            "expiresAt": _expires_at_ms(cached_st, max_age_seconds),
        }
    finally:
        os.close(cache_fd)


def decode_and_cache_bytes(
    raw_bytes,
    cache_key,
    cache_dir,
    max_files=MAX_CACHE_FILES,
    max_bytes=MAX_CACHE_TOTAL_BYTES,
    max_age_seconds=REMOTE_CACHE_TTL_SECONDS,
    decoder_pref="auto",
    timeout_seconds=DECODER_TIMEOUT_SECONDS,
    cancel_state=None,
    cancel_fd=-1,
    lock_timeout_seconds=CACHE_LOCK_TIMEOUT_SECONDS,
):
    """Validate raster bytes, decode 128x128 PNG in isolation, and atomically cache with LRU pruning."""
    cache_fd = _open_cache_dir_fd(cache_dir, create=True)
    try:
        fmt, _w, _h = inspect_raster_image(raw_bytes)
        cache_name = cache_key_filename(cache_key)
        final_path = os.path.join(cache_dir, cache_name)

        work_dir = tempfile.mkdtemp(prefix=".work-", dir=cache_dir)
        try:
            os.chmod(work_dir, 0o700)
            out_path = _decode_thumbnail_isolated(
                raw_bytes,
                fmt,
                work_dir,
                decoder_pref=decoder_pref,
                timeout_seconds=timeout_seconds,
                cancel_state=cancel_state,
                cancel_fd=cancel_fd,
            )
            os.chmod(out_path, 0o600)
            with _cache_lock(
                cache_dir,
                timeout_seconds=lock_timeout_seconds,
                cancel_state=cancel_state,
                cancel_fd=cancel_fd,
                dir_fd=cache_fd,
            ):
                os.replace(out_path, cache_name, dst_dir_fd=cache_fd)
                created_st = os.stat(cache_name, dir_fd=cache_fd, follow_symlinks=False)
                try:
                    prune_cache(
                        cache_dir,
                        keep_name=cache_name,
                        max_files=max_files,
                        max_bytes=max_bytes,
                        dir_fd=cache_fd,
                    )
                except ArtworkError:
                    try:
                        os.unlink(cache_name, dir_fd=cache_fd)
                    except OSError:
                        pass
                    raise
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

        return {
            "ok": True,
            "path": final_path,
            "cached": False,
            "expiresAt": _expires_at_ms(created_st, max_age_seconds),
        }
    finally:
        os.close(cache_fd)


def fetch_and_thumbnail(raw_url, cache_dir=None, curl_binary="curl", allow_loopback_http=False, decoder_pref="auto"):
    """Validate, fetch/read, decode, thumbnail, and cache one artwork item.

    Returns dict {"ok": True, "path": <abs_png_path>, "cached": bool, "expiresAt": int}.
    Raises ArtworkError on any validation, transfer, decode, or cache failure.
    """
    kind, target = validate_artwork_url(raw_url, allow_loopback_http=allow_loopback_http)
    resolved_cache_dir = cache_dir or _default_cache_dir()
    cache_fd = _open_cache_dir_fd(resolved_cache_dir, create=True)
    try:
        raw_bytes = None
        if kind == "remote":
            digest = hashlib.sha256(("remote:" + target).encode("utf-8")).hexdigest()
            cache_name = digest + ".png"
            final_path = os.path.join(resolved_cache_dir, cache_name)
            cached_st = _validate_thumbnail_file(
                cache_name,
                max_age_seconds=REMOTE_CACHE_TTL_SECONDS,
                touch_atime=True,
                dir_fd=cache_fd,
            )
            if cached_st is not None:
                return {
                    "ok": True,
                    "path": final_path,
                    "cached": True,
                    "expiresAt": _remote_expires_at_ms(cached_st),
                }
        else:
            flags = os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
            try:
                fd = os.open(target, flags)
            except OSError:
                raise ArtworkError("file_open_failed")
            try:
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode):
                    raise ArtworkError("not_regular_file")
                key_material = f"file:{target}:{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}"
                digest = hashlib.sha256(key_material.encode("utf-8", errors="surrogateescape")).hexdigest()
                cache_name = digest + ".png"
                final_path = os.path.join(resolved_cache_dir, cache_name)
                cached_st = _validate_thumbnail_file(cache_name, touch_atime=True, dir_fd=cache_fd)
                if cached_st is not None:
                    return {"ok": True, "path": final_path, "cached": True, "expiresAt": 0}
                raw_bytes = _read_fd_bounded(fd, MAX_ARTWORK_BYTES)
            finally:
                os.close(fd)
            if not raw_bytes:
                raise ArtworkError("empty_file")

        work_dir = tempfile.mkdtemp(prefix=".work-", dir=resolved_cache_dir)
        try:
            os.chmod(work_dir, 0o700)
            if kind == "remote":
                raw_download = os.path.join(work_dir, "download.bin")
                raw_bytes = _fetch_remote_bounded(target, raw_download, curl_binary, allow_loopback_http=allow_loopback_http)
                try:
                    os.unlink(raw_download)
                except OSError:
                    pass

            fmt, _w, _h = inspect_raster_image(raw_bytes)
            out_path = _decode_thumbnail_isolated(raw_bytes, fmt, work_dir, decoder_pref=decoder_pref)
            os.chmod(out_path, 0o600)
            with _cache_lock(resolved_cache_dir, dir_fd=cache_fd):
                os.replace(out_path, cache_name, dst_dir_fd=cache_fd)
                created_st = os.stat(cache_name, dir_fd=cache_fd, follow_symlinks=False)
                try:
                    prune_cache(resolved_cache_dir, keep_name=cache_name, dir_fd=cache_fd)
                except ArtworkError:
                    try:
                        os.unlink(cache_name, dir_fd=cache_fd)
                    except OSError:
                        pass
                    raise
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

        expires_at = _remote_expires_at_ms(created_st) if kind == "remote" else 0
        return {"ok": True, "path": final_path, "cached": False, "expiresAt": expires_at}
    finally:
        os.close(cache_fd)


def _emit_json(payload):
    encoded = (json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
    if len(encoded) > MAX_STDOUT_BYTES:
        encoded = b'{"ok":false,"reason":"reply_too_large"}\n'
    sys.stdout.buffer.write(encoded)
    sys.stdout.buffer.flush()


def _read_url_from_stdin(max_bytes=MAX_URL_LENGTH * 4):
    """Read a single newline-terminated URL from stdin with a hard byte bound."""
    limit = max(64, int(max_bytes))
    try:
        raw = sys.stdin.buffer.readline(limit + 1)
    except OSError:
        return None
    if not raw or len(raw) > limit:
        return None
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return None
    if text.endswith("\n"):
        text = text[:-1]
    if text.endswith("\r"):
        text = text[:-1]
    if not text or "\r" in text or "\n" in text or "\x00" in text:
        return None
    return text


def main(argv):
    if len(argv) < 2:
        _emit_json({"ok": False, "reason": "invalid_args"})
        return 2

    cmd = argv[1]
    rest = argv[2:]
    if cmd == "probe":
        backend, _ = _select_decoder("auto")
        _emit_json({"ok": True, "decoder": backend or ""})
        return 0

    if cmd != "fetch":
        _emit_json({"ok": False, "reason": "invalid_args"})
        return 2

    cache_dir = None
    curl_binary = "curl"
    allow_loopback_http = False
    decoder_pref = "auto"
    url_from_stdin = False
    url = None

    i = 0
    while i < len(rest):
        arg = rest[i]
        if arg == "--cache-dir" and i + 1 < len(rest):
            cache_dir = rest[i + 1]
            i += 2
        elif arg == "--curl-binary" and i + 1 < len(rest):
            curl_binary = rest[i + 1]
            i += 2
        elif arg == "--decoder" and i + 1 < len(rest):
            decoder_pref = rest[i + 1]
            i += 2
        elif arg == "--allow-loopback-http":
            allow_loopback_http = True
            i += 1
        elif arg == "--url-stdin":
            url_from_stdin = True
            i += 1
        elif arg == "--":
            if url_from_stdin or i + 2 != len(rest):
                _emit_json({"ok": False, "reason": "invalid_args"})
                return 2
            url = rest[i + 1]
            break
        elif url is None and not url_from_stdin and not arg.startswith("-"):
            url = arg
            i += 1
        else:
            _emit_json({"ok": False, "reason": "invalid_args"})
            return 2

    if url_from_stdin:
        if url is not None:
            _emit_json({"ok": False, "reason": "invalid_args"})
            return 2
        url = _read_url_from_stdin()

    if not url:
        _emit_json({"ok": False, "reason": "invalid_args"})
        return 2

    try:
        result = fetch_and_thumbnail(
            url,
            cache_dir=cache_dir,
            curl_binary=curl_binary,
            allow_loopback_http=allow_loopback_http,
            decoder_pref=decoder_pref,
        )
        _emit_json(result)
        return 0
    except ArtworkError as exc:
        _emit_json({"ok": False, "reason": exc.reason})
        return 1
    except Exception:
        _emit_json({"ok": False, "reason": "internal_error"})
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
