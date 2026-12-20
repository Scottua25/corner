#!/usr/bin/env python3
"""On-demand, bounded-I/O helper for Corner's embedded Omarchy Agents panel.

Enforces hard per-file, aggregate byte, directory-scan, file-count, serialized
stdout, and line limits *during* OS-level reading before any data crosses into
Quickshell's shared memory. Every subcommand exits immediately on completion
(no persistent daemon).
"""

import errno
import json
import os
import re
import select
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

# Hard resource bounds enforced during reading (never via st_size prechecks).
MAX_DIR_SCAN_ENTRIES = 512
MAX_USAGE_FILES = 64
MAX_USAGE_FILE_BYTES = 262_144       # 256 KiB per agent usage record
MAX_USAGE_TOTAL_BYTES = 2_097_152    # 2 MiB aggregate across all usage records
MAX_STATE_STDOUT_BYTES = 2_097_152   # 2 MiB hard serialized stdout cap
MAX_ORDER_BYTES = 16_384             # 16 KiB for order.json
MAX_ORDER_ITEMS = 64
MAX_HOSTNAME_BYTES = 256
MAX_I18N_CATALOG_BYTES = 65_536
MAX_LANGUAGE_FILE_BYTES = 64

MAX_SYNC_FILES = 64
MAX_SYNC_FILE_BYTES = 262_144        # 256 KiB per synced snapshot file
MAX_SYNC_TOTAL_BYTES = 1_048_576     # 1 MiB aggregate across all synced files
MAX_SYNC_STDOUT_BYTES = 1_048_576    # 1 MiB hard serialized stdout cap

MAX_CHECK_BYTES = 16_384
MAX_SUBPROC_STDIO_BYTES = 4_096
MAX_ADD_LINE_BYTES = 2_048
MAX_ADD_TOTAL_BYTES = 262_144
MAX_ADD_LINES = 2_000
MAX_PASTE_LINE_BYTES = 2_048
MAX_JSON_DEPTH = 12
READ_CHUNK_BYTES = 8_192

AGENT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
ACCOUNT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}\.json$")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
TAGGED_RE = re.compile(r"^@@omarchy (status|progress|paste|key|done|error) (.*)$")
CODE_RE = re.compile(r"(?:^|[Cc]ode:)\s*([A-Z0-9]{4}-[A-Z0-9]{4})\s*$")
HTTPS_URL_RE = re.compile(r"(https://[^\s\"'<>]+)")
ANY_URL_QUERY_RE = re.compile(r"(https?://[^\s\"'<>?#]+)[?#][^\s\"'<>]*", re.IGNORECASE)
AUTH_HEADER_RE = re.compile(
    r"\b(?:authorization\s*:\s*)?(?:bearer|basic|token)\s+[A-Za-z0-9._~+/=-]{6,}",
    re.IGNORECASE,
)
PROVIDER_KEY_RE = re.compile(
    r"\b(?:sk-ant-[A-Za-z0-9_-]{10,}|sk-[A-Za-z0-9_-]{12,}|xai-[A-Za-z0-9_-]{12,}|"
    r"gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,}|AIza[A-Za-z0-9_-]{20,})\b"
)
JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
KV_SECRET_RE = re.compile(
    r"\b(access_token|refresh_token|id_token|api_key|apikey|client_secret|session_token|"
    r"session_id|cookie|set-cookie|x-api-key|x-auth-token|password|passwd|secret|token|"
    r"authorization|code_verifier|auth_code|oauth_code)\s*([=:])\s*(?:\"[^\"]*\"|'[^']*'|[^\s\"'&,;}{]+)",
    re.IGNORECASE,
)
CODE_SECRET_RE = re.compile(
    r"\b(code)\s*([=:])\s*(?:\"[^\"]{6,}\"|'[^']{6,}'|[^\s\"'&,;}{]{6,})",
    re.IGNORECASE,
)
MIXED_TOKEN_RE = re.compile(
    r"\b(?=[A-Za-z0-9_=-]{36,}\b)(?=[A-Za-z0-9_=-]*[A-Z])(?=[A-Za-z0-9_=-]*[a-z])(?=[A-Za-z0-9_=-]*[0-9])[A-Za-z0-9_=-]{36,}\b"
)
HEX_TOKEN_RE = re.compile(r"\b[0-9a-fA-F]{32,}\b")

ADD_PROVIDERS = frozenset({"claude", "codex", "grok"})
ACCOUNT_ACTIONS = frozenset({"rename", "use", "mode", "threshold"})
THRESHOLD_RE = re.compile(r"^[0-9]{2,3}$")
FORBIDDEN_KEYS = frozenset({"__proto__", "constructor", "prototype"})
LANGUAGE_RE = re.compile(r"^[a-z]{2,3}(?:-[A-Za-z]{2})?$")
SAFE_PLACEHOLDER_FORBIDDEN_RE = re.compile(r"[=:\?#/\\{}\[\]\"';\x00-\x1f\x7f]")
SENSITIVE_KEYWORD_RE = re.compile(
    r"\b(?:bearer|basic|token|secret|password|passwd|apikey|api_key|cookie|authorization|oauth_code|auth_code)\b",
    re.IGNORECASE,
)

