#!/usr/bin/env python3
"""Corner v1.3.0 native local MPD transport client (Python 3 stdlib only).

Implements:
- Local-only MPD endpoint discovery (Unix domain sockets and verified loopback
  TCP only; fails closed on non-loopback hosts and resolves literal loopback
  IPs for endpoint binding so subsequent RPCs never silently switch IPv4/IPv6).
- Strict MPD protocol framing, argument escaping, greeting verification,
  optional local authentication (with password redaction across all outputs),
  and capability probing (`commands`/`tagtypes`).
- Bounded non-blocking / select()-driven socket I/O with hard pre-buffering
  byte limits (including line terminators), explicit deadlines, and
  async-signal-safe cancellation.
- Non-transactional `command_list_ok_begin` execution with strict `list_OK`
  accounting, three-way outcome classification (`failed`, `partial`, `unknown`),
  and zero blind retries.
- Visibility-scoped `watch` (`idle`) event stream using `signal.set_wakeup_fd`
  for zero-polling idle sleep, bounded completion deadlines once idle response
  bytes begin arriving, and non-blocking stdout writes for prompt SIGTERM
  teardown even under pipe backpressure.

Connection-Generation Binding Contract:
- This module accepts `--endpoint <resolved-id>` and `--generation <int>`,
  echoes both on every RPC result and `watch` event, and provides
  `validate_generation_binding()`.
- `music/Backend.qml` owns maintaining the active monotonic
  `connectionGeneration`, binding subsequent RPCs to the watcher's resolved
  `endpoint.id`, invalidating/dropping stale queued QML mutations whenever the
  endpoint changes or `connectionGeneration` advances, and driving bounded
  exponential-backoff reconnection.
"""

from __future__ import annotations

import errno
import json
import math
import os
import re
import select
import signal
import socket
import stat
import sys
import time

TYPE_CHECKING = False
if TYPE_CHECKING:
    import argparse
    from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

# Hard protocol & resource ceilings
DEFAULT_CONNECT_TIMEOUT = 2.0
DEFAULT_COMMAND_TIMEOUT = 5.0
DEFAULT_STDOUT_WRITE_TIMEOUT = 2.0
MAX_GREETING_BYTES = 256
MAX_LINE_BYTES = 16 * 1024
DEFAULT_MAX_RESPONSE_BYTES = 512 * 1024
HARD_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
DEFAULT_MAX_WATCH_EVENT_BYTES = 64 * 1024
HARD_MAX_WATCH_EVENT_BYTES = 256 * 1024
READ_CHUNK_BYTES = 8192
DEFAULT_MPD_PORT = 6600
MAX_BATCH_COMMANDS = 500
MAX_QUEUE_PAGE_SIZE = 500
MAX_LIBRARY_PAGE_SIZE = 500
DEFAULT_LIBRARY_PAGE_SIZE = 200
DEFAULT_PLAYLIST_PAGE_SIZE = 200
MAX_NON_WINDOWED_ITEMS = 2000
MAX_PLAYLIST_VERIFY_ENTRIES = MAX_NON_WINDOWED_ITEMS
MAX_SEARCH_QUERY_LEN = 128
MAX_PLAYLIST_NAME_LEN = 128
MAX_MPD_IDENTIFIER_LEN = 4096
PLAYLIST_FINGERPRINT_RE = re.compile(r"^[0-9a-f]{64}$")
TEMP_PLAYLIST_PREFIX = ".corner-tmp-"
MAX_COUNT_PROBE_STEPS = 16
MAX_PRIO_SCAN_PAGES = 20
PRIOID_CHUNK_SIZE = 50
ARTWORK_BINARY_LIMIT = 65536
MAX_ARTWORK_BYTES = 2 * 1024 * 1024
DEFAULT_ARTWORK_TIMEOUT = 5.0
MAX_ARTWORK_CHUNKS = 512
MAX_ARTWORK_HEADER_LINES = 16
MAX_ARTWORK_HEADER_BYTES = 4096
ARTWORK_MAX_REPLY_BYTES = 4096
NON_NEG_INT_RE = re.compile(r"^\d+$")

GREETING_RE = re.compile(r"^OK MPD (\d+)\.(\d+)\.(\d+)$")
ACK_RE = re.compile(r"^ACK \[(\d+)@(\d+)\] \{([^}]*)\} (.*)$")
COMMAND_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
MPRIS_BUS_NAME_RE = re.compile(r"^org\.mpris\.MediaPlayer2\.[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*$")
DBUS_UNIQUE_OWNER_RE = re.compile(r"^:[A-Za-z0-9_.-]{1,126}$")
MAX_MPRIS_BUS_NAME_LEN = 160
MAX_DBUS_OWNER_LEN = 128
MAX_PROC_NET_BYTES = 1024 * 1024
MAX_PROC_NET_LINES = 8192
MAX_PROC_FDS_PER_PID = 2048
MAX_PROC_PIDS_SCAN = 4096
MAX_TOTAL_FD_READS = 32768
MAX_CORRELATE_INSPECT_SECONDS = 1.5
MAX_NETLINK_PACKETS = 256
MAX_NETLINK_ENTRIES = 16384
VALID_SUBSYSTEMS = frozenset({
    "database",
    "update",
    "stored_playlist",
    "playlist",
    "player",
    "mixer",
    "output",
    "options",
    "partition",
    "sticker",
    "subscription",
    "message",
    "neighbor",
    "mount",
})
DEFAULT_WATCH_SUBSYSTEMS = (
    "player",
    "mixer",
    "playlist",
    "stored_playlist",
    "database",
    "update",
    "output",
    "options",
)
TRACKED_COMMANDS = (
    "readpicture",
    "albumart",
    "binarylimit",
    "getvol",
    "setvol",
    "outputs",
    "enableoutput",
    "disableoutput",
    "listplaylists",
    "listplaylist",
    "listplaylistinfo",
    "playlistadd",
    "playlistdelete",
    "playlistmove",
    "rename",
    "rm",
    "save",
    "update",
    "addid",
    "playid",
    "moveid",
    "deleteid",
    "prioid",
    "seekcur",
    "search",
    "find",
    "list",
    "lsinfo",
    "playlistinfo",
    "clear",
)
LOOPBACK_HOSTNAMES = frozenset({"127.0.0.1", "::1", "localhost"})


class MpdError(Exception):
    """Base error for local MPD transport failures."""

    def __init__(self, code: str, message: str, outcome: str = "failed"):
        super().__init__(message)
        self.code = code
        self.message = message
        self.outcome = outcome


class MpdRemoteRejectedError(MpdError):
    """Raised when a configured host is non-loopback or disallowed."""

    def __init__(self, message: str = "Remote MPD servers are not supported in Corner v1.3.0"):
        super().__init__("remote_rejected", message, outcome="failed")


class MpdProtocolError(MpdError):
    """Raised on invalid arguments, malformed responses, or byte-cap overflow."""


class MpdAckError(MpdError):
    """Raised when MPD returns an explicit ACK error."""

    def __init__(self, ack_code: int, cmd_index: int, ack_command: str, ack_message: str):
        super().__init__("mpd_ack", ack_message, outcome="failed")
        self.ack_code = ack_code
        self.cmd_index = cmd_index
        self.ack_command = ack_command
        self.ack_message = ack_message


class MpdUnknownOutcomeError(MpdError):
    """Raised when disconnect, timeout, or cancellation occurs after request write."""

    def __init__(self, code: str, message: str, completed_count: int = 0, results: Optional[List[Any]] = None):
        super().__init__(code, message, outcome="unknown")
        self.completed_count = completed_count
        self.results = results if results is not None else []


class Endpoint:
    """Validated local MPD endpoint. Password is never serialized."""

    __slots__ = ("kind", "host", "port", "password")

    def __init__(self, kind: str, host: str, port: int = 0, password: Optional[str] = None) -> None:
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "host", host)
        object.__setattr__(self, "port", port)
        object.__setattr__(self, "password", password)

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError(f"Endpoint is immutable (cannot assign {name!r})")

    def __delattr__(self, name: str) -> None:
        raise AttributeError(f"Endpoint is immutable (cannot delete {name!r})")

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Endpoint):
            return NotImplemented
        return (self.kind, self.host, self.port, self.password) == (
            other.kind, other.host, other.port, other.password
        )

    def __hash__(self) -> int:
        return hash((self.kind, self.host, self.port, self.password))

    def __repr__(self) -> str:
        return f"Endpoint(kind={self.kind!r}, host={self.host!r}, port={self.port!r})"

    @property
    def id(self) -> str:
        if self.kind == "unix":
            return f"unix:{self.host}"
        host_fmt = f"[{self.host}]" if ":" in self.host else self.host
        return f"tcp:{host_fmt}:{self.port}"

    @property
    def label(self) -> str:
        if self.kind == "unix":
            return "Local socket"
        host_fmt = f"[{self.host}]" if ":" in self.host else self.host
        return f"{host_fmt}:{self.port}"

    def to_public_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "label": self.label,
        }


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)


def _redact_secret(text: str, secret: Optional[str]) -> str:
    if not secret:
        return text
    return text.replace(secret, "[REDACTED]")


def _sanitize_error_text(text: Any, secret: Optional[str] = None, max_len: int = 240) -> str:
    raw = _redact_secret(str(text or ""), secret)
    cleaned = "".join(ch if 0x20 <= ord(ch) < 0x7F or ord(ch) >= 0xA0 else " " for ch in raw).strip()
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1] + "…"
    return cleaned


def validate_port(raw_port: Any) -> int:
    if raw_port is None or raw_port == "":
        return DEFAULT_MPD_PORT
    if isinstance(raw_port, bool):
        raise MpdProtocolError("invalid_port", "Invalid MPD port")
    text = str(raw_port).strip()
    if not re.fullmatch(r"\d{1,5}", text):
        raise MpdProtocolError("invalid_port", "Invalid MPD port")
    port = int(text, 10)
    if port < 1 or port > 65535:
        raise MpdProtocolError("invalid_port", "MPD port out of range")
    return port


def _check_unix_socket_path(path: str, must_exist: bool = True) -> bool:
    if not path or not path.startswith("/") or _has_control_chars(path):
        raise MpdProtocolError("invalid_socket_path", "Invalid Unix socket path")
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        if must_exist:
            return False
        raise MpdError("connect_failed", "Local MPD socket not found")
    except OSError as exc:
        raise MpdError("connect_failed", f"Cannot access local MPD socket: {exc.strerror or exc}")
    if stat.S_ISLNK(st.st_mode):
        raise MpdProtocolError("symlink_socket_rejected", "Refusing symlinked MPD socket path")
    if not stat.S_ISSOCK(st.st_mode):
        raise MpdProtocolError("not_a_socket", "Configured MPD path is not a Unix socket")
    return True


def parse_mpd_host(raw_host: str, raw_port: Any = None) -> Endpoint:
    """Parse MPD_HOST / MPD_PORT strictly enforcing local-only endpoints."""
    if not isinstance(raw_host, str) or not raw_host.strip():
        raise MpdProtocolError("invalid_host", "Empty MPD host")
    if _has_control_chars(raw_host):
        raise MpdProtocolError("invalid_host", "Control characters are not allowed in MPD host")

    password: Optional[str] = None
    host_part = raw_host
    if "@" in raw_host:
        if raw_host.startswith("@"):
            raise MpdRemoteRejectedError("Abstract Unix sockets are not supported")
        password, host_part = raw_host.rsplit("@", 1)

    host_part = host_part.strip()
    if not host_part:
        raise MpdProtocolError("invalid_host", "Empty MPD host")
    if host_part.startswith("@"):
        raise MpdRemoteRejectedError("Abstract Unix sockets are not supported")

    if host_part.startswith("/"):
        return Endpoint(kind="unix", host=host_part, port=0, password=password)

    normalized = host_part
    if normalized.startswith("[") and normalized.endswith("]"):
        normalized = normalized[1:-1]

    low = normalized.lower().rstrip(".")
    if low not in LOOPBACK_HOSTNAMES:
        try:
            import ipaddress
            addr = ipaddress.ip_address(low)
        except ValueError:
            raise MpdRemoteRejectedError()
        if not addr.is_loopback:
            raise MpdRemoteRejectedError()

    port = validate_port(raw_port)
    return Endpoint(kind="tcp", host=low, port=port, password=password)


def parse_endpoint_id(endpoint_id: str, password: Optional[str] = None) -> Endpoint:
    """Parse a Corner endpoint descriptor (`unix:/path` or `tcp:host:port`)."""
    if not isinstance(endpoint_id, str) or not endpoint_id or _has_control_chars(endpoint_id):
        raise MpdProtocolError("invalid_endpoint", "Invalid endpoint identifier")
    if endpoint_id.startswith("unix:"):
        path = endpoint_id[5:]
        if not path.startswith("/"):
            raise MpdProtocolError("invalid_endpoint", "Unix endpoint must be an absolute path")
        return Endpoint(kind="unix", host=path, port=0, password=password)
    if endpoint_id.startswith("tcp:"):
        rest = endpoint_id[4:]
        if rest.startswith("["):
            end_bracket = rest.find("]:")
            if end_bracket < 0:
                raise MpdProtocolError("invalid_endpoint", "Malformed IPv6 TCP endpoint")
            host = rest[1:end_bracket]
            port_str = rest[end_bracket + 2 :]
        else:
            if ":" not in rest:
                raise MpdProtocolError("invalid_endpoint", "Missing port in TCP endpoint")
            host, port_str = rest.rsplit(":", 1)
        ep = parse_mpd_host(host, port_str)
        return Endpoint(kind=ep.kind, host=ep.host, port=ep.port, password=password)
    raise MpdProtocolError("invalid_endpoint", "Unsupported endpoint scheme")


def resolve_verified_loopback(
    host: str,
    port: int,
    resolver: Callable[..., List[Tuple[Any, ...]]] = socket.getaddrinfo,
) -> List[Tuple[int, int, int, Any, str]]:
    """Resolve TCP host and verify EVERY resolved IP is actually loopback.

    Returns list of (family, socktype, proto, sockaddr, canonical_ip_str).
    """
    try:
        infos = resolver(host, port, 0, socket.SOCK_STREAM)
    except OSError as exc:
        raise MpdError("connect_failed", f"Failed to resolve local MPD host: {exc}")
    if not infos:
        raise MpdError("connect_failed", "No local addresses resolved for MPD host")

    verified: List[Tuple[int, int, int, Any, str]] = []
    for family, socktype, proto, _canonname, sockaddr in infos:
        if family not in (socket.AF_INET, socket.AF_INET6):
            continue
        ip_str = sockaddr[0].split("%", 1)[0]
        try:
            import ipaddress
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError:
            raise MpdRemoteRejectedError("Resolved MPD address is not a valid IP")
        if not ip_obj.is_loopback:
            raise MpdRemoteRejectedError(
                "Resolved MPD host mapped to a non-loopback address; failing closed"
            )
        verified.append((family, socktype, proto, sockaddr, str(ip_obj)))

    if not verified:
        raise MpdError("connect_failed", "No loopback TCP addresses available for MPD host")
    return verified


def discover_endpoints(env: Optional[Dict[str, str]] = None) -> List[Endpoint]:
    """Return ordered candidate local MPD endpoints."""
    environ = os.environ if env is None else env
    raw_host = environ.get("MPD_HOST", "").strip()
    raw_port = environ.get("MPD_PORT", "").strip()
    if raw_host:
        return [parse_mpd_host(raw_host, raw_port or None)]

    port = validate_port(raw_port or None)
    candidates: List[Endpoint] = []

    runtime_dir = environ.get("XDG_RUNTIME_DIR", "").strip()
    if runtime_dir and runtime_dir.startswith("/") and not _has_control_chars(runtime_dir):
        user_sock = os.path.join(runtime_dir, "mpd", "socket")
        try:
            if _check_unix_socket_path(user_sock, must_exist=True):
                candidates.append(Endpoint(kind="unix", host=user_sock))
        except MpdError:
            pass

    sys_sock = "/run/mpd/socket"
    try:
        if _check_unix_socket_path(sys_sock, must_exist=True):
            candidates.append(Endpoint(kind="unix", host=sys_sock))
    except MpdError:
        pass

    candidates.append(Endpoint(kind="tcp", host="127.0.0.1", port=port))
    candidates.append(Endpoint(kind="tcp", host="::1", port=port))
    return candidates


def escape_arg(value: Any) -> str:
    """Escape a single MPD protocol string argument."""
    if not isinstance(value, str):
        raise MpdProtocolError("invalid_argument", "MPD string argument must be a string")
    if "\x00" in value or "\r" in value or "\n" in value:
        raise MpdProtocolError("invalid_argument", "MPD argument contains forbidden control characters")
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def escape_filter_literal(value: str) -> str:
    """Escape a string literal inside an MPD filter expression (inner quoting)."""
    if not isinstance(value, str):
        raise MpdProtocolError("invalid_argument", "MPD filter literal must be a string")
    if "\x00" in value or "\r" in value or "\n" in value:
        raise MpdProtocolError("invalid_argument", "MPD filter literal contains forbidden control characters")
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


def format_int(value: Any, min_val: Optional[int] = None, max_val: Optional[int] = None) -> str:
    if isinstance(value, bool):
        raise MpdProtocolError("invalid_argument", "Boolean is not a valid MPD integer")
    if isinstance(value, int):
        num = value
    elif isinstance(value, str) and re.fullmatch(r"-?\d+", value.strip()):
        num = int(value.strip(), 10)
    else:
        raise MpdProtocolError("invalid_argument", "Invalid integer argument")
    if min_val is not None and num < min_val:
        raise MpdProtocolError("invalid_argument", "Integer argument below minimum")
    if max_val is not None and num > max_val:
        raise MpdProtocolError("invalid_argument", "Integer argument above maximum")
    return str(num)


def format_command(cmd: str, args: Sequence[Any] = ()) -> str:
    """Format a validated MPD protocol command line (excluding trailing LF)."""
    if not isinstance(cmd, str) or not COMMAND_NAME_RE.fullmatch(cmd):
        raise MpdProtocolError("invalid_command", "Invalid MPD command name")
    parts = [cmd]
    for arg in args:
        if isinstance(arg, bool):
            parts.append("1" if arg else "0")
        elif isinstance(arg, int):
            parts.append(str(arg))
        elif isinstance(arg, str):
            parts.append(escape_arg(arg))
        else:
            raise MpdProtocolError("invalid_argument", "Unsupported MPD argument type")
    return " ".join(parts)


def validate_generation_binding(
    expected_endpoint_id: Optional[str],
    expected_generation: Optional[int],
    active_endpoint_id: str,
    active_generation: Optional[int],
) -> Tuple[bool, str]:
    """Verify an operation still targets the active resolved endpoint and generation.

    M2 (`music/Backend.qml`) calls this contract to discard stale queued
    mutations after disconnect, endpoint change, or daemon restart.
    """
    if expected_endpoint_id and expected_endpoint_id != active_endpoint_id:
        return False, "endpoint_changed"
    if expected_generation is not None and active_generation is not None:
        if expected_generation != active_generation:
            return False, "generation_mismatch"
    return True, ""