# Official Omarchy omarchy-agent-account-add / omarchy-agent-account-state i18n protocol keys.
# Parameter kinds: "provider" (strict provider display name) or "label" (safe bounded account/email text).
AUTH_PROTOCOL_TEMPLATES = {
    "status": (
        ("agents.installingCli", "Installing the %1 CLI…", {"1": "provider"}),
        ("agents.signInBrowser", "Sign in to %1 in the browser window that opens.", {"1": "provider"}),
        ("agents.signInAgainBrowser", "Sign in to %1 again in the browser window that opens.", {"1": "provider"}),
        ("agents.signInPrivate", "Sign in as the account you're adding in the private window that opens.", {}),
        ("agents.signInAgainPrivate", "Sign in again as this account in the private window that opens.", {}),
    ),
    "done": (
        ("agents.signedIn", "Signed in to %1.", {"1": "provider"}),
        ("agents.signedInAgain", "Signed in to %1 again.", {"1": "provider"}),
        ("agents.added", "Added %1.", {"1": "label"}),
        ("agents.addedNotSelected", "Added %1, but couldn't switch new sessions to it.", {"1": "label"}),
    ),
    "error": (
        ("agents.installCliFailed", "Installing the %1 CLI didn't finish.", {"1": "provider"}),
        ("agents.homeFailed", "Couldn't set up a home for the new account.", {}),
        ("agents.noAccountNamed", "No %1 account named %2.", {"1": "provider", "2": "label"}),
        ("agents.signInFailed", "The %1 sign-in didn't finish.", {"1": "provider"}),
        ("agents.loginUnfinished", "The login didn't finish, so no account was added.", {}),
        (
            "agents.sameAccount",
            "That's %1 (already added). Try again, and sign in as the other account in the private window.",
            {"1": "label"},
        ),
        (
            "agents.sameAccountEmail",
            "That's %1 (%2). Try again, and sign in as the other account in the private window.",
            {"1": "label", "2": "label"},
        ),
        (
            "agents.wrongAccount",
            "That's %1, not %2. Try again, and sign in as %2.",
            {"1": "label", "2": "label"},
        ),
    ),
}

AUTH_FALLBACK_TEXT = {
    "status": "Waiting for sign-in…",
    "done": "Sign-in complete.",
    "error": "Sign-in did not finish.",
}


class ReadLimitError(Exception):
    def __init__(self, reason, consumed=0):
        super().__init__(reason)
        self.reason = reason
        self.consumed = consumed


def _valid_account_id(value, allow_primary_sentinel=False):
    if not isinstance(value, str) or not value:
        return False
    if allow_primary_sentinel and value == ":primary":
        return True
    if ".." in value:
        return False
    return ACCOUNT_ID_RE.match(value) is not None


def _valid_label(value):
    if not isinstance(value, str):
        return False
    cleaned = value.strip()
    if not cleaned or len(cleaned) > 80:
        return False
    if cleaned.startswith("-"):
        return False
    if CTRL_RE.search(cleaned):
        return False
    return True


def _valid_threshold(value):
    if not isinstance(value, str):
        return False
    if not THRESHOLD_RE.match(value):
        return False
    num = int(value)
    return 50 <= num <= 100


def _valid_https_url(raw):
    if not isinstance(raw, str):
        return ""
    value = raw.strip()
    if not value.startswith("https://") or len(value) > 2048:
        return ""
    if CTRL_RE.search(value) or any(ch.isspace() for ch in value):
        return ""
    try:
        parsed = urlsplit(value)
    except ValueError:
        return ""
    if parsed.scheme != "https" or not parsed.hostname:
        return ""
    if parsed.username is not None or parsed.password is not None:
        return ""
    return value


def sanitize_auth_text(raw):
    """Scrub credentials, tokens, secrets, and URL query strings from text."""
    text = ANSI_RE.sub("", str(raw or ""))
    text = CTRL_RE.sub(" ", text)
    text = " ".join(text.split())
    if not text:
        return ""
    text = ANY_URL_QUERY_RE.sub(r"\1?[redacted]", text)
    text = JWT_RE.sub("[redacted]", text)
    text = AUTH_HEADER_RE.sub("[redacted]", text)
    text = PROVIDER_KEY_RE.sub("[redacted]", text)
    text = KV_SECRET_RE.sub(r"\1\2[redacted]", text)
    text = CODE_SECRET_RE.sub(r"\1\2[redacted]", text)
    text = MIXED_TOKEN_RE.sub("[redacted]", text)
    text = HEX_TOKEN_RE.sub("[redacted]", text)
    return text[:240]


def _safe_protocol_placeholder(value):
    text = str(value or "").strip()
    if not text or len(text) > 120:
        return False
    if SAFE_PLACEHOLDER_FORBIDDEN_RE.search(text):
        return False
    if SENSITIVE_KEYWORD_RE.search(text):
        return False
    if sanitize_auth_text(text) != text:
        return False
    return True


def _compile_protocol_template(template, param_kinds):
    """Compile an Omarchy %1/%2 i18n template into an anchored allowlist regex."""
    parts = re.split(r"(%[12])", str(template or ""))
    regex_parts = ["^"]
    group_kinds = []
    for part in parts:
        if part in ("%1", "%2"):
            idx = part[1]
            kind = param_kinds.get(idx, "label")
            group_kinds.append(kind)
            if kind == "provider":
                regex_parts.append(r"(Claude Code|Claude|Codex|Grok)")
            else:
                regex_parts.append(r"(.{1,120}?)")
        else:
            regex_parts.append(re.escape(part))
    regex_parts.append("$")
    return re.compile("".join(regex_parts)), group_kinds