class SignalCancelWakeup:
    """Async-signal-safe SIGTERM/SIGINT cancellation with a wakeup pipe for select()."""

    def __init__(self) -> None:
        self.signum: int = 0
        self.state: Dict[str, int] = {"signum": 0}
        self._rfd: int = -1
        self._wfd: int = -1
        self._prev_term: Any = None
        self._prev_int: Any = None
        self._prev_wakeup_fd: int = -1
        self._installed: bool = False

    @property
    def cancelled(self) -> bool:
        return self.signum != 0

    @property
    def read_fd(self) -> int:
        return self._rfd

    def install(self) -> None:
        if self._installed:
            return
        rfd, wfd = os.pipe()
        os.set_blocking(rfd, False)
        os.set_blocking(wfd, False)
        self._rfd = rfd
        self._wfd = wfd

        def _handler(signum: int, _frame: Any) -> None:
            self.signum = signum
            self.state["signum"] = signum

        self._prev_term = signal.signal(signal.SIGTERM, _handler)
        self._prev_int = signal.signal(signal.SIGINT, _handler)
        self._prev_wakeup_fd = signal.set_wakeup_fd(wfd, warn_on_full_buffer=False)
        self._installed = True

    def close(self) -> None:
        if not self._installed:
            return
        self._installed = False
        try:
            signal.set_wakeup_fd(self._prev_wakeup_fd)
        except (ValueError, OSError):
            pass
        try:
            signal.signal(signal.SIGTERM, self._prev_term)
            signal.signal(signal.SIGINT, self._prev_int)
        except (ValueError, OSError):
            pass
        for fd in (self._rfd, self._wfd):
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
        self._rfd = -1
        self._wfd = -1