def _load_cli_catalog(path):
    if not path:
        return {}
    try:
        raw, _ = read_regular_bounded(path, MAX_I18N_CATALOG_BYTES)
        parsed = parse_json_bytes(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _detect_omarchy_language():
    lang_file = os.environ.get("OMARCHY_LANGUAGE_FILE", "")
    if not lang_file:
        xdg_cfg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.environ.get("HOME", ""), ".config")
        lang_file = os.path.join(xdg_cfg, "omarchy", "language")
    try:
        raw, _ = read_regular_bounded(lang_file, MAX_LANGUAGE_FILE_BYTES)
        candidate = "".join(raw.decode("utf-8", errors="replace").split())
        if LANGUAGE_RE.match(candidate):
            return candidate
    except Exception:
        pass
    return "en"


def build_auth_protocol_matchers():
    """Build allowlist matchers from the active Omarchy locale catalog + English fallback."""
    omarchy_path = os.environ.get("OMARCHY_PATH", "")
    lang = _detect_omarchy_language()
    catalogs = []
    if omarchy_path:
        i18n_root = os.path.join(omarchy_path, "default", "i18n")
        if lang != "en":
            lang_cat = _load_cli_catalog(os.path.join(i18n_root, lang, "cli.json"))
            if lang_cat:
                catalogs.append(lang_cat)
        en_cat = _load_cli_catalog(os.path.join(i18n_root, "en", "cli.json"))
        if en_cat:
            catalogs.append(en_cat)

    matchers = {"status": [], "done": [], "error": []}
    for kind, entries in AUTH_PROTOCOL_TEMPLATES.items():
        seen_templates = set()
        for key, fallback_en, param_kinds in entries:
            candidates = []
            for cat in catalogs:
                val = cat.get(key)
                if isinstance(val, str) and val.strip():
                    candidates.append(" ".join(val.split()))
            candidates.append(fallback_en)
            for tmpl in candidates:
                if tmpl in seen_templates:
                    continue
                seen_templates.add(tmpl)
                matchers[kind].append(_compile_protocol_template(tmpl, param_kinds))
    return matchers


def filter_auth_protocol_message(kind, raw_detail, matchers):
    """Allowlist-first filter for @@omarchy status|done|error messages.

    Recognized native protocol messages (in the active Omarchy locale or English)
    with validated non-sensitive placeholders pass through intact. Any
    unrecognized or potentially sensitive text is replaced with a safe generic
    fallback so arbitrary credential-bearing text can never leak into Quickshell.
    """
    normalized = ANSI_RE.sub("", str(raw_detail or ""))
    normalized = CTRL_RE.sub(" ", normalized)
    normalized = " ".join(normalized.split())
    if normalized and len(normalized) <= 240:
        for pattern, group_kinds in matchers.get(kind, ()):
            match = pattern.match(normalized)
            if not match:
                continue
            groups = match.groups()
            if all(
                gkind == "provider" or _safe_protocol_placeholder(gval)
                for gval, gkind in zip(groups, group_kinds)
            ):
                return normalized, False
    return AUTH_FALLBACK_TEXT.get(kind, "Sign-in status updated."), True


def _pgroup_alive(pgid):
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _terminate_process_group(proc, wait_seconds=0.8):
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
            proc.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            pass


def _open_regular_readonly(path):
    """Open a regular non-symlink file non-blockingly and verify via fstat."""
    flags = os.O_RDONLY | os.O_NONBLOCK
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError(errno.EINVAL, "not a regular file")
        return fd
    except Exception:
        os.close(fd)
        raise


def read_regular_bounded(path, per_file_limit, budget_remaining=None):
    """Read a regular file incrementally, enforcing per-file and aggregate limits during reading.

    Returns (data_bytes, bytes_consumed). Raises ReadLimitError('file_limit' | 'aggregate_limit', consumed)
    immediately if either ceiling would be exceeded while reading chunks.
    """
    if budget_remaining is not None and budget_remaining <= 0:
        raise ReadLimitError("aggregate_limit", 0)
    fd = _open_regular_readonly(path)
    chunks = []
    consumed = 0
    try:
        while True:
            file_room = (per_file_limit + 1) - consumed
            if budget_remaining is not None:
                agg_room = (budget_remaining + 1) - consumed
                to_read = min(READ_CHUNK_BYTES, file_room, agg_room)
            else:
                to_read = min(READ_CHUNK_BYTES, file_room)
            if to_read <= 0:
                if budget_remaining is not None and consumed >= budget_remaining:
                    raise ReadLimitError("aggregate_limit", consumed)
                raise ReadLimitError("file_limit", consumed)
            try:
                chunk = os.read(fd, to_read)
            except BlockingIOError:
                raise OSError(errno.EAGAIN, "non-blocking read would block")
            if not chunk:
                break
            consumed += len(chunk)
            if budget_remaining is not None and consumed > budget_remaining:
                raise ReadLimitError("aggregate_limit", consumed)
            if consumed > per_file_limit:
                raise ReadLimitError("file_limit", consumed)
            chunks.append(chunk)
        return b"".join(chunks), consumed
    finally:
        os.close(fd)


def enumerate_json_bounded(directory, max_files, name_validator=None, max_scan_entries=MAX_DIR_SCAN_ENTRIES):
    """Stream directory entries with os.scandir under hard scan and file-count bounds.

    Never materializes or sorts an unbounded directory listing.
    Returns (sorted_selected_names, skipped_invalid_count, truncated_bool).
    """
    selected = []
    skipped = 0
    truncated = False
    scanned = 0
    try:
        with os.scandir(directory) as it:
            for entry in it:
                scanned += 1
                if scanned > max_scan_entries:
                    truncated = True
                    break
                name = entry.name
                if not name.endswith(".json"):
                    continue
                if name_validator is not None and not name_validator(name):
                    skipped += 1
                    continue
                if len(selected) >= max_files:
                    truncated = True
                    break
                selected.append(name)
    except OSError:
        return [], 0, False
    selected.sort()
    return selected, skipped, truncated