def parse_kv_pairs(lines: Sequence[str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for line in lines:
        if ": " in line:
            k, v = line.split(": ", 1)
            out[k] = v
    return out


def parse_list_values(lines: Sequence[str], key: str) -> List[str]:
    prefix = f"{key}: "
    return [line[len(prefix) :] for line in lines if line.startswith(prefix)]


def parse_records(lines: Sequence[str], delimiter_keys: Sequence[str]) -> List[Dict[str, str]]:
    """Split repeated MPD key-value records on any starting delimiter key."""
    delims = set(delimiter_keys)
    records: List[Dict[str, str]] = []
    current: Optional[Dict[str, str]] = None
    for line in lines:
        if ": " not in line:
            continue
        k, v = line.split(": ", 1)
        if k in delims:
            if current is not None:
                records.append(current)
            current = {k: v}
        elif current is not None:
            if k not in current:
                current[k] = v
    if current is not None:
        records.append(current)
    return records


def _safe_nonneg_float(raw: Optional[str], default: float = 0.0) -> float:
    if raw is None:
        return default
    try:
        val = float(raw)
    except ValueError:
        return default
    if not math.isfinite(val) or val < 0.0:
        return default
    return val


def normalize_status(
    kv: Dict[str, str],
    capabilities: Optional[Dict[str, bool]] = None,
    secret: Optional[str] = None,
) -> Dict[str, Any]:
    def _int(name: str, default: int = -1) -> int:
        raw = kv.get(name)
        if raw is None:
            return default
        try:
            return int(raw, 10)
        except ValueError:
            return default

    vol = _int("volume", -1)
    can_setvol = True if capabilities is None else bool(capabilities.get("setvol", False))
    state = kv.get("state", "stop")
    if state not in ("play", "pause", "stop"):
        state = "stop"

    elapsed = _safe_nonneg_float(kv.get("elapsed"), 0.0)
    duration = _safe_nonneg_float(kv.get("duration"), 0.0)
    if duration == 0.0 and "time" in kv and ":" in kv["time"]:
        t_el, t_dur = kv["time"].split(":", 1)
        if elapsed == 0.0:
            elapsed = _safe_nonneg_float(t_el, 0.0)
        duration = _safe_nonneg_float(t_dur, 0.0)

    return {
        "state": state,
        "volume": vol if 0 <= vol <= 100 else -1,
        "volumeSupported": (0 <= vol <= 100) and can_setvol,
        "repeat": kv.get("repeat") == "1",
        "random": kv.get("random") == "1",
        "single": kv.get("single", "0"),
        "consume": kv.get("consume", "0"),
        "playlistVersion": _int("playlist", -1),
        "playlistLength": max(0, _int("playlistlength", 0)),
        "songPos": _int("song", -1),
        "songId": _int("songid", -1),
        "elapsed": elapsed,
        "duration": duration,
        "updatingDb": max(0, _int("updating_db", 0)),
        "error": _sanitize_error_text(kv.get("error", ""), secret=secret),
    }


_URI_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")


def fallback_title_from_uri(uri: str) -> str:
    """Derive a safe display title from a track/stream URI without credentials, query, or fragment."""
    s = str(uri or "").strip()
    if not s:
        return ""
    for sep in ("#", "?"):
        idx = s.find(sep)
        if idx >= 0:
            s = s[:idx]
    s = s.strip()
    if not s:
        return ""
    m = _URI_SCHEME_RE.match(s)
    if m:
        rest = s[m.end():]
        slash = rest.find("/")
        if slash >= 0:
            authority = rest[:slash]
            path_part = rest[slash:].rstrip("/")
        else:
            authority = rest
            path_part = ""
        at = authority.rfind("@")
        host_part = authority[at + 1:] if at >= 0 else authority
        if host_part.startswith("["):
            rb = host_part.find("]")
            if rb >= 0:
                host_part = host_part[:rb + 1]
        elif ":" in host_part:
            host_part = host_part.split(":", 1)[0]
        if path_part:
            base = path_part.rsplit("/", 1)[-1]
            if "." in base and not base.startswith("."):
                base = base.rsplit(".", 1)[0]
            return base.strip()
        return host_part.strip()
    s = s.rstrip("/")
    if not s:
        return ""
    if "/" in s:
        base = s.rsplit("/", 1)[-1]
    else:
        at = s.rfind("@")
        base = s[at + 1:] if at >= 0 else s
    if "." in base and not base.startswith("."):
        base = base.rsplit(".", 1)[0]
    return base.strip()


def normalize_song(kv: Dict[str, str]) -> Optional[Dict[str, Any]]:
    uri = kv.get("file", "")
    if not uri:
        return None
    title = kv.get("Title", "").strip()
    if not title:
        title = fallback_title_from_uri(uri)

    def _int(name: str, default: int = -1) -> int:
        raw = kv.get(name)
        if raw is None:
            return default
        try:
            return int(raw, 10)
        except ValueError:
            return default

    duration = _safe_nonneg_float(kv.get("duration"), _safe_nonneg_float(kv.get("Time"), 0.0))
    return {
        "id": _int("Id", -1),
        "pos": _int("Pos", -1),
        "prio": max(0, _int("Prio", 0)),
        "uri": uri,
        "title": title,
        "artist": kv.get("Artist", ""),
        "albumArtist": kv.get("AlbumArtist", ""),
        "album": kv.get("Album", ""),
        "track": kv.get("Track", ""),
        "disc": kv.get("Disc", ""),
        "duration": duration,
    }


def normalize_outputs(lines: Sequence[str]) -> List[Dict[str, Any]]:
    records = parse_records(lines, ("outputid",))
    out: List[Dict[str, Any]] = []
    for rec in records:
        try:
            oid = int(rec.get("outputid", ""), 10)
        except ValueError:
            continue
        out.append({
            "id": oid,
            "name": rec.get("outputname", f"Output {oid}"),
            "plugin": rec.get("plugin", ""),
            "enabled": rec.get("outputenabled") == "1",
        })
    return out


class MpdConnection:
    """Bounded, non-blocking local MPD protocol client connection."""

    def __init__(
        self,
        endpoint: Endpoint,
        connect_timeout: float = DEFAULT_CONNECT_TIMEOUT,
        command_timeout: float = DEFAULT_COMMAND_TIMEOUT,
        max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
        cancel: Optional[SignalCancelWakeup] = None,
        resolver: Callable[..., List[Tuple[Any, ...]]] = socket.getaddrinfo,
    ) -> None:
        self.endpoint = endpoint
        self.resolved_endpoint: Endpoint = endpoint
        self.connect_timeout = max(0.1, float(connect_timeout))
        self.command_timeout = max(0.1, float(command_timeout))
        self.max_response_bytes = max(1024, min(HARD_MAX_RESPONSE_BYTES, int(max_response_bytes)))
        self.cancel = cancel
        self._resolver = resolver
        self._sock: Optional[socket.socket] = None
        self._buf = bytearray()
        self.protocol_version: Tuple[int, int, int] = (0, 0, 0)
        self.protocol_version_str: str = ""
        self.capabilities: Dict[str, bool] = {}
        self.tagtypes: List[str] = []

    def _secret(self) -> Optional[str]:
        return self.endpoint.password

    def _check_cancel(self, after_write: bool = False, completed_count: int = 0, results: Optional[List[Any]] = None) -> None:
        if self.cancel and self.cancel.cancelled:
            if after_write:
                raise MpdUnknownOutcomeError("cancelled", "Operation cancelled after send", completed_count, results)
            raise MpdError("cancelled", "Operation cancelled", outcome="failed")

    def _select_fds(
        self,
        want_read: bool,
        want_write: bool,
        deadline: Optional[float],
        after_write: bool = False,
        completed_count: int = 0,
        results: Optional[List[Any]] = None,
    ) -> Tuple[bool, bool]:
        assert self._sock is not None
        rlist: List[Any] = [self._sock] if want_read else []
        wlist: List[Any] = [self._sock] if want_write else []
        if self.cancel and self.cancel.read_fd >= 0:
            rlist.append(self.cancel.read_fd)

        while True:
            self._check_cancel(after_write=after_write, completed_count=completed_count, results=results)
            timeout: Optional[float] = None
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    if after_write:
                        raise MpdUnknownOutcomeError("timeout", "Timed out waiting for MPD response", completed_count, results)
                    raise MpdError("timeout", "MPD operation timed out", outcome="failed")
                timeout = remaining
            try:
                ready_r, ready_w, _ = select.select(rlist, wlist, [], timeout)
            except InterruptedError:
                continue
            if self.cancel and self.cancel.read_fd >= 0 and self.cancel.read_fd in ready_r:
                try:
                    os.read(self.cancel.read_fd, 64)
                except OSError:
                    pass
                self._check_cancel(after_write=after_write, completed_count=completed_count, results=results)
            sock_r = self._sock in ready_r
            sock_w = self._sock in ready_w
            if sock_r or sock_w:
                return sock_r, sock_w
            if deadline is not None and time.monotonic() >= deadline:
                if after_write:
                    raise MpdUnknownOutcomeError("timeout", "Timed out waiting for MPD response", completed_count, results)
                raise MpdError("timeout", "MPD operation timed out", outcome="failed")

    def _connect_socket(self, sock: socket.socket, address: Any, deadline: float) -> None:
        sock.setblocking(False)
        try:
            err = sock.connect_ex(address)
        except OSError as exc:
            raise MpdError("connect_failed", f"Connect failed: {exc}")
        if err not in (0, errno.EINPROGRESS, errno.EWOULDBLOCK):
            raise MpdError("connect_failed", f"Connect failed: {os.strerror(err)}")
        if err != 0:
            self._sock = sock
            try:
                self._select_fds(want_read=False, want_write=True, deadline=deadline, after_write=False)
                so_err = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                if so_err != 0:
                    raise MpdError("connect_failed", f"Connect failed: {os.strerror(so_err)}")
            except BaseException:
                self._sock = None
                raise

    def connect(self) -> None:
        self._check_cancel()
        deadline = time.monotonic() + self.connect_timeout

        if self.endpoint.kind == "unix":
            _check_unix_socket_path(self.endpoint.host, must_exist=False)
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                self._connect_socket(sock, self.endpoint.host, deadline)
                self._sock = sock
                self.resolved_endpoint = self.endpoint
            except BaseException:
                sock.close()
                self._sock = None
                raise
        elif self.endpoint.kind == "tcp":
            targets = resolve_verified_loopback(self.endpoint.host, self.endpoint.port, resolver=self._resolver)
            last_err: Optional[Exception] = None
            for family, socktype, proto, sockaddr, canonical_ip in targets:
                self._check_cancel()
                candidate = socket.socket(family, socktype, proto)
                try:
                    self._connect_socket(candidate, sockaddr, deadline)
                    self._sock = candidate
                    # Bind resolved_endpoint to the literal loopback IP so subsequent
                    # RPCs never silently switch between IPv4 and IPv6.
                    self.resolved_endpoint = Endpoint(
                        kind="tcp",
                        host=canonical_ip,
                        port=self.endpoint.port,
                        password=self.endpoint.password,
                    )
                    last_err = None
                    break
                except Exception as exc:
                    candidate.close()
                    self._sock = None
                    last_err = exc
            if self._sock is None:
                if isinstance(last_err, MpdError):
                    raise last_err
                raise MpdError("connect_failed", f"Could not connect to local MPD: {last_err}")
        else:
            raise MpdProtocolError("invalid_endpoint", "Unsupported endpoint kind")

        # Wrap the entire handshake (greeting + auth) so any failure closes the socket reliably.
        try:
            greeting, _nbytes = self._read_line(
                deadline=deadline,
                max_line_bytes=MAX_GREETING_BYTES,
                after_write=False,
            )
            match = GREETING_RE.fullmatch(greeting)
            if not match:
                raise MpdProtocolError("invalid_greeting", "Unexpected MPD server greeting")
            self.protocol_version = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
            self.protocol_version_str = ".".join(str(x) for x in self.protocol_version)

            if self.endpoint.password is not None:
                self.execute("password", (self.endpoint.password,))
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        self._buf.clear()

    def __enter__(self) -> "MpdConnection":
        if self._sock is None:
            self.connect()
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        self.close()

    def _write_all(self, payload: bytes, deadline: float) -> bool:
        """Write payload; returns True once at least 1 byte has been written to the socket."""
        assert self._sock is not None
        view = memoryview(payload)
        sent = 0
        while sent < len(view):
            self._select_fds(want_read=False, want_write=True, deadline=deadline, after_write=(sent > 0))
            try:
                n = self._sock.send(view[sent:])
            except BlockingIOError:
                continue
            except OSError as exc:
                if sent > 0:
                    raise MpdUnknownOutcomeError("disconnect", f"Connection lost while sending command: {exc}")
                raise MpdError("disconnect", f"Failed to send command: {exc}", outcome="failed")
            if n <= 0:
                if sent > 0:
                    raise MpdUnknownOutcomeError("disconnect", "Connection closed while sending command")
                raise MpdError("disconnect", "Connection closed before sending command", outcome="failed")
            sent += n
        return sent > 0

    def _read_line(
        self,
        deadline: Optional[float],
        max_line_bytes: int = MAX_LINE_BYTES,
        after_write: bool = True,
        completed_count: int = 0,
        results: Optional[List[Any]] = None,
        byte_budget_remaining: Optional[int] = None,
        arm_deadline_on_first_byte: Optional[float] = None,
    ) -> Tuple[str, int]:
        """Read one LF-terminated line and return (decoded_text, raw_wire_byte_count).

        `raw_wire_byte_count` includes the terminating LF (and CR if present) so
        total byte budgets account accurately for line terminators.
        When `deadline is None` and `arm_deadline_on_first_byte` is set (used by
        `idle_wait`), waits indefinitely until the first response byte arrives,
        then enforces `time.monotonic() + arm_deadline_on_first_byte` until the
        line completes.
        """
        assert self._sock is not None
        effective_cap = max_line_bytes
        if byte_budget_remaining is not None:
            effective_cap = min(effective_cap, byte_budget_remaining)

        active_deadline = deadline
        if active_deadline is None and arm_deadline_on_first_byte is not None and len(self._buf) > 0:
            active_deadline = time.monotonic() + arm_deadline_on_first_byte

        while True:
            nl = self._buf.find(b"\n")
            if nl >= 0:
                wire_len = nl + 1
                if wire_len > effective_cap:
                    raise MpdProtocolError(
                        "response_too_large",
                        "MPD response line exceeded safety limit",
                        outcome="unknown" if after_write else "failed",
                    )
                raw_line = bytes(self._buf[:nl])
                del self._buf[:wire_len]
                if raw_line.endswith(b"\r"):
                    raw_line = raw_line[:-1]
                return raw_line.decode("utf-8", errors="replace"), wire_len

            if len(self._buf) >= effective_cap:
                raise MpdProtocolError(
                    "response_too_large",
                    "MPD response exceeded pre-buffering byte limit",
                    outcome="unknown" if after_write else "failed",
                )

            self._select_fds(
                want_read=True,
                want_write=False,
                deadline=active_deadline,
                after_write=after_write,
                completed_count=completed_count,
                results=results,
            )
            try:
                chunk = self._sock.recv(READ_CHUNK_BYTES)
            except BlockingIOError:
                continue
            except OSError as exc:
                if after_write:
                    raise MpdUnknownOutcomeError("disconnect", f"MPD connection error: {exc}", completed_count, results)
                raise MpdError("disconnect", f"MPD connection error: {exc}", outcome="failed")
            if not chunk:
                if after_write:
                    raise MpdUnknownOutcomeError("disconnect", "MPD closed connection unexpectedly", completed_count, results)
                raise MpdError("disconnect", "MPD closed connection", outcome="failed")
            if active_deadline is None and arm_deadline_on_first_byte is not None:
                active_deadline = time.monotonic() + arm_deadline_on_first_byte
            self._buf.extend(chunk)

    def execute(
        self,
        cmd: str,
        args: Sequence[Any] = (),
        timeout: Optional[float] = None,
        max_bytes: Optional[int] = None,
    ) -> List[str]:
        """Execute a single MPD command and return response lines before OK."""
        if self._sock is None:
            raise MpdError("not_connected", "MPD socket is not connected")
        line = format_command(cmd, args) + "\n"
        deadline = time.monotonic() + (self.command_timeout if timeout is None else timeout)
        limit = self.max_response_bytes if max_bytes is None else min(HARD_MAX_RESPONSE_BYTES, int(max_bytes))

        self._write_all(line.encode("utf-8"), deadline)

        lines: List[str] = []
        total_bytes = 0
        try:
            while True:
                remaining_budget = limit - total_bytes
                if remaining_budget <= 0:
                    raise MpdProtocolError("response_too_large", "MPD response exceeded byte cap", outcome="unknown")
                resp, wire_len = self._read_line(
                    deadline=deadline,
                    max_line_bytes=min(MAX_LINE_BYTES, remaining_budget),
                    after_write=True,
                    byte_budget_remaining=remaining_budget,
                )
                total_bytes += wire_len
                if resp == "OK":
                    return lines
                if resp.startswith("ACK "):
                    m = ACK_RE.fullmatch(resp)
                    if m:
                        raise MpdAckError(
                            int(m.group(1)),
                            int(m.group(2)),
                            _sanitize_error_text(m.group(3), secret=self._secret()),
                            _sanitize_error_text(m.group(4), secret=self._secret()),
                        )
                    raise MpdProtocolError("malformed_ack", "Malformed MPD ACK response", outcome="unknown")
                lines.append(_redact_secret(resp, self._secret()))
        except MpdAckError:
            # Ordinary framed ACK keeps the protocol stream synchronized and reusable.
            raise
        except BaseException:
            # Close connection on overflow, malformed framing, timeout, cancel, or disconnect
            # so subsequent commands can never consume residual bytes.
            self.close()
            raise

    def execute_bounded_stream(
        self,
        cmd: str,
        args: Sequence[Any] = (),
        timeout: Optional[float] = None,
        max_bytes: Optional[int] = None,
        max_items: int = MAX_NON_WINDOWED_ITEMS,
        item_start_prefixes: Sequence[str] = (),
    ) -> Tuple[List[str], bool, str]:
        """Execute a non-windowed read command (`list`, `lsinfo`) with hard byte & item caps.

        Never allocates unbounded memory. If the response exceeds `max_bytes` or
        `max_items`, closes the connection immediately and returns the bounded
        complete-record prefix together with `(truncated=True, reason)`.
        """
        if self._sock is None:
            raise MpdError("not_connected", "MPD socket is not connected")
        line = format_command(cmd, args) + "\n"
        deadline = time.monotonic() + (self.command_timeout if timeout is None else timeout)
        limit_bytes = self.max_response_bytes if max_bytes is None else min(HARD_MAX_RESPONSE_BYTES, int(max_bytes))
        limit_items = max(1, min(MAX_NON_WINDOWED_ITEMS, int(max_items)))
        prefixes = tuple(item_start_prefixes)

        self._write_all(line.encode("utf-8"), deadline)

        lines: List[str] = []
        last_complete_len = 0
        item_count = 0
        total_bytes = 0
        try:
            while True:
                remaining_budget = limit_bytes - total_bytes
                if remaining_budget <= 0:
                    self.close()
                    return lines[:last_complete_len] if prefixes else lines, True, "byte_limit"
                try:
                    resp, wire_len = self._read_line(
                        deadline=deadline,
                        max_line_bytes=min(MAX_LINE_BYTES, remaining_budget),
                        after_write=True,
                        byte_budget_remaining=remaining_budget,
                    )
                except (MpdProtocolError, MpdUnknownOutcomeError) as exc:
                    if exc.code in ("response_too_large", "line_too_large"):
                        self.close()
                        return lines[:last_complete_len] if prefixes else lines, True, "byte_limit"
                    raise
                total_bytes += wire_len
                if resp == "OK":
                    return lines, False, ""
                if resp.startswith("ACK "):
                    m = ACK_RE.fullmatch(resp)
                    if m:
                        raise MpdAckError(
                            int(m.group(1)),
                            int(m.group(2)),
                            _sanitize_error_text(m.group(3), secret=self._secret()),
                            _sanitize_error_text(m.group(4), secret=self._secret()),
                        )
                    raise MpdProtocolError("malformed_ack", "Malformed MPD ACK response", outcome="unknown")

                clean = _redact_secret(resp, self._secret())
                if prefixes and clean.startswith(prefixes):
                    if item_count >= limit_items:
                        self.close()
                        return lines, True, "item_limit"
                    last_complete_len = len(lines)
                    item_count += 1
                elif not prefixes:
                    if len(lines) >= limit_items:
                        self.close()
                        return lines, True, "item_limit"
                lines.append(clean)
        except MpdAckError:
            raise
        except BaseException:
            self.close()
            raise

    def execute_batch(
        self,
        commands: Sequence[Tuple[str, Sequence[Any]]],
        timeout: Optional[float] = None,
        max_bytes: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Execute a non-transactional `command_list_ok_begin` batch with strict integrity checks.

        Requires exactly `len(commands)` `list_OK` markers before accepting `OK`.
        Premature `OK`, excess `list_OK`, malformed `ACK`, inconsistent `ACK`
        index, disconnects, timeouts, and cancellation after write are all
        classified as `outcome: "unknown"` with `retrySafe: False`.
        """
        if self._sock is None:
            return {
                "ok": False,
                "outcome": "failed",
                "completedCount": 0,
                "failedIndex": 0,
                "results": [],
                "error": "MPD socket is not connected",
                "retrySafe": False,
            }
        if not commands:
            return {
                "ok": True,
                "outcome": "ok",
                "completedCount": 0,
                "failedIndex": None,
                "results": [],
                "retrySafe": True,
            }
        expected_count = len(commands)
        if expected_count > MAX_BATCH_COMMANDS:
            raise MpdProtocolError(
                "batch_limit_exceeded",
                f"Batch exceeds maximum of {MAX_BATCH_COMMANDS} commands; refusing silent truncation",
            )

        wire_lines = ["command_list_ok_begin"]
        for cmd, args in commands:
            wire_lines.append(format_command(cmd, args))
        wire_lines.append("command_list_end")
        payload = ("\n".join(wire_lines) + "\n").encode("utf-8")

        deadline = time.monotonic() + (self.command_timeout if timeout is None else timeout)
        limit = self.max_response_bytes if max_bytes is None else min(HARD_MAX_RESPONSE_BYTES, int(max_bytes))

        try:
            self._write_all(payload, deadline)
        except MpdUnknownOutcomeError as exc:
            self.close()
            return {
                "ok": False,
                "outcome": "unknown",
                "completedCount": 0,
                "failedIndex": None,
                "results": [],
                "error": _sanitize_error_text(exc.message, secret=self._secret()),
                "retrySafe": False,
            }
        except MpdError as exc:
            self.close()
            return {
                "ok": False,
                "outcome": "failed",
                "completedCount": 0,
                "failedIndex": 0,
                "results": [],
                "error": _sanitize_error_text(exc.message, secret=self._secret()),
                "retrySafe": False,
            }

        results: List[List[str]] = []
        current: List[str] = []
        total_bytes = 0

        try:
            while True:
                remaining_budget = limit - total_bytes
                if remaining_budget <= 0:
                    raise MpdUnknownOutcomeError(
                        "response_too_large",
                        "MPD batch response exceeded byte cap",
                        completed_count=len(results),
                        results=results,
                    )
                resp, wire_len = self._read_line(
                    deadline=deadline,
                    max_line_bytes=min(MAX_LINE_BYTES, remaining_budget),
                    after_write=True,
                    completed_count=len(results),
                    results=results,
                    byte_budget_remaining=remaining_budget,
                )
                total_bytes += wire_len
                if resp == "list_OK":
                    if len(results) >= expected_count:
                        self.close()
                        return {
                            "ok": False,
                            "outcome": "unknown",
                            "code": "excess_list_ok",
                            "completedCount": len(results),
                            "failedIndex": None,
                            "results": results,
                            "error": "Excess list_OK acknowledgment in batch response",
                            "retrySafe": False,
                        }
                    results.append(current)
                    current = []
                    continue
                if resp == "OK":
                    if len(results) != expected_count or current:
                        self.close()
                        return {
                            "ok": False,
                            "outcome": "unknown",
                            "code": "premature_ok",
                            "completedCount": len(results),
                            "failedIndex": None,
                            "results": results,
                            "error": "Premature or inconsistent OK in batch response",
                            "retrySafe": False,
                        }
                    return {
                        "ok": True,
                        "outcome": "ok",
                        "completedCount": len(results),
                        "failedIndex": None,
                        "results": results,
                        "retrySafe": True,
                    }
                if resp.startswith("ACK "):
                    m = ACK_RE.fullmatch(resp)
                    if not m:
                        self.close()
                        return {
                            "ok": False,
                            "outcome": "unknown",
                            "code": "malformed_ack",
                            "completedCount": len(results),
                            "failedIndex": None,
                            "results": results,
                            "error": "Malformed MPD ACK in batch response",
                            "retrySafe": False,
                        }
                    ack_code = int(m.group(1))
                    failed_idx = int(m.group(2))
                    ack_cmd = _sanitize_error_text(m.group(3), secret=self._secret())
                    ack_msg = _sanitize_error_text(m.group(4), secret=self._secret())
                    completed = len(results)
                    if failed_idx != completed or failed_idx < 0 or failed_idx >= expected_count:
                        self.close()
                        return {
                            "ok": False,
                            "outcome": "unknown",
                            "code": "inconsistent_ack_index",
                            "completedCount": completed,
                            "failedIndex": failed_idx,
                            "ackCode": ack_code,
                            "ackCommand": ack_cmd,
                            "results": results,
                            "error": "Inconsistent ACK command index in batch response",
                            "retrySafe": False,
                        }
                    outcome = "partial" if completed > 0 else "failed"
                    return {
                        "ok": False,
                        "outcome": outcome,
                        "completedCount": completed,
                        "failedIndex": failed_idx,
                        "ackCode": ack_code,
                        "ackCommand": ack_cmd,
                        "results": results,
                        "error": ack_msg,
                        "retrySafe": False,
                    }
                current.append(_redact_secret(resp, self._secret()))
        except MpdUnknownOutcomeError as exc:
            self.close()
            return {
                "ok": False,
                "outcome": "unknown",
                "code": exc.code,
                "completedCount": len(results),
                "failedIndex": None,
                "results": results,
                "error": _sanitize_error_text(exc.message, secret=self._secret()),
                "retrySafe": False,
            }
        except MpdError as exc:
            self.close()
            return {
                "ok": False,
                "outcome": "unknown",
                "code": exc.code,
                "completedCount": len(results),
                "failedIndex": None,
                "results": results,
                "error": _sanitize_error_text(exc.message, secret=self._secret()),
                "retrySafe": False,
            }

    def _read_exact(self, num_bytes: int, deadline: float) -> bytes:
        """Read exactly `num_bytes` raw bytes without UTF-8 decoding or line splitting."""
        assert self._sock is not None
        if num_bytes < 0:
            raise MpdProtocolError("malformed_binary_framing", "Negative binary read size", outcome="failed")
        if num_bytes == 0:
            return b""
        out = bytearray()
        if self._buf:
            take = min(num_bytes, len(self._buf))
            out.extend(self._buf[:take])
            del self._buf[:take]
        while len(out) < num_bytes:
            self._select_fds(want_read=True, want_write=False, deadline=deadline, after_write=True)
            need = num_bytes - len(out)
            try:
                chunk = self._sock.recv(min(READ_CHUNK_BYTES, max(need, 4096)))
            except BlockingIOError:
                continue
            except OSError as exc:
                raise MpdError("disconnect", f"MPD connection error during binary read: {exc}", outcome="failed")
            if not chunk:
                raise MpdProtocolError("incomplete_transfer", "MPD closed connection during binary transfer", outcome="failed")
            if len(chunk) <= need:
                out.extend(chunk)
            else:
                out.extend(chunk[:need])
                self._buf.extend(chunk[need:])
        return bytes(out)

    def execute_binary_chunk(
        self,
        cmd: str,
        uri: str,
        offset: int,
        deadline: float,
        max_chunk_bytes: Optional[int] = None,
        max_total_bytes: int = MAX_ARTWORK_BYTES,
    ) -> Dict[str, Any]:
        """Execute one chunk of `readpicture` or `albumart` with strict binary framing."""
        if self._sock is None:
            raise MpdError("not_connected", "MPD socket is not connected")
        if cmd not in ("readpicture", "albumart"):
            raise MpdProtocolError("invalid_command", f"Unsupported binary command: {cmd}")
        if offset < 0 or offset > max_total_bytes:
            raise MpdProtocolError("invalid_argument", "Invalid artwork offset")

        line = format_command(cmd, (uri, offset)) + "\n"
        self._write_all(line.encode("utf-8"), deadline)

        declared_size: Optional[int] = None
        mime_type: Optional[str] = None
        cover_file: Optional[str] = None
        header_lines = 0
        header_bytes = 0

        try:
            while True:
                if header_lines >= MAX_ARTWORK_HEADER_LINES:
                    raise MpdProtocolError("malformed_binary_framing", "Too many headers in MPD binary response")
                remaining_header_budget = MAX_ARTWORK_HEADER_BYTES - header_bytes
                if remaining_header_budget <= 0:
                    raise MpdProtocolError("malformed_binary_framing", "MPD binary response headers exceeded safety limit")
                resp, wire_len = self._read_line(
                    deadline=deadline,
                    max_line_bytes=min(MAX_LINE_BYTES, remaining_header_budget),
                    after_write=True,
                    byte_budget_remaining=remaining_header_budget,
                )
                header_bytes += wire_len
                if resp == "OK":
                    return {
                        "status": "ok_no_binary",
                        "size": declared_size,
                        "type": mime_type,
                        "data": b"",
                    }
                if resp.startswith("ACK "):
                    m = ACK_RE.fullmatch(resp)
                    if m:
                        raise MpdAckError(
                            int(m.group(1)),
                            int(m.group(2)),
                            _sanitize_error_text(m.group(3), secret=self._secret()),
                            _sanitize_error_text(m.group(4), secret=self._secret()),
                        )
                    raise MpdProtocolError("malformed_ack", "Malformed MPD ACK in binary response")
                if ": " not in resp:
                    raise MpdProtocolError("malformed_binary_framing", "Malformed header line in MPD binary response")
                header_lines += 1
                key, val = resp.split(": ", 1)
                if key == "size":
                    if declared_size is not None:
                        raise MpdProtocolError("malformed_binary_framing", "Duplicate size header in MPD binary response")
                    if not NON_NEG_INT_RE.fullmatch(val):
                        raise MpdProtocolError("malformed_binary_framing", "Invalid size header in MPD binary response")
                    declared_size = int(val, 10)
                    if declared_size > max_total_bytes:
                        raise MpdProtocolError("size_limit", "MPD artwork exceeds 2 MiB size limit")
                elif key == "type":
                    if mime_type is not None:
                        raise MpdProtocolError("malformed_binary_framing", "Duplicate type header in MPD binary response")
                    mime_type = val
                elif key == "file":
                    # MPD 0.25+ may emit `file: <relative-cover-path>` before `size:` on `albumart`.
                    if cover_file is not None:
                        raise MpdProtocolError("malformed_binary_framing", "Duplicate file header in MPD binary response")
                    cover_file = val
                elif key == "binary":
                    if declared_size is None:
                        raise MpdProtocolError("malformed_binary_framing", "Missing size header before binary payload")
                    if not NON_NEG_INT_RE.fullmatch(val):
                        raise MpdProtocolError("malformed_binary_framing", "Invalid binary length in MPD binary response")
                    chunk_len = int(val, 10)
                    if chunk_len > max_total_bytes:
                        raise MpdProtocolError("size_limit", "MPD binary chunk exceeds 2 MiB size limit")
                    if max_chunk_bytes is not None and chunk_len > max_chunk_bytes:
                        raise MpdProtocolError("chunk_too_large", "MPD binary chunk exceeded negotiated binarylimit")
                    if offset + chunk_len > max_total_bytes:
                        raise MpdProtocolError("size_limit", "MPD artwork aggregate transfer exceeds 2 MiB size limit")
                    if offset + chunk_len > declared_size:
                        raise MpdProtocolError("inconsistent_size", "MPD binary chunk exceeds declared artwork size")
                    raw_chunk = self._read_exact(chunk_len, deadline)
                    sep = self._read_exact(1, deadline)
                    if sep != b"\n":
                        raise MpdProtocolError("malformed_binary_framing", "Missing newline delimiter after binary payload")
                    end_line, _end_len = self._read_line(
                        deadline=deadline,
                        max_line_bytes=min(MAX_LINE_BYTES, 256),
                        after_write=True,
                    )
                    if end_line != "OK":
                        raise MpdProtocolError("malformed_binary_framing", "Missing OK terminator after binary payload")
                    return {
                        "status": "chunk",
                        "size": declared_size,
                        "type": mime_type,
                        "data": raw_chunk,
                    }
                else:
                    raise MpdProtocolError("malformed_binary_framing", "Unexpected header in MPD binary response")
        except MpdAckError:
            raise
        except BaseException:
            self.close()
            raise

    def probe_capabilities(self, timeout: Optional[float] = None, include_tagtypes: bool = True) -> Dict[str, Any]:
        """Probe MPD `commands` and `tagtypes` plus greeting-gated sub-arguments."""
        cmd_lines = self.execute("commands", timeout=timeout)
        available_cmds = set(parse_list_values(cmd_lines, "command"))
        caps = {name: (name in available_cmds) for name in TRACKED_COMMANDS}
        caps["saveReplace"] = caps.get("save", False) and self.protocol_version >= (0, 24, 0)
        caps["relativeAddId"] = caps.get("addid", False) and self.protocol_version >= (0, 23, 0)
        caps["playlistRange"] = caps.get("listplaylistinfo", False) and self.protocol_version >= (0, 24, 0)

        tagtypes: List[str] = []
        if include_tagtypes:
            try:
                tag_lines = self.execute("tagtypes", timeout=timeout)
                tagtypes = parse_list_values(tag_lines, "tagtype")
            except MpdAckError:
                tagtypes = []

        self.capabilities = caps
        self.tagtypes = tagtypes
        return {
            "protocolVersion": self.protocol_version_str,
            "capabilities": caps,
            "tagtypes": tagtypes,
        }

    def idle_wait(self, subsystems: Sequence[str] = DEFAULT_WATCH_SUBSYSTEMS) -> List[str]:
        """Wait indefinitely with zero polling in MPD `idle`, then enforce a bounded
        completion deadline once response bytes begin arriving."""
        if self._sock is None:
            raise MpdError("not_connected", "MPD socket is not connected")
        clean_subs = [s for s in subsystems if s in VALID_SUBSYSTEMS]
        cmd_line = ("idle " + " ".join(clean_subs) if clean_subs else "idle") + "\n"
        self._write_all(cmd_line.encode("utf-8"), deadline=time.monotonic() + self.command_timeout)

        changed: List[str] = []
        total_bytes = 0
        response_deadline: Optional[float] = None
        try:
            while True:
                remaining_budget = self.max_response_bytes - total_bytes
                if remaining_budget <= 0:
                    raise MpdProtocolError("response_too_large", "MPD idle response exceeded byte cap", outcome="unknown")
                resp, wire_len = self._read_line(
                    deadline=response_deadline,
                    max_line_bytes=min(MAX_LINE_BYTES, remaining_budget),
                    after_write=True,
                    byte_budget_remaining=remaining_budget,
                    arm_deadline_on_first_byte=self.command_timeout if response_deadline is None else None,
                )
                if response_deadline is None:
                    response_deadline = time.monotonic() + self.command_timeout
                total_bytes += wire_len
                if resp == "OK":
                    return changed
                if resp.startswith("ACK "):
                    m = ACK_RE.fullmatch(resp)
                    if m:
                        raise MpdAckError(
                            int(m.group(1)),
                            int(m.group(2)),
                            _sanitize_error_text(m.group(3), secret=self._secret()),
                            _sanitize_error_text(m.group(4), secret=self._secret()),
                        )
                    raise MpdProtocolError("malformed_ack", "Malformed MPD ACK in idle", outcome="unknown")
                if resp.startswith("changed: "):
                    sub = resp[len("changed: ") :].strip()
                    if sub in VALID_SUBSYSTEMS and sub not in changed:
                        changed.append(sub)
        except MpdAckError:
            raise
        except BaseException:
            self.close()
            raise


def _match_env_password_for_endpoint(
    ep: Endpoint,
    environ: Dict[str, str],
    resolver: Callable[..., List[Tuple[Any, ...]]] = socket.getaddrinfo,
) -> Optional[str]:
    """Attach MPD_HOST password only when MPD_HOST matches the bound endpoint
    (directly or via verified loopback resolution of the same port)."""
    raw_host = environ.get("MPD_HOST", "").strip()
    if not raw_host:
        return None
    try:
        env_ep = parse_mpd_host(raw_host, environ.get("MPD_PORT", "").strip() or None)
    except MpdError:
        return None
    if env_ep.password is None:
        return None
    if env_ep.id == ep.id:
        return env_ep.password
    if env_ep.kind == "tcp" and ep.kind == "tcp" and env_ep.port == ep.port:
        try:
            resolved = resolve_verified_loopback(env_ep.host, env_ep.port, resolver=resolver)
        except MpdError:
            return None
        resolved_ips = {item[4] for item in resolved}
        if ep.host in resolved_ips:
            return env_ep.password
    return None


def connect_discovered(
    endpoint_id: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    connect_timeout: float = DEFAULT_CONNECT_TIMEOUT,
    command_timeout: float = DEFAULT_COMMAND_TIMEOUT,
    max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
    cancel: Optional[SignalCancelWakeup] = None,
    resolver: Callable[..., List[Tuple[Any, ...]]] = socket.getaddrinfo,
) -> MpdConnection:
    """Connect to an explicit validated local endpoint or discover local MPD."""
    environ = os.environ if env is None else env
    if endpoint_id:
        ep_no_pwd = parse_endpoint_id(endpoint_id)
        pwd = _match_env_password_for_endpoint(ep_no_pwd, environ, resolver=resolver)
        ep = Endpoint(kind=ep_no_pwd.kind, host=ep_no_pwd.host, port=ep_no_pwd.port, password=pwd)
        conn = MpdConnection(
            ep,
            connect_timeout=connect_timeout,
            command_timeout=command_timeout,
            max_response_bytes=max_response_bytes,
            cancel=cancel,
            resolver=resolver,
        )
        conn.connect()
        return conn

    candidates = discover_endpoints(env=environ)
    last_error: Optional[Exception] = None
    for ep in candidates:
        if cancel and cancel.cancelled:
            raise MpdError("cancelled", "Operation cancelled")
        conn = MpdConnection(
            ep,
            connect_timeout=connect_timeout,
            command_timeout=command_timeout,
            max_response_bytes=max_response_bytes,
            cancel=cancel,
            resolver=resolver,
        )
        try:
            conn.connect()
            return conn
        except MpdRemoteRejectedError:
            raise
        except MpdError as exc:
            if exc.code == "cancelled":
                raise
            last_error = exc
            conn.close()
    if isinstance(last_error, MpdError):
        raise last_error
    raise MpdError("unavailable", "No local MPD instance found")


def _write_fd_nonblocking(
    fd: int,
    data: bytes,
    cancel: Optional[SignalCancelWakeup],
    timeout: float = DEFAULT_STDOUT_WRITE_TIMEOUT,
) -> bool:
    """Write `data` to non-blocking `fd`, waking immediately on SIGTERM or timeout."""
    deadline = time.monotonic() + max(0.1, timeout)
    view = memoryview(data)
    sent = 0
    while sent < len(view):
        if cancel and cancel.cancelled:
            return False
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        rlist = [cancel.read_fd] if (cancel and cancel.read_fd >= 0) else []
        try:
            ready_r, ready_w, _ = select.select(rlist, [fd], [], remaining)
        except InterruptedError:
            continue
        if cancel and cancel.read_fd >= 0 and cancel.read_fd in ready_r:
            try:
                os.read(cancel.read_fd, 64)
            except OSError:
                pass
            if cancel.cancelled:
                return False
        if fd in ready_w:
            try:
                n = os.write(fd, view[sent:])
            except BlockingIOError:
                continue
            except OSError:
                return False
            if n <= 0:
                return False
            sent += n
    return True


def _serialize_bounded_json(
    payload: Dict[str, Any],
    max_bytes: int,
    minimal_fallback: Dict[str, Any],
    detailed_fallback: Optional[Dict[str, Any]] = None,
) -> Tuple[bytes, bool]:
    """Serialize strictly valid JSON (`allow_nan=False`) within `max_bytes`."""
    encoded = (json.dumps(payload, separators=(",", ":"), ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    if len(encoded) <= max_bytes:
        return encoded, True
    if detailed_fallback is not None:
        fb = (json.dumps(detailed_fallback, separators=(",", ":"), ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
        if len(fb) <= max_bytes:
            return fb, False
    mf = (json.dumps(minimal_fallback, separators=(",", ":"), ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    return mf, False


def _emit_watch_line(
    payload: Dict[str, Any],
    max_bytes: int,
    cancel: Optional[SignalCancelWakeup],
    stdout_fd: int = 1,
    write_timeout: float = DEFAULT_STDOUT_WRITE_TIMEOUT,
) -> Tuple[bool, bool]:
    """Emit a bounded JSON line to stdout. Returns (within_limit, write_succeeded)."""
    detailed_fb = {
        "type": "error",
        "code": "event_too_large",
        "error": "MPD event exceeded maximum line size",
        "endpoint": payload.get("endpoint"),
        "connectionGeneration": payload.get("connectionGeneration"),
    }
    minimal_fb = {"type": "error", "code": "event_too_large"}
    encoded, within_limit = _serialize_bounded_json(payload, max_bytes, minimal_fb, detailed_fb)
    wrote = _write_fd_nonblocking(stdout_fd, encoded, cancel=cancel, timeout=write_timeout)
    return within_limit, wrote


def _fetch_snapshot_data(conn: MpdConnection, include_outputs: bool) -> Dict[str, Any]:
    status_kv = parse_kv_pairs(conn.execute("status"))
    song_kv = parse_kv_pairs(conn.execute("currentsong"))
    data: Dict[str, Any] = {
        "status": normalize_status(status_kv, conn.capabilities, secret=conn._secret()),
        "currentSong": normalize_song(song_kv),
    }
    if include_outputs and conn.capabilities.get("outputs", False):
        try:
            data["outputs"] = normalize_outputs(conn.execute("outputs"))
        except MpdAckError:
            data["outputs"] = []
    return data


def _env_secret_hint() -> Optional[str]:
    raw_host = os.environ.get("MPD_HOST", "").strip()
    if not raw_host:
        return None
    try:
        return parse_mpd_host(raw_host, os.environ.get("MPD_PORT", "").strip() or None).password
    except MpdError:
        return None


def cmd_watch(args: argparse.Namespace) -> int:
    cancel = SignalCancelWakeup()
    cancel.install()
    stdout_fd = sys.stdout.fileno()
    try:
        os.set_blocking(stdout_fd, False)
    except OSError:
        pass
    max_event_bytes = max(128, min(HARD_MAX_WATCH_EVENT_BYTES, int(args.max_event_bytes)))
    subsystems = [s for s in (args.subsystems or DEFAULT_WATCH_SUBSYSTEMS) if s in VALID_SUBSYSTEMS]
    if not subsystems:
        subsystems = list(DEFAULT_WATCH_SUBSYSTEMS)
    include_outputs = "output" in subsystems
    conn: Optional[MpdConnection] = None
    secret_hint = _env_secret_hint()

    try:
        conn = connect_discovered(
            endpoint_id=args.endpoint or None,
            connect_timeout=args.connect_timeout,
            command_timeout=args.timeout,
            max_response_bytes=args.max_bytes,
            cancel=cancel,
        )
        secret_hint = conn._secret() or secret_hint
        cap_info = conn.probe_capabilities()
        snap = _fetch_snapshot_data(conn, include_outputs=include_outputs)
        within_limit, wrote = _emit_watch_line(
            {
                "type": "snapshot",
                "endpoint": conn.resolved_endpoint.to_public_dict(),
                "connectionGeneration": args.generation,
                "protocolVersion": cap_info["protocolVersion"],
                "capabilities": cap_info["capabilities"],
                "tagtypes": cap_info["tagtypes"],
                "status": snap["status"],
                "currentSong": snap["currentSong"],
                "outputs": snap.get("outputs", []),
            },
            max_bytes=max_event_bytes,
            cancel=cancel,
            stdout_fd=stdout_fd,
        )
        if not within_limit or not wrote:
            return 0

        while not cancel.cancelled:
            changed = conn.idle_wait(subsystems)
            if cancel.cancelled:
                break
            event: Dict[str, Any] = {
                "type": "changed",
                "endpoint": conn.resolved_endpoint.to_public_dict(),
                "connectionGeneration": args.generation,
                "subsystems": changed,
            }
            if any(s in changed for s in ("player", "mixer", "options", "update", "playlist")):
                snap = _fetch_snapshot_data(conn, include_outputs=False)
                event["status"] = snap["status"]
                event["currentSong"] = snap["currentSong"]
            if "output" in changed and include_outputs and conn.capabilities.get("outputs", False):
                try:
                    event["outputs"] = normalize_outputs(conn.execute("outputs"))
                except MpdAckError:
                    event["outputs"] = []
            within_limit, wrote = _emit_watch_line(
                event,
                max_bytes=max_event_bytes,
                cancel=cancel,
                stdout_fd=stdout_fd,
            )
            if not within_limit or not wrote:
                return 0
        return 0
    except MpdError as exc:
        if cancel.cancelled or exc.code == "cancelled":
            return 0
        _emit_watch_line(
            {
                "type": "disconnected",
                "code": exc.code,
                "error": _sanitize_error_text(exc.message, secret=secret_hint),
                "endpoint": conn.resolved_endpoint.to_public_dict() if conn else None,
                "connectionGeneration": args.generation,
            },
            max_bytes=max_event_bytes,
            cancel=cancel,
            stdout_fd=stdout_fd,
        )
        return 1
    finally:
        if conn is not None:
            conn.close()
        cancel.close()




_OPS_MODULE = None


def _load_ops():
    global _OPS_MODULE
    if _OPS_MODULE is not None:
        return _OPS_MODULE
    if __package__:
        from . import mpd_ops as _ops
    else:
        sys.modules.setdefault("mpd_client", sys.modules[__name__])
        import mpd_ops as _ops
    _OPS_MODULE = _ops
    return _ops


def __getattr__(name: str) -> Any:
    ops = _load_ops()
    if hasattr(ops, name):
        return getattr(ops, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def cmd_call(args: argparse.Namespace) -> int:
    return _load_ops().cmd_call(args)


def cmd_art(args: argparse.Namespace) -> int:
    return _load_ops().cmd_art(args)


def build_arg_parser() -> "argparse.ArgumentParser":
    import argparse
    parser = argparse.ArgumentParser(description="Corner local MPD transport client")
    sub = parser.add_subparsers(dest="mode", required=True)

    def _add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--endpoint", default="", help="Bound local endpoint id (unix:/path or tcp:host:port)")
        p.add_argument("--generation", type=int, default=0, help="Caller connection generation token")
        p.add_argument("--connect-timeout", type=float, default=DEFAULT_CONNECT_TIMEOUT)
        p.add_argument("--timeout", type=float, default=DEFAULT_COMMAND_TIMEOUT)
        p.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_RESPONSE_BYTES)

    p_watch = sub.add_parser("watch", help="Visibility-scoped MPD idle event watcher")
    _add_common(p_watch)
    p_watch.add_argument("--subsystems", nargs="*", default=None)
    p_watch.add_argument("--max-event-bytes", type=int, default=DEFAULT_MAX_WATCH_EVENT_BYTES)

    p_call = sub.add_parser("call", help="One-shot local MPD RPC")
    _add_common(p_call)
    p_call.add_argument("--batch-json", default=None)
    p_call.add_argument("--start", type=int, default=0)
    p_call.add_argument("--limit", type=int, default=MAX_QUEUE_PAGE_SIZE)
    p_call.add_argument("--expected-playlist", type=int, default=None)
    p_call.add_argument("--expected-song-id", type=int, default=None)
    p_call.add_argument("--expected-state", choices=("play", "pause", "stop"), default=None)
    p_call.add_argument("--song-id", type=int, default=None)
    p_call.add_argument("--source-pos", type=int, default=None)
    p_call.add_argument("--target-pos", type=int, default=None)
    p_call.add_argument("--playlist-name", default=None)
    p_call.add_argument("--new-name", default=None)
    p_call.add_argument("--expected-fingerprint", default=None)
    p_call.add_argument("--create-new", action="store_true", default=False)
    p_call.add_argument("--replace", action="store_true", default=False)
    p_call.add_argument("--max-prio-scan-pages", type=int, default=MAX_PRIO_SCAN_PAGES)
    p_call.add_argument("--bus-name", default=None)
    p_call.add_argument("--tab", choices=("artists", "albums", "folders", "genres"), default=None)
    p_call.add_argument("--artist", default=None)
    p_call.add_argument("--artist-mode", choices=("albumartist", "artist_fallback", "artist", "dec06", "untagged"), default="albumartist")
    p_call.add_argument("--album", default=None)
    p_call.add_argument("--album-artist", default=None)
    p_call.add_argument("--genre", default=None)
    p_call.add_argument("--folder", default=None)
    p_call.add_argument("--all-tracks", action="store_true", default=False)
    p_call.add_argument("--query", default=None)
    p_call.add_argument("--max-items", type=int, default=MAX_NON_WINDOWED_ITEMS)
    p_call.add_argument("--container-kind", choices=("artist", "album", "genre", "folder", "playlist"), default=None)
    p_call.add_argument("--uris-stdin", action="store_true", default=False)
    p_call.add_argument(
        "action",
        choices=(
            "probe",
            "status",
            "queue",
            "browse",
            "search",
            "playlists",
            "playlist_tracks",
            "playlist_create",
            "playlist_rename",
            "playlist_delete",
            "playlist_add",
            "playlist_remove_entry",
            "playlist_move_entry",
            "play_now",
            "play_next",
            "append",
            "reorder",
            "save_queue",
            "correlate_bridge",
            "command",
            "batch",
        ),
    )
    p_call.add_argument("mpd_cmd", nargs="*")

    p_art = sub.add_parser("art", help="Bounded MPD binary artwork retrieval and thumbnail caching")
    p_art.add_argument("--endpoint", default="", help="Bound local endpoint id (unix:/path or tcp:host:port)")
    p_art.add_argument("--generation", type=int, default=0, help="Caller connection generation token")
    p_art.add_argument("--connect-timeout", type=float, default=DEFAULT_CONNECT_TIMEOUT)
    p_art.add_argument("--timeout", type=float, default=DEFAULT_ARTWORK_TIMEOUT)
    p_art.add_argument("--binary-limit", type=int, default=ARTWORK_BINARY_LIMIT)
    p_art.add_argument("--max-bytes", type=int, default=MAX_ARTWORK_BYTES)
    p_art.add_argument("--cache-dir", default="")
    p_art.add_argument("--decoder", choices=("auto", "magick", "ffmpeg", "none"), default="auto")
    p_art.add_argument("--no-cache", action="store_true", default=False)
    p_art.add_argument("--uri", default=None)
    p_art.add_argument("--uri-stdin", action="store_true", default=False)
    p_art.add_argument("--album", default=None)
    p_art.add_argument("--album-artist", default=None)
    p_art.add_argument("--artist-mode", choices=("albumartist", "artist_fallback", "artist", "dec06", "untagged"), default="albumartist")
    p_art.add_argument("--genre", default=None)

    return parser


class _WatchArgs:
    __slots__ = ("mode", "endpoint", "generation", "connect_timeout", "timeout", "max_bytes", "subsystems", "max_event_bytes")

    def __init__(self) -> None:
        self.mode = "watch"
        self.endpoint = ""
        self.generation = 0
        self.connect_timeout = DEFAULT_CONNECT_TIMEOUT
        self.timeout = DEFAULT_COMMAND_TIMEOUT
        self.max_bytes = DEFAULT_MAX_RESPONSE_BYTES
        self.subsystems: Optional[List[str]] = None
        self.max_event_bytes = DEFAULT_MAX_WATCH_EVENT_BYTES


def _parse_watch_argv_fast(raw_args: Sequence[str]) -> Optional[_WatchArgs]:
    """Fast stdlib-free parser for standard `watch` invocations (avoids importing argparse)."""
    if not raw_args or raw_args[0] != "watch":
        return None
    ns = _WatchArgs()
    i = 1
    n = len(raw_args)
    try:
        while i < n:
            tok = raw_args[i]
            if tok == "--endpoint" and i + 1 < n:
                ns.endpoint = raw_args[i + 1]
                i += 2
            elif tok == "--generation" and i + 1 < n:
                ns.generation = int(raw_args[i + 1])
                i += 2
            elif tok == "--connect-timeout" and i + 1 < n:
                ns.connect_timeout = float(raw_args[i + 1])
                i += 2
            elif tok == "--timeout" and i + 1 < n:
                ns.timeout = float(raw_args[i + 1])
                i += 2
            elif tok == "--max-bytes" and i + 1 < n:
                ns.max_bytes = int(raw_args[i + 1])
                i += 2
            elif tok == "--max-event-bytes" and i + 1 < n:
                ns.max_event_bytes = int(raw_args[i + 1])
                i += 2
            elif tok == "--subsystems":
                subs: List[str] = []
                i += 1
                while i < n and not raw_args[i].startswith("-"):
                    subs.append(raw_args[i])
                    i += 1
                ns.subsystems = subs
            else:
                return None
    except ValueError:
        return None
    return ns


def main(argv: Optional[Sequence[str]] = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    fast_watch = _parse_watch_argv_fast(raw)
    if fast_watch is not None:
        return cmd_watch(fast_watch)  # type: ignore[arg-type]
    parser = build_arg_parser()
    args = parser.parse_args(raw)
    if args.mode == "call" and args.mpd_cmd and args.mpd_cmd[0] == "--":
        args.mpd_cmd = args.mpd_cmd[1:]
    if args.mode == "watch":
        return cmd_watch(args)
    if args.mode == "call":
        return cmd_call(args)
    if args.mode == "art":
        return cmd_art(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