def _strip_forbidden_and_bound_depth(value, depth=0):
    if depth > MAX_JSON_DEPTH:
        raise ValueError("json depth exceeded")
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if not isinstance(k, str) or k in FORBIDDEN_KEYS:
                continue
            out[k] = _strip_forbidden_and_bound_depth(v, depth + 1)
        return out
    if isinstance(value, list):
        return [_strip_forbidden_and_bound_depth(item, depth + 1) for item in value]
    return value


def parse_json_bytes(raw_bytes):
    def reject_constant(token):
        raise ValueError(f"invalid json constant: {token}")

    text = raw_bytes.decode("utf-8", errors="strict")
    parsed = json.loads(text, parse_constant=reject_constant)
    return _strip_forbidden_and_bound_depth(parsed)


def read_stdin_bounded(limit):
    """Read a single newline-delimited payload from stdin up to limit bytes."""
    raw = sys.stdin.buffer.readline(limit + 1)
    if len(raw) > limit:
        raise ReadLimitError("stdin_limit", len(raw))
    return raw


def atomic_write_bytes(target_path, payload_bytes):
    parent = os.path.dirname(target_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".corner-agents-", dir=parent or ".")
    try:
        view = memoryview(payload_bytes)
        written = 0
        while written < len(view):
            n = os.write(fd, view[written:])
            if n <= 0:
                raise OSError(errno.EIO, "short write")
            written += n
        os.fsync(fd)
        os.close(fd)
        fd = -1
        os.replace(tmp_path, target_path)
    finally:
        if fd >= 0:
            os.close(fd)
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _write_bounded_json_stdout(payload_obj, max_bytes):
    encoded = (json.dumps(payload_obj, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
    if len(encoded) > max_bytes:
        raise ValueError("serialized stdout limit exceeded")
    sys.stdout.buffer.write(encoded)
    sys.stdout.buffer.flush()


def read_hostname():
    try:
        raw, _ = read_regular_bounded("/etc/hostname", MAX_HOSTNAME_BYTES)
        return raw.decode("utf-8", errors="replace").strip()[:80]
    except Exception:
        return ""


def _run_bounded_subprocess(cmd, timeout_seconds, capture_stdout_limit=0, capture_stderr_limit=MAX_SUBPROC_STDIO_BYTES):
    """Run a subprocess in its own process group with bounded stdio draining and async-signal-safe cleanup.

    Installs signal handlers BEFORE spawning so SIGTERM during startup cannot
    orphan the child process group. Signal handlers only set an atomic flag and
    never invoke subprocess waits or os.killpg reentrantly.

    Returns (rc, stdout_bytes, stderr_bytes, timed_out).
    """
    interrupted = {"signum": 0}

    def handle_signal(signum, _frame):
        interrupted["signum"] = signum

    prev_term = signal.signal(signal.SIGTERM, handle_signal)
    prev_int = signal.signal(signal.SIGINT, handle_signal)

    proc = None
    pg_terminated = False
    stdout_buf = bytearray()
    stderr_buf = bytearray()
    timed_out = False
    try:
        if interrupted["signum"] != 0:
            return 128 + interrupted["signum"], b"", b"", False

        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture_stdout_limit >= 0 else subprocess.DEVNULL,
            stderr=subprocess.PIPE if capture_stderr_limit >= 0 else subprocess.DEVNULL,
            start_new_session=True,
        )

        if interrupted["signum"] != 0:
            _terminate_process_group(proc)
            pg_terminated = True
            return 128 + interrupted["signum"], b"", b"", False

        fds = {}
        if proc.stdout is not None:
            fd_out = proc.stdout.fileno()
            os.set_blocking(fd_out, False)
            fds[fd_out] = ("out", capture_stdout_limit, stdout_buf)
        if proc.stderr is not None:
            fd_err = proc.stderr.fileno()
            os.set_blocking(fd_err, False)
            fds[fd_err] = ("err", capture_stderr_limit, stderr_buf)

        deadline = time.monotonic() + timeout_seconds
        while fds and interrupted["signum"] == 0:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                _terminate_process_group(proc)
                pg_terminated = True
                break
            try:
                ready, _, _ = select.select(list(fds.keys()), [], [], min(0.1, remaining))
            except InterruptedError:
                continue
            if interrupted["signum"] != 0:
                break
            if not ready:
                if proc.poll() is not None:
                    # One non-blocking drain pass before exiting.
                    for fd in list(fds.keys()):
                        _, cap, buf = fds[fd]
                        try:
                            chunk = os.read(fd, 4096)
                        except (BlockingIOError, OSError):
                            chunk = b""
                        if not chunk:
                            del fds[fd]
                        elif cap > 0 and len(buf) < cap:
                            buf.extend(chunk[: cap - len(buf)])
                    if not fds:
                        break
                continue
            for fd in ready:
                _, cap, buf = fds[fd]
                try:
                    chunk = os.read(fd, 4096)
                except BlockingIOError:
                    continue
                except OSError:
                    del fds[fd]
                    continue
                if not chunk:
                    del fds[fd]
                    continue
                if cap > 0 and len(buf) < cap:
                    buf.extend(chunk[: cap - len(buf)])

        if interrupted["signum"] != 0:
            if not pg_terminated:
                _terminate_process_group(proc)
                pg_terminated = True
            return 128 + interrupted["signum"], bytes(stdout_buf), bytes(stderr_buf), False

        if timed_out:
            return 124, bytes(stdout_buf), bytes(stderr_buf), True

        while interrupted["signum"] == 0:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                _terminate_process_group(proc)
                pg_terminated = True
                return 124, bytes(stdout_buf), bytes(stderr_buf), True
            try:
                rc = proc.wait(timeout=min(0.1, remaining))
                return rc, bytes(stdout_buf), bytes(stderr_buf), False
            except subprocess.TimeoutExpired:
                continue

        if not pg_terminated:
            _terminate_process_group(proc)
            pg_terminated = True
        return 128 + interrupted["signum"], bytes(stdout_buf), bytes(stderr_buf), False
    finally:
        try:
            if proc is not None and not pg_terminated and (interrupted["signum"] != 0 or proc.poll() is None or _pgroup_alive(proc.pid)):
                _terminate_process_group(proc)
            if proc is not None:
                for stream in (proc.stdout, proc.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except OSError:
                            pass
        finally:
            signal.signal(signal.SIGTERM, prev_term)
            signal.signal(signal.SIGINT, prev_int)


def cmd_probe():
    payload = {
        "available": shutil.which("omarchy-agent-usage-update") is not None,
        "accountAddAvailable": shutil.which("omarchy-agent-account-add") is not None,
        "accountUseAvailable": shutil.which("omarchy-agent-account-use") is not None,
        "accountRenameAvailable": shutil.which("omarchy-agent-account-rename") is not None,
        "accountModeAvailable": shutil.which("omarchy-agent-account-mode") is not None,
        "accountThresholdAvailable": shutil.which("omarchy-agent-account-threshold") is not None,
        "agentMakeAvailable": shutil.which("omarchy-agent-make") is not None,
        "agentPromptAvailable": shutil.which("omarchy-agent-prompt") is not None,
    }
    _write_bounded_json_stdout(payload, 4_096)
    return 0


def cmd_read_state(argv):
    if len(argv) != 2:
        return 2
    usage_dir, order_path = argv[0], argv[1]
    records = {}
    skipped = 0
    truncated = False
    budget = MAX_USAGE_TOTAL_BYTES

    order = []
    if order_path:
        try:
            raw_order, _ = read_regular_bounded(order_path, MAX_ORDER_BYTES)
            parsed_order = parse_json_bytes(raw_order)
            if isinstance(parsed_order, list):
                seen = set()
                for item in parsed_order:
                    if len(order) >= MAX_ORDER_ITEMS:
                        break
                    if isinstance(item, str) and AGENT_ID_RE.match(item) and item not in seen:
                        seen.add(item)
                        order.append(item)
        except Exception:
            order = []

    hostname = read_hostname()
    base_envelope = {
        "records": {},
        "order": order,
        "hostname": hostname,
        "skippedCount": 0,
        "truncated": False,
    }
    # Reserve headroom for envelope metadata + skippedCount/truncated fields.
    serialized_budget = MAX_STATE_STDOUT_BYTES - len(
        json.dumps(base_envelope, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ) - 256

    if os.path.isdir(usage_dir):
        selected, invalid_names, enum_truncated = enumerate_json_bounded(
            usage_dir,
            MAX_USAGE_FILES,
            name_validator=lambda n: AGENT_ID_RE.match(n[:-5]) is not None,
        )
        skipped += invalid_names
        if enum_truncated:
            truncated = True

        for name in selected:
            if budget <= 0 or serialized_budget <= 0:
                truncated = True
                break
            agent_id = name[:-5]
            path = os.path.join(usage_dir, name)
            try:
                raw, consumed = read_regular_bounded(path, MAX_USAGE_FILE_BYTES, budget)
                budget = max(0, budget - consumed)
                parsed = parse_json_bytes(raw)
                if not isinstance(parsed, dict):
                    skipped += 1
                    continue
                entry_bytes = len(
                    json.dumps({agent_id: parsed}, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
                )
                if entry_bytes > serialized_budget:
                    truncated = True
                    skipped += 1
                    break
                records[agent_id] = parsed
                serialized_budget -= entry_bytes
            except ReadLimitError as exc:
                budget = max(0, budget - exc.consumed)
                skipped += 1
                if exc.reason == "aggregate_limit" or budget <= 0:
                    truncated = True
                    break
            except Exception:
                skipped += 1

    out = {
        "records": records,
        "order": order,
        "hostname": hostname,
        "skippedCount": skipped,
        "truncated": truncated,
    }
    _write_bounded_json_stdout(out, MAX_STATE_STDOUT_BYTES)
    return 0


def cmd_write_order(argv):
    if len(argv) != 1 or not argv[0]:
        return 2
    order_path = argv[0]
    try:
        raw = read_stdin_bounded(MAX_ORDER_BYTES)
        parsed = parse_json_bytes(raw)
        if not isinstance(parsed, list):
            return 1
        cleaned = []
        seen = set()
        for item in parsed:
            if len(cleaned) >= MAX_ORDER_ITEMS:
                break
            if isinstance(item, str) and AGENT_ID_RE.match(item) and item not in seen:
                seen.add(item)
                cleaned.append(item)
        payload = (json.dumps(cleaned, separators=(",", ":")) + "\n").encode("utf-8")
        atomic_write_bytes(order_path, payload)
        return 0
    except Exception:
        return 1


def cmd_sync_snapshots(argv):
    if len(argv) != 2:
        return 2
    sync_dir, file_name = argv[0], argv[1]
    if not sync_dir or not SAFE_FILENAME_RE.match(file_name) or "/" in file_name or "\\" in file_name:
        return 2
    if file_name in (".", ".."):
        return 2

    try:
        local_raw = read_stdin_bounded(MAX_SYNC_FILE_BYTES)
        local_parsed = parse_json_bytes(local_raw)
        if not isinstance(local_parsed, dict):
            return 1
        os.makedirs(sync_dir, exist_ok=True)
        target_path = os.path.join(sync_dir, file_name)
        formatted = (json.dumps(local_parsed, indent=2) + "\n").encode("utf-8")
        if len(formatted) > MAX_SYNC_FILE_BYTES:
            formatted = (json.dumps(local_parsed, separators=(",", ":")) + "\n").encode("utf-8")
        if len(formatted) > MAX_SYNC_FILE_BYTES:
            return 1
        atomic_write_bytes(target_path, formatted)
    except Exception:
        return 1

    snapshots = []
    skipped = 0
    truncated = False
    budget = MAX_SYNC_TOTAL_BYTES
    serialized_budget = MAX_SYNC_STDOUT_BYTES - 256

    if not os.path.isdir(sync_dir):
        return 1

    selected, invalid_names, enum_truncated = enumerate_json_bounded(sync_dir, MAX_SYNC_FILES)
    skipped += invalid_names
    if enum_truncated:
        truncated = True

    for name in selected:
        if budget <= 0 or serialized_budget <= 0:
            truncated = True
            break
        path = os.path.join(sync_dir, name)
        try:
            raw, consumed = read_regular_bounded(path, MAX_SYNC_FILE_BYTES, budget)
            budget = max(0, budget - consumed)
            parsed = parse_json_bytes(raw)
            if not (isinstance(parsed, dict) and isinstance(parsed.get("providers"), dict)):
                skipped += 1
                continue
            snap_bytes = len(json.dumps(parsed, separators=(",", ":"), ensure_ascii=False).encode("utf-8")) + 1
            if snap_bytes > serialized_budget:
                truncated = True
                skipped += 1
                break
            snapshots.append(parsed)
            serialized_budget -= snap_bytes
        except ReadLimitError as exc:
            budget = max(0, budget - exc.consumed)
            skipped += 1
            if exc.reason == "aggregate_limit" or budget <= 0:
                truncated = True
                break
        except Exception:
            skipped += 1

    out = {
        "snapshots": snapshots,
        "skippedCount": skipped,
        "truncated": truncated,
    }
    _write_bounded_json_stdout(out, MAX_SYNC_STDOUT_BYTES)
    return 0


def cmd_run_update(argv):
    cmd = ["omarchy-agent-usage-update"]
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("--force", "--limits-only"):
            cmd.append(arg)
            i += 1
        elif arg == "--except":
            if i + 1 >= len(argv) or not AGENT_ID_RE.match(argv[i + 1]):
                return 2
            cmd.extend(["--except", argv[i + 1]])
            i += 2
        elif AGENT_ID_RE.match(arg):
            cmd.append(arg)
            i += 1
        else:
            return 2

    if shutil.which("omarchy-agent-usage-update") is None:
        _write_bounded_json_stdout({"ok": False, "exitCode": 127, "unavailable": True}, 4_096)
        return 0

    try:
        rc, _out, err_bytes, timed_out = _run_bounded_subprocess(
            cmd,
            timeout_seconds=120.0,
            capture_stdout_limit=-1,
            capture_stderr_limit=MAX_SUBPROC_STDIO_BYTES,
        )
        _write_bounded_json_stdout(
            {"ok": rc == 0 and not timed_out, "exitCode": rc, "timedOut": timed_out, "hasStderr": len(err_bytes) > 0},
            4_096,
        )
        return 0
    except Exception:
        _write_bounded_json_stdout({"ok": False, "exitCode": 1, "timedOut": False}, 4_096)
        return 0


def cmd_run_account_action(argv):
    if len(argv) < 3:
        return 2
    action = argv[0]
    provider = argv[1]
    if action not in ACCOUNT_ACTIONS or provider not in ADD_PROVIDERS:
        return 2

    if action == "rename":
        if len(argv) != 4:
            return 2
        account_id, label = argv[2], argv[3]
        if not _valid_account_id(account_id) or not _valid_label(label):
            return 2
        binary = "omarchy-agent-account-rename"
        cmd = [binary, provider, account_id, label.strip()]
    elif action == "use":
        if len(argv) != 3:
            return 2
        account_id = argv[2]
        if not _valid_account_id(account_id):
            return 2
        binary = "omarchy-agent-account-use"
        cmd = [binary, provider, account_id]
    elif action == "threshold":
        if len(argv) != 3 or not _valid_threshold(argv[2]):
            return 2
        binary = "omarchy-agent-account-threshold"
        cmd = [binary, provider, str(int(argv[2]))]
    else:  # mode
        if len(argv) != 3 or argv[2] not in ("auto", "manual"):
            return 2
        binary = "omarchy-agent-account-mode"
        cmd = [binary, provider, argv[2]]

    if shutil.which(binary) is None:
        _write_bounded_json_stdout(
            {"ok": False, "exitCode": 127, "timedOut": False, "unavailable": True, "action": action},
            4_096,
        )
        return 0

    try:
        rc, _out, err_bytes, timed_out = _run_bounded_subprocess(
            cmd,
            timeout_seconds=30.0,
            capture_stdout_limit=MAX_SUBPROC_STDIO_BYTES,
            capture_stderr_limit=MAX_SUBPROC_STDIO_BYTES,
        )
        _write_bounded_json_stdout(
            {
                "ok": rc == 0 and not timed_out,
                "exitCode": rc,
                "timedOut": timed_out,
                "unavailable": False,
                "hasStderr": len(err_bytes) > 0,
                "action": action,
            },
            4_096,
        )
        return 0
    except Exception:
        _write_bounded_json_stdout(
            {"ok": False, "exitCode": 1, "timedOut": False, "unavailable": False, "action": action},
            4_096,
        )
        return 0


def cmd_run_check():
    if shutil.which("omarchy-agent-account-add") is None:
        _write_bounded_json_stdout({"available": False, "checks": {}}, MAX_CHECK_BYTES)
        return 0

    try:
        rc, out_bytes, _err, timed_out = _run_bounded_subprocess(
            ["omarchy-agent-account-add", "--check"],
            timeout_seconds=15.0,
            capture_stdout_limit=MAX_CHECK_BYTES,
            capture_stderr_limit=-1,
        )
        checks = {}
        if rc == 0 and not timed_out:
            text = out_bytes.decode("utf-8", errors="replace")
            for line in text.splitlines():
                parts = line.strip().split()
                if len(parts) == 2 and parts[0] in ADD_PROVIDERS and parts[1] in ("first", "additional", "unavailable"):
                    checks[parts[0]] = parts[1]
        _write_bounded_json_stdout({"available": True, "checks": checks, "timedOut": timed_out}, MAX_CHECK_BYTES)
        return 0
    except Exception:
        _write_bounded_json_stdout({"available": False, "checks": {}}, MAX_CHECK_BYTES)
        return 0


def _emit_add_event(event_obj):
    encoded = (json.dumps(event_obj, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
    if len(encoded) > 4_096:
        return
    sys.stdout.buffer.write(encoded)
    sys.stdout.buffer.flush()


def _process_add_line(raw_line_bytes, state):
    text = ANSI_RE.sub("", raw_line_bytes.decode("utf-8", errors="replace")).rstrip("\r\n")
    tagged = TAGGED_RE.match(text)
    if tagged:
        kind = tagged.group(1)
        if kind == "paste":
            if not state["paste_sent"]:
                state["paste_sent"] = True
                _emit_add_event({"type": "paste"})
            return
        if kind in ("progress", "key"):
            return
        safe_text, is_fallback = filter_auth_protocol_message(kind, tagged.group(2), state["matchers"])
        evt = {"type": kind, "text": safe_text}
        if is_fallback:
            evt["fallback"] = True
        _emit_add_event(evt)
        return
    code = CODE_RE.search(text)
    if code:
        _emit_add_event({"type": "code", "code": code.group(1)})
    if re.search(r"paste code", text, re.IGNORECASE) and not state["paste_sent"]:
        state["paste_sent"] = True
        _emit_add_event({"type": "paste"})
    if not state["url_sent"]:
        url_match = HTTPS_URL_RE.search(text)
        if url_match:
            safe_url = _valid_https_url(url_match.group(1))
            if safe_url:
                state["url_sent"] = True
                _emit_add_event({"type": "url", "url": safe_url})


def cmd_run_add(argv):
    reauth_account = ""
    i = 0
    if i < len(argv) and argv[i] == "--reauth":
        if i + 1 >= len(argv):
            return 2
        reauth_account = argv[i + 1]
        if not _valid_account_id(reauth_account, allow_primary_sentinel=True):
            return 2
        i += 2

    if i >= len(argv) or argv[i] not in ADD_PROVIDERS:
        return 2
    provider = argv[i]
    i += 1

    label = ""
    if i < len(argv):
        if reauth_account or i + 1 != len(argv):
            return 2
        if not _valid_label(argv[i]):
            return 2
        label = argv[i].strip()

    if shutil.which("omarchy-agent-account-add") is None:
        _emit_add_event({"type": "error", "text": "omarchy-agent-account-add unavailable"})
        return 1

    cmd = ["omarchy-agent-account-add", "--events"]
    if reauth_account:
        cmd.extend(["--reauth", reauth_account, provider])
    else:
        cmd.append(provider)
        if label:
            cmd.append(label)

    cancelled = {"signum": 0}

    def handle_signal(signum, _frame):
        cancelled["signum"] = signum

    prev_term = signal.signal(signal.SIGTERM, handle_signal)
    prev_int = signal.signal(signal.SIGINT, handle_signal)

    proc = None
    pg_terminated = False
    try:
        if cancelled["signum"] != 0:
            return 128 + cancelled["signum"]

        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            _emit_add_event({"type": "error", "text": "Could not start account sign-in"})
            return 1

        if cancelled["signum"] != 0:
            _terminate_process_group(proc)
            pg_terminated = True
            return 128 + cancelled["signum"]

        child_out_fd = proc.stdout.fileno()
        os.set_blocking(child_out_fd, False)
        child_in_fd = None
        if proc.stdin is not None:
            try:
                child_in_fd = proc.stdin.fileno()
                os.set_blocking(child_in_fd, False)
            except OSError:
                child_in_fd = None
        stdin_fd = sys.stdin.fileno()
        stdin_open = True
        stdin_eof = False
        try:
            os.set_blocking(stdin_fd, False)
        except OSError:
            stdin_open = False

        line_buf = bytearray()
        line_discarding = False
        stdin_buf = bytearray()
        stdin_discarding = False
        pending_child_in = bytearray()
        max_pending_child_in = MAX_PASTE_LINE_BYTES * 2
        total_bytes = 0
        total_lines = 0
        output_capped = False
        state = {
            "paste_sent": False,
            "url_sent": False,
            "matchers": build_auth_protocol_matchers(),
        }

        def close_child_stdin():
            nonlocal child_in_fd
            pending_child_in.clear()
            child_in_fd = None
            if proc.stdin is not None:
                try:
                    proc.stdin.close()
                except OSError:
                    pass

        while cancelled["signum"] == 0:
            watch_read = [child_out_fd]
            if stdin_open:
                watch_read.append(stdin_fd)
            watch_write = [child_in_fd] if (child_in_fd is not None and pending_child_in) else []
            try:
                ready, ready_write, _ = select.select(watch_read, watch_write, [], 0.1)
            except InterruptedError:
                continue

            if cancelled["signum"] != 0:
                break

            if child_in_fd is not None and child_in_fd in ready_write and pending_child_in:
                try:
                    written = os.write(child_in_fd, bytes(pending_child_in[:4096]))
                    if written > 0:
                        del pending_child_in[:written]
                except BlockingIOError:
                    pass
                except OSError:
                    close_child_stdin()
                if stdin_eof and not pending_child_in:
                    close_child_stdin()

            if stdin_open and stdin_fd in ready:
                try:
                    in_chunk = os.read(stdin_fd, 1024)
                except BlockingIOError:
                    in_chunk = None
                except OSError:
                    in_chunk = b""
                if in_chunk == b"":
                    stdin_open = False
                    stdin_eof = True
                    if not pending_child_in:
                        close_child_stdin()
                elif in_chunk:
                    for byte in in_chunk:
                        if byte == 10:  # '\n'
                            if not stdin_discarding and child_in_fd is not None and len(stdin_buf) > 0:
                                try:
                                    decoded = stdin_buf.decode("utf-8", errors="strict")
                                except UnicodeDecodeError:
                                    decoded = ""
                                if decoded and "\u2028" not in decoded and "\u2029" not in decoded:
                                    line_out = bytes(stdin_buf) + b"\n"
                                    if len(pending_child_in) + len(line_out) <= max_pending_child_in:
                                        pending_child_in.extend(line_out)
                            stdin_buf.clear()
                            stdin_discarding = False
                        elif not stdin_discarding:
                            if byte < 0x20 or byte == 0x7F or len(stdin_buf) >= MAX_PASTE_LINE_BYTES:
                                stdin_discarding = True
                                stdin_buf.clear()
                            else:
                                stdin_buf.append(byte)

            if child_out_fd in ready:
                try:
                    chunk = os.read(child_out_fd, 4096)
                except BlockingIOError:
                    chunk = None
                except OSError:
                    chunk = b""
                if chunk == b"":
                    if line_buf and not output_capped:
                        _process_add_line(bytes(line_buf), state)
                        line_buf.clear()
                    break
                if chunk:
                    if output_capped:
                        continue
                    for byte in chunk:
                        total_bytes += 1
                        if total_bytes > MAX_ADD_TOTAL_BYTES:
                            if line_buf:
                                _process_add_line(bytes(line_buf), state)
                                line_buf.clear()
                            output_capped = True
                            break
                        if byte == 10:  # '\n'
                            total_lines += 1
                            _process_add_line(bytes(line_buf), state)
                            line_buf.clear()
                            line_discarding = False
                            if total_lines >= MAX_ADD_LINES:
                                output_capped = True
                                break
                        elif not line_discarding:
                            if len(line_buf) < MAX_ADD_LINE_BYTES:
                                line_buf.append(byte)
                            else:
                                line_discarding = True
            elif proc.poll() is not None:
                try:
                    tail = os.read(child_out_fd, 4096)
                except OSError:
                    tail = b""
                if not tail:
                    if line_buf and not output_capped:
                        _process_add_line(bytes(line_buf), state)
                        line_buf.clear()
                    break
                if not output_capped:
                    for byte in tail:
                        total_bytes += 1
                        if total_bytes > MAX_ADD_TOTAL_BYTES:
                            output_capped = True
                            break
                        if byte == 10:
                            total_lines += 1
                            _process_add_line(bytes(line_buf), state)
                            line_buf.clear()
                            line_discarding = False
                            if total_lines >= MAX_ADD_LINES:
                                output_capped = True
                                break
                        elif not line_discarding and len(line_buf) < MAX_ADD_LINE_BYTES:
                            line_buf.append(byte)
                        elif not line_discarding:
                            line_discarding = True

        while cancelled["signum"] == 0:
            try:
                return proc.wait(timeout=0.1)
            except subprocess.TimeoutExpired:
                continue

        if not pg_terminated:
            _terminate_process_group(proc)
            pg_terminated = True
        return 128 + cancelled["signum"]
    finally:
        try:
            if proc is not None and not pg_terminated and (cancelled["signum"] != 0 or proc.poll() is None or _pgroup_alive(proc.pid)):
                _terminate_process_group(proc)
            if proc is not None:
                for stream in (proc.stdin, proc.stdout):
                    if stream is not None:
                        try:
                            stream.close()
                        except OSError:
                            pass
        finally:
            signal.signal(signal.SIGTERM, prev_term)
            signal.signal(signal.SIGINT, prev_int)


def main(argv):
    if len(argv) < 2:
        return 2
    sub = argv[1]
    rest = argv[2:]
    if sub == "probe":
        return cmd_probe()
    if sub == "read-state":
        return cmd_read_state(rest)
    if sub == "write-order":
        return cmd_write_order(rest)
    if sub == "sync-snapshots":
        return cmd_sync_snapshots(rest)
    if sub == "run-update":
        return cmd_run_update(rest)
    if sub == "run-account-action":
        return cmd_run_account_action(rest)
    if sub == "run-check":
        return cmd_run_check()
    if sub == "run-add":
        return cmd_run_add(rest)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
