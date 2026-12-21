#!/usr/bin/env python3
"""One-shot MPD RPC, artwork, and bridge-correlation operations for Corner v1.3.0.

Loaded lazily by `music/mpd_client.py` only for `call` and `art` invocations so
the long-lived visibility-scoped `watch` process avoids parsing/compiling unused
RPC handlers and stays well within the `< 20 MiB` RSS budget (REQ-PERF-02).
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import ipaddress
import json
import math
import os
import re
import secrets
import select
import signal
import socket
import stat
import struct
import subprocess
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

if __package__:
    from . import mpd_client as _core
else:
    import mpd_client as _core

_SKIP_EXPORT = frozenset({
    "__name__", "__doc__", "__package__", "__loader__", "__spec__",
    "__file__", "__cached__", "__builtins__", "__getattr__",
    "_OPS_MODULE", "_load_ops", "cmd_call", "cmd_art", "build_arg_parser", "main",
})
for _k, _v in vars(_core).items():
    if _k not in _SKIP_EXPORT:
        globals().setdefault(_k, _v)


MAX_STDIN_URI_JSON_BYTES = 16 * 1024
MAX_STDIN_URIS_JSON_BYTES = 2 * 1024 * 1024


def _read_stdin_json_object(max_bytes: int, label: str = "stdin payload") -> Dict[str, Any]:
    """Read a single newline-terminated JSON object from stdin with a hard byte bound."""
    limit = max(64, int(max_bytes))
    try:
        raw = sys.stdin.buffer.readline(limit + 1)
    except OSError as exc:
        raise MpdProtocolError("invalid_argument", f"Failed to read {label}: {exc}") from exc
    if not raw:
        raise MpdProtocolError("invalid_argument", f"Missing {label} on stdin")
    if len(raw) > limit:
        raise MpdProtocolError("invalid_argument", f"{label} exceeds maximum byte limit")
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise MpdProtocolError("invalid_argument", f"Invalid UTF-8 in {label}") from exc
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError) as exc:
        raise MpdProtocolError("invalid_argument", f"Invalid JSON in {label}") from exc
    if not isinstance(parsed, dict):
        raise MpdProtocolError("invalid_argument", f"{label} must be a JSON object")
    return parsed


def _read_stdin_uris() -> List[str]:
    obj = _read_stdin_json_object(MAX_STDIN_URIS_JSON_BYTES, "URI batch")
    raw_uris = obj.get("uris")
    if not isinstance(raw_uris, list) or not all(isinstance(u, str) for u in raw_uris):
        raise MpdProtocolError("invalid_argument", "stdin URI batch must contain a string 'uris' list")
    return validate_uri_batch(raw_uris)


def _read_stdin_single_uri() -> str:
    obj = _read_stdin_json_object(MAX_STDIN_URI_JSON_BYTES, "artwork URI")
    raw_uri = obj.get("uri")
    if not isinstance(raw_uri, str):
        raise MpdProtocolError("invalid_argument", "stdin artwork payload must contain a string 'uri'")
    return validate_mpd_identifier(raw_uri, "Track URI", allow_empty=False)


def _write_call_json(payload: Dict[str, Any], max_bytes: int) -> bool:
    orig_outcome = payload.get("outcome", "failed")
    # Never downgrade a completed, partially completed, or unknown mutation
    # into a definitive "failed" outcome solely because its JSON reply overflowed.
    if orig_outcome == "partial":
        fallback_outcome = "partial"
    elif orig_outcome in ("ok", "unknown"):
        fallback_outcome = "unknown"
    else:
        fallback_outcome = "failed"

    minimal_fb: Dict[str, Any] = {
        "ok": False,
        "outcome": fallback_outcome,
        "code": "response_too_large",
        "retrySafe": False,
    }
    if "completedCount" in payload:
        minimal_fb["completedCount"] = payload["completedCount"]

    detailed_fb: Dict[str, Any] = {
        "ok": False,
        "outcome": fallback_outcome,
        "code": "response_too_large",
        "error": "Serialized MPD reply exceeded maximum byte limit",
        "retrySafe": False,
        "endpoint": payload.get("endpoint"),
        "connectionGeneration": payload.get("connectionGeneration"),
    }
    if "completedCount" in payload:
        detailed_fb["completedCount"] = payload["completedCount"]
    if payload.get("failedIndex") is not None:
        detailed_fb["failedIndex"] = payload["failedIndex"]

    encoded, within_limit = _serialize_bounded_json(payload, max_bytes, minimal_fb, detailed_fb)
    sys.stdout.buffer.write(encoded)
    sys.stdout.buffer.flush()
    return within_limit


def validate_playlist_name(raw_name: Any) -> str:
    """Validate an MPD stored playlist name."""
    if not isinstance(raw_name, str):
        raise MpdProtocolError("invalid_playlist_name", "Playlist name must be a string")
    if _has_control_chars(raw_name):
        raise MpdProtocolError("invalid_playlist_name", "Playlist name cannot contain control characters")
    if "/" in raw_name or "\\" in raw_name:
        raise MpdProtocolError("invalid_playlist_name", "Playlist name cannot contain path separators")
    trimmed = raw_name.strip()
    if not trimmed:
        raise MpdProtocolError("invalid_playlist_name", "Playlist name cannot be empty")
    if len(trimmed) > MAX_PLAYLIST_NAME_LEN:
        raise MpdProtocolError(
            "invalid_playlist_name",
            f"Playlist name cannot exceed {MAX_PLAYLIST_NAME_LEN} characters",
        )
    if trimmed in (".", ".."):
        raise MpdProtocolError("invalid_playlist_name", "Playlist name cannot be '.' or '..'")
    return trimmed


def validate_existing_playlist_name(raw_name: Any) -> str:
    """Validate an existing MPD stored playlist identifier WITHOUT trimming or truncating it.

    Preserves exact operational identity for playlists already returned by MPD
    `listplaylists` (including leading/trailing whitespace or long names) while
    still rejecting control characters, path separators, '.', '..', and oversized inputs.
    """
    if not isinstance(raw_name, str):
        raise MpdProtocolError("invalid_playlist_name", "Playlist name must be a string")
    if not raw_name:
        raise MpdProtocolError("invalid_playlist_name", "Playlist name cannot be empty")
    if len(raw_name) > MAX_MPD_IDENTIFIER_LEN:
        raise MpdProtocolError(
            "invalid_playlist_name",
            f"Playlist name exceeds {MAX_MPD_IDENTIFIER_LEN} characters",
        )
    if "\x00" in raw_name or "\r" in raw_name or "\n" in raw_name:
        raise MpdProtocolError("invalid_playlist_name", "Playlist name cannot contain control characters")
    if "/" in raw_name or "\\" in raw_name:
        raise MpdProtocolError("invalid_playlist_name", "Playlist name cannot contain path separators")
    if raw_name in (".", ".."):
        raise MpdProtocolError("invalid_playlist_name", "Playlist name cannot be '.' or '..'")
    return raw_name


def compute_playlist_fingerprint(uris: Sequence[str]) -> str:
    """Compute an unambiguous SHA-256 fingerprint of an entire ordered URI list.

    Length-prefixes every UTF-8 URI so order, count, duplicates, and entries
    outside any visible UI page all determine the resulting digest.
    """
    h = hashlib.sha256()
    h.update(f"v1:{len(uris)}\n".encode("ascii"))
    for u in uris:
        b = str(u).encode("utf-8")
        h.update(f"{len(b)}:".encode("ascii"))
        h.update(b)
        h.update(b"\n")
    return h.hexdigest()


def validate_playlist_fingerprint(raw_fp: Any) -> str:
    if not isinstance(raw_fp, str) or not PLAYLIST_FINGERPRINT_RE.fullmatch(raw_fp):
        raise MpdProtocolError(
            "invalid_fingerprint",
            "Missing or invalid playlist content fingerprint",
        )
    return raw_fp


def validate_uri_batch(uris: Sequence[Any]) -> List[str]:
    """Validate 1..500 MPD track URIs without ever silently truncating."""
    if not uris:
        raise MpdProtocolError("empty_selection", "No tracks specified")
    if len(uris) > MAX_BATCH_COMMANDS:
        raise MpdProtocolError(
            "batch_limit_exceeded",
            f"Selection has {len(uris)} tracks, exceeding the {MAX_BATCH_COMMANDS}-track batch limit; no tracks were added",
        )
    cleaned: List[str] = []
    for uri in uris:
        if not isinstance(uri, str) or not uri:
            raise MpdProtocolError("invalid_argument", "Track URI must be a non-empty string")
        if len(uri) > MAX_MPD_IDENTIFIER_LEN:
            raise MpdProtocolError("invalid_argument", f"Track URI exceeds {MAX_MPD_IDENTIFIER_LEN} characters")
        if "\x00" in uri or "\r" in uri or "\n" in uri:
            raise MpdProtocolError("invalid_argument", "Track URI contains forbidden control characters")
        cleaned.append(uri)
    return cleaned


def compute_shuffle_priorities(max_existing_prio: int, count: int) -> Tuple[List[int], bool]:
    """Compute Play Next `prioid` priorities under random=1 per Section 8.2 (DEC-03).

    Preserves all existing track priorities without mutating them.
    Returns (priorities_list, ceiling_reached_bool).
    """
    if count <= 0:
        return [], False
    base = max(0, min(255, int(max_existing_prio)))
    if count == 1:
        target = min(255, base + 1)
        return [target], (base >= 255)
    if base + count <= 255:
        return [base + count - i for i in range(count)], False
    return [255] * count, True


def _parse_addid_line(lines: Sequence[str]) -> Optional[int]:
    kv = parse_kv_pairs(lines)
    raw = kv.get("Id")
    if raw is None:
        return None
    try:
        val = int(raw, 10)
        return val if val >= 0 else None
    except ValueError:
        return None


def _extract_addid_ids(results: Sequence[Sequence[str]]) -> List[int]:
    ids: List[int] = []
    for lines in results:
        sid = _parse_addid_line(lines)
        if sid is not None:
            ids.append(sid)
    return ids


def _check_preflight_insertion(
    status: Dict[str, Any],
    expected_playlist: Optional[int],
    expected_song_id: Optional[int],
    expected_state: Optional[str],
) -> Optional[str]:
    """Verify current song ID, playback state, and queue revision before insertion.

    Per Section 8.3:
    - If state or current song ID changed externally, abort conservatively (`stale_queue`).
    - When stopped/no active song (or when expected_song_id was not supplied), a
      queue revision (`status.playlist`) mismatch also aborts conservatively.
    - When playing/paused with matching song ID and state, insertion anchors at
      the freshly read `status.song + 1` even if unrelated queue entries shifted.
    """
    if expected_state is not None and status["state"] != expected_state:
        return "Playback state changed externally; refreshed."
    if expected_song_id is not None:
        if status["songId"] != expected_song_id:
            return "Current track changed externally; refreshed."
        if expected_song_id >= 0 and status["state"] in ("play", "pause") and status["songPos"] < 0:
            return "Queue changed externally; refreshed."
    if expected_playlist is not None and expected_playlist >= 0:
        if expected_song_id is None or status["songId"] < 0 or status["state"] == "stop":
            if status["playlistVersion"] != expected_playlist:
                return "Queue changed externally; refreshed."
    return None


def _read_max_existing_prio(
    conn: MpdConnection,
    playlist_length: int,
    timeout: float,
    max_bytes: int,
    max_pages: int = MAX_PRIO_SCAN_PAGES,
) -> Tuple[int, bool, int]:
    """Inspect existing queue `Prio` values in bounded windows without modifying them.

    Returns `(max_prio, scan_complete, scanned_count)`.
    `scan_complete` is True when all queue entries were inspected OR when
    `max_prio == 255` (the absolute MPD priority ceiling) has already been observed.
    """
    if playlist_length <= 0:
        return 0, True, 0
    page_cap = max(1, min(MAX_PRIO_SCAN_PAGES, int(max_pages)))
    max_prio = 0
    start = 0
    pages = 0
    while start < playlist_length and pages < page_cap:
        end = min(playlist_length, start + MAX_QUEUE_PAGE_SIZE)
        lines = conn.execute("playlistinfo", (f"{start}:{end}",), timeout=timeout, max_bytes=max_bytes)
        for line in lines:
            if line.startswith("Prio: "):
                try:
                    val = int(line[6:].strip(), 10)
                    if val > max_prio:
                        max_prio = min(255, val)
                        if max_prio >= 255:
                            return 255, True, end
                except ValueError:
                    pass
        start = end
        pages += 1
    scanned = min(start, playlist_length)
    return max_prio, (scanned >= playlist_length), scanned


def op_queue(
    conn: MpdConnection,
    start: int,
    limit: int,
    timeout: float,
    max_bytes: int,
) -> Dict[str, Any]:
    """Fetch a bounded `playlistinfo start:end` queue page with revision consistency verification.

    Queries `status` before and after `playlistinfo` and rejects inconsistent
    snapshots (`inconsistent_queue_snapshot`) if the queue revision, length, or
    returned window count changed during retrieval. Intentionally omits playback
    `status`/`currentSong` from the reply so delayed queue queries cannot
    overwrite newer real-time playback state delivered by the idle watcher.
    """
    if start < 0:
        raise MpdProtocolError("invalid_argument", "Queue start offset must be non-negative")
    if limit < 1 or limit > MAX_QUEUE_PAGE_SIZE:
        raise MpdProtocolError(
            "invalid_argument",
            f"Queue page size must be between 1 and {MAX_QUEUE_PAGE_SIZE}",
        )
    st_before = normalize_status(parse_kv_pairs(conn.execute("status", timeout=timeout)), secret=conn._secret())
    total = st_before["playlistLength"]
    eff_start = start
    if eff_start >= total and total > 0:
        eff_start = ((total - 1) // limit) * limit
    elif total == 0:
        eff_start = 0
    eff_end = min(total, eff_start + limit)
    items: List[Dict[str, Any]] = []
    if total > 0 and eff_start < eff_end:
        lines = conn.execute("playlistinfo", (f"{eff_start}:{eff_end}",), timeout=timeout, max_bytes=max_bytes)
        for rec in parse_records(lines, ("file",)):
            song = normalize_song(rec)
            if song is not None:
                items.append(song)
        st_after = normalize_status(parse_kv_pairs(conn.execute("status", timeout=timeout)), secret=conn._secret())
        expected_window_len = eff_end - eff_start
        if (
            st_after["playlistVersion"] != st_before["playlistVersion"]
            or st_after["playlistLength"] != st_before["playlistLength"]
            or len(items) != expected_window_len
        ):
            return {
                "ok": False,
                "outcome": "failed",
                "code": "inconsistent_queue_snapshot",
                "error": "Queue changed during retrieval",
                "playlistVersionBefore": st_before["playlistVersion"],
                "playlistVersionAfter": st_after["playlistVersion"],
                "retrySafe": True,
            }
    return {
        "ok": True,
        "outcome": "ok",
        "queue": {
            "playlistVersion": st_before["playlistVersion"],
            "totalLength": total,
            "start": eff_start,
            "end": eff_end,
            "hasMore": eff_end < total,
            "items": items,
        },
    }


def op_play_now(
    conn: MpdConnection,
    uris: Sequence[str],
    expected_playlist: Optional[int],
    expected_song_id: Optional[int],
    expected_state: Optional[str],
    timeout: float,
    max_bytes: int,
) -> Dict[str, Any]:
    """Implement Play Now queue insertion semantics.

    Preserves active random/repeat/single/consume modes. Never retries partial
    or unknown mutations.
    """
    clean_uris = validate_uri_batch(uris)
    st = normalize_status(parse_kv_pairs(conn.execute("status", timeout=timeout)), secret=conn._secret())
    stale_msg = _check_preflight_insertion(st, expected_playlist, expected_song_id, expected_state)
    if stale_msg is not None:
        return {
            "ok": False,
            "outcome": "failed",
            "code": "stale_queue",
            "error": stale_msg,
            "status": st,
            "completedCount": 0,
            "insertedIds": [],
            "retrySafe": False,
        }

    is_active = st["state"] in ("play", "pause") and st["songPos"] >= 0
    if len(clean_uris) == 1:
        uri = clean_uris[0]
        if is_active:
            add_args: Tuple[Any, ...] = (uri, "+0") if conn.protocol_version >= (0, 23, 0) else (uri, st["songPos"] + 1)
        elif st["playlistLength"] > 0:
            add_args = (uri, 0)
        else:
            add_args = (uri,)

        try:
            add_lines = conn.execute("addid", add_args, timeout=timeout, max_bytes=max_bytes)
        except MpdAckError as exc:
            return {
                "ok": False,
                "outcome": "failed",
                "code": "mpd_ack",
                "ackCode": exc.ack_code,
                "ackCommand": exc.ack_command,
                "completedCount": 0,
                "failedIndex": 0,
                "insertedIds": [],
                "error": _sanitize_error_text(exc.ack_message, secret=conn._secret()),
                "retrySafe": False,
            }
        except MpdUnknownOutcomeError as exc:
            return {
                "ok": False,
                "outcome": "unknown",
                "code": exc.code,
                "completedCount": 0,
                "failedIndex": None,
                "insertedIds": [],
                "error": _sanitize_error_text(exc.message, secret=conn._secret()),
                "retrySafe": False,
            }

        song_id = _parse_addid_line(add_lines)
        if song_id is None:
            return {
                "ok": False,
                "outcome": "unknown",
                "code": "missing_song_id",
                "completedCount": 1,
                "failedIndex": None,
                "insertedIds": [],
                "error": "MPD did not return an Id after addid",
                "retrySafe": False,
            }

        try:
            conn.execute("playid", (song_id,), timeout=timeout)
        except MpdAckError as exc:
            return {
                "ok": False,
                "outcome": "partial",
                "code": "mpd_ack",
                "ackCode": exc.ack_code,
                "ackCommand": exc.ack_command,
                "completedCount": 1,
                "failedIndex": 1,
                "insertedIds": [song_id],
                "error": _sanitize_error_text(exc.ack_message, secret=conn._secret()),
                "retrySafe": False,
            }
        except MpdUnknownOutcomeError as exc:
            return {
                "ok": False,
                "outcome": "unknown",
                "code": exc.code,
                "completedCount": 1,
                "failedIndex": None,
                "insertedIds": [song_id],
                "error": _sanitize_error_text(exc.message, secret=conn._secret()),
                "retrySafe": False,
            }

        return {
            "ok": True,
            "outcome": "ok",
            "completedCount": 2,
            "insertedIds": [song_id],
            "retrySafe": True,
        }

    # Multi-track selection (2..500 URIs)
    if is_active:
        base_pos = st["songPos"] + 1
        cmds: List[Tuple[str, Sequence[Any]]] = [("addid", (u, base_pos + i)) for i, u in enumerate(clean_uris)]
    elif st["playlistLength"] > 0:
        cmds = [("addid", (u, i)) for i, u in enumerate(clean_uris)]
    else:
        cmds = [("addid", (u,)) for u in clean_uris]

    batch_res = conn.execute_batch(cmds, timeout=timeout, max_bytes=max_bytes)
    inserted_ids = _extract_addid_ids(batch_res.get("results", []))
    if not batch_res.get("ok"):
        batch_res["insertedIds"] = inserted_ids
        batch_res.pop("results", None)
        return batch_res

    if len(inserted_ids) != len(clean_uris):
        return {
            "ok": False,
            "outcome": "unknown",
            "code": "missing_song_id",
            "completedCount": len(inserted_ids),
            "failedIndex": None,
            "insertedIds": inserted_ids,
            "error": "MPD did not return expected song IDs after batch addid",
            "retrySafe": False,
        }

    try:
        conn.execute("playid", (inserted_ids[0],), timeout=timeout)
    except MpdAckError as exc:
        return {
            "ok": False,
            "outcome": "partial",
            "code": "mpd_ack",
            "ackCode": exc.ack_code,
            "ackCommand": exc.ack_command,
            "completedCount": len(inserted_ids),
            "failedIndex": len(inserted_ids),
            "insertedIds": inserted_ids,
            "error": _sanitize_error_text(exc.ack_message, secret=conn._secret()),
            "retrySafe": False,
        }
    except MpdUnknownOutcomeError as exc:
        return {
            "ok": False,
            "outcome": "unknown",
            "code": exc.code,
            "completedCount": len(inserted_ids),
            "failedIndex": None,
            "insertedIds": inserted_ids,
            "error": _sanitize_error_text(exc.message, secret=conn._secret()),
            "retrySafe": False,
        }

    return {
        "ok": True,
        "outcome": "ok",
        "completedCount": len(inserted_ids) + 1,
        "insertedIds": inserted_ids,
        "retrySafe": True,
    }


def op_play_next(
    conn: MpdConnection,
    uris: Sequence[str],
    expected_playlist: Optional[int],
    expected_song_id: Optional[int],
    expected_state: Optional[str],
    timeout: float,
    max_bytes: int,
    max_prio_scan_pages: int = MAX_PRIO_SCAN_PAGES,
) -> Dict[str, Any]:
    """Implement single and multi-track Play Next (Section 8.2, DEC-03).

    Under random=1:
    - Discovers `prioid` capability and performs a bounded priority scan without
      altering existing track priorities.
    - Runs final insertion preflight AFTER capability discovery and priority
      inspection, immediately prior to `addid`, revalidating queue revision,
      playback mode, song ID, and playback state.
    - Explicitly reports incomplete priority inspection, priority-255 ceiling,
      and unsupported `prioid` without claiming strict ordering when unknown.
    """
    clean_uris = validate_uri_batch(uris)
    st_initial = normalize_status(parse_kv_pairs(conn.execute("status", timeout=timeout)), secret=conn._secret())
    stale_msg = _check_preflight_insertion(st_initial, expected_playlist, expected_song_id, expected_state)
    if stale_msg is not None:
        return {
            "ok": False,
            "outcome": "failed",
            "code": "stale_queue",
            "error": stale_msg,
            "status": st_initial,
            "completedCount": 0,
            "insertedIds": [],
            "retrySafe": False,
        }

    prioid_supported = False
    max_existing_prio = 0
    scan_complete = True
    scanned_count = 0
    st = st_initial

    if st_initial["random"]:
        try:
            cmd_lines = conn.execute("commands", timeout=timeout)
            prioid_supported = "prioid" in set(parse_list_values(cmd_lines, "command"))
        except MpdAckError:
            prioid_supported = False

        if prioid_supported:
            max_existing_prio, scan_complete, scanned_count = _read_max_existing_prio(
                conn,
                st_initial["playlistLength"],
                timeout=timeout,
                max_bytes=max_bytes,
                max_pages=max_prio_scan_pages,
            )

        # Final preflight immediately before mutation dispatch (after commands + priority scan).
        st = normalize_status(parse_kv_pairs(conn.execute("status", timeout=timeout)), secret=conn._secret())
        final_stale_msg = _check_preflight_insertion(st, expected_playlist, expected_song_id, expected_state)
        if final_stale_msg is not None:
            return {
                "ok": False,
                "outcome": "failed",
                "code": "stale_queue",
                "error": final_stale_msg,
                "status": st,
                "completedCount": 0,
                "insertedIds": [],
                "retrySafe": False,
            }
        if st["random"] != st_initial["random"]:
            return {
                "ok": False,
                "outcome": "failed",
                "code": "stale_queue",
                "error": "Playback mode changed externally; refreshed.",
                "status": st,
                "completedCount": 0,
                "insertedIds": [],
                "retrySafe": False,
            }
        if prioid_supported and (
            st["playlistVersion"] != st_initial["playlistVersion"]
            or st["playlistLength"] != st_initial["playlistLength"]
        ):
            return {
                "ok": False,
                "outcome": "failed",
                "code": "stale_queue",
                "error": "Queue changed during priority inspection; refreshed.",
                "status": st,
                "completedCount": 0,
                "insertedIds": [],
                "retrySafe": False,
            }

    use_prioid = bool(st["random"] and prioid_supported)

    is_active = st["state"] in ("play", "pause") and st["songPos"] >= 0
    if is_active:
        if len(clean_uris) == 1 and conn.protocol_version >= (0, 23, 0):
            cmds: List[Tuple[str, Sequence[Any]]] = [("addid", (clean_uris[0], "+0"))]
        else:
            base_pos = st["songPos"] + 1
            cmds = [("addid", (u, base_pos + i)) for i, u in enumerate(clean_uris)]
    elif st["playlistLength"] > 0:
        cmds = [("addid", (u, i)) for i, u in enumerate(clean_uris)]
    else:
        cmds = [("addid", (u,)) for u in clean_uris]

    if len(cmds) == 1:
        try:
            add_lines = conn.execute(cmds[0][0], cmds[0][1], timeout=timeout, max_bytes=max_bytes)
        except MpdAckError as exc:
            return {
                "ok": False,
                "outcome": "failed",
                "code": "mpd_ack",
                "ackCode": exc.ack_code,
                "ackCommand": exc.ack_command,
                "completedCount": 0,
                "failedIndex": 0,
                "insertedIds": [],
                "error": _sanitize_error_text(exc.ack_message, secret=conn._secret()),
                "retrySafe": False,
            }
        except MpdUnknownOutcomeError as exc:
            return {
                "ok": False,
                "outcome": "unknown",
                "code": exc.code,
                "completedCount": 0,
                "failedIndex": None,
                "insertedIds": [],
                "error": _sanitize_error_text(exc.message, secret=conn._secret()),
                "retrySafe": False,
            }
        sid = _parse_addid_line(add_lines)
        inserted_ids = [sid] if sid is not None else []
        add_completed = 1
    else:
        batch_res = conn.execute_batch(cmds, timeout=timeout, max_bytes=max_bytes)
        inserted_ids = _extract_addid_ids(batch_res.get("results", []))
        if not batch_res.get("ok"):
            batch_res["insertedIds"] = inserted_ids
            batch_res.pop("results", None)
            return batch_res
        add_completed = len(inserted_ids)

    if len(inserted_ids) != len(clean_uris):
        return {
            "ok": False,
            "outcome": "unknown",
            "code": "missing_song_id",
            "completedCount": add_completed,
            "failedIndex": None,
            "insertedIds": inserted_ids,
            "error": "MPD did not return expected song IDs after addid",
            "retrySafe": False,
        }

    assigned_priorities: List[int] = []
    ceiling_reached = False
    prio_completed = 0
    shuffle_status = "not_applicable"
    strict_guaranteed = True
    warning = ""

    if st["random"] and not prioid_supported:
        shuffle_status = "unsupported"
        strict_guaranteed = False
        warning = "Added to queue, but MPD does not permit prioid; shuffle playback order cannot be prioritized."
    elif use_prioid and inserted_ids:
        assigned_priorities, ceiling_reached = compute_shuffle_priorities(max_existing_prio, len(inserted_ids))
        if ceiling_reached and len(inserted_ids) > 1 and all(p == 255 for p in assigned_priorities):
            prio_cmds: List[Tuple[str, Sequence[Any]]] = [
                ("prioid", (255, *inserted_ids[i : i + PRIOID_CHUNK_SIZE]))
                for i in range(0, len(inserted_ids), PRIOID_CHUNK_SIZE)
            ]
        else:
            prio_cmds = [("prioid", (prio, sid)) for prio, sid in zip(assigned_priorities, inserted_ids)]

        if len(prio_cmds) == 1:
            try:
                conn.execute(prio_cmds[0][0], prio_cmds[0][1], timeout=timeout)
                prio_completed = 1
            except MpdAckError as exc:
                return {
                    "ok": False,
                    "outcome": "partial",
                    "code": "mpd_ack",
                    "ackCode": exc.ack_code,
                    "ackCommand": exc.ack_command,
                    "completedCount": add_completed,
                    "failedIndex": add_completed,
                    "insertedIds": inserted_ids,
                    "error": _sanitize_error_text(exc.ack_message, secret=conn._secret()),
                    "retrySafe": False,
                }
            except MpdUnknownOutcomeError as exc:
                return {
                    "ok": False,
                    "outcome": "unknown",
                    "code": exc.code,
                    "completedCount": add_completed,
                    "failedIndex": None,
                    "insertedIds": inserted_ids,
                    "error": _sanitize_error_text(exc.message, secret=conn._secret()),
                    "retrySafe": False,
                }
        else:
            pbatch = conn.execute_batch(prio_cmds, timeout=timeout, max_bytes=max_bytes)
            if not pbatch.get("ok"):
                p_done = int(pbatch.get("completedCount", 0))
                p_outcome = "unknown" if pbatch.get("outcome") == "unknown" else "partial"
                return {
                    "ok": False,
                    "outcome": p_outcome,
                    "code": pbatch.get("code", "mpd_ack"),
                    "ackCode": pbatch.get("ackCode"),
                    "ackCommand": pbatch.get("ackCommand"),
                    "completedCount": add_completed + p_done,
                    "failedIndex": (add_completed + int(pbatch["failedIndex"])) if pbatch.get("failedIndex") is not None else None,
                    "insertedIds": inserted_ids,
                    "error": pbatch.get("error", "Failed to assign shuffle priorities"),
                    "retrySafe": False,
                }
            prio_completed = int(pbatch.get("completedCount", 0))

        if ceiling_reached:
            shuffle_status = "ceiling_reached"
            strict_guaranteed = False
            warning = "Added to Play Next (shuffle priority ceiling 255 reached; strict ordering among priority-255 tracks cannot be guaranteed)."
        elif not scan_complete:
            shuffle_status = "incomplete_scan"
            strict_guaranteed = False
            warning = (
                f"Added to Play Next, but queue exceeded the bounded priority inspection limit "
                f"({scanned_count} of {st['playlistLength']} tracks scanned); strict shuffle ordering cannot be guaranteed."
            )
        else:
            shuffle_status = "prioritized"
            strict_guaranteed = True

    return {
        "ok": True,
        "outcome": "ok",
        "completedCount": add_completed + prio_completed,
        "insertedIds": inserted_ids,
        "assignedPriorities": assigned_priorities,
        "prioidSupported": prioid_supported if st["random"] else True,
        "priorityCeilingReached": ceiling_reached,
        "priorityScanIncomplete": bool(use_prioid and not scan_complete and not ceiling_reached),
        "strictOrderGuaranteed": strict_guaranteed,
        "shufflePriorityStatus": shuffle_status,
        "warning": warning,
        "retrySafe": True,
    }


def op_append(
    conn: MpdConnection,
    uris: Sequence[str],
    timeout: float,
    max_bytes: int,
) -> Dict[str, Any]:
    """Append 1..500 URIs to the end of the queue without affecting playback."""
    clean_uris = validate_uri_batch(uris)
    if len(clean_uris) == 1:
        try:
            lines = conn.execute("addid", (clean_uris[0],), timeout=timeout, max_bytes=max_bytes)
        except MpdAckError as exc:
            return {
                "ok": False,
                "outcome": "failed",
                "code": "mpd_ack",
                "ackCode": exc.ack_code,
                "ackCommand": exc.ack_command,
                "completedCount": 0,
                "failedIndex": 0,
                "insertedIds": [],
                "error": _sanitize_error_text(exc.ack_message, secret=conn._secret()),
                "retrySafe": False,
            }
        except MpdUnknownOutcomeError as exc:
            return {
                "ok": False,
                "outcome": "unknown",
                "code": exc.code,
                "completedCount": 0,
                "failedIndex": None,
                "insertedIds": [],
                "error": _sanitize_error_text(exc.message, secret=conn._secret()),
                "retrySafe": False,
            }
        sid = _parse_addid_line(lines)
        return {
            "ok": True,
            "outcome": "ok",
            "completedCount": 1,
            "insertedIds": [sid] if sid is not None else [],
            "retrySafe": True,
        }

    cmds: List[Tuple[str, Sequence[Any]]] = [("addid", (u,)) for u in clean_uris]
    batch_res = conn.execute_batch(cmds, timeout=timeout, max_bytes=max_bytes)
    inserted_ids = _extract_addid_ids(batch_res.get("results", []))
    batch_res["insertedIds"] = inserted_ids
    batch_res.pop("results", None)
    return batch_res


def op_reorder(
    conn: MpdConnection,
    song_id: int,
    target_pos: int,
    expected_playlist: int,
    timeout: float,
) -> Dict[str, Any]:
    """Reorder a queue item via `moveid` with pre-flight `status.playlist` guard."""
    if song_id < 0 or target_pos < 0 or expected_playlist < 0:
        raise MpdProtocolError("invalid_argument", "Invalid reorder arguments")
    st = normalize_status(parse_kv_pairs(conn.execute("status", timeout=timeout)), secret=conn._secret())
    if st["playlistVersion"] != expected_playlist or target_pos >= st["playlistLength"]:
        return {
            "ok": False,
            "outcome": "failed",
            "code": "stale_queue",
            "error": "Queue changed externally; refreshed.",
            "status": st,
            "completedCount": 0,
            "retrySafe": False,
        }
    try:
        conn.execute("moveid", (song_id, target_pos), timeout=timeout)
    except MpdAckError as exc:
        code = "no_such_song" if exc.ack_code == 50 else "mpd_ack"
        return {
            "ok": False,
            "outcome": "failed",
            "code": code,
            "ackCode": exc.ack_code,
            "ackCommand": exc.ack_command,
            "completedCount": 0,
            "error": _sanitize_error_text(exc.ack_message, secret=conn._secret()),
            "retrySafe": False,
        }
    return {
        "ok": True,
        "outcome": "ok",
        "completedCount": 1,
        "retrySafe": True,
    }


def op_save_queue(
    conn: MpdConnection,
    raw_name: str,
    replace: bool,
    timeout: float,
) -> Dict[str, Any]:
    """Save the current queue as a stored playlist per Section 8.4.

    Uses native `save <name> replace` ONLY when supported by MPD 0.24+.
    NEVER performs destructive `rm` + `save` fallback.
    """
    name = validate_playlist_name(raw_name)
    cap_info = conn.probe_capabilities()
    caps = cap_info["capabilities"]
    if not caps.get("save", False):
        return {
            "ok": False,
            "outcome": "failed",
            "code": "unsupported",
            "error": "MPD server does not permit saving playlists",
            "playlistName": name,
            "canReplace": False,
            "retrySafe": False,
        }

    can_native_replace = bool(caps.get("saveReplace", False))
    existing_names: set[str] = set()
    if caps.get("listplaylists", False):
        try:
            pl_lines = conn.execute("listplaylists", timeout=timeout)
            existing_names = set(parse_list_values(pl_lines, "playlist"))
        except MpdAckError:
            existing_names = set()

    if name in existing_names:
        if not can_native_replace:
            return {
                "ok": False,
                "outcome": "failed",
                "code": "replace_unsupported",
                "canReplace": False,
                "playlistName": name,
                "error": f"Playlist '{name}' already exists. Enter a different name (in-place replacement requires MPD 0.24+).",
                "retrySafe": False,
            }
        if not replace:
            return {
                "ok": False,
                "outcome": "failed",
                "code": "playlist_exists",
                "canReplace": True,
                "playlistName": name,
                "error": f"Playlist '{name}' already exists.",
                "retrySafe": False,
            }
        try:
            conn.execute("save", (name, "replace"), timeout=timeout)
        except MpdAckError as exc:
            if exc.ack_code == 2:
                return {
                    "ok": False,
                    "outcome": "failed",
                    "code": "replace_unsupported",
                    "canReplace": False,
                    "playlistName": name,
                    "ackCode": exc.ack_code,
                    "error": f"Playlist '{name}' already exists. Enter a different name (in-place replacement requires MPD 0.24+).",
                    "retrySafe": False,
                }
            raise
        return {
            "ok": True,
            "outcome": "ok",
            "playlistName": name,
            "replaced": True,
            "retrySafe": True,
        }

    # Not currently listed as existing; create safely (MPD >= 0.24 uses explicit `create`).
    save_args: Tuple[Any, ...] = (name, "create") if can_native_replace else (name,)
    if replace and can_native_replace:
        save_args = (name, "replace")
    try:
        conn.execute("save", save_args, timeout=timeout)
    except MpdAckError as exc:
        if exc.ack_code == 56:
            if can_native_replace:
                return {
                    "ok": False,
                    "outcome": "failed",
                    "code": "playlist_exists",
                    "canReplace": True,
                    "playlistName": name,
                    "ackCode": exc.ack_code,
                    "error": f"Playlist '{name}' already exists.",
                    "retrySafe": False,
                }
            return {
                "ok": False,
                "outcome": "failed",
                "code": "replace_unsupported",
                "canReplace": False,
                "playlistName": name,
                "ackCode": exc.ack_code,
                "error": f"Playlist '{name}' already exists. Enter a different name (in-place replacement requires MPD 0.24+).",
                "retrySafe": False,
            }
        if exc.ack_code == 2 and replace:
            return {
                "ok": False,
                "outcome": "failed",
                "code": "replace_unsupported",
                "canReplace": False,
                "playlistName": name,
                "ackCode": exc.ack_code,
                "error": f"Playlist '{name}' already exists. Enter a different name (in-place replacement requires MPD 0.24+).",
                "retrySafe": False,
            }
        raise
    return {
        "ok": True,
        "outcome": "ok",
        "playlistName": name,
        "replaced": bool(replace),
        "retrySafe": True,
    }


# ---------------------------------------------------------------------------
# Kernel-level MPD / MPRIS bridge correlation (Issue #1 / REQ-MPD-07)
# ---------------------------------------------------------------------------

def _validate_mpris_bus_name(bus_name: Any) -> str:
    if not isinstance(bus_name, str):
        raise MpdProtocolError("invalid_bus_name", "MPRIS bus name must be a string")
    cleaned = bus_name.strip()
    if (
        not cleaned
        or len(cleaned) > MAX_MPRIS_BUS_NAME_LEN
        or _has_control_chars(cleaned)
        or not MPRIS_BUS_NAME_RE.fullmatch(cleaned)
    ):
        raise MpdProtocolError("invalid_bus_name", "Invalid MPRIS D-Bus name")
    return cleaned


def _parse_busctl_pid_output(stdout: str) -> Optional[int]:
    m = re.fullmatch(r"u\s+(\d+)", str(stdout or "").strip())
    if not m:
        return None
    pid = int(m.group(1), 10)
    return pid if pid > 0 else None


def _parse_busctl_owner_output(stdout: str) -> Optional[str]:
    m = re.fullmatch(r's\s+"([^"]+)"', str(stdout or "").strip())
    if not m:
        return None
    owner = m.group(1).strip()
    if not owner or len(owner) > MAX_DBUS_OWNER_LEN or not DBUS_UNIQUE_OWNER_RE.fullmatch(owner):
        return None
    return owner


def _resolve_dbus_bus_owner(bus_name: str, timeout: float = 2.0) -> Optional[str]:
    try:
        proc = subprocess.run(
            [
                "busctl",
                "--user",
                "call",
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "GetNameOwner",
                "s",
                bus_name,
            ],
            capture_output=True,
            text=True,
            timeout=max(0.2, min(2.0, float(timeout))),
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return _parse_busctl_owner_output(proc.stdout)


def _resolve_dbus_bus_pid(bus_name: str, timeout: float = 2.0) -> Optional[int]:
    try:
        proc = subprocess.run(
            [
                "busctl",
                "--user",
                "call",
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "GetConnectionUnixProcessID",
                "s",
                bus_name,
            ],
            capture_output=True,
            text=True,
            timeout=max(0.2, min(2.0, float(timeout))),
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return _parse_busctl_pid_output(proc.stdout)


def _read_bounded_proc_text(path: str, max_bytes: int = MAX_PROC_NET_BYTES) -> Tuple[str, bool, bool]:
    """Read a procfs text file with a strict byte ceiling; returns (text, truncated, ok)."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read(max_bytes + 1)
    except OSError:
        return "", False, False
    if len(raw) > max_bytes:
        return "", True, True
    return raw.decode("utf-8", errors="replace"), False, True


def _decode_proc_ip(hex_ip: str, ipv6: bool) -> Optional[str]:
    try:
        if not ipv6:
            if len(hex_ip) != 8:
                return None
            raw = struct.pack("=I", int(hex_ip, 16))
            return str(ipaddress.IPv4Address(raw))
        if len(hex_ip) != 32:
            return None
        words = [int(hex_ip[i : i + 8], 16) for i in range(0, 32, 8)]
        raw = struct.pack("=4I", *words)
        addr = ipaddress.IPv6Address(raw)
        if addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        return str(addr)
    except (ValueError, struct.error):
        return None


def _parse_proc_net_tcp_bounded(
    text: str, ipv6: bool, max_lines: int = MAX_PROC_NET_LINES
) -> Tuple[List[Dict[str, Any]], bool]:
    entries: List[Dict[str, Any]] = []
    truncated = False
    lines = text.splitlines()
    data_lines = lines[1:]
    if len(data_lines) > max_lines:
        truncated = True
        data_lines = data_lines[:max_lines]
    for line in data_lines:
        parts = line.split()
        if len(parts) < 10:
            continue
        local_raw = parts[1]
        rem_raw = parts[2]
        state = parts[3].upper()
        inode_raw = parts[9]
        if ":" not in local_raw or ":" not in rem_raw or not inode_raw.isdigit():
            continue
        l_hex, l_port_hex = local_raw.split(":", 1)
        r_hex, r_port_hex = rem_raw.split(":", 1)
        l_ip = _decode_proc_ip(l_hex, ipv6)
        r_ip = _decode_proc_ip(r_hex, ipv6)
        if l_ip is None or r_ip is None:
            continue
        try:
            l_port = int(l_port_hex, 16)
            r_port = int(r_port_hex, 16)
            inode = int(inode_raw, 10)
        except ValueError:
            continue
        if inode <= 0:
            continue
        entries.append(
            {
                "localIp": l_ip,
                "localPort": l_port,
                "remoteIp": r_ip,
                "remotePort": r_port,
                "state": state,
                "inode": inode,
                "ipv6": ipv6,
            }
        )
    return entries, truncated


def _parse_proc_net_tcp_text(text: str, ipv6: bool) -> List[Dict[str, Any]]:
    entries, _ = _parse_proc_net_tcp_bounded(text, ipv6=ipv6)
    return entries


def _parse_proc_net_unix_bounded(
    text: str, max_lines: int = MAX_PROC_NET_LINES
) -> Tuple[List[Dict[str, Any]], bool]:
    entries: List[Dict[str, Any]] = []
    truncated = False
    lines = text.splitlines()
    data_lines = lines[1:]
    if len(data_lines) > max_lines:
        truncated = True
        data_lines = data_lines[:max_lines]
    for line in data_lines:
        parts = line.split(None, 7)
        if len(parts) < 7 or not parts[6].isdigit():
            continue
        try:
            flags = int(parts[3], 16)
            state = int(parts[5], 16)
            inode = int(parts[6], 10)
        except ValueError:
            continue
        if inode <= 0:
            continue
        path = parts[7].strip() if len(parts) >= 8 else ""
        entries.append(
            {
                "flags": flags,
                "state": state,
                "inode": inode,
                "path": path,
            }
        )
    return entries, truncated


def _parse_proc_net_unix_text(text: str) -> List[Dict[str, Any]]:
    entries, _ = _parse_proc_net_unix_bounded(text)
    return entries


def _query_unix_sock_diag(timeout: float = 1.0) -> Tuple[Dict[int, int], Dict[int, str], bool]:
    """Query kernel NETLINK_SOCK_DIAG for AF_UNIX peer inodes and socket paths.

    Returns (peers, names, incomplete).
    """
    peers: Dict[int, int] = {}
    names: Dict[int, str] = {}
    if not hasattr(socket, "AF_NETLINK"):
        return peers, names, True
    NETLINK_SOCK_DIAG = 4
    SOCK_DIAG_BY_FAMILY = 20
    NLM_F_REQUEST = 1
    NLM_F_DUMP = 0x300
    NLMSG_DONE = 3
    NLMSG_ERROR = 2
    UDIAG_SHOW_NAME = 1
    UDIAG_SHOW_PEER = 4
    UNIX_DIAG_NAME = 0
    UNIX_DIAG_PEER = 2
    nl: Optional[socket.socket] = None
    incomplete = False
    try:
        nl = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, NETLINK_SOCK_DIAG)
        nl.settimeout(max(0.2, min(1.5, float(timeout))))
        req = struct.pack("=BBHIIIII", socket.AF_UNIX, 0, 0, 0xFFFFFFFF, 0, UDIAG_SHOW_NAME | UDIAG_SHOW_PEER, 0, 0)
        hdr = struct.pack("=IHHII", 16 + len(req), SOCK_DIAG_BY_FAMILY, NLM_F_REQUEST | NLM_F_DUMP, 1, 0)
        nl.send(hdr + req)
        done = False
        packets = 0
        entries_seen = 0
        while not done:
            if packets >= MAX_NETLINK_PACKETS:
                incomplete = True
                break
            packets += 1
            data = nl.recv(65536)
            if not data:
                incomplete = True
                break
            off = 0
            while off + 16 <= len(data):
                nlmsg_len, nlmsg_type, _flags, _seq, _pid = struct.unpack_from("=IHHII", data, off)
                if nlmsg_len < 16 or off + nlmsg_len > len(data):
                    incomplete = True
                    done = True
                    break
                if nlmsg_type == NLMSG_DONE:
                    done = True
                    break
                if nlmsg_type == NLMSG_ERROR:
                    incomplete = True
                    done = True
                    break
                if nlmsg_type == SOCK_DIAG_BY_FAMILY and nlmsg_len >= 32:
                    entries_seen += 1
                    if entries_seen > MAX_NETLINK_ENTRIES:
                        incomplete = True
                        done = True
                        break
                    _fam, _stype, _state, _pad, ino, _c0, _c1 = struct.unpack_from("=BBBBIII", data, off + 16)
                    aoff = off + 32
                    end = off + nlmsg_len
                    while aoff + 4 <= end:
                        rta_len, rta_type = struct.unpack_from("=HH", data, aoff)
                        if rta_len < 4 or aoff + rta_len > end:
                            break
                        val = data[aoff + 4 : aoff + rta_len]
                        if rta_type == UNIX_DIAG_PEER and len(val) >= 4:
                            peers[ino] = struct.unpack_from("=I", val, 0)[0]
                        elif rta_type == UNIX_DIAG_NAME:
                            names[ino] = val.rstrip(b"\x00").decode("utf-8", errors="replace")
                        aoff += (rta_len + 3) & ~3
                off += (nlmsg_len + 3) & ~3
    except OSError:
        return {}, {}, True
    finally:
        if nl is not None:
            try:
                nl.close()
            except OSError:
                pass
    return peers, names, incomplete


def _socket_inodes_for_pid(
    pid: int, proc_root: str = "/proc", max_fds: int = MAX_PROC_FDS_PER_PID
) -> Tuple[set[int], bool]:
    inodes: set[int] = set()
    truncated = False
    fd_dir = os.path.join(proc_root, str(pid), "fd")
    try:
        with os.scandir(fd_dir) as it:
            count = 0
            for entry in it:
                count += 1
                if count > max_fds:
                    truncated = True
                    break
                try:
                    target = os.readlink(entry.path)
                except OSError:
                    continue
                if target.startswith("socket:[") and target.endswith("]"):
                    inner = target[8:-1]
                    if inner.isdigit():
                        inodes.add(int(inner, 10))
    except OSError:
        return set(), False
    return inodes, truncated


def _map_inodes_to_pids(
    target_inodes: set[int],
    proc_root: str = "/proc",
    max_pids: int = MAX_PROC_PIDS_SCAN,
    max_fds_per_pid: int = MAX_PROC_FDS_PER_PID,
    max_total_fd_reads: int = MAX_TOTAL_FD_READS,
    deadline: Optional[float] = None,
) -> Tuple[Dict[int, set[int]], bool]:
    """Map target socket inodes to ALL readable owning PIDs within explicit caps.

    Scans all readable processes (rather than stopping on first match) so
    socket inodes shared across multiple PIDs (e.g. forked processes) are
    detected conservatively. Returns (inode_to_pids, incomplete).
    """
    found: Dict[int, set[int]] = {}
    if not target_inodes:
        return found, False
    incomplete = False
    total_fd_reads = 0
    try:
        with os.scandir(proc_root) as it:
            scanned = 0
            for entry in it:
                if not entry.name.isdigit():
                    continue
                if deadline is not None and time.monotonic() > deadline:
                    incomplete = True
                    break
                scanned += 1
                if scanned > max_pids:
                    incomplete = True
                    break
                pid = int(entry.name, 10)
                fd_dir = os.path.join(entry.path, "fd")
                try:
                    with os.scandir(fd_dir) as fds:
                        fd_count = 0
                        for fd_entry in fds:
                            fd_count += 1
                            if fd_count > max_fds_per_pid:
                                incomplete = True
                                break
                            total_fd_reads += 1
                            if total_fd_reads > max_total_fd_reads:
                                incomplete = True
                                break
                            try:
                                target = os.readlink(fd_entry.path)
                            except OSError:
                                continue
                            if target.startswith("socket:[") and target.endswith("]"):
                                inner = target[8:-1]
                                if inner.isdigit():
                                    ino = int(inner, 10)
                                    if ino in target_inodes:
                                        found.setdefault(ino, set()).add(pid)
                except OSError:
                    continue
                if incomplete:
                    break
    except OSError:
        return found, True
    return found, incomplete


def _normalize_ip_str(host: str) -> str:
    try:
        addr = ipaddress.ip_address(host)
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        return str(addr)
    except ValueError:
        return host.lower()


def _is_loopback_ip(host: str) -> bool:
    try:
        addr = ipaddress.ip_address(host)
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
            return addr.ipv4_mapped.is_loopback
        return addr.is_loopback
    except ValueError:
        return False


def _plausible_tcp_listener_inodes(tcp_entries: Sequence[Dict[str, Any]], host: str, port: int) -> set[int]:
    """Return ALL TCP LISTEN inodes that could plausibly accept connections to (host, port)."""
    norm_host = _normalize_ip_str(host)
    is_v4 = "." in norm_host
    plausible: set[int] = set()
    for row in tcp_entries:
        if row.get("state") != "0A" or row.get("localPort") != port:
            continue
        lip = _normalize_ip_str(str(row.get("localIp", "")))
        ino = int(row.get("inode", 0))
        if ino <= 0:
            continue
        if lip == norm_host:
            plausible.add(ino)
        elif is_v4 and lip in ("0.0.0.0", "::"):
            plausible.add(ino)
        elif not is_v4 and lip == "::":
            plausible.add(ino)
    return plausible


def _canonical_unix_path(path: str) -> str:
    if not path or not path.startswith("/"):
        return ""
    try:
        return os.path.realpath(path)
    except OSError:
        return path


def _normalize_inode_owner_map(inode_to_pid: Dict[int, Any]) -> Dict[int, set[int]]:
    out: Dict[int, set[int]] = {}
    for ino, val in inode_to_pid.items():
        if isinstance(val, int) and val > 0:
            out[int(ino)] = {val}
        elif isinstance(val, (set, frozenset, list, tuple)):
            clean = {int(p) for p in val if isinstance(p, int) and p > 0}
            if clean:
                out[int(ino)] = clean
    return out


def _reciprocal_established_inodes(
    tcp_entries: Sequence[Dict[str, Any]], bridge_inodes: set[int]
) -> Dict[int, set[int]]:
    """Map each bridge ESTABLISHED TCP inode to its reciprocal server ESTABLISHED socket inode(s)."""
    established_by_tuple: Dict[Tuple[str, int, str, int], set[int]] = {}
    for row in tcp_entries:
        if row.get("state") != "01":
            continue
        ino = int(row.get("inode", 0))
        if ino <= 0:
            continue
        key = (
            _normalize_ip_str(str(row.get("localIp", ""))),
            int(row.get("localPort", 0)),
            _normalize_ip_str(str(row.get("remoteIp", ""))),
            int(row.get("remotePort", 0)),
        )
        established_by_tuple.setdefault(key, set()).add(ino)

    out: Dict[int, set[int]] = {}
    for row in tcp_entries:
        if row.get("state") != "01":
            continue
        b_ino = int(row.get("inode", 0))
        if b_ino not in bridge_inodes:
            continue
        c_ip = _normalize_ip_str(str(row.get("localIp", "")))
        c_port = int(row.get("localPort", 0))
        s_ip = _normalize_ip_str(str(row.get("remoteIp", "")))
        s_port = int(row.get("remotePort", 0))
        peers = set(established_by_tuple.get((s_ip, s_port, c_ip, c_port), set()))
        peers.discard(b_ino)
        out[b_ino] = peers
    return out


def correlate_bridge_evidence(
    endpoint: Endpoint,
    bridge_inodes: set[int],
    tcp_entries: Sequence[Dict[str, Any]],
    unix_entries: Sequence[Dict[str, Any]],
    unix_peers: Dict[int, int],
    unix_names: Dict[int, str],
    inode_to_pid: Dict[int, Any],
    inspection_incomplete: bool = False,
    unix_inspection_incomplete: bool = False,
) -> Dict[str, Any]:
    """Conservatively classify whether an MPRIS bridge connects to Corner's MPD daemon.

    Establishes TCP peer ownership using reciprocal ESTABLISHED connection
    tuples `(local=S_ip:S_port, remote=C_ip:C_port)` rather than listener
    ownership alone, requires unambiguous single-PID ownership on all plausible
    Corner listeners, and fails closed to `ambiguous` on incomplete inspection,
    multiple plausible owners, or unresolved peer ownership.

    Returns one of:
    - `same_process`: kernel reciprocal-socket + PID proof that bridge connects
      to the exact same MPD daemon PID that uniquely serves Corner's endpoint.
    - `exact_endpoint`: bridge connects exclusively to Corner's exact endpoint
      when server PID is unreadable (e.g. system-user mpd) and no multi-owner
      ambiguity exists; caller still requires full Section 7.3 corroboration.
    - `mismatch`: bridge is provably connected to a different MPD daemon PID or
      different TCP endpoint.
    - `ambiguous`: fail-closed when evidence is missing, incomplete, or
      inconclusive.
    """
    if inspection_incomplete:
        return {"match": "ambiguous", "reason": "incomplete_inspection"}
    if not bridge_inodes:
        return {"match": "ambiguous", "reason": "bridge_sockets_unavailable"}

    owners_map = _normalize_inode_owner_map(inode_to_pid)

    # 1. Establish ALL plausible listener inodes for Corner's endpoint.
    corner_listener_inodes: set[int] = set()
    corner_canon_unix = ""
    if endpoint.kind == "tcp":
        corner_listener_inodes = _plausible_tcp_listener_inodes(tcp_entries, endpoint.host, endpoint.port)
    elif endpoint.kind == "unix":
        corner_canon_unix = _canonical_unix_path(endpoint.host)
        for row in unix_entries:
            p = _canonical_unix_path(str(row.get("path", "")))
            if p and p == corner_canon_unix and (row.get("flags") == 0x10000 or row.get("state") == 1):
                corner_listener_inodes.add(int(row["inode"]))

    corner_pids: set[int] = set()
    corner_unresolved_listener = False
    for ino in corner_listener_inodes:
        pids = owners_map.get(ino, set())
        if not pids:
            corner_unresolved_listener = True
        else:
            corner_pids.update(pids)

    unique_corner_pid: Optional[int] = None
    if corner_listener_inodes and not corner_unresolved_listener and len(corner_pids) == 1:
        unique_corner_pid = next(iter(corner_pids))
    corner_multiple_owners = len(corner_pids) > 1 or (
        len(corner_listener_inodes) > 1 and unique_corner_pid is None
    )

    # 2. Inspect bridge's ESTABLISHED TCP sockets via reciprocal ESTABLISHED tuples.
    bridge_tcp_conns = [
        row for row in tcp_entries if row.get("state") == "01" and int(row.get("inode", 0)) in bridge_inodes
    ]
    recip_map = _reciprocal_established_inodes(tcp_entries, bridge_inodes)
    tcp_peer_pids: set[int] = set()
    tcp_peer_unresolved = False
    tcp_peer_multi_owner = False
    tcp_non_loopback = False
    tcp_exact_endpoint_hits = 0
    tcp_other_endpoint_hits = 0
    corner_norm_ip = _normalize_ip_str(endpoint.host) if endpoint.kind == "tcp" else ""

    for row in bridge_tcp_conns:
        b_ino = int(row.get("inode", 0))
        rip = _normalize_ip_str(str(row.get("remoteIp", "")))
        rport = int(row.get("remotePort", 0))
        if not _is_loopback_ip(rip):
            tcp_non_loopback = True
            tcp_other_endpoint_hits += 1
            continue
        if endpoint.kind == "tcp" and rip == corner_norm_ip and rport == endpoint.port:
            tcp_exact_endpoint_hits += 1
        else:
            tcp_other_endpoint_hits += 1

        recip_inodes = recip_map.get(b_ino, set())
        if len(recip_inodes) != 1:
            tcp_peer_unresolved = True
            continue
        recip_ino = next(iter(recip_inodes))
        peer_owners = owners_map.get(recip_ino, set())
        if not peer_owners:
            tcp_peer_unresolved = True
        elif len(peer_owners) > 1:
            tcp_peer_multi_owner = True
            tcp_peer_unresolved = True
            tcp_peer_pids.update(peer_owners)
        else:
            tcp_peer_pids.update(peer_owners)

    # 3. Inspect bridge's connected Unix sockets via NETLINK_SOCK_DIAG peer map.
    unix_same_process_hit = False
    unix_exact_endpoint_hit = False
    unix_peer_ambiguous = False
    for b_ino in bridge_inodes:
        peer_ino = unix_peers.get(b_ino)
        if not peer_ino:
            continue
        peer_owners = owners_map.get(peer_ino, set())
        peer_name = _canonical_unix_path(unix_names.get(peer_ino, ""))
        if endpoint.kind == "unix" and corner_canon_unix and peer_name == corner_canon_unix:
            if len(peer_owners) > 1:
                unix_peer_ambiguous = True
            else:
                unix_exact_endpoint_hit = True
        if unique_corner_pid is not None and not corner_multiple_owners and peer_owners:
            if peer_owners == {unique_corner_pid}:
                if endpoint.kind != "unix" or not peer_name or peer_name == corner_canon_unix:
                    unix_same_process_hit = True
            elif unique_corner_pid in peer_owners:
                # Shared peer inode across multiple PIDs including Corner's PID -> ambiguous.
                unix_peer_ambiguous = True

    if corner_multiple_owners:
        return {"match": "ambiguous", "reason": "multiple_server_owners"}

    # 4. Kernel PID-verified same MPD daemon (works across 127.0.0.1 <-> ::1 and Unix).
    if unique_corner_pid is not None and not tcp_non_loopback and not unix_peer_ambiguous:
        tcp_matches_only_corner = (
            bool(bridge_tcp_conns)
            and not tcp_peer_unresolved
            and not tcp_peer_multi_owner
            and tcp_peer_pids == {unique_corner_pid}
        )
        unix_matches_only_corner = (
            unix_same_process_hit
            and not unix_inspection_incomplete
            and (
                not bridge_tcp_conns
                or (not tcp_peer_unresolved and not tcp_peer_multi_owner and tcp_peer_pids == {unique_corner_pid})
            )
        )
        if tcp_matches_only_corner or unix_matches_only_corner:
            return {
                "match": "same_process",
                "reason": "pid_verified_same_daemon",
            }

    # 5. Provably different daemon PID or remote host.
    if unique_corner_pid is not None and not unix_same_process_hit and bridge_tcp_conns:
        if tcp_non_loopback:
            return {"match": "mismatch", "reason": "remote_tcp_bridge"}
        if not tcp_peer_unresolved and tcp_peer_pids and unique_corner_pid not in tcp_peer_pids:
            return {"match": "mismatch", "reason": "different_daemon_pid"}

    if tcp_peer_multi_owner or unix_peer_ambiguous:
        return {"match": "ambiguous", "reason": "multiple_peer_owners"}

    # 6. Exact endpoint fallback when server PID is unreadable (e.g. system-user mpd).
    if endpoint.kind == "tcp":
        if (
            tcp_exact_endpoint_hits > 0
            and tcp_other_endpoint_hits == 0
            and not tcp_non_loopback
            and unique_corner_pid is None
            and len(corner_listener_inodes) <= 1
            and not tcp_peer_pids
        ):
            return {
                "match": "exact_endpoint",
                "reason": "tcp_exact_endpoint",
            }
        if bridge_tcp_conns and tcp_exact_endpoint_hits == 0:
            all_same_port_loopback = all(
                _is_loopback_ip(_normalize_ip_str(str(r.get("remoteIp", ""))))
                and int(r.get("remotePort", 0)) == endpoint.port
                for r in bridge_tcp_conns
            )
            if not all_same_port_loopback:
                return {
                    "match": "mismatch",
                    "reason": "different_tcp_endpoint",
                }
            return {
                "match": "ambiguous",
                "reason": "unresolved_peer_ownership",
            }
    elif endpoint.kind == "unix":
        if unix_inspection_incomplete and not bridge_tcp_conns:
            return {"match": "ambiguous", "reason": "incomplete_unix_inspection"}
        if (
            unix_exact_endpoint_hit
            and not unix_inspection_incomplete
            and not tcp_non_loopback
            and not bridge_tcp_conns
            and len(corner_listener_inodes) <= 1
        ):
            return {
                "match": "exact_endpoint",
                "reason": "unix_exact_endpoint",
            }
        if bridge_tcp_conns and not unix_exact_endpoint_hit and not unix_same_process_hit:
            if tcp_non_loopback:
                return {"match": "mismatch", "reason": "remote_tcp_bridge"}

    if tcp_peer_unresolved or corner_unresolved_listener:
        return {"match": "ambiguous", "reason": "unresolved_peer_ownership"}

    return {"match": "ambiguous", "reason": "insufficient_evidence"}


def op_correlate_bridge(
    endpoint: Endpoint,
    bus_name: str,
    timeout: float = 2.0,
    pid_resolver: Optional[Callable[[str, float], Optional[int]]] = None,
    owner_resolver: Optional[Callable[[str, float], Optional[str]]] = None,
    proc_root: str = "/proc",
) -> Dict[str, Any]:
    clean_bus = _validate_mpris_bus_name(bus_name)
    budget = max(0.2, min(float(timeout), MAX_CORRELATE_INSPECT_SECONDS))
    deadline = time.monotonic() + budget

    # Resolve unique D-Bus owner before inspecting /proc when using default D-Bus
    # lookup or an injected owner_resolver, then re-verify after inspection so
    # an owner swap mid-probe always fails closed.
    use_owner_check = owner_resolver is not None or pid_resolver is None
    o_resolver = owner_resolver or _resolve_dbus_bus_owner
    p_resolver = pid_resolver or _resolve_dbus_bus_pid

    owner_before = ""
    if use_owner_check:
        resolved_owner = o_resolver(clean_bus, max(0.2, deadline - time.monotonic()))
        if not resolved_owner:
            return {
                "ok": True,
                "outcome": "ok",
                "busName": clean_bus,
                "bridgeOwner": "",
                "bridgeMatch": "ambiguous",
                "reason": "dbus_owner_unavailable",
            }
        owner_before = resolved_owner

    pid_target = owner_before if (use_owner_check and pid_resolver is None) else clean_bus
    bridge_pid = p_resolver(pid_target, max(0.2, deadline - time.monotonic()))
    if bridge_pid is None or bridge_pid <= 0:
        return {
            "ok": True,
            "outcome": "ok",
            "busName": clean_bus,
            "bridgeOwner": owner_before,
            "bridgeMatch": "ambiguous",
            "reason": "dbus_pid_unavailable",
        }

    bridge_inodes, bridge_fd_truncated = _socket_inodes_for_pid(bridge_pid, proc_root=proc_root)
    if bridge_fd_truncated:
        return {
            "ok": True,
            "outcome": "ok",
            "busName": clean_bus,
            "bridgeOwner": owner_before,
            "bridgeMatch": "ambiguous",
            "reason": "incomplete_inspection",
        }
    if not bridge_inodes:
        return {
            "ok": True,
            "outcome": "ok",
            "busName": clean_bus,
            "bridgeOwner": owner_before,
            "bridgeMatch": "ambiguous",
            "reason": "bridge_sockets_unavailable",
        }

    inspection_incomplete = False
    tcp_entries: List[Dict[str, Any]] = []
    for rel, is_v6 in (("net/tcp", False), ("net/tcp6", True)):
        raw_text, bytes_trunc, read_ok = _read_bounded_proc_text(os.path.join(proc_root, rel))
        if bytes_trunc:
            inspection_incomplete = True
            continue
        if read_ok:
            parsed_rows, lines_trunc = _parse_proc_net_tcp_bounded(raw_text, ipv6=is_v6)
            tcp_entries.extend(parsed_rows)
            if lines_trunc:
                inspection_incomplete = True

    unix_entries: List[Dict[str, Any]] = []
    raw_unix, unix_bytes_trunc, unix_read_ok = _read_bounded_proc_text(os.path.join(proc_root, "net/unix"))
    if unix_bytes_trunc:
        inspection_incomplete = True
    elif unix_read_ok:
        unix_entries, unix_lines_trunc = _parse_proc_net_unix_bounded(raw_unix)
        if unix_lines_trunc:
            inspection_incomplete = True

    unix_peers, unix_names, unix_diag_incomplete = _query_unix_sock_diag(
        timeout=max(0.2, min(1.0, deadline - time.monotonic()))
    )

    # Collect ONLY the specific target inodes we need to map to ALL owning PIDs:
    # - Plausible Corner listener inodes (to confirm unambiguous Corner daemon ownership)
    # - Reciprocal ESTABLISHED TCP server socket inodes for every bridge connection
    # - Connected Unix peer inodes for the bridge
    target_inodes: set[int] = set()
    if endpoint.kind == "tcp":
        target_inodes.update(_plausible_tcp_listener_inodes(tcp_entries, endpoint.host, endpoint.port))
    elif endpoint.kind == "unix":
        canon = _canonical_unix_path(endpoint.host)
        for row in unix_entries:
            if canon and _canonical_unix_path(str(row.get("path", ""))) == canon:
                if row.get("flags") == 0x10000 or row.get("state") == 1:
                    target_inodes.add(int(row["inode"]))

    recip_map = _reciprocal_established_inodes(tcp_entries, bridge_inodes)
    for peers in recip_map.values():
        target_inodes.update(peers)

    for b_ino in bridge_inodes:
        peer_ino = unix_peers.get(b_ino)
        if peer_ino:
            target_inodes.add(peer_ino)

    inode_to_pids, scan_incomplete = _map_inodes_to_pids(
        target_inodes,
        proc_root=proc_root,
        deadline=deadline,
    )
    if scan_incomplete:
        inspection_incomplete = True

    # Re-verify D-Bus owner did not change while /proc was being inspected.
    if use_owner_check:
        owner_after = o_resolver(clean_bus, 0.5)
        if not owner_after or owner_after != owner_before:
            return {
                "ok": True,
                "outcome": "ok",
                "busName": clean_bus,
                "bridgeOwner": owner_after or "",
                "bridgeMatch": "ambiguous",
                "reason": "dbus_owner_changed_during_probe",
            }

    ev = correlate_bridge_evidence(
        endpoint=endpoint,
        bridge_inodes=bridge_inodes,
        tcp_entries=tcp_entries,
        unix_entries=unix_entries,
        unix_peers=unix_peers,
        unix_names=unix_names,
        inode_to_pid=inode_to_pids,
        inspection_incomplete=inspection_incomplete,
        unix_inspection_incomplete=unix_diag_incomplete,
    )
    return {
        "ok": True,
        "outcome": "ok",
        "busName": clean_bus,
        "bridgeOwner": owner_before,
        "bridgeMatch": ev["match"],
        "reason": ev["reason"],
    }


# ---------------------------------------------------------------------------
# M5 Library browsing, global search & container URI resolution
# ---------------------------------------------------------------------------

def escape_filter_value(value: Any) -> str:
    """Escape a string literal for inclusion inside single-quoted MPD filter syntax.

    MPD filter expressions use single quotes for literals (`'...'`) with `\\` and `\'`
    escaping; `format_command` subsequently wraps the whole filter expression in
    double quotes for wire transmission (Section 6.2, REQ-SEC-03).
    """
    if not isinstance(value, str):
        raise MpdProtocolError("invalid_filter_value", "Filter value must be a string")
    if len(value) > MAX_MPD_IDENTIFIER_LEN:
        raise MpdProtocolError("invalid_filter_value", f"Filter value exceeds {MAX_MPD_IDENTIFIER_LEN} characters")
    if "\x00" in value or "\r" in value or "\n" in value:
        raise MpdProtocolError("invalid_filter_value", "Control characters are not allowed in filter values")
    return value.replace("\\", "\\\\").replace("'", "\\'")


def validate_folder_path(raw_path: Any) -> str:
    if raw_path is None or raw_path == "":
        return ""
    if not isinstance(raw_path, str):
        raise MpdProtocolError("invalid_folder", "Folder path must be a string")
    if _has_control_chars(raw_path) or len(raw_path) > MAX_MPD_IDENTIFIER_LEN:
        raise MpdProtocolError("invalid_folder", "Invalid folder path")
    cleaned = raw_path.strip("/")
    if raw_path.startswith("/") or "//" in raw_path:
        raise MpdProtocolError("invalid_folder", "Folder path must be a relative MPD library path")
    if cleaned:
        for seg in cleaned.split("/"):
            if seg in ("", ".", ".."):
                raise MpdProtocolError("invalid_folder", "Path traversal segments are not allowed")
    return cleaned


def validate_search_query(raw_query: Any) -> str:
    if not isinstance(raw_query, str):
        raise MpdProtocolError("invalid_search_query", "Search query must be a string")
    if _has_control_chars(raw_query):
        raise MpdProtocolError("invalid_search_query", "Control characters are not allowed in search query")
    cleaned = raw_query.strip()
    if not cleaned:
        raise MpdProtocolError("invalid_search_query", "Search query cannot be empty")
    if len(cleaned) > MAX_SEARCH_QUERY_LEN:
        raise MpdProtocolError("invalid_search_query", f"Search query exceeds {MAX_SEARCH_QUERY_LEN} characters")
    return cleaned


def build_artist_filter(artist: str, artist_mode: str = "albumartist") -> str:
    esc = escape_filter_value(artist)
    if artist_mode == "artist":
        return f"(Artist == '{esc}')"
    if artist_mode == "artist_fallback":
        return f"((AlbumArtist == '') AND (Artist == '{esc}'))"
    return f"(AlbumArtist == '{esc}')"


def _artist_filters_for_mode(artist: str, artist_mode: str = "albumartist") -> List[str]:
    """Return 1 or 2 disjoint MPD filters implementing DEC-06 AlbumArtist with Artist fallback.

    On MPD 0.25+, `(AlbumArtist == X)` natively includes Artist-only tracks and
    `((AlbumArtist == '') AND (Artist == X))` returns empty (0 duplicates).
    On legacy non-fallback servers (and mixed-tag libraries), `dec06` unions both
    disjoint sets while strictly excluding compilations (`AlbumArtist == 'Various Artists'`).
    """
    esc = escape_filter_value(artist)
    if artist_mode == "artist":
        return [f"(Artist == '{esc}')"]
    if artist_mode == "artist_fallback":
        return [f"((AlbumArtist == '') AND (Artist == '{esc}'))"]
    if artist_mode == "dec06":
        return [
            f"(AlbumArtist == '{esc}')",
            f"((AlbumArtist == '') AND (Artist == '{esc}'))",
        ]
    return [f"(AlbumArtist == '{esc}')"]


def build_album_filter(
    album: str,
    album_artist: Optional[str] = None,
    artist_mode: str = "albumartist",
    genre: Optional[str] = None,
) -> str:
    clauses = [f"(Album == '{escape_filter_value(album)}')"]
    if artist_mode == "untagged":
        clauses.append("((AlbumArtist == '') AND (Artist == ''))")
    elif album_artist is not None and album_artist != "":
        clauses.append(build_artist_filter(album_artist, artist_mode))
    if genre is not None and genre != "":
        clauses.append(f"(Genre == '{escape_filter_value(genre)}')")
    if len(clauses) == 1:
        return clauses[0]
    return "(" + " AND ".join(clauses) + ")"


def _album_filters_for_mode(
    album: str,
    album_artist: Optional[str] = None,
    artist_mode: str = "albumartist",
    genre: Optional[str] = None,
) -> List[str]:
    album_clause = f"(Album == '{escape_filter_value(album)}')"
    genre_clause = f"(Genre == '{escape_filter_value(genre)}')" if (genre is not None and genre != "") else ""
    if artist_mode == "untagged":
        clauses = [album_clause, "((AlbumArtist == '') AND (Artist == ''))"]
        if genre_clause:
            clauses.append(genre_clause)
        return ["(" + " AND ".join(clauses) + ")"]
    if album_artist is None or album_artist == "":
        clauses = [album_clause] + ([genre_clause] if genre_clause else [])
        return [clauses[0] if len(clauses) == 1 else "(" + " AND ".join(clauses) + ")"]
    out: List[str] = []
    for af in _artist_filters_for_mode(album_artist, artist_mode):
        clauses = [album_clause, af]
        if genre_clause:
            clauses.append(genre_clause)
        out.append("(" + " AND ".join(clauses) + ")")
    return out


def build_container_filter(
    container_kind: str,
    artist: Optional[str] = None,
    artist_mode: str = "albumartist",
    album: Optional[str] = None,
    album_artist: Optional[str] = None,
    genre: Optional[str] = None,
    folder: str = "",
) -> str:
    return _container_filters(
        container_kind=container_kind,
        artist=artist,
        artist_mode=artist_mode,
        album=album,
        album_artist=album_artist,
        genre=genre,
        folder=folder,
    )[0]


def _container_filters(
    container_kind: str,
    artist: Optional[str] = None,
    artist_mode: str = "albumartist",
    album: Optional[str] = None,
    album_artist: Optional[str] = None,
    genre: Optional[str] = None,
    folder: str = "",
) -> List[str]:
    if container_kind == "artist":
        if not artist:
            raise MpdProtocolError("invalid_argument", "Artist container requires --artist")
        return _artist_filters_for_mode(artist, artist_mode)
    if container_kind == "album":
        if not album:
            raise MpdProtocolError("invalid_argument", "Album container requires --album")
        eff_artist = album_artist if (album_artist is not None and album_artist != "") else artist
        return _album_filters_for_mode(album, album_artist=eff_artist, artist_mode=artist_mode, genre=genre)
    if container_kind == "genre":
        if not genre:
            raise MpdProtocolError("invalid_argument", "Genre container requires --genre")
        return [f"(Genre == '{escape_filter_value(genre)}')"]
    if container_kind == "folder":
        clean_dir = validate_folder_path(folder)
        if not clean_dir:
            raise MpdProtocolError("invalid_argument", "Folder container requires a non-empty --folder path")
        return [f"(base '{escape_filter_value(clean_dir)}')"]
    raise MpdProtocolError("invalid_argument", f"Unsupported container kind: {container_kind}")


def _parse_grouped_albums(lines: Sequence[str], artist_key: str, default_mode: str) -> List[Dict[str, Any]]:
    albums: List[Dict[str, Any]] = []
    current_artist = ""
    low_key = artist_key.lower()
    for line in lines:
        if ": " not in line:
            continue
        k, v = line.split(": ", 1)
        kl = k.lower()
        if kl == low_key:
            current_artist = v
        elif kl == "album":
            if not v:
                continue
            albums.append(
                {
                    "kind": "album",
                    "value": v,
                    "name": v,
                    "album": v,
                    "artist": current_artist,
                    "artistMode": default_mode if current_artist else "untagged",
                }
            )
    return albums


def _merge_grouped_albums_dec06(
    aa_albums: Sequence[Dict[str, Any]],
    fb_albums: Sequence[Dict[str, Any]],
    fb_queried: bool = False,
) -> List[Dict[str, Any]]:
    """Merge AlbumArtist-grouped albums with Artist-only fallback albums under DEC-06.

    Preserves exact album & artist identifiers. Any (album, artist) pair present
    in both explicit AlbumArtist and fallback Artist-only tracks is upgraded to
    `artistMode = 'dec06'` so drill-down and container actions include all tracks.
    Genuinely artist-less albums (neither AlbumArtist nor Artist set) are kept
    independently with `artist = ''` and `artistMode = 'untagged'`, even when
    tagged artists share the exact same album title.
    """
    by_key: Dict[Tuple[str, str], Dict[str, Any]] = {}
    aa_non_empty = [a for a in aa_albums if a.get("artist")]
    fb_artist_albums = [fa for fa in fb_albums if fa.get("artist")]
    fb_untagged_albums = [fa for fa in fb_albums if not fa.get("artist")]

    for a in aa_non_empty:
        k = (a["album"], a["artist"])
        if k not in by_key:
            by_key[k] = dict(a)

    for fa in fb_artist_albums:
        k = (fa["album"], fa["artist"])
        if k in by_key:
            by_key[k]["artistMode"] = "dec06"
        else:
            by_key[k] = dict(fa)

    # Preserve genuinely artist-less albums (AlbumArtist == '' AND Artist == '')
    # independently of tagged albums with the same title.
    if fb_queried:
        for ua in fb_untagged_albums:
            k = (ua["album"], "")
            if k not in by_key:
                entry = dict(ua)
                entry["artist"] = ""
                entry["artistMode"] = "untagged"
                by_key[k] = entry
    else:
        for a in aa_albums:
            if not a.get("artist"):
                k = (a["album"], "")
                if k not in by_key:
                    entry = dict(a)
                    entry["artist"] = ""
                    entry["artistMode"] = "untagged"
                    by_key[k] = entry

    merged = list(by_key.values())
    merged.sort(key=lambda x: (x["album"].casefold(), x["artist"].casefold(), x["album"], x["artist"]))
    return merged


def _parse_lsinfo_entries(lines: Sequence[str]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Parse `lsinfo` lines into (folders, tracks), skipping stored `playlist:` entries (M6)."""
    folders: List[Dict[str, Any]] = []
    tracks: List[Dict[str, Any]] = []
    cur_kind = ""
    cur_rec: Dict[str, str] = {}

    def _flush() -> None:
        nonlocal cur_kind, cur_rec
        if cur_kind == "directory":
            uri = cur_rec.get("directory", "")
            if uri:
                name = uri.rsplit("/", 1)[-1] or uri
                folders.append(
                    {
                        "kind": "folder",
                        "value": uri,
                        "name": name,
                        "uri": uri,
                    }
                )
        elif cur_kind == "file":
            song = normalize_song(cur_rec)
            if song.get("uri"):
                tracks.append(
                    {
                        "kind": "track",
                        "value": song["uri"],
                        "name": song["title"] or song["uri"].rsplit("/", 1)[-1],
                        "uri": song["uri"],
                        "title": song["title"],
                        "artist": song["artist"],
                        "albumArtist": song["albumArtist"],
                        "album": song["album"],
                        "track": song["track"],
                        "disc": song["disc"],
                        "duration": song["duration"],
                    }
                )
        cur_kind = ""
        cur_rec = {}

    for line in lines:
        if ": " not in line:
            continue
        k, v = line.split(": ", 1)
        if k in ("directory", "file", "playlist"):
            _flush()
            cur_kind = k
            cur_rec = {k: v}
        elif cur_kind in ("directory", "file"):
            if k not in cur_rec:
                cur_rec[k] = v
    _flush()
    return folders, tracks


def _song_to_library_track(song: Dict[str, Any]) -> Dict[str, Any]:
    uri = str(song.get("uri", ""))
    return {
        "kind": "track",
        "value": uri,
        "name": song.get("title") or uri.rsplit("/", 1)[-1] or uri,
        "uri": uri,
        "title": song.get("title", ""),
        "artist": song.get("artist", ""),
        "albumArtist": song.get("albumArtist", ""),
        "album": song.get("album", ""),
        "track": song.get("track", ""),
        "disc": song.get("disc", ""),
        "duration": song.get("duration", 0.0),
    }


def _overflow_warning(cmd_name: str, shown: int, reason: str) -> str:
    if reason == "byte_limit":
        return f"Showing first {shown} items (MPD {cmd_name} response exceeded safety byte limit; use Search to narrow results)."
    return f"Showing first {shown} items (display cap reached; use Search to narrow results)."


def _windowed_find_tracks(
    conn: MpdConnection,
    filter_expr: str,
    start: int,
    limit: int,
    timeout: Optional[float],
    max_bytes: Optional[int],
) -> Tuple[List[Dict[str, Any]], bool]:
    # Request limit + 1 items via server-side MPD `window` for exact `hasMore` detection.
    win_start = max(0, int(start))
    win_limit = max(1, min(MAX_LIBRARY_PAGE_SIZE, int(limit)))
    lines = conn.execute(
        "find",
        (filter_expr, "window", f"{win_start}:{win_start + win_limit + 1}"),
        timeout=timeout,
        max_bytes=max_bytes,
    )
    records = parse_records(lines, ("file",))
    has_more = len(records) > win_limit
    page_records = records[:win_limit]
    tracks = [_song_to_library_track(normalize_song(rec)) for rec in page_records]
    return tracks, has_more


def _probe_exact_filter_count_bounded(
    conn: MpdConnection,
    filter_expr: str,
    upper_bound: int,
    max_probe_steps: int,
    timeout: Optional[float],
    max_bytes: Optional[int],
) -> Optional[int]:
    """Find exact track count in `[0, upper_bound]` via bounded 1-record binary search.

    Only called when `count` is unavailable and `find filter window upper_bound:...`
    already returned empty (proving `0 <= actual_count <= upper_bound`).
    Returns exact integer count if established within `max_probe_steps` 1-record
    probes, or `None` if `upper_bound` exceeds the bounded search horizon.
    Never returns an approximate or incomplete count.
    """
    hi = max(0, int(upper_bound))
    if hi == 0:
        return 0
    # Short-circuit empty filter in a single 1-record probe regardless of upper_bound.
    first_lines = conn.execute("find", (filter_expr, "window", "0:1"), timeout=timeout, max_bytes=max_bytes)
    if not parse_records(first_lines, ("file",)):
        return 0
    steps_budget = max(1, int(max_probe_steps))
    if hi > (1 << steps_budget):
        return None
    lo = 1
    steps = 0
    while lo < hi:
        if steps >= steps_budget:
            return None
        mid = (lo + hi) // 2
        lines = conn.execute(
            "find",
            (filter_expr, "window", f"{mid}:{mid + 1}"),
            timeout=timeout,
            max_bytes=max_bytes,
        )
        steps += 1
        if parse_records(lines, ("file",)):
            lo = mid + 1
        else:
            hi = mid
    return lo


def _windowed_find_tracks_multi(
    conn: MpdConnection,
    filters: Sequence[str],
    start: int,
    limit: int,
    timeout: Optional[float],
    max_bytes: Optional[int],
    max_count_probe_steps: int = MAX_COUNT_PROBE_STEPS,
) -> Tuple[List[Dict[str, Any]], bool, bool, str, str]:
    """Bounded windowed track fetch across 1 or 2 disjoint DEC-06 filters.

    Returns `(tracks, has_more, truncated, overflow_reason, warning)`.
    When `count` is unavailable on the MPD server, uses bounded O(log N) 1-record
    binary search to establish exact `f1` count without ever scanning full prefixes
    or computing a second-filter offset from an incomplete count. If the offset
    exceeds the bounded probe horizon, fails conservatively with an explicit warning.
    """
    if not filters:
        return [], False, False, "", ""
    if len(filters) == 1:
        tracks, has_more = _windowed_find_tracks(conn, filters[0], start, limit, timeout, max_bytes)
        return tracks, has_more, False, "", ""

    win_start = max(0, int(start))
    win_limit = max(1, min(MAX_LIBRARY_PAGE_SIZE, int(limit)))
    f1, f2 = filters[0], filters[1]

    if win_start == 0:
        t1, more1 = _windowed_find_tracks(conn, f1, 0, win_limit, timeout, max_bytes)
        if more1:
            return t1, True, False, "", ""
        need = win_limit - len(t1)
        if need == 0:
            # Probe 1 extra track from f2 strictly to determine exact hasMore.
            probe2, _ = _windowed_find_tracks(conn, f2, 0, 1, timeout, max_bytes)
            seen = {t["uri"] for t in t1}
            has_more = any(t["uri"] not in seen for t in probe2)
            return t1, has_more, False, "", ""
        t2, more2 = _windowed_find_tracks(conn, f2, 0, need, timeout, max_bytes)
        seen = {t["uri"] for t in t1}
        merged = list(t1)
        for tr in t2:
            if tr["uri"] not in seen:
                seen.add(tr["uri"])
                merged.append(tr)
        return merged[:win_limit], (more2 or len(merged) > win_limit), False, "", ""

    # For start > 0, use O(1) MPD `count` on f1 so we never scan prior pages.
    count1: Optional[int] = None
    try:
        c_lines = conn.execute("count", (f1,), timeout=timeout, max_bytes=max_bytes)
        kv = parse_kv_pairs(c_lines)
        if "songs" in kv:
            count1 = max(0, int(kv["songs"], 10))
    except (MpdAckError, ValueError):
        count1 = None

    if count1 is None:
        # Fallback when server disables `count`: check f1 at offset first.
        t1, more1 = _windowed_find_tracks(conn, f1, win_start, win_limit, timeout, max_bytes)
        if more1:
            return t1, True, False, "", ""
        if t1:
            need = win_limit - len(t1)
            if need <= 0:
                probe2, _ = _windowed_find_tracks(conn, f2, 0, 1, timeout, max_bytes)
                seen = {t["uri"] for t in t1}
                return t1[:win_limit], any(t["uri"] not in seen for t in probe2), False, "", ""
            t2, more2 = _windowed_find_tracks(conn, f2, 0, need, timeout, max_bytes)
            seen = {t["uri"] for t in t1}
            merged = list(t1)
            for tr in t2:
                if tr["uri"] not in seen:
                    seen.add(tr["uri"])
                    merged.append(tr)
            return merged[:win_limit], (more2 or len(merged) > win_limit), False, "", ""
        # f1 returned empty at win_start -> 0 <= count1 <= win_start.
        # Establish exact count1 via bounded O(log N) 1-record binary search; NEVER guess from a partial prefix.
        count1 = _probe_exact_filter_count_bounded(
            conn,
            f1,
            upper_bound=win_start,
            max_probe_steps=max_count_probe_steps,
            timeout=timeout,
            max_bytes=max_bytes,
        )
        if count1 is None:
            return (
                [],
                False,
                True,
                "count_unavailable",
                "MPD server does not allow 'count'; exact pagination at this offset for mixed-tag tracks cannot be established. Use Search or browse by Album.",
            )

    if win_start + win_limit < count1:
        tracks, has_more = _windowed_find_tracks(conn, f1, win_start, win_limit, timeout, max_bytes)
        return tracks, has_more, False, "", ""
    if win_start >= count1:
        tracks, has_more = _windowed_find_tracks(conn, f2, win_start - count1, win_limit, timeout, max_bytes)
        return tracks, has_more, False, "", ""

    # Boundary page spanning tail of f1 and head of f2.
    part1_lim = count1 - win_start
    t1, _ = _windowed_find_tracks(conn, f1, win_start, part1_lim, timeout, max_bytes)
    need = win_limit - len(t1)
    if need <= 0:
        probe2, _ = _windowed_find_tracks(conn, f2, 0, 1, timeout, max_bytes)
        seen = {t["uri"] for t in t1}
        return t1[:win_limit], any(t["uri"] not in seen for t in probe2), False, "", ""
    t2, more2 = _windowed_find_tracks(conn, f2, 0, need, timeout, max_bytes)
    seen = {t["uri"] for t in t1}
    merged = list(t1)
    for tr in t2:
        if tr["uri"] not in seen:
            seen.add(tr["uri"])
            merged.append(tr)
    return merged[:win_limit], (more2 or len(merged) > win_limit), False, "", ""


def op_browse(
    conn: MpdConnection,
    tab: str,
    artist: Optional[str] = None,
    artist_mode: str = "albumartist",
    album: Optional[str] = None,
    album_artist: Optional[str] = None,
    genre: Optional[str] = None,
    folder: str = "",
    all_tracks: bool = False,
    start: int = 0,
    limit: int = DEFAULT_LIBRARY_PAGE_SIZE,
    timeout: Optional[float] = None,
    max_bytes: Optional[int] = None,
    max_non_windowed_items: int = MAX_NON_WINDOWED_ITEMS,
) -> Dict[str, Any]:
    """Execute a bounded MPD library browse query for Artists, Albums, Folders, or Genres."""
    if tab not in ("artists", "albums", "folders", "genres"):
        raise MpdProtocolError("invalid_argument", f"Unsupported library tab: {tab}")
    safe_start = max(0, int(start))
    safe_limit = max(1, min(MAX_LIBRARY_PAGE_SIZE, int(limit)))
    safe_item_cap = max(1, min(MAX_NON_WINDOWED_ITEMS, int(max_non_windowed_items)))
    # Reserve headroom for JSON serialization expansion (~6x over raw MPD `Key: val` lines)
    # so bounded non-windowed responses stay cleanly inside stdout max_bytes.
    eff_max_bytes = int(max_bytes) if max_bytes is not None else DEFAULT_MAX_RESPONSE_BYTES
    stream_max_bytes = max(256, eff_max_bytes // 8)

    # ------------------------------------------------------------ Folders
    if tab == "folders":
        clean_dir = validate_folder_path(folder)
        lines, truncated, overflow_reason = conn.execute_bounded_stream(
            "lsinfo",
            (clean_dir,),
            timeout=timeout,
            max_bytes=stream_max_bytes,
            max_items=safe_item_cap,
            item_start_prefixes=("directory: ", "file: ", "playlist: "),
        )
        folders, tracks = _parse_lsinfo_entries(lines)
        folders.sort(key=lambda item: (item["name"].casefold(), item["name"]))
        items = folders + tracks
        warning = _overflow_warning("lsinfo", len(items), overflow_reason) if truncated else ""
        return {
            "ok": True,
            "outcome": "ok",
            "browse": {
                "tab": "folders",
                "viewKind": "folders",
                "items": items,
                "start": 0,
                "end": len(items),
                "hasMore": False,
                "truncated": truncated,
                "overflowReason": overflow_reason,
                "warning": warning,
                "windowed": False,
            },
        }

    # ------------------------------------------------------------ Artists
    if tab == "artists":
        if artist:
            artist_filters = _artist_filters_for_mode(artist, artist_mode)
            if album:
                filts = _album_filters_for_mode(album, album_artist=artist, artist_mode=artist_mode)
                tracks, has_more, truncated, overflow_reason, warning = _windowed_find_tracks_multi(conn, filts, safe_start, safe_limit, timeout, max_bytes)
                return {
                    "ok": True,
                    "outcome": "ok",
                    "browse": {
                        "tab": "artists",
                        "viewKind": "tracks",
                        "items": tracks,
                        "start": safe_start,
                        "end": safe_start + len(tracks),
                        "hasMore": has_more,
                        "truncated": truncated,
                        "overflowReason": overflow_reason,
                        "warning": warning,
                        "windowed": True,
                    },
                }
            if all_tracks:
                tracks, has_more, truncated, overflow_reason, warning = _windowed_find_tracks_multi(conn, artist_filters, safe_start, safe_limit, timeout, max_bytes)
                return {
                    "ok": True,
                    "outcome": "ok",
                    "browse": {
                        "tab": "artists",
                        "viewKind": "tracks",
                        "items": tracks,
                        "start": safe_start,
                        "end": safe_start + len(tracks),
                        "hasMore": has_more,
                        "truncated": truncated,
                        "overflowReason": overflow_reason,
                        "warning": warning,
                        "windowed": True,
                    },
                }
            album_name_set: set[str] = set()
            truncated = False
            overflow_reason = ""
            for af in artist_filters:
                if truncated or conn._sock is None:
                    break
                rem_cap = max(1, safe_item_cap - len(album_name_set))
                lines, trunc_i, reason_i = conn.execute_bounded_stream(
                    "list",
                    ("album", af),
                    timeout=timeout,
                    max_bytes=stream_max_bytes,
                    max_items=rem_cap,
                    item_start_prefixes=("Album: ",),
                )
                for v in parse_list_values(lines, "Album"):
                    if v:
                        album_name_set.add(v)
                if trunc_i:
                    truncated = True
                    overflow_reason = reason_i
            album_names = sorted(album_name_set, key=lambda s: (s.casefold(), s))
            if len(album_names) > safe_item_cap:
                album_names = album_names[:safe_item_cap]
                truncated = True
                overflow_reason = overflow_reason or "item_limit"
            items: List[Dict[str, Any]] = [
                {
                    "kind": "all_tracks",
                    "value": "all",
                    "name": "All tracks",
                    "artist": artist,
                    "artistMode": artist_mode,
                }
            ]
            for alb in album_names:
                items.append(
                    {
                        "kind": "album",
                        "value": alb,
                        "name": alb,
                        "album": alb,
                        "artist": artist,
                        "artistMode": artist_mode,
                    }
                )
            warning = _overflow_warning("list", len(album_names), overflow_reason) if truncated else ""
            return {
                "ok": True,
                "outcome": "ok",
                "browse": {
                    "tab": "artists",
                    "viewKind": "albums",
                    "items": items,
                    "start": 0,
                    "end": len(items),
                    "hasMore": False,
                    "truncated": truncated,
                    "overflowReason": overflow_reason,
                    "warning": warning,
                    "windowed": False,
                },
            }

        # Top-level Artists: AlbumArtist with Artist fallback (DEC-06).
        # Handles MPD 0.25 native fallback, pure Artist-only fallback on legacy
        # servers, AND mixed-tag libraries where one artist has both explicit
        # AlbumArtist tracks and Artist-only tracks (upgraded to `dec06`).
        aa_lines, trunc_aa, reason_aa = conn.execute_bounded_stream(
            "list",
            ("albumartist",),
            timeout=timeout,
            max_bytes=stream_max_bytes,
            max_items=safe_item_cap,
            item_start_prefixes=("AlbumArtist: ",),
        )
        aa_names = {v for v in parse_list_values(aa_lines, "AlbumArtist") if v}
        fb_names: set[str] = set()
        truncated = trunc_aa
        overflow_reason = reason_aa
        if not truncated and conn._sock is not None:
            fb_cap = max(1, safe_item_cap)
            try:
                fb_lines, trunc_fb, reason_fb = conn.execute_bounded_stream(
                    "list",
                    ("artist", "(AlbumArtist == '')"),
                    timeout=timeout,
                    max_bytes=stream_max_bytes,
                    max_items=fb_cap,
                    item_start_prefixes=("Artist: ",),
                )
                for v in parse_list_values(fb_lines, "Artist"):
                    if v:
                        fb_names.add(v)
                if trunc_fb:
                    truncated = True
                    overflow_reason = reason_fb
            except MpdAckError:
                pass

        all_artist_names = aa_names | fb_names
        artist_items: List[Dict[str, Any]] = []
        for nm in all_artist_names:
            if nm in aa_names and nm in fb_names:
                a_mode = "dec06"
            elif nm in aa_names:
                a_mode = "albumartist"
            else:
                a_mode = "artist_fallback"
            artist_items.append({"kind": "artist", "value": nm, "name": nm, "artist": nm, "artistMode": a_mode})
        artist_items.sort(key=lambda x: (x["name"].casefold(), x["name"]))
        if len(artist_items) > safe_item_cap:
            artist_items = artist_items[:safe_item_cap]
            truncated = True
            overflow_reason = overflow_reason or "item_limit"
        warning = _overflow_warning("list", len(artist_items), overflow_reason) if truncated else ""
        return {
            "ok": True,
            "outcome": "ok",
            "browse": {
                "tab": "artists",
                "viewKind": "artists",
                "items": artist_items,
                "start": 0,
                "end": len(artist_items),
                "hasMore": False,
                "truncated": truncated,
                "overflowReason": overflow_reason,
                "warning": warning,
                "windowed": False,
            },
        }

    # ------------------------------------------------------------- Albums
    if tab == "albums":
        if album:
            filts = _album_filters_for_mode(album, album_artist=album_artist, artist_mode=artist_mode)
            tracks, has_more, truncated, overflow_reason, warning = _windowed_find_tracks_multi(conn, filts, safe_start, safe_limit, timeout, max_bytes)
            return {
                "ok": True,
                "outcome": "ok",
                "browse": {
                    "tab": "albums",
                    "viewKind": "tracks",
                    "items": tracks,
                    "start": safe_start,
                    "end": safe_start + len(tracks),
                    "hasMore": has_more,
                    "truncated": truncated,
                    "overflowReason": overflow_reason,
                    "warning": warning,
                    "windowed": True,
                },
            }

        lines, truncated, overflow_reason = conn.execute_bounded_stream(
            "list",
            ("album", "group", "albumartist"),
            timeout=timeout,
            max_bytes=stream_max_bytes,
            max_items=safe_item_cap,
            item_start_prefixes=("Album: ",),
        )
        albums = _parse_grouped_albums(lines, "AlbumArtist", "albumartist")
        fb_albums: List[Dict[str, Any]] = []
        fb_queried = False
        has_empty_aa = any(not a["artist"] for a in albums)
        if has_empty_aa and not truncated and conn._sock is not None:
            try:
                fb_lines, trunc_fb, reason_fb = conn.execute_bounded_stream(
                    "list",
                    ("album", "(AlbumArtist == '')", "group", "artist"),
                    timeout=timeout,
                    max_bytes=stream_max_bytes,
                    max_items=safe_item_cap,
                    item_start_prefixes=("Album: ",),
                )
                fb_queried = True
                fb_albums = _parse_grouped_albums(fb_lines, "Artist", "artist_fallback")
                if trunc_fb:
                    truncated = True
                    overflow_reason = reason_fb
            except MpdAckError:
                pass
        dedup_albums = _merge_grouped_albums_dec06(albums, fb_albums, fb_queried=fb_queried)
        if len(dedup_albums) > safe_item_cap:
            dedup_albums = dedup_albums[:safe_item_cap]
            truncated = True
            overflow_reason = overflow_reason or "item_limit"
        warning = _overflow_warning("list", len(dedup_albums), overflow_reason) if truncated else ""
        return {
            "ok": True,
            "outcome": "ok",
            "browse": {
                "tab": "albums",
                "viewKind": "albums",
                "items": dedup_albums,
                "start": 0,
                "end": len(dedup_albums),
                "hasMore": False,
                "truncated": truncated,
                "overflowReason": overflow_reason,
                "warning": warning,
                "windowed": False,
            },
        }

    # ------------------------------------------------------------- Genres
    if genre:
        genre_filter = f"(Genre == '{escape_filter_value(genre)}')"
        if album:
            filts = _album_filters_for_mode(album, album_artist=album_artist, artist_mode=artist_mode, genre=genre)
            tracks, has_more, truncated, overflow_reason, warning = _windowed_find_tracks_multi(conn, filts, safe_start, safe_limit, timeout, max_bytes)
            return {
                "ok": True,
                "outcome": "ok",
                "browse": {
                    "tab": "genres",
                    "viewKind": "tracks",
                    "items": tracks,
                    "start": safe_start,
                    "end": safe_start + len(tracks),
                    "hasMore": has_more,
                    "truncated": truncated,
                    "overflowReason": overflow_reason,
                    "warning": warning,
                    "windowed": True,
                },
            }
        if all_tracks:
            tracks, has_more = _windowed_find_tracks(conn, genre_filter, safe_start, safe_limit, timeout, max_bytes)
            return {
                "ok": True,
                "outcome": "ok",
                "browse": {
                    "tab": "genres",
                    "viewKind": "tracks",
                    "items": tracks,
                    "start": safe_start,
                    "end": safe_start + len(tracks),
                    "hasMore": has_more,
                    "truncated": False,
                    "overflowReason": "",
                    "warning": "",
                    "windowed": True,
                },
            }
        lines, truncated, overflow_reason = conn.execute_bounded_stream(
            "list",
            ("album", genre_filter, "group", "albumartist"),
            timeout=timeout,
            max_bytes=stream_max_bytes,
            max_items=safe_item_cap,
            item_start_prefixes=("Album: ",),
        )
        g_aa_albums = _parse_grouped_albums(lines, "AlbumArtist", "albumartist")
        g_fb_albums: List[Dict[str, Any]] = []
        g_fb_queried = False
        if any(not a["artist"] for a in g_aa_albums) and not truncated and conn._sock is not None:
            try:
                g_fb_filter = f"({genre_filter} AND (AlbumArtist == ''))"
                g_fb_lines, trunc_gfb, reason_gfb = conn.execute_bounded_stream(
                    "list",
                    ("album", g_fb_filter, "group", "artist"),
                    timeout=timeout,
                    max_bytes=stream_max_bytes,
                    max_items=safe_item_cap,
                    item_start_prefixes=("Album: ",),
                )
                g_fb_queried = True
                g_fb_albums = _parse_grouped_albums(g_fb_lines, "Artist", "artist_fallback")
                if trunc_gfb:
                    truncated = True
                    overflow_reason = reason_gfb
            except MpdAckError:
                pass
        g_albums = _merge_grouped_albums_dec06(g_aa_albums, g_fb_albums, fb_queried=g_fb_queried)
        if len(g_albums) > safe_item_cap:
            g_albums = g_albums[:safe_item_cap]
            truncated = True
            overflow_reason = overflow_reason or "item_limit"
        items = [
            {
                "kind": "all_tracks",
                "value": "all",
                "name": "All tracks",
                "genre": genre,
            }
        ]
        for ga in g_albums:
            ga["genre"] = genre
            items.append(ga)
        warning = _overflow_warning("list", len(g_albums), overflow_reason) if truncated else ""
        return {
            "ok": True,
            "outcome": "ok",
            "browse": {
                "tab": "genres",
                "viewKind": "albums",
                "items": items,
                "start": 0,
                "end": len(items),
                "hasMore": False,
                "truncated": truncated,
                "overflowReason": overflow_reason,
                "warning": warning,
                "windowed": False,
            },
        }

    g_lines, truncated, overflow_reason = conn.execute_bounded_stream(
        "list",
        ("genre",),
        timeout=timeout,
        max_bytes=stream_max_bytes,
        max_items=safe_item_cap,
        item_start_prefixes=("Genre: ",),
    )
    genres = sorted({v for v in parse_list_values(g_lines, "Genre") if v}, key=lambda s: (s.casefold(), s))
    genre_items = [{"kind": "genre", "value": g, "name": g, "genre": g} for g in genres]
    warning = _overflow_warning("list", len(genre_items), overflow_reason) if truncated else ""
    return {
        "ok": True,
        "outcome": "ok",
        "browse": {
            "tab": "genres",
            "viewKind": "genres",
            "items": genre_items,
            "start": 0,
            "end": len(genre_items),
            "hasMore": False,
            "truncated": truncated,
            "overflowReason": overflow_reason,
            "warning": warning,
            "windowed": False,
        },
    }


def op_search(
    conn: MpdConnection,
    raw_query: str,
    start: int = 0,
    limit: int = DEFAULT_LIBRARY_PAGE_SIZE,
    timeout: Optional[float] = None,
    max_bytes: Optional[int] = None,
) -> Dict[str, Any]:
    """Server-side bounded MPD global library search (`search (any contains ...) window ...`)."""
    query = validate_search_query(raw_query)
    safe_start = max(0, int(start))
    safe_limit = max(1, min(MAX_LIBRARY_PAGE_SIZE, int(limit)))
    filt = f"(any contains '{escape_filter_value(query)}')"
    lines = conn.execute(
        "search",
        (filt, "window", f"{safe_start}:{safe_start + safe_limit + 1}"),
        timeout=timeout,
        max_bytes=max_bytes,
    )
    records = parse_records(lines, ("file",))
    has_more = len(records) > safe_limit
    page_records = records[:safe_limit]
    tracks = [_song_to_library_track(normalize_song(rec)) for rec in page_records]

    # Derive grouped artist and album entries under DEC-06 (AlbumArtist with Artist
    # fallback, preserving compilation grouping under their actual AlbumArtist).
    # Exact untrimmed tag values are preserved; `artistMode='dec06'` guarantees
    # search drill-down and container actions work on both MPD 0.25 and legacy/mixed servers.
    seen_artists: set[str] = set()
    artists: List[Dict[str, Any]] = []
    seen_albums: set[Tuple[str, str]] = set()
    albums: List[Dict[str, Any]] = []
    for t in tracks:
        aa = str(t.get("albumArtist", "") or "")
        ar = str(t.get("artist", "") or "")
        grouped_artist = aa if aa != "" else ar
        a_mode = "dec06" if grouped_artist != "" else "untagged"
        if grouped_artist != "" and grouped_artist not in seen_artists and len(artists) < 100:
            seen_artists.add(grouped_artist)
            artists.append(
                {
                    "kind": "artist",
                    "value": grouped_artist,
                    "name": grouped_artist,
                    "artist": grouped_artist,
                    "artistMode": a_mode,
                }
            )
        alb = str(t.get("album", "") or "")
        if alb != "" and (alb, grouped_artist) not in seen_albums and len(albums) < 100:
            seen_albums.add((alb, grouped_artist))
            albums.append(
                {
                    "kind": "album",
                    "value": alb,
                    "name": alb,
                    "album": alb,
                    "artist": grouped_artist,
                    "artistMode": a_mode,
                }
            )

    warning = ""
    if has_more:
        warning = f"Showing tracks {safe_start + 1}–{safe_start + len(tracks)} (more matches available; paginate or refine search)."

    return {
        "ok": True,
        "outcome": "ok",
        "search": {
            "query": query,
            "tracks": tracks,
            "artists": artists,
            "albums": albums,
            "start": safe_start,
            "end": safe_start + len(tracks),
            "hasMore": has_more,
            "truncated": has_more,
            "warning": warning,
        },
    }


def resolve_container_uris(
    conn: MpdConnection,
    container_kind: str,
    artist: Optional[str] = None,
    artist_mode: str = "albumartist",
    album: Optional[str] = None,
    album_artist: Optional[str] = None,
    genre: Optional[str] = None,
    folder: str = "",
    timeout: Optional[float] = None,
    max_bytes: Optional[int] = None,
) -> List[str]:
    """Resolve track URIs for a library container via bounded MPD `find ... window 0:501`.

    NEVER silently truncates selections exceeding MAX_BATCH_COMMANDS (500).
    """
    filts = _container_filters(
        container_kind=container_kind,
        artist=artist,
        artist_mode=artist_mode,
        album=album,
        album_artist=album_artist,
        genre=genre,
        folder=folder,
    )
    uris: List[str] = []
    seen_uris: set[str] = set()
    for filt in filts:
        remaining = (MAX_BATCH_COMMANDS + 1) - len(uris)
        if remaining <= 0:
            break
        lines = conn.execute(
            "find",
            (filt, "window", f"0:{remaining}"),
            timeout=timeout,
            max_bytes=max_bytes,
        )
        for u in parse_list_values(lines, "file"):
            if u and u not in seen_uris:
                seen_uris.add(u)
                uris.append(u)
        if len(uris) > MAX_BATCH_COMMANDS:
            raise MpdProtocolError(
                "batch_limit_exceeded",
                f"Selection exceeds maximum of {MAX_BATCH_COMMANDS} tracks; refusing silent truncation. Choose a smaller album, folder, or individual tracks.",
            )
    if not uris:
        raise MpdProtocolError("empty_selection", "No tracks found in selection")
    if len(uris) > MAX_BATCH_COMMANDS:
        raise MpdProtocolError(
            "batch_limit_exceeded",
            f"Selection exceeds maximum of {MAX_BATCH_COMMANDS} tracks; refusing silent truncation. Choose a smaller album, folder, or individual tracks.",
        )
    return uris


# ---------------------------------------------------------------------------
# M6 Stored Playlist Operations (REQ-PL-01..06, Sections 8.4 & 13.1)
# ---------------------------------------------------------------------------

def _read_full_playlist_uris(
    conn: MpdConnection,
    name: str,
    timeout: Optional[float] = None,
    max_bytes: Optional[int] = None,
    max_entries: int = MAX_PLAYLIST_VERIFY_ENTRIES,
) -> Tuple[List[str], bool, str]:
    """Read the entire ordered URI sequence of a stored playlist within hard safety bounds.

    Preserves exact URI strings, exact order, and intentional duplicates.
    Returns `(uris, truncated, overflow_reason)`.
    """
    safe_cap = max(1, min(MAX_PLAYLIST_VERIFY_ENTRIES, int(max_entries)))
    eff_bytes = min(HARD_MAX_RESPONSE_BYTES, max(1024, int(max_bytes or DEFAULT_MAX_RESPONSE_BYTES)))
    lines, truncated, reason = conn.execute_bounded_stream(
        "listplaylist",
        (name,),
        timeout=timeout,
        max_bytes=eff_bytes,
        max_items=safe_cap,
        item_start_prefixes=("file: ",),
    )
    uris = [line[6:] for line in lines if line.startswith("file: ")]
    return uris, truncated, reason


def resolve_playlist_uris(
    conn: MpdConnection,
    raw_name: str,
    timeout: Optional[float] = None,
    max_bytes: Optional[int] = None,
) -> List[str]:
    """Resolve stored playlist track URIs for Play Now / Play Next / Append.

    Preserves exact playlist order and intentional duplicate entries.
    Enforces MAX_BATCH_COMMANDS (500) without ever silently truncating.
    """
    name = validate_existing_playlist_name(raw_name)
    eff_bytes = min(HARD_MAX_RESPONSE_BYTES, max(1024, int(max_bytes or DEFAULT_MAX_RESPONSE_BYTES)))
    lines: List[str] = []
    truncated = False
    used_range = False

    if conn.protocol_version >= (0, 24, 0):
        try:
            lines = conn.execute(
                "listplaylist",
                (name, f"0:{MAX_BATCH_COMMANDS + 1}"),
                timeout=timeout,
                max_bytes=eff_bytes,
            )
            used_range = True
        except MpdAckError as exc:
            if exc.ack_code == 50:
                raise MpdProtocolError("no_such_playlist", f"Playlist '{name}' does not exist")
            if exc.ack_code != 2:
                raise

    if not used_range:
        try:
            lines, truncated, _reason = conn.execute_bounded_stream(
                "listplaylist",
                (name,),
                timeout=timeout,
                max_bytes=eff_bytes,
                max_items=MAX_BATCH_COMMANDS + 1,
                item_start_prefixes=("file: ",),
            )
        except MpdAckError as exc:
            if exc.ack_code == 50:
                raise MpdProtocolError("no_such_playlist", f"Playlist '{name}' does not exist")
            raise

    uris = [line[6:] for line in lines if line.startswith("file: ")]
    if not uris:
        raise MpdProtocolError("empty_selection", f"Playlist '{name}' is empty")
    if truncated or len(uris) > MAX_BATCH_COMMANDS:
        raise MpdProtocolError(
            "batch_limit_exceeded",
            f"Playlist exceeds maximum of {MAX_BATCH_COMMANDS} tracks; refusing silent truncation. Play individual tracks instead.",
        )
    return uris


def op_list_playlists(
    conn: MpdConnection,
    timeout: Optional[float] = None,
    max_bytes: Optional[int] = None,
    max_non_windowed_items: int = MAX_NON_WINDOWED_ITEMS,
) -> Dict[str, Any]:
    """List MPD stored playlists (`listplaylists`) with bounded read & overflow disclosure."""
    safe_cap = max(1, min(MAX_NON_WINDOWED_ITEMS, int(max_non_windowed_items)))
    eff_bytes = max(1024, min(HARD_MAX_RESPONSE_BYTES, int(max_bytes or DEFAULT_MAX_RESPONSE_BYTES)))
    stream_max_bytes = max(256, eff_bytes // 6)
    lines, truncated, overflow_reason = conn.execute_bounded_stream(
        "listplaylists",
        (),
        timeout=timeout,
        max_bytes=stream_max_bytes,
        max_items=safe_cap,
        item_start_prefixes=("playlist: ",),
    )
    records = parse_records(lines, ("playlist",))
    items: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for rec in records:
        raw_pl = rec.get("playlist", "")
        if not raw_pl or raw_pl in seen:
            continue
        if len(raw_pl) > MAX_MPD_IDENTIFIER_LEN or "\x00" in raw_pl or "\r" in raw_pl or "\n" in raw_pl:
            continue
        seen.add(raw_pl)
        items.append(
            {
                "kind": "playlist",
                "name": raw_pl,
                "displayName": raw_pl,
                "lastModified": str(rec.get("Last-Modified", "") or ""),
            }
        )
    items.sort(key=lambda x: (x["name"].casefold(), x["name"]))
    warning = _overflow_warning("listplaylists", len(items), overflow_reason) if truncated else ""
    return {
        "ok": True,
        "outcome": "ok",
        "playlists": {
            "items": items,
            "start": 0,
            "end": len(items),
            "hasMore": False,
            "truncated": truncated,
            "overflowReason": overflow_reason,
            "warning": warning,
            "windowed": False,
        },
    }


def op_playlist_tracks(
    conn: MpdConnection,
    raw_name: str,
    start: int = 0,
    limit: int = DEFAULT_PLAYLIST_PAGE_SIZE,
    timeout: Optional[float] = None,
    max_bytes: Optional[int] = None,
    max_verify_items: int = MAX_PLAYLIST_VERIFY_ENTRIES,
) -> Dict[str, Any]:
    """Inspect a stored playlist's ordered tracks plus bounded full-playlist fingerprint.

    Uses server-side RANGE pagination (`listplaylistinfo <name> start:end`) on MPD 0.24+
    with automatic bounded fallback on older MPD servers, and verifies full-playlist
    ordered-URI consistency immediately via bounded `listplaylist <name>`.
    """
    name = validate_existing_playlist_name(raw_name)
    safe_start = max(0, int(start))
    safe_limit = max(1, min(MAX_LIBRARY_PAGE_SIZE, int(limit)))
    safe_verify_cap = max(1, min(MAX_PLAYLIST_VERIFY_ENTRIES, int(max_verify_items)))
    eff_bytes = max(1024, min(HARD_MAX_RESPONSE_BYTES, int(max_bytes or DEFAULT_MAX_RESPONSE_BYTES)))
    stream_max_bytes = max(256, eff_bytes // 6)

    windowed = False
    info_truncated = False
    info_overflow_reason = ""
    page_records: List[Dict[str, str]] = []
    has_more = False

    if conn.protocol_version >= (0, 24, 0):
        try:
            info_lines = conn.execute(
                "listplaylistinfo",
                (name, f"{safe_start}:{safe_start + safe_limit + 1}"),
                timeout=timeout,
                max_bytes=eff_bytes,
            )
            recs = parse_records(info_lines, ("file",))
            has_more = len(recs) > safe_limit
            page_records = recs[:safe_limit]
            windowed = True
        except MpdAckError as exc:
            if exc.ack_code == 50:
                return {
                    "ok": False,
                    "outcome": "failed",
                    "code": "no_such_playlist",
                    "ackCode": exc.ack_code,
                    "playlistName": name,
                    "error": f"Playlist '{name}' does not exist.",
                    "retrySafe": False,
                }
            if exc.ack_code != 2:
                raise

    if not windowed:
        try:
            info_lines, info_truncated, info_overflow_reason = conn.execute_bounded_stream(
                "listplaylistinfo",
                (name,),
                timeout=timeout,
                max_bytes=stream_max_bytes,
                max_items=safe_verify_cap,
                item_start_prefixes=("file: ",),
            )
        except MpdAckError as exc:
            if exc.ack_code == 50:
                return {
                    "ok": False,
                    "outcome": "failed",
                    "code": "no_such_playlist",
                    "ackCode": exc.ack_code,
                    "playlistName": name,
                    "error": f"Playlist '{name}' does not exist.",
                    "retrySafe": False,
                }
            raise
        all_recs = parse_records(info_lines, ("file",))
        page_records = all_recs[safe_start : safe_start + safe_limit]
        has_more = (safe_start + len(page_records)) < len(all_recs)

    tracks: List[Dict[str, Any]] = []
    for idx, rec in enumerate(page_records):
        song = normalize_song(rec)
        tracks.append(
            {
                "kind": "playlist_track",
                "pos": safe_start + idx,
                "uri": song["uri"],
                "title": song["title"],
                "artist": song["artist"],
                "albumArtist": song["albumArtist"],
                "album": song["album"],
                "track": song["track"],
                "disc": song["disc"],
                "duration": song["duration"],
            }
        )

    fingerprint = ""
    verifiable = False
    edit_disabled_reason = ""
    total_length = -1
    truncated = info_truncated
    overflow_reason = info_overflow_reason
    warning = ""

    if info_truncated or conn._sock is None:
        verifiable = False
        edit_disabled_reason = (
            f"Playlist exceeded bounded inspection limits ({overflow_reason or 'limit'}); "
            "positional remove and reorder are disabled to prevent stale edits."
        )
        warning = edit_disabled_reason
    else:
        try:
            full_uris, full_truncated, full_reason = _read_full_playlist_uris(
                conn,
                name,
                timeout=timeout,
                max_bytes=eff_bytes,
                max_entries=safe_verify_cap,
            )
        except MpdAckError as exc:
            if exc.ack_code == 50:
                return {
                    "ok": False,
                    "outcome": "failed",
                    "code": "no_such_playlist",
                    "ackCode": exc.ack_code,
                    "playlistName": name,
                    "error": f"Playlist '{name}' does not exist.",
                    "retrySafe": False,
                }
            raise

        if full_truncated:
            verifiable = False
            truncated = True
            overflow_reason = full_reason or "item_limit"
            edit_disabled_reason = (
                f"Playlist exceeds the bounded verification limit ({safe_verify_cap} entries / byte cap); "
                "positional remove and reorder are disabled to prevent stale edits."
            )
            warning = edit_disabled_reason
        else:
            page_uris = [t["uri"] for t in tracks]
            expected_slice = full_uris[safe_start : safe_start + len(page_uris)]
            expected_has_more = (safe_start + len(page_uris)) < len(full_uris)
            # Detect concurrent mutation between `listplaylistinfo` and `listplaylist`.
            if page_uris != expected_slice or (safe_start < len(full_uris) and len(page_uris) == 0 and len(full_uris) > 0) or has_more != expected_has_more:
                return {
                    "ok": False,
                    "outcome": "failed",
                    "code": "inconsistent_playlist_snapshot",
                    "playlistName": name,
                    "error": "Playlist changed during refresh; retrying.",
                    "retrySafe": True,
                }
            fingerprint = compute_playlist_fingerprint(full_uris)
            verifiable = True
            total_length = len(full_uris)
            has_more = expected_has_more

    if not warning and truncated:
        warning = _overflow_warning("listplaylistinfo", len(tracks), overflow_reason)

    return {
        "ok": True,
        "outcome": "ok",
        "playlistDetail": {
            "name": name,
            "displayName": name,
            "items": tracks,
            "start": safe_start,
            "end": safe_start + len(tracks),
            "totalLength": total_length,
            "hasMore": has_more,
            "truncated": truncated,
            "overflowReason": overflow_reason,
            "warning": warning,
            "windowed": windowed,
            "fingerprint": fingerprint,
            "verifiable": verifiable,
            "editDisabledReason": edit_disabled_reason,
        },
    }


def _playlist_exists_bounded(
    conn: MpdConnection,
    name: str,
    timeout: float,
    max_bytes: int,
) -> bool:
    """Check whether stored playlist `name` currently exists without unbounded reads.

    Uses bounded `listplaylist <name> 0:1` on MPD >= 0.24 (O(1), never truncates or
    closes the connection) and falls back to bounded `listplaylists` on older servers.
    Fails closed (`MpdProtocolError("playlist_list_truncated", ...)`) if a legacy
    server's playlist list exceeds safety bounds.
    """
    eff_bytes = min(HARD_MAX_RESPONSE_BYTES, max(4096, int(max_bytes or DEFAULT_MAX_RESPONSE_BYTES)))
    if conn.protocol_version >= (0, 24, 0):
        try:
            conn.execute("listplaylist", (name, "0:1"), timeout=timeout, max_bytes=eff_bytes)
            return True
        except MpdAckError as exc:
            if exc.ack_code == 50:
                return False
            if exc.ack_code != 2:
                raise

    pl_lines, truncated, _reason = conn.execute_bounded_stream(
        "listplaylists",
        (),
        timeout=timeout,
        max_bytes=eff_bytes,
        max_items=MAX_NON_WINDOWED_ITEMS,
        item_start_prefixes=("playlist: ",),
    )
    existing = set(parse_list_values(pl_lines, "playlist"))
    if name in existing:
        return True
    if truncated or conn._sock is None:
        raise MpdProtocolError(
            "playlist_list_truncated",
            "Could not verify playlist existence because the playlist list exceeded safety limits.",
        )
    return False


def _allocate_temp_playlist_name(
    conn: MpdConnection,
    dest_name: str,
    timeout: float,
    max_bytes: int,
) -> str:
    """Allocate a fresh, verified-absent temporary stored playlist name."""
    for _ in range(4):
        candidate = f"{TEMP_PLAYLIST_PREFIX}{secrets.token_hex(8)}"
        if candidate == dest_name:
            continue
        if not _playlist_exists_bounded(conn, candidate, timeout, max_bytes):
            return candidate
    raise MpdProtocolError(
        "temp_playlist_collision",
        "Could not allocate a unique temporary playlist name.",
    )


def _safe_cleanup_temp_playlist(
    conn: MpdConnection,
    tmp_name: str,
    expected_uris: Sequence[str],
    timeout: float,
    max_bytes: int,
) -> Tuple[bool, str, str]:
    """Remove temporary playlist `tmp_name` ONLY after verifying its exact contents.

    Never deletes unverified content that may belong to another client, and never
    suppresses cleanup failures. Returns `(cleaned_ok, outcome, error_detail)`.
    """
    if conn._sock is None:
        return False, "unknown", f"connection closed before temporary playlist '{tmp_name}' could be verified"

    expected_list = list(expected_uris)
    max_entries = max(len(expected_list) + 1, MAX_PLAYLIST_VERIFY_ENTRIES)
    try:
        entries, truncated, _reason = _read_full_playlist_uris(
            conn,
            tmp_name,
            timeout=timeout,
            max_bytes=max_bytes,
            max_entries=max_entries,
        )
    except MpdAckError as exc:
        if exc.ack_code == 50:
            return True, "ok", ""
        return (
            False,
            "partial",
            f"could not verify temporary playlist '{tmp_name}' before cleanup: "
            f"{_sanitize_error_text(exc.ack_message, secret=conn._secret())}",
        )
    except MpdUnknownOutcomeError as exc:
        return (
            False,
            "unknown",
            f"uncertain state while verifying temporary playlist '{tmp_name}': "
            f"{_sanitize_error_text(exc.message, secret=conn._secret())}",
        )

    if truncated or entries != expected_list:
        return (
            False,
            "partial",
            f"temporary playlist '{tmp_name}' contents did not match expected staging state; left untouched",
        )

    try:
        conn.execute("rm", (tmp_name,), timeout=timeout)
    except MpdAckError as exc:
        if exc.ack_code == 50:
            return True, "ok", ""
        return (
            False,
            "partial",
            f"could not remove temporary playlist '{tmp_name}': "
            f"{_sanitize_error_text(exc.ack_message, secret=conn._secret())}",
        )
    except MpdUnknownOutcomeError as exc:
        return (
            False,
            "unknown",
            f"uncertain outcome while removing temporary playlist '{tmp_name}': "
            f"{_sanitize_error_text(exc.message, secret=conn._secret())}",
        )
    return True, "ok", ""


def op_playlist_create(
    conn: MpdConnection,
    raw_name: str,
    timeout: float,
    max_bytes: int,
) -> Dict[str, Any]:
    """Create a new empty stored playlist safely using a temporary playlist + native `rename`.

    Verified against real MPD 0.25.0:
    - `playlistclear <new_name>` returns ACK [50@0] No such playlist (does not create).
    - `rename <tmp> <dest>` atomically rejects any existing destination (empty or non-empty)
      with ACK [56@0] Playlist exists already without touching `<dest>`.
    - Staging in a uniquely named temporary playlist ensures:
      1. No seed track is ever appended directly to `<name>`.
      2. Existing destination playlists (including concurrently created ones) stay untouched.
      3. Concurrent queue changes cannot cause a supposedly empty playlist to contain tracks
         (staged temporary playlist is strictly verified empty before `rename`).
      4. Cleanup never removes unverified content and never suppresses cleanup failures.
      5. The active queue remains untouched.
    """
    name = validate_playlist_name(raw_name)
    cap_info = conn.probe_capabilities()
    caps = cap_info["capabilities"]

    if not (caps.get("rename", False) and caps.get("listplaylist", False) and caps.get("rm", False)):
        return {
            "ok": False,
            "outcome": "failed",
            "code": "empty_playlist_unsupported",
            "playlistName": name,
            "error": "MPD does not permit the commands required for safe conflict-free empty playlist creation (requires rename, listplaylist, and rm).",
            "retrySafe": False,
        }

    # Fast-fail if destination already exists (without creating a temp playlist).
    if _playlist_exists_bounded(conn, name, timeout, max_bytes):
        return {
            "ok": False,
            "outcome": "failed",
            "code": "playlist_exists",
            "playlistName": name,
            "error": f"Playlist '{name}' already exists. Choose a different name.",
            "retrySafe": False,
        }

    st = normalize_status(parse_kv_pairs(conn.execute("status", timeout=timeout)), secret=conn._secret())

    can_save_empty = st["playlistLength"] == 0 and bool(caps.get("save", False))
    can_seed_empty = bool(caps.get("playlistadd", False) and caps.get("playlistdelete", False) and caps.get("find", False))

    if not can_save_empty and not can_seed_empty:
        return {
            "ok": False,
            "outcome": "failed",
            "code": "empty_playlist_unsupported",
            "playlistName": name,
            "error": "MPD does not permit the commands required to create an empty playlist.",
            "retrySafe": False,
        }

    method = ""
    tmp_name = ""
    staged_steps = 0

    if can_save_empty:
        tmp_name = _allocate_temp_playlist_name(conn, name, timeout, max_bytes)
        can_create_mode = bool(caps.get("saveReplace", False))
        save_args: Tuple[Any, ...] = (tmp_name, "create") if can_create_mode else (tmp_name,)
        try:
            conn.execute("save", save_args, timeout=timeout)
        except MpdAckError as exc:
            return {
                "ok": False,
                "outcome": "failed",
                "code": "mpd_ack",
                "ackCode": exc.ack_code,
                "ackCommand": exc.ack_command,
                "playlistName": name,
                "completedCount": 0,
                "error": _sanitize_error_text(exc.ack_message, secret=conn._secret()),
                "retrySafe": False,
            }
        except MpdUnknownOutcomeError as exc:
            return {
                "ok": False,
                "outcome": "unknown",
                "code": exc.code,
                "playlistName": name,
                "tempPlaylistName": tmp_name,
                "completedCount": 0,
                "error": _sanitize_error_text(exc.message, secret=conn._secret()),
                "retrySafe": False,
            }
        staged_steps = 1
        method = "temp_save_rename"

        # Strictly verify the staged temporary playlist is empty before promoting to `name`.
        # Protects against concurrent queue additions between `status` and `save <tmp>`.
        try:
            entries, trunc, _reason = _read_full_playlist_uris(
                conn, tmp_name, timeout=timeout, max_bytes=max_bytes, max_entries=MAX_PLAYLIST_VERIFY_ENTRIES
            )
        except MpdUnknownOutcomeError as exc:
            return {
                "ok": False,
                "outcome": "unknown",
                "code": exc.code,
                "playlistName": name,
                "tempPlaylistName": tmp_name,
                "completedCount": staged_steps,
                "error": _sanitize_error_text(exc.message, secret=conn._secret()),
                "retrySafe": False,
            }
        except MpdAckError as exc:
            return {
                "ok": False,
                "outcome": "partial",
                "code": "mpd_ack",
                "ackCode": exc.ack_code,
                "ackCommand": exc.ack_command,
                "playlistName": name,
                "tempPlaylistName": tmp_name,
                "completedCount": staged_steps,
                "error": _sanitize_error_text(exc.ack_message, secret=conn._secret()),
                "retrySafe": False,
            }

        if trunc or entries != []:
            # Queue changed concurrently before `save <tmp>` wrote the temp playlist; never promote non-empty data.
            if trunc:
                return {
                    "ok": False,
                    "outcome": "partial",
                    "code": "concurrent_queue_change",
                    "playlistName": name,
                    "tempPlaylistName": tmp_name,
                    "tempCleaned": False,
                    "completedCount": staged_steps,
                    "error": f"Active queue changed concurrently while creating empty playlist; temporary playlist '{tmp_name}' exceeded verification bounds and was left untouched.",
                    "retrySafe": False,
                }
            cleaned, cl_outcome, cl_err = _safe_cleanup_temp_playlist(conn, tmp_name, entries, timeout, max_bytes)
            if cleaned:
                return {
                    "ok": False,
                    "outcome": "failed",
                    "code": "concurrent_queue_change",
                    "playlistName": name,
                    "tempCleaned": True,
                    "completedCount": 0,
                    "error": "Active queue changed concurrently while creating empty playlist; please retry.",
                    "retrySafe": False,
                }
            return {
                "ok": False,
                "outcome": cl_outcome,
                "code": "concurrent_queue_change",
                "playlistName": name,
                "tempPlaylistName": tmp_name,
                "tempCleaned": False,
                "completedCount": staged_steps,
                "error": f"Active queue changed concurrently while creating empty playlist, and cleanup failed: {cl_err}",
                "retrySafe": False,
            }
    else:
        seed_lines = conn.execute("find", ("(file != '')", "window", "0:1"), timeout=timeout, max_bytes=max_bytes)
        seed_uris = [u for u in parse_list_values(seed_lines, "file") if u]
        if not seed_uris:
            return {
                "ok": False,
                "outcome": "failed",
                "code": "empty_playlist_unsupported",
                "playlistName": name,
                "error": "MPD requires either an empty queue or at least one indexed library track to create an empty playlist.",
                "retrySafe": False,
            }
        seed_uri = seed_uris[0]
        tmp_name = _allocate_temp_playlist_name(conn, name, timeout, max_bytes)

        try:
            conn.execute("playlistadd", (tmp_name, seed_uri), timeout=timeout)
        except MpdAckError as exc:
            return {
                "ok": False,
                "outcome": "failed",
                "code": "mpd_ack",
                "ackCode": exc.ack_code,
                "ackCommand": exc.ack_command,
                "playlistName": name,
                "completedCount": 0,
                "error": _sanitize_error_text(exc.ack_message, secret=conn._secret()),
                "retrySafe": False,
            }
        except MpdUnknownOutcomeError as exc:
            return {
                "ok": False,
                "outcome": "unknown",
                "code": exc.code,
                "playlistName": name,
                "tempPlaylistName": tmp_name,
                "completedCount": 0,
                "error": _sanitize_error_text(exc.message, secret=conn._secret()),
                "retrySafe": False,
            }
        staged_steps = 1
        method = "temp_seed_rename"

        # Verify `tmp_name` contains ONLY our seed URI before removing index 0.
        try:
            entries, trunc, _reason = _read_full_playlist_uris(
                conn, tmp_name, timeout=timeout, max_bytes=max_bytes, max_entries=MAX_PLAYLIST_VERIFY_ENTRIES
            )
        except MpdUnknownOutcomeError as exc:
            return {
                "ok": False,
                "outcome": "unknown",
                "code": exc.code,
                "playlistName": name,
                "tempPlaylistName": tmp_name,
                "completedCount": staged_steps,
                "error": _sanitize_error_text(exc.message, secret=conn._secret()),
                "retrySafe": False,
            }
        except MpdAckError as exc:
            return {
                "ok": False,
                "outcome": "partial",
                "code": "mpd_ack",
                "ackCode": exc.ack_code,
                "ackCommand": exc.ack_command,
                "playlistName": name,
                "tempPlaylistName": tmp_name,
                "completedCount": staged_steps,
                "error": _sanitize_error_text(exc.ack_message, secret=conn._secret()),
                "retrySafe": False,
            }

        if trunc or entries != [seed_uri]:
            # Never remove unverified content!
            return {
                "ok": False,
                "outcome": "partial",
                "code": "concurrent_playlist_change",
                "playlistName": name,
                "tempPlaylistName": tmp_name,
                "tempCleaned": False,
                "completedCount": staged_steps,
                "failedIndex": staged_steps,
                "error": f"Temporary staging playlist '{tmp_name}' changed unexpectedly; left untouched without modifying '{name}'.",
                "retrySafe": False,
            }

        try:
            conn.execute("playlistdelete", (tmp_name, 0), timeout=timeout)
        except MpdAckError as exc:
            cleaned, cl_outcome, cl_err = _safe_cleanup_temp_playlist(conn, tmp_name, [seed_uri], timeout, max_bytes)
            base_err = _sanitize_error_text(exc.ack_message, secret=conn._secret())
            if cleaned:
                return {
                    "ok": False,
                    "outcome": "failed",
                    "code": "mpd_ack",
                    "ackCode": exc.ack_code,
                    "ackCommand": exc.ack_command,
                    "playlistName": name,
                    "tempCleaned": True,
                    "completedCount": 0,
                    "failedIndex": 1,
                    "error": base_err,
                    "retrySafe": False,
                }
            return {
                "ok": False,
                "outcome": cl_outcome,
                "code": "mpd_ack",
                "ackCode": exc.ack_code,
                "ackCommand": exc.ack_command,
                "playlistName": name,
                "tempPlaylistName": tmp_name,
                "tempCleaned": False,
                "completedCount": staged_steps,
                "failedIndex": staged_steps,
                "error": f"{base_err}; cleanup failed: {cl_err}",
                "retrySafe": False,
            }
        except MpdUnknownOutcomeError as exc:
            return {
                "ok": False,
                "outcome": "unknown",
                "code": exc.code,
                "playlistName": name,
                "tempPlaylistName": tmp_name,
                "completedCount": staged_steps,
                "failedIndex": None,
                "error": _sanitize_error_text(exc.message, secret=conn._secret()),
                "retrySafe": False,
            }
        staged_steps = 2

        # Re-verify `tmp_name` is strictly empty before promoting to `name`.
        try:
            after_entries, after_trunc, _reason = _read_full_playlist_uris(
                conn, tmp_name, timeout=timeout, max_bytes=max_bytes, max_entries=MAX_PLAYLIST_VERIFY_ENTRIES
            )
        except MpdUnknownOutcomeError as exc:
            return {
                "ok": False,
                "outcome": "unknown",
                "code": exc.code,
                "playlistName": name,
                "tempPlaylistName": tmp_name,
                "completedCount": staged_steps,
                "error": _sanitize_error_text(exc.message, secret=conn._secret()),
                "retrySafe": False,
            }
        except MpdAckError as exc:
            return {
                "ok": False,
                "outcome": "partial",
                "code": "mpd_ack",
                "ackCode": exc.ack_code,
                "ackCommand": exc.ack_command,
                "playlistName": name,
                "tempPlaylistName": tmp_name,
                "completedCount": staged_steps,
                "error": _sanitize_error_text(exc.ack_message, secret=conn._secret()),
                "retrySafe": False,
            }

        if after_trunc or after_entries != []:
            return {
                "ok": False,
                "outcome": "partial",
                "code": "concurrent_playlist_change",
                "playlistName": name,
                "tempPlaylistName": tmp_name,
                "tempCleaned": False,
                "completedCount": staged_steps,
                "failedIndex": staged_steps,
                "error": f"Temporary staging playlist '{tmp_name}' was not empty before commit; left untouched.",
                "retrySafe": False,
            }

    # Commit via MPD's native conflict-rejecting `rename <tmp_name> <name>`.
    # Never touches an existing destination (empty or non-empty); fails with ACK [56@0].
    try:
        conn.execute("rename", (tmp_name, name), timeout=timeout)
    except MpdAckError as exc:
        cleaned, cl_outcome, cl_err = _safe_cleanup_temp_playlist(conn, tmp_name, [], timeout, max_bytes)
        if exc.ack_code == 56:
            if cleaned:
                return {
                    "ok": False,
                    "outcome": "failed",
                    "code": "playlist_exists",
                    "ackCode": exc.ack_code,
                    "playlistName": name,
                    "tempCleaned": True,
                    "completedCount": 0,
                    "error": f"Playlist '{name}' already exists. Choose a different name.",
                    "retrySafe": False,
                }
            return {
                "ok": False,
                "outcome": cl_outcome,
                "code": "playlist_exists_cleanup_failed",
                "ackCode": exc.ack_code,
                "playlistName": name,
                "tempPlaylistName": tmp_name,
                "tempCleaned": False,
                "completedCount": staged_steps,
                "error": f"Playlist '{name}' already exists, and temporary playlist cleanup failed: {cl_err}",
                "retrySafe": False,
            }
        base_err = _sanitize_error_text(exc.ack_message, secret=conn._secret())
        if cleaned:
            return {
                "ok": False,
                "outcome": "failed",
                "code": "mpd_ack",
                "ackCode": exc.ack_code,
                "ackCommand": exc.ack_command,
                "playlistName": name,
                "tempCleaned": True,
                "completedCount": 0,
                "error": base_err,
                "retrySafe": False,
            }
        return {
            "ok": False,
            "outcome": cl_outcome,
            "code": "mpd_ack",
            "ackCode": exc.ack_code,
            "ackCommand": exc.ack_command,
            "playlistName": name,
            "tempPlaylistName": tmp_name,
            "tempCleaned": False,
            "completedCount": staged_steps,
            "error": f"{base_err}; cleanup failed: {cl_err}",
            "retrySafe": False,
        }
    except MpdUnknownOutcomeError as exc:
        return {
            "ok": False,
            "outcome": "unknown",
            "code": exc.code,
            "playlistName": name,
            "tempPlaylistName": tmp_name,
            "completedCount": staged_steps,
            "error": _sanitize_error_text(exc.message, secret=conn._secret()),
            "retrySafe": False,
        }

    return {
        "ok": True,
        "outcome": "ok",
        "playlistName": name,
        "created": True,
        "method": method,
        "completedCount": staged_steps + 1,
        "retrySafe": True,
    }


def op_playlist_rename(
    conn: MpdConnection,
    raw_old_name: str,
    raw_new_name: str,
    timeout: float,
    max_bytes: int,
) -> Dict[str, Any]:
    """Rename a stored playlist safely. NEVER deletes an existing target (`rm` + `rename`)."""
    old_name = validate_existing_playlist_name(raw_old_name)
    new_name = validate_playlist_name(raw_new_name)
    if old_name == new_name:
        return {
            "ok": False,
            "outcome": "failed",
            "code": "same_name",
            "oldName": old_name,
            "playlistName": new_name,
            "error": "New playlist name must be different.",
            "retrySafe": False,
        }
    cap_info = conn.probe_capabilities()
    caps = cap_info["capabilities"]
    if not caps.get("rename", False):
        return {
            "ok": False,
            "outcome": "failed",
            "code": "unsupported",
            "oldName": old_name,
            "playlistName": new_name,
            "error": "MPD server does not permit renaming playlists.",
            "retrySafe": False,
        }

    if caps.get("listplaylists", False):
        try:
            pl_lines, _trunc, _reason = conn.execute_bounded_stream(
                "listplaylists",
                (),
                timeout=timeout,
                max_bytes=min(HARD_MAX_RESPONSE_BYTES, max(4096, max_bytes)),
                max_items=MAX_NON_WINDOWED_ITEMS,
                item_start_prefixes=("playlist: ",),
            )
            existing = set(parse_list_values(pl_lines, "playlist"))
            if new_name in existing:
                return {
                    "ok": False,
                    "outcome": "failed",
                    "code": "playlist_exists",
                    "oldName": old_name,
                    "playlistName": new_name,
                    "error": f"Playlist '{new_name}' already exists. Choose a different name.",
                    "retrySafe": False,
                }
        except MpdAckError:
            pass
        if conn._sock is None:
            # Re-open would not be needed; fail conservatively if we cannot inspect cleanly.
            return {
                "ok": False,
                "outcome": "failed",
                "code": "playlist_list_truncated",
                "oldName": old_name,
                "playlistName": new_name,
                "error": "Could not verify target playlist name because the playlist list exceeded safety limits.",
                "retrySafe": False,
            }

    try:
        conn.execute("rename", (old_name, new_name), timeout=timeout)
    except MpdAckError as exc:
        if exc.ack_code == 56:
            return {
                "ok": False,
                "outcome": "failed",
                "code": "playlist_exists",
                "ackCode": exc.ack_code,
                "oldName": old_name,
                "playlistName": new_name,
                "error": f"Playlist '{new_name}' already exists. Choose a different name.",
                "retrySafe": False,
            }
        if exc.ack_code == 50:
            return {
                "ok": False,
                "outcome": "failed",
                "code": "no_such_playlist",
                "ackCode": exc.ack_code,
                "oldName": old_name,
                "playlistName": new_name,
                "error": f"Playlist '{old_name}' no longer exists.",
                "retrySafe": False,
            }
        raise
    return {
        "ok": True,
        "outcome": "ok",
        "oldName": old_name,
        "playlistName": new_name,
        "completedCount": 1,
        "retrySafe": True,
    }


def op_playlist_delete(
    conn: MpdConnection,
    raw_name: str,
    timeout: float,
) -> Dict[str, Any]:
    """Delete a stored playlist via `rm <name>` (requires prior inline UI confirmation)."""
    name = validate_existing_playlist_name(raw_name)
    cap_info = conn.probe_capabilities()
    if not cap_info["capabilities"].get("rm", False):
        return {
            "ok": False,
            "outcome": "failed",
            "code": "unsupported",
            "playlistName": name,
            "error": "MPD server does not permit deleting playlists.",
            "retrySafe": False,
        }
    try:
        conn.execute("rm", (name,), timeout=timeout)
    except MpdAckError as exc:
        if exc.ack_code == 50:
            return {
                "ok": False,
                "outcome": "failed",
                "code": "no_such_playlist",
                "ackCode": exc.ack_code,
                "playlistName": name,
                "error": f"Playlist '{name}' no longer exists.",
                "retrySafe": False,
            }
        raise
    return {
        "ok": True,
        "outcome": "ok",
        "playlistName": name,
        "completedCount": 1,
        "retrySafe": True,
    }


def op_playlist_add(
    conn: MpdConnection,
    raw_name: str,
    uris: Sequence[str],
    create_new: bool,
    timeout: float,
    max_bytes: int,
) -> Dict[str, Any]:
    """Append 1..500 URIs to a stored playlist via `playlistadd` without silent truncation.

    - When `create_new=True`: stages tracks into a uniquely named temporary stored playlist,
      verifies exact ordered contents, and commits via MPD's native conflict-rejecting
      `rename <tmp> <name>`. Never appends into a concurrently created destination (empty
      or non-empty) and never removes unverified temporary content.
    - When `create_new=False`: verifies via bounded `listplaylist` immediately prior to
      `playlistadd` that `<name>` still exists, rejecting an already-deleted destination
      (`no_such_playlist`) rather than knowingly recreating it. (Because MPD lacks a
      no-create flag on `playlistadd`, a tiny unavoidable residual race remains if another
      client deletes `<name>` between pre-flight verification and `playlistadd`.)
    """
    name = validate_playlist_name(raw_name) if create_new else validate_existing_playlist_name(raw_name)
    clean_uris = validate_uri_batch(uris)
    cap_info = conn.probe_capabilities()
    caps = cap_info["capabilities"]
    if not caps.get("playlistadd", False):
        return {
            "ok": False,
            "outcome": "failed",
            "code": "unsupported",
            "playlistName": name,
            "completedCount": 0,
            "error": "MPD server does not permit adding tracks to playlists.",
            "retrySafe": False,
        }

    if create_new:
        if not (caps.get("rename", False) and caps.get("listplaylist", False) and caps.get("rm", False)):
            return {
                "ok": False,
                "outcome": "failed",
                "code": "unsupported",
                "playlistName": name,
                "completedCount": 0,
                "error": "MPD does not permit the commands required for safe conflict-free new playlist creation (requires playlistadd, rename, listplaylist, and rm).",
                "retrySafe": False,
            }

        # Fast-fail if destination already exists before staging tracks.
        if _playlist_exists_bounded(conn, name, timeout, max_bytes):
            return {
                "ok": False,
                "outcome": "failed",
                "code": "playlist_exists",
                "playlistName": name,
                "completedCount": 0,
                "error": f"Playlist '{name}' already exists. Choose a different name or select the existing playlist.",
                "retrySafe": False,
            }

        tmp_name = _allocate_temp_playlist_name(conn, name, timeout, max_bytes)

        if len(clean_uris) == 1:
            try:
                conn.execute("playlistadd", (tmp_name, clean_uris[0]), timeout=timeout, max_bytes=max_bytes)
            except MpdAckError as exc:
                return {
                    "ok": False,
                    "outcome": "failed",
                    "code": "mpd_ack",
                    "ackCode": exc.ack_code,
                    "ackCommand": exc.ack_command,
                    "playlistName": name,
                    "completedCount": 0,
                    "failedIndex": 0,
                    "addedCount": 0,
                    "error": _sanitize_error_text(exc.ack_message, secret=conn._secret()),
                    "retrySafe": False,
                }
            except MpdUnknownOutcomeError as exc:
                return {
                    "ok": False,
                    "outcome": "unknown",
                    "code": exc.code,
                    "playlistName": name,
                    "tempPlaylistName": tmp_name,
                    "completedCount": 0,
                    "failedIndex": None,
                    "addedCount": 0,
                    "error": _sanitize_error_text(exc.message, secret=conn._secret()),
                    "retrySafe": False,
                }
        else:
            cmds: List[Tuple[str, Sequence[Any]]] = [("playlistadd", (tmp_name, u)) for u in clean_uris]
            batch_res = conn.execute_batch(cmds, timeout=timeout, max_bytes=max_bytes)
            batch_res.pop("results", None)
            if not batch_res.get("ok"):
                done = int(batch_res.get("completedCount", 0))
                b_outcome = str(batch_res.get("outcome", "failed"))
                if b_outcome == "unknown":
                    batch_res["playlistName"] = name
                    batch_res["tempPlaylistName"] = tmp_name
                    batch_res["addedCount"] = 0
                    return batch_res
                if done > 0:
                    cleaned, cl_outcome, cl_err = _safe_cleanup_temp_playlist(
                        conn, tmp_name, clean_uris[:done], timeout, max_bytes
                    )
                    batch_res["playlistName"] = name
                    batch_res["addedCount"] = 0
                    batch_res["tempCleaned"] = cleaned
                    if not cleaned:
                        batch_res["tempPlaylistName"] = tmp_name
                        batch_res["outcome"] = cl_outcome if cl_outcome == "unknown" else "partial"
                        batch_res["error"] = f"{batch_res.get('error', 'Batch failed')}; cleanup failed: {cl_err}"
                    else:
                        batch_res["outcome"] = "partial"
                    return batch_res
                batch_res["playlistName"] = name
                batch_res["addedCount"] = 0
                return batch_res

        # Verify exact staged ordered contents before committing via `rename`.
        try:
            entries, trunc, _reason = _read_full_playlist_uris(
                conn,
                tmp_name,
                timeout=timeout,
                max_bytes=max_bytes,
                max_entries=max(len(clean_uris) + 1, MAX_PLAYLIST_VERIFY_ENTRIES),
            )
        except MpdUnknownOutcomeError as exc:
            return {
                "ok": False,
                "outcome": "unknown",
                "code": exc.code,
                "playlistName": name,
                "tempPlaylistName": tmp_name,
                "completedCount": len(clean_uris),
                "addedCount": 0,
                "error": _sanitize_error_text(exc.message, secret=conn._secret()),
                "retrySafe": False,
            }
        except MpdAckError as exc:
            return {
                "ok": False,
                "outcome": "partial",
                "code": "mpd_ack",
                "ackCode": exc.ack_code,
                "ackCommand": exc.ack_command,
                "playlistName": name,
                "tempPlaylistName": tmp_name,
                "completedCount": len(clean_uris),
                "addedCount": 0,
                "error": _sanitize_error_text(exc.ack_message, secret=conn._secret()),
                "retrySafe": False,
            }

        if trunc or entries != clean_uris:
            return {
                "ok": False,
                "outcome": "partial",
                "code": "concurrent_playlist_change",
                "playlistName": name,
                "tempPlaylistName": tmp_name,
                "tempCleaned": False,
                "completedCount": len(clean_uris),
                "addedCount": 0,
                "error": f"Temporary staging playlist '{tmp_name}' contents changed unexpectedly; left untouched without modifying '{name}'.",
                "retrySafe": False,
            }

        # Commit via MPD's native conflict-rejecting `rename <tmp_name> <name>`.
        try:
            conn.execute("rename", (tmp_name, name), timeout=timeout)
        except MpdAckError as exc:
            cleaned, cl_outcome, cl_err = _safe_cleanup_temp_playlist(conn, tmp_name, clean_uris, timeout, max_bytes)
            if exc.ack_code == 56:
                if cleaned:
                    return {
                        "ok": False,
                        "outcome": "failed",
                        "code": "playlist_exists",
                        "ackCode": exc.ack_code,
                        "playlistName": name,
                        "tempCleaned": True,
                        "completedCount": 0,
                        "addedCount": 0,
                        "error": f"Playlist '{name}' already exists. Choose a different name or select the existing playlist.",
                        "retrySafe": False,
                    }
                return {
                    "ok": False,
                    "outcome": cl_outcome,
                    "code": "playlist_exists_cleanup_failed",
                    "ackCode": exc.ack_code,
                    "playlistName": name,
                    "tempPlaylistName": tmp_name,
                    "tempCleaned": False,
                    "completedCount": len(clean_uris),
                    "addedCount": 0,
                    "error": f"Playlist '{name}' already exists, and temporary playlist cleanup failed: {cl_err}",
                    "retrySafe": False,
                }
            base_err = _sanitize_error_text(exc.ack_message, secret=conn._secret())
            if cleaned:
                return {
                    "ok": False,
                    "outcome": "failed",
                    "code": "mpd_ack",
                    "ackCode": exc.ack_code,
                    "ackCommand": exc.ack_command,
                    "playlistName": name,
                    "tempCleaned": True,
                    "completedCount": 0,
                    "addedCount": 0,
                    "error": base_err,
                    "retrySafe": False,
                }
            return {
                "ok": False,
                "outcome": cl_outcome,
                "code": "mpd_ack",
                "ackCode": exc.ack_code,
                "ackCommand": exc.ack_command,
                "playlistName": name,
                "tempPlaylistName": tmp_name,
                "tempCleaned": False,
                "completedCount": len(clean_uris),
                "addedCount": 0,
                "error": f"{base_err}; cleanup failed: {cl_err}",
                "retrySafe": False,
            }
        except MpdUnknownOutcomeError as exc:
            return {
                "ok": False,
                "outcome": "unknown",
                "code": exc.code,
                "playlistName": name,
                "tempPlaylistName": tmp_name,
                "completedCount": len(clean_uris),
                "addedCount": 0,
                "error": _sanitize_error_text(exc.message, secret=conn._secret()),
                "retrySafe": False,
            }

        return {
            "ok": True,
            "outcome": "ok",
            "playlistName": name,
            "created": True,
            "method": "temp_add_rename",
            "addedCount": len(clean_uris),
            "completedCount": len(clean_uris) + 1,
            "retrySafe": True,
        }

    # Add to Existing Playlist: verify destination still exists before dispatching `playlistadd`
    # so we do not knowingly recreate an already-deleted playlist.
    if not caps.get("listplaylist", False):
        return {
            "ok": False,
            "outcome": "failed",
            "code": "unsupported",
            "playlistName": name,
            "completedCount": 0,
            "error": "MPD server does not allow verifying destination playlist existence.",
            "retrySafe": False,
        }
    if not _playlist_exists_bounded(conn, name, timeout, max_bytes):
        return {
            "ok": False,
            "outcome": "failed",
            "code": "no_such_playlist",
            "ackCode": 50,
            "playlistName": name,
            "completedCount": 0,
            "addedCount": 0,
            "error": f"Playlist '{name}' no longer exists.",
            "retrySafe": False,
        }

    if len(clean_uris) == 1:
        try:
            conn.execute("playlistadd", (name, clean_uris[0]), timeout=timeout, max_bytes=max_bytes)
        except MpdAckError as exc:
            return {
                "ok": False,
                "outcome": "failed",
                "code": "mpd_ack",
                "ackCode": exc.ack_code,
                "ackCommand": exc.ack_command,
                "playlistName": name,
                "completedCount": 0,
                "failedIndex": 0,
                "error": _sanitize_error_text(exc.ack_message, secret=conn._secret()),
                "retrySafe": False,
            }
        except MpdUnknownOutcomeError as exc:
            return {
                "ok": False,
                "outcome": "unknown",
                "code": exc.code,
                "playlistName": name,
                "completedCount": 0,
                "failedIndex": None,
                "error": _sanitize_error_text(exc.message, secret=conn._secret()),
                "retrySafe": False,
            }
        return {
            "ok": True,
            "outcome": "ok",
            "playlistName": name,
            "addedCount": 1,
            "completedCount": 1,
            "retrySafe": True,
        }

    cmds_existing: List[Tuple[str, Sequence[Any]]] = [("playlistadd", (name, u)) for u in clean_uris]
    batch_res_ex = conn.execute_batch(cmds_existing, timeout=timeout, max_bytes=max_bytes)
    batch_res_ex["playlistName"] = name
    batch_res_ex["addedCount"] = int(batch_res_ex.get("completedCount", 0))
    batch_res_ex.pop("results", None)
    return batch_res_ex


def op_playlist_remove_entry(
    conn: MpdConnection,
    raw_name: str,
    pos: int,
    expected_fingerprint: str,
    timeout: float,
    max_bytes: int,
    max_verify_items: int = MAX_PLAYLIST_VERIFY_ENTRIES,
) -> Dict[str, Any]:
    """Remove entry at `pos` via `playlistdelete` with pre-flight full ordered-URI verification.

    Note: Because MPD provides no server-side CAS on stored playlists, a tiny
    unavoidable residual race window remains between pre-flight `listplaylist`
    and `playlistdelete`. Pre-flight ordered-content verification minimizes
    stale-index edits without claiming transactional isolation.
    """
    name = validate_existing_playlist_name(raw_name)
    fp = validate_playlist_fingerprint(expected_fingerprint)
    if pos < 0:
        raise MpdProtocolError("invalid_argument", "Playlist entry position must be non-negative")

    cap_info = conn.probe_capabilities()
    caps = cap_info["capabilities"]
    if not caps.get("playlistdelete", False) or not caps.get("listplaylist", False):
        return {
            "ok": False,
            "outcome": "failed",
            "code": "unsupported",
            "playlistName": name,
            "completedCount": 0,
            "error": "MPD server does not permit verified playlist entry removal.",
            "retrySafe": False,
        }

    try:
        uris, truncated, _reason = _read_full_playlist_uris(
            conn,
            name,
            timeout=timeout,
            max_bytes=max_bytes,
            max_entries=max_verify_items,
        )
    except MpdAckError as exc:
        if exc.ack_code == 50:
            return {
                "ok": False,
                "outcome": "failed",
                "code": "no_such_playlist",
                "ackCode": exc.ack_code,
                "playlistName": name,
                "completedCount": 0,
                "error": f"Playlist '{name}' no longer exists.",
                "retrySafe": False,
            }
        raise

    if truncated:
        return {
            "ok": False,
            "outcome": "failed",
            "code": "playlist_unverifiable",
            "playlistName": name,
            "completedCount": 0,
            "error": "Playlist exceeds bounded verification limits; positional removal refused.",
            "retrySafe": False,
        }

    actual_fp = compute_playlist_fingerprint(uris)
    if actual_fp != fp or pos >= len(uris):
        return {
            "ok": False,
            "outcome": "failed",
            "code": "stale_playlist",
            "playlistName": name,
            "completedCount": 0,
            "error": "Playlist changed externally; refreshed.",
            "retrySafe": False,
        }

    try:
        conn.execute("playlistdelete", (name, pos), timeout=timeout)
    except MpdAckError as exc:
        code = "no_such_playlist" if exc.ack_code == 50 else "mpd_ack"
        return {
            "ok": False,
            "outcome": "failed",
            "code": code,
            "ackCode": exc.ack_code,
            "ackCommand": exc.ack_command,
            "playlistName": name,
            "completedCount": 0,
            "error": _sanitize_error_text(exc.ack_message, secret=conn._secret()),
            "retrySafe": False,
        }

    return {
        "ok": True,
        "outcome": "ok",
        "playlistName": name,
        "removedPos": pos,
        "completedCount": 1,
        "retrySafe": True,
    }


def op_playlist_move_entry(
    conn: MpdConnection,
    raw_name: str,
    from_pos: int,
    to_pos: int,
    expected_fingerprint: str,
    timeout: float,
    max_bytes: int,
    max_verify_items: int = MAX_PLAYLIST_VERIFY_ENTRIES,
) -> Dict[str, Any]:
    """Reorder entry `from_pos -> to_pos` via `playlistmove` with full ordered-URI verification.

    Note: Because MPD provides no server-side CAS on stored playlists, a tiny
    unavoidable residual race window remains between pre-flight `listplaylist`
    and `playlistmove`. Pre-flight ordered-content verification minimizes
    stale-index edits without claiming transactional isolation.
    """
    name = validate_existing_playlist_name(raw_name)
    fp = validate_playlist_fingerprint(expected_fingerprint)
    if from_pos < 0 or to_pos < 0 or from_pos == to_pos:
        raise MpdProtocolError("invalid_argument", "Invalid playlist move positions")

    cap_info = conn.probe_capabilities()
    caps = cap_info["capabilities"]
    if not caps.get("playlistmove", False) or not caps.get("listplaylist", False):
        return {
            "ok": False,
            "outcome": "failed",
            "code": "unsupported",
            "playlistName": name,
            "completedCount": 0,
            "error": "MPD server does not permit verified playlist reordering.",
            "retrySafe": False,
        }

    try:
        uris, truncated, _reason = _read_full_playlist_uris(
            conn,
            name,
            timeout=timeout,
            max_bytes=max_bytes,
            max_entries=max_verify_items,
        )
    except MpdAckError as exc:
        if exc.ack_code == 50:
            return {
                "ok": False,
                "outcome": "failed",
                "code": "no_such_playlist",
                "ackCode": exc.ack_code,
                "playlistName": name,
                "completedCount": 0,
                "error": f"Playlist '{name}' no longer exists.",
                "retrySafe": False,
            }
        raise

    if truncated:
        return {
            "ok": False,
            "outcome": "failed",
            "code": "playlist_unverifiable",
            "playlistName": name,
            "completedCount": 0,
            "error": "Playlist exceeds bounded verification limits; positional reordering refused.",
            "retrySafe": False,
        }

    actual_fp = compute_playlist_fingerprint(uris)
    if actual_fp != fp or from_pos >= len(uris) or to_pos >= len(uris):
        return {
            "ok": False,
            "outcome": "failed",
            "code": "stale_playlist",
            "playlistName": name,
            "completedCount": 0,
            "error": "Playlist changed externally; refreshed.",
            "retrySafe": False,
        }

    try:
        conn.execute("playlistmove", (name, from_pos, to_pos), timeout=timeout)
    except MpdAckError as exc:
        code = "no_such_playlist" if exc.ack_code == 50 else "mpd_ack"
        return {
            "ok": False,
            "outcome": "failed",
            "code": code,
            "ackCode": exc.ack_code,
            "ackCommand": exc.ack_command,
            "playlistName": name,
            "completedCount": 0,
            "error": _sanitize_error_text(exc.ack_message, secret=conn._secret()),
            "retrySafe": False,
        }

    return {
        "ok": True,
        "outcome": "ok",
        "playlistName": name,
        "fromPos": from_pos,
        "toPos": to_pos,
        "completedCount": 1,
        "retrySafe": True,
    }


def cmd_call(args: argparse.Namespace) -> int:
    cancel = SignalCancelWakeup()
    cancel.install()
    conn: Optional[MpdConnection] = None
    action = args.action
    gen = args.generation
    max_reply_bytes = max(128, min(HARD_MAX_RESPONSE_BYTES, int(args.max_bytes)))
    secret_hint = _env_secret_hint()

    stdin_uris: Optional[List[str]] = None
    uris_from_stdin = bool(getattr(args, "uris_stdin", False))

    try:
        # Validate arguments fail-closed before opening a socket.
        if uris_from_stdin and action not in ("play_now", "play_next", "append", "playlist_add"):
            raise MpdProtocolError("invalid_argument", "--uris-stdin is only supported for track URI actions")
        if action in ("play_now", "play_next", "append"):
            if uris_from_stdin:
                if args.container_kind or args.mpd_cmd:
                    raise MpdProtocolError("invalid_argument", "--uris-stdin cannot be combined with container or positional URIs")
                stdin_uris = _read_stdin_uris()
            elif args.container_kind == "playlist":
                validate_existing_playlist_name(args.playlist_name if args.playlist_name is not None else "")
            elif args.container_kind:
                build_container_filter(
                    container_kind=args.container_kind,
                    artist=args.artist,
                    artist_mode=args.artist_mode,
                    album=args.album,
                    album_artist=args.album_artist,
                    genre=args.genre,
                    folder=args.folder or "",
                )
            else:
                validate_uri_batch(args.mpd_cmd)
            if action == "play_next" and (args.max_prio_scan_pages < 1 or args.max_prio_scan_pages > MAX_PRIO_SCAN_PAGES):
                raise MpdProtocolError("invalid_argument", f"max-prio-scan-pages must be between 1 and {MAX_PRIO_SCAN_PAGES}")
        elif action == "playlists":
            if args.max_items < 1 or args.max_items > MAX_NON_WINDOWED_ITEMS:
                raise MpdProtocolError("invalid_argument", f"max-items must be between 1 and {MAX_NON_WINDOWED_ITEMS}")
        elif action == "playlist_tracks":
            validate_existing_playlist_name(args.playlist_name if args.playlist_name is not None else (args.mpd_cmd[0] if len(args.mpd_cmd) == 1 else ""))
            if args.start < 0:
                raise MpdProtocolError("invalid_argument", "Playlist start offset must be non-negative")
            if args.limit < 1 or args.limit > MAX_LIBRARY_PAGE_SIZE:
                raise MpdProtocolError("invalid_argument", f"Playlist page size must be between 1 and {MAX_LIBRARY_PAGE_SIZE}")
            if args.max_items < 1 or args.max_items > MAX_PLAYLIST_VERIFY_ENTRIES:
                raise MpdProtocolError("invalid_argument", f"max-items must be between 1 and {MAX_PLAYLIST_VERIFY_ENTRIES}")
        elif action == "playlist_create":
            raw_pl = args.playlist_name if args.playlist_name is not None else (args.mpd_cmd[0] if len(args.mpd_cmd) == 1 else "")
            validate_playlist_name(raw_pl)
        elif action == "playlist_rename":
            validate_existing_playlist_name(args.playlist_name if args.playlist_name is not None else "")
            validate_playlist_name(args.new_name if args.new_name is not None else "")
        elif action == "playlist_delete":
            raw_pl = args.playlist_name if args.playlist_name is not None else (args.mpd_cmd[0] if len(args.mpd_cmd) == 1 else "")
            validate_existing_playlist_name(raw_pl)
        elif action == "playlist_add":
            raw_pl = args.playlist_name if args.playlist_name is not None else ""
            if args.create_new:
                validate_playlist_name(raw_pl)
            else:
                validate_existing_playlist_name(raw_pl)
            if uris_from_stdin:
                if args.container_kind or args.mpd_cmd:
                    raise MpdProtocolError("invalid_argument", "--uris-stdin cannot be combined with container or positional URIs")
                stdin_uris = _read_stdin_uris()
            elif args.container_kind == "playlist":
                raise MpdProtocolError("invalid_argument", "Cannot add a stored playlist container into a playlist directly")
            elif args.container_kind:
                build_container_filter(
                    container_kind=args.container_kind,
                    artist=args.artist,
                    artist_mode=args.artist_mode,
                    album=args.album,
                    album_artist=args.album_artist,
                    genre=args.genre,
                    folder=args.folder or "",
                )
            else:
                validate_uri_batch(args.mpd_cmd)
        elif action == "playlist_remove_entry":
            validate_existing_playlist_name(args.playlist_name if args.playlist_name is not None else "")
            if args.source_pos is None or args.source_pos < 0:
                raise MpdProtocolError("invalid_argument", "playlist_remove_entry requires non-negative --source-pos")
            validate_playlist_fingerprint(args.expected_fingerprint)
            if args.max_items < 1 or args.max_items > MAX_PLAYLIST_VERIFY_ENTRIES:
                raise MpdProtocolError("invalid_argument", f"max-items must be between 1 and {MAX_PLAYLIST_VERIFY_ENTRIES}")
        elif action == "playlist_move_entry":
            validate_existing_playlist_name(args.playlist_name if args.playlist_name is not None else "")
            if args.source_pos is None or args.target_pos is None or args.source_pos < 0 or args.target_pos < 0 or args.source_pos == args.target_pos:
                raise MpdProtocolError("invalid_argument", "playlist_move_entry requires distinct non-negative --source-pos and --target-pos")
            validate_playlist_fingerprint(args.expected_fingerprint)
            if args.max_items < 1 or args.max_items > MAX_PLAYLIST_VERIFY_ENTRIES:
                raise MpdProtocolError("invalid_argument", f"max-items must be between 1 and {MAX_PLAYLIST_VERIFY_ENTRIES}")
        elif action == "browse":
            if not args.tab:
                raise MpdProtocolError("invalid_argument", "browse requires --tab")
            if args.start < 0:
                raise MpdProtocolError("invalid_argument", "Browse start offset must be non-negative")
            if args.limit < 1 or args.limit > MAX_LIBRARY_PAGE_SIZE:
                raise MpdProtocolError("invalid_argument", f"Browse page size must be between 1 and {MAX_LIBRARY_PAGE_SIZE}")
            if args.tab == "folders":
                validate_folder_path(args.folder or "")
            if args.artist:
                escape_filter_value(args.artist)
            if args.album:
                escape_filter_value(args.album)
            if args.album_artist:
                escape_filter_value(args.album_artist)
            if args.genre:
                escape_filter_value(args.genre)
        elif action == "search":
            raw_q = args.query if args.query is not None else (args.mpd_cmd[0] if len(args.mpd_cmd) == 1 else "")
            validate_search_query(raw_q)
            if args.start < 0:
                raise MpdProtocolError("invalid_argument", "Search start offset must be non-negative")
            if args.limit < 1 or args.limit > MAX_LIBRARY_PAGE_SIZE:
                raise MpdProtocolError("invalid_argument", f"Search page size must be between 1 and {MAX_LIBRARY_PAGE_SIZE}")
        elif action == "queue":
            if args.start < 0:
                raise MpdProtocolError("invalid_argument", "Queue start offset must be non-negative")
            if args.limit < 1 or args.limit > MAX_QUEUE_PAGE_SIZE:
                raise MpdProtocolError("invalid_argument", f"Queue page size must be between 1 and {MAX_QUEUE_PAGE_SIZE}")
        elif action == "reorder":
            if args.song_id is None or args.target_pos is None or args.expected_playlist is None:
                raise MpdProtocolError("invalid_argument", "reorder requires --song-id, --target-pos, and --expected-playlist")
            if args.song_id < 0 or args.target_pos < 0 or args.expected_playlist < 0:
                raise MpdProtocolError("invalid_argument", "Invalid reorder arguments")
        elif action == "save_queue":
            raw_pl_name = args.playlist_name if args.playlist_name is not None else (args.mpd_cmd[0] if len(args.mpd_cmd) == 1 else "")
            if args.playlist_name is None and len(args.mpd_cmd) > 1:
                raise MpdProtocolError("invalid_playlist_name", "Exactly one playlist name is required")
            validate_playlist_name(raw_pl_name)
        elif action == "correlate_bridge":
            raw_bus = args.bus_name if args.bus_name is not None else (args.mpd_cmd[0] if len(args.mpd_cmd) == 1 else "")
            clean_bus = _validate_mpris_bus_name(raw_bus)
            if not args.endpoint:
                raise MpdProtocolError("invalid_endpoint", "correlate_bridge requires --endpoint")
            bound_ep = parse_endpoint_id(args.endpoint)
            result = op_correlate_bridge(bound_ep, clean_bus, timeout=args.timeout)
            result["endpoint"] = bound_ep.to_public_dict()
            result["connectionGeneration"] = gen
            within_limit = _write_call_json(result, max_reply_bytes)
            return 0 if (within_limit and result.get("ok")) else 1

        conn = connect_discovered(
            endpoint_id=args.endpoint or None,
            connect_timeout=args.connect_timeout,
            command_timeout=args.timeout,
            max_response_bytes=max_reply_bytes,
            cancel=cancel,
        )
        secret_hint = conn._secret() or secret_hint
        ep_dict = conn.resolved_endpoint.to_public_dict()

        if action == "probe":
            cap_info = conn.probe_capabilities()
            snap = _fetch_snapshot_data(conn, include_outputs=True)
            result: Dict[str, Any] = {
                "ok": True,
                "outcome": "ok",
                "endpoint": ep_dict,
                "connectionGeneration": gen,
                "protocolVersion": cap_info["protocolVersion"],
                "capabilities": cap_info["capabilities"],
                "tagtypes": cap_info["tagtypes"],
                "status": snap["status"],
                "currentSong": snap["currentSong"],
                "outputs": snap.get("outputs", []),
            }
        elif action == "status":
            snap = _fetch_snapshot_data(conn, include_outputs=False)
            result = {
                "ok": True,
                "outcome": "ok",
                "endpoint": ep_dict,
                "connectionGeneration": gen,
                "status": snap["status"],
                "currentSong": snap["currentSong"],
            }
        elif action == "queue":
            result = op_queue(
                conn,
                start=args.start,
                limit=args.limit,
                timeout=args.timeout,
                max_bytes=max_reply_bytes,
            )
            result["endpoint"] = ep_dict
            result["connectionGeneration"] = gen
        elif action == "browse":
            result = op_browse(
                conn,
                tab=args.tab,
                artist=args.artist,
                artist_mode=args.artist_mode,
                album=args.album,
                album_artist=args.album_artist,
                genre=args.genre,
                folder=args.folder or "",
                all_tracks=bool(args.all_tracks),
                start=args.start,
                limit=args.limit,
                timeout=args.timeout,
                max_bytes=max_reply_bytes,
                max_non_windowed_items=args.max_items,
            )
            result["endpoint"] = ep_dict
            result["connectionGeneration"] = gen
        elif action == "search":
            raw_q = args.query if args.query is not None else args.mpd_cmd[0]
            result = op_search(
                conn,
                raw_query=raw_q,
                start=args.start,
                limit=args.limit,
                timeout=args.timeout,
                max_bytes=max_reply_bytes,
            )
            result["endpoint"] = ep_dict
            result["connectionGeneration"] = gen
        elif action == "playlists":
            result = op_list_playlists(
                conn,
                timeout=args.timeout,
                max_bytes=max_reply_bytes,
                max_non_windowed_items=args.max_items,
            )
            result["endpoint"] = ep_dict
            result["connectionGeneration"] = gen
        elif action == "playlist_tracks":
            raw_pl_name = args.playlist_name if args.playlist_name is not None else args.mpd_cmd[0]
            result = op_playlist_tracks(
                conn,
                raw_name=raw_pl_name,
                start=args.start,
                limit=args.limit,
                timeout=args.timeout,
                max_bytes=max_reply_bytes,
                max_verify_items=args.max_items,
            )
            result["endpoint"] = ep_dict
            result["connectionGeneration"] = gen
        elif action == "playlist_create":
            raw_pl_name = args.playlist_name if args.playlist_name is not None else args.mpd_cmd[0]
            result = op_playlist_create(
                conn,
                raw_name=raw_pl_name,
                timeout=args.timeout,
                max_bytes=max_reply_bytes,
            )
            result["endpoint"] = ep_dict
            result["connectionGeneration"] = gen
        elif action == "playlist_rename":
            result = op_playlist_rename(
                conn,
                raw_old_name=args.playlist_name or "",
                raw_new_name=args.new_name or "",
                timeout=args.timeout,
                max_bytes=max_reply_bytes,
            )
            result["endpoint"] = ep_dict
            result["connectionGeneration"] = gen
        elif action == "playlist_delete":
            raw_pl_name = args.playlist_name if args.playlist_name is not None else args.mpd_cmd[0]
            result = op_playlist_delete(
                conn,
                raw_name=raw_pl_name,
                timeout=args.timeout,
            )
            result["endpoint"] = ep_dict
            result["connectionGeneration"] = gen
        elif action == "playlist_add":
            target_uris = (
                stdin_uris
                if stdin_uris is not None
                else (
                    resolve_container_uris(
                        conn,
                        container_kind=args.container_kind,
                        artist=args.artist,
                        artist_mode=args.artist_mode,
                        album=args.album,
                        album_artist=args.album_artist,
                        genre=args.genre,
                        folder=args.folder or "",
                        timeout=args.timeout,
                        max_bytes=max_reply_bytes,
                    )
                    if args.container_kind
                    else args.mpd_cmd
                )
            )
            result = op_playlist_add(
                conn,
                raw_name=args.playlist_name or "",
                uris=target_uris,
                create_new=bool(args.create_new),
                timeout=args.timeout,
                max_bytes=max_reply_bytes,
            )
            result["endpoint"] = ep_dict
            result["connectionGeneration"] = gen
        elif action == "playlist_remove_entry":
            assert args.source_pos is not None and args.expected_fingerprint is not None
            result = op_playlist_remove_entry(
                conn,
                raw_name=args.playlist_name or "",
                pos=args.source_pos,
                expected_fingerprint=args.expected_fingerprint,
                timeout=args.timeout,
                max_bytes=max_reply_bytes,
                max_verify_items=args.max_items,
            )
            result["endpoint"] = ep_dict
            result["connectionGeneration"] = gen
        elif action == "playlist_move_entry":
            assert args.source_pos is not None and args.target_pos is not None and args.expected_fingerprint is not None
            result = op_playlist_move_entry(
                conn,
                raw_name=args.playlist_name or "",
                from_pos=args.source_pos,
                to_pos=args.target_pos,
                expected_fingerprint=args.expected_fingerprint,
                timeout=args.timeout,
                max_bytes=max_reply_bytes,
                max_verify_items=args.max_items,
            )
            result["endpoint"] = ep_dict
            result["connectionGeneration"] = gen
        elif action == "play_now":
            if stdin_uris is not None:
                target_uris = stdin_uris
            elif args.container_kind == "playlist":
                target_uris = resolve_playlist_uris(
                    conn,
                    raw_name=args.playlist_name or "",
                    timeout=args.timeout,
                    max_bytes=max_reply_bytes,
                )
            elif args.container_kind:
                target_uris = resolve_container_uris(
                    conn,
                    container_kind=args.container_kind,
                    artist=args.artist,
                    artist_mode=args.artist_mode,
                    album=args.album,
                    album_artist=args.album_artist,
                    genre=args.genre,
                    folder=args.folder or "",
                    timeout=args.timeout,
                    max_bytes=max_reply_bytes,
                )
            else:
                target_uris = args.mpd_cmd
            result = op_play_now(
                conn,
                uris=target_uris,
                expected_playlist=args.expected_playlist,
                expected_song_id=args.expected_song_id,
                expected_state=args.expected_state,
                timeout=args.timeout,
                max_bytes=max_reply_bytes,
            )
            result["endpoint"] = ep_dict
            result["connectionGeneration"] = gen
        elif action == "play_next":
            if stdin_uris is not None:
                target_uris = stdin_uris
            elif args.container_kind == "playlist":
                target_uris = resolve_playlist_uris(
                    conn,
                    raw_name=args.playlist_name or "",
                    timeout=args.timeout,
                    max_bytes=max_reply_bytes,
                )
            elif args.container_kind:
                target_uris = resolve_container_uris(
                    conn,
                    container_kind=args.container_kind,
                    artist=args.artist,
                    artist_mode=args.artist_mode,
                    album=args.album,
                    album_artist=args.album_artist,
                    genre=args.genre,
                    folder=args.folder or "",
                    timeout=args.timeout,
                    max_bytes=max_reply_bytes,
                )
            else:
                target_uris = args.mpd_cmd
            result = op_play_next(
                conn,
                uris=target_uris,
                expected_playlist=args.expected_playlist,
                expected_song_id=args.expected_song_id,
                expected_state=args.expected_state,
                timeout=args.timeout,
                max_bytes=max_reply_bytes,
                max_prio_scan_pages=args.max_prio_scan_pages,
            )
            result["endpoint"] = ep_dict
            result["connectionGeneration"] = gen
        elif action == "append":
            if stdin_uris is not None:
                target_uris = stdin_uris
            elif args.container_kind == "playlist":
                target_uris = resolve_playlist_uris(
                    conn,
                    raw_name=args.playlist_name or "",
                    timeout=args.timeout,
                    max_bytes=max_reply_bytes,
                )
            elif args.container_kind:
                target_uris = resolve_container_uris(
                    conn,
                    container_kind=args.container_kind,
                    artist=args.artist,
                    artist_mode=args.artist_mode,
                    album=args.album,
                    album_artist=args.album_artist,
                    genre=args.genre,
                    folder=args.folder or "",
                    timeout=args.timeout,
                    max_bytes=max_reply_bytes,
                )
            else:
                target_uris = args.mpd_cmd
            result = op_append(
                conn,
                uris=target_uris,
                timeout=args.timeout,
                max_bytes=max_reply_bytes,
            )
            result["endpoint"] = ep_dict
            result["connectionGeneration"] = gen
        elif action == "reorder":
            assert args.song_id is not None and args.target_pos is not None and args.expected_playlist is not None
            result = op_reorder(
                conn,
                song_id=args.song_id,
                target_pos=args.target_pos,
                expected_playlist=args.expected_playlist,
                timeout=args.timeout,
            )
            result["endpoint"] = ep_dict
            result["connectionGeneration"] = gen
        elif action == "save_queue":
            raw_pl_name = args.playlist_name if args.playlist_name is not None else args.mpd_cmd[0]
            result = op_save_queue(
                conn,
                raw_name=raw_pl_name,
                replace=bool(args.replace),
                timeout=args.timeout,
            )
            result["endpoint"] = ep_dict
            result["connectionGeneration"] = gen
        elif action == "command":
            if not args.mpd_cmd:
                raise MpdProtocolError("invalid_command", "Missing MPD command")
            cmd_name = args.mpd_cmd[0]
            cmd_args = args.mpd_cmd[1:]
            lines = conn.execute(cmd_name, cmd_args, timeout=args.timeout, max_bytes=max_reply_bytes)
            result = {
                "ok": True,
                "outcome": "ok",
                "endpoint": ep_dict,
                "connectionGeneration": gen,
                "lines": lines,
            }
        elif action == "batch":
            raw_json = args.batch_json if args.batch_json is not None else sys.stdin.read(DEFAULT_MAX_RESPONSE_BYTES + 1)
            if len(raw_json.encode("utf-8")) > DEFAULT_MAX_RESPONSE_BYTES:
                raise MpdProtocolError("batch_too_large", "Batch specification exceeded byte limit")
            parsed = json.loads(raw_json)
            if not isinstance(parsed, list):
                raise MpdProtocolError("invalid_batch", "Batch payload must be a JSON array")
            cmd_list: List[Tuple[str, Sequence[Any]]] = []
            for item in parsed:
                if not isinstance(item, list) or not item or not isinstance(item[0], str):
                    raise MpdProtocolError("invalid_batch", "Each batch entry must be [command, ...args]")
                cmd_list.append((item[0], item[1:]))
            batch_res = conn.execute_batch(cmd_list, timeout=args.timeout, max_bytes=max_reply_bytes)
            batch_res["endpoint"] = ep_dict
            batch_res["connectionGeneration"] = gen
            result = batch_res
        else:
            raise MpdProtocolError("unknown_action", f"Unsupported action: {action}")

        within_limit = _write_call_json(result, max_reply_bytes)
        return 0 if (within_limit and result.get("ok")) else 1
    except MpdAckError as exc:
        payload = {
            "ok": False,
            "outcome": "failed",
            "code": "mpd_ack",
            "ackCode": exc.ack_code,
            "failedIndex": exc.cmd_index,
            "ackCommand": _sanitize_error_text(exc.ack_command, secret=secret_hint),
            "completedCount": 0,
            "error": _sanitize_error_text(exc.ack_message, secret=secret_hint),
            "retrySafe": False,
            "endpoint": conn.resolved_endpoint.to_public_dict() if conn else None,
            "connectionGeneration": gen,
        }
        _write_call_json(payload, max_reply_bytes)
        return 1
    except MpdUnknownOutcomeError as exc:
        payload = {
            "ok": False,
            "outcome": "unknown",
            "code": exc.code,
            "completedCount": exc.completed_count,
            "error": _sanitize_error_text(exc.message, secret=secret_hint),
            "retrySafe": False,
            "endpoint": conn.resolved_endpoint.to_public_dict() if conn else None,
            "connectionGeneration": gen,
        }
        _write_call_json(payload, max_reply_bytes)
        return 1
    except (MpdError, json.JSONDecodeError) as exc:
        code = exc.code if isinstance(exc, MpdError) else "invalid_json"
        outcome = exc.outcome if isinstance(exc, MpdError) else "failed"
        msg = exc.message if isinstance(exc, MpdError) else str(exc)
        payload = {
            "ok": False,
            "outcome": outcome,
            "code": code,
            "error": _sanitize_error_text(msg, secret=secret_hint),
            "retrySafe": False,
            "endpoint": conn.resolved_endpoint.to_public_dict() if conn else None,
            "connectionGeneration": gen,
        }
        _write_call_json(payload, max_reply_bytes)
        return 1
    finally:
        if conn is not None:
            conn.close()
        cancel.close()


def validate_mpd_identifier(raw_value: Any, label: str = "MPD identifier", allow_empty: bool = False) -> str:
    """Validate an exact MPD operational identifier without trimming or truncation."""
    if not isinstance(raw_value, str):
        raise MpdProtocolError("invalid_argument", f"{label} must be a string")
    if not allow_empty and raw_value == "":
        raise MpdProtocolError("invalid_argument", f"{label} cannot be empty")
    if len(raw_value) > MAX_MPD_IDENTIFIER_LEN:
        raise MpdProtocolError("invalid_argument", f"{label} exceeds maximum length")
    if "\x00" in raw_value or "\r" in raw_value or "\n" in raw_value:
        raise MpdProtocolError("invalid_argument", f"{label} contains forbidden control characters")
    return raw_value


def _load_media_artwork_module() -> Any:
    parent_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if parent_dir not in sys.path:
        sys.path.insert(0, parent_dir)
    import media_artwork as _ma
    return _ma


def resolve_album_sample_uri(
    conn: MpdConnection,
    album: str,
    album_artist: Optional[str] = None,
    artist_mode: str = "albumartist",
    genre: Optional[str] = None,
    deadline: Optional[float] = None,
) -> str:
    """Resolve one representative track URI for an album strictly via MPD `find ... window 0:1`."""
    if not conn.capabilities.get("find", False):
        raise MpdError("unsupported", "MPD server does not allow 'find'")
    valid_album = validate_mpd_identifier(album, "Album", allow_empty=False)
    valid_artist = validate_mpd_identifier(album_artist or "", "Album artist", allow_empty=True)
    valid_genre = validate_mpd_identifier(genre or "", "Genre", allow_empty=True)
    eff_mode = artist_mode if artist_mode in ("albumartist", "artist_fallback", "artist", "dec06", "untagged") else "albumartist"
    filts = _album_filters_for_mode(
        valid_album,
        album_artist=valid_artist if valid_artist != "" else None,
        artist_mode=eff_mode,
        genre=valid_genre if valid_genre != "" else None,
    )
    for filt in filts:
        rem: Optional[float] = None
        if deadline is not None:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise MpdError("timeout", "Artwork transfer exceeded deadline")
        lines = conn.execute("find", (filt, "window", "0:1"), timeout=rem, max_bytes=DEFAULT_MAX_RESPONSE_BYTES)
        recs = parse_records(lines, ("file",))
        for rec in recs:
            uri = rec.get("file", "")
            if uri:
                return validate_mpd_identifier(uri, "Track URI", allow_empty=False)
    raise MpdError("not_found", "No track found for album")


def fetch_mpd_artwork_bytes(
    conn: MpdConnection,
    uri: str,
    deadline: float,
    binary_limit: int = ARTWORK_BINARY_LIMIT,
    max_bytes: int = MAX_ARTWORK_BYTES,
) -> Tuple[bytes, str]:
    """Fetch binary artwork via `readpicture` with `albumart` fallback under strict caps.

    Negotiates `binarylimit 65536` when supported, validates chunk offsets,
    declared-size consistency, binary framing, 2 MiB aggregate cap, and the
    shared transfer deadline.
    """
    valid_uri = validate_mpd_identifier(uri, "Track URI", allow_empty=False)
    limit_bytes = max(1, min(MAX_ARTWORK_BYTES, int(max_bytes)))
    req_binary_limit = max(1024, min(limit_bytes, int(binary_limit)))

    can_readpicture = bool(conn.capabilities.get("readpicture", False))
    can_albumart = bool(conn.capabilities.get("albumart", False))
    can_binarylimit = bool(conn.capabilities.get("binarylimit", False))
    if not can_readpicture and not can_albumart:
        raise MpdError("unsupported", "MPD server does not support readpicture or albumart")

    enforced_chunk_limit: Optional[int] = None
    if can_binarylimit:
        rem = deadline - time.monotonic()
        if rem <= 0:
            raise MpdError("timeout", "Artwork transfer exceeded deadline")
        try:
            conn.execute("binarylimit", (req_binary_limit,), timeout=rem, max_bytes=4096)
            enforced_chunk_limit = req_binary_limit
        except MpdAckError as exc:
            # Older or restricted MPD instances may reject `binarylimit`; continue
            # with strict aggregate/offset validation unless a transport error occurred.
            if exc.ack_code not in (4, 5):
                raise

    aggregate_bytes = 0

    def _retrieve(cmd_name: str) -> Optional[bytes]:
        nonlocal aggregate_bytes
        offset = 0
        expected_size: Optional[int] = None
        chunks = bytearray()
        chunk_count = 0
        while True:
            if chunk_count >= MAX_ARTWORK_CHUNKS:
                conn.close()
                raise MpdProtocolError("too_many_chunks", "MPD artwork transfer exceeded maximum chunk count")
            if time.monotonic() >= deadline:
                conn.close()
                raise MpdError("timeout", "Artwork transfer exceeded deadline")
            remaining_aggregate = limit_bytes - aggregate_bytes
            if remaining_aggregate <= 0:
                conn.close()
                raise MpdProtocolError("size_limit", "MPD artwork aggregate transfer exceeds 2 MiB size limit")
            try:
                res = conn.execute_binary_chunk(
                    cmd_name,
                    valid_uri,
                    offset,
                    deadline=deadline,
                    max_chunk_bytes=enforced_chunk_limit,
                    max_total_bytes=min(limit_bytes, offset + remaining_aggregate),
                )
            except MpdAckError as exc:
                if offset > 0 or aggregate_bytes > 0:
                    conn.close()
                    raise MpdProtocolError(
                        "incomplete_transfer",
                        f"MPD interrupted artwork transfer with ACK [{exc.ack_code}] after {aggregate_bytes} bytes",
                    )
                raise
            if res["status"] == "ok_no_binary":
                if offset == 0 and (res["size"] is None or res["size"] == 0):
                    return None
                conn.close()
                raise MpdProtocolError("incomplete_transfer", "MPD returned OK before artwork transfer completed")

            declared_size = res["size"]
            data = res["data"]
            assert isinstance(declared_size, int)
            assert isinstance(data, bytes)
            if declared_size == 0:
                if len(data) > 0:
                    conn.close()
                    raise MpdProtocolError("inconsistent_size", "MPD sent binary bytes for zero-length artwork")
                if offset == 0:
                    return None
                conn.close()
                raise MpdProtocolError("inconsistent_size", "MPD artwork declared size changed to zero mid-transfer")
            if expected_size is None:
                if declared_size > limit_bytes or aggregate_bytes + declared_size > limit_bytes:
                    conn.close()
                    raise MpdProtocolError("size_limit", "MPD artwork exceeds 2 MiB size limit")
                expected_size = declared_size
            elif declared_size != expected_size:
                conn.close()
                raise MpdProtocolError("inconsistent_size", "MPD artwork declared size changed across chunks")
            if len(data) == 0:
                conn.close()
                raise MpdProtocolError("incomplete_transfer", "MPD returned empty binary chunk before completion")
            if offset + len(data) > expected_size:
                conn.close()
                raise MpdProtocolError("inconsistent_size", "MPD artwork exceeded declared size")
            if aggregate_bytes + len(data) > limit_bytes:
                conn.close()
                raise MpdProtocolError("size_limit", "MPD artwork exceeded 2 MiB size limit")
            chunks.extend(data)
            offset += len(data)
            aggregate_bytes += len(data)
            chunk_count += 1
            if offset == expected_size:
                return bytes(chunks)

    if can_readpicture:
        try:
            raw = _retrieve("readpicture")
            if raw is not None:
                return raw, "readpicture"
        except MpdAckError as exc:
            if aggregate_bytes == 0 and exc.ack_code in (4, 5, 50) and can_albumart:
                pass
            elif aggregate_bytes == 0 and exc.ack_code == 50:
                raise MpdError("not_found", "No artwork available for track")
            else:
                raise

    if can_albumart:
        if aggregate_bytes > 0:
            conn.close()
            raise MpdProtocolError("incomplete_transfer", "Refusing albumart fallback after partial binary payload")
        try:
            raw = _retrieve("albumart")
            if raw is not None:
                return raw, "albumart"
        except MpdAckError as exc:
            if aggregate_bytes == 0 and exc.ack_code == 50:
                raise MpdError("not_found", "No artwork available for track")
            raise

    raise MpdError("not_found", "No artwork available for track")


def cmd_art(args: argparse.Namespace) -> int:
    """Retrieve, validate, isolate-decode, and cache MPD binary artwork."""
    cancel = SignalCancelWakeup()
    cancel.install()
    conn: Optional[MpdConnection] = None
    gen = args.generation
    secret_hint = _env_secret_hint()
    ma = _load_media_artwork_module()

    def _emit_art_err(code: str, message: str, uri: str = "") -> int:
        payload: Dict[str, Any] = {
            "ok": False,
            "code": code,
            "reason": code,
            "error": _sanitize_error_text(message, secret=secret_hint),
            "endpoint": conn.resolved_endpoint.to_public_dict() if conn else None,
            "connectionGeneration": gen,
        }
        if uri and len(uri.encode("utf-8")) <= 512:
            payload["uri"] = uri
        _write_call_json(payload, ARTWORK_MAX_REPLY_BYTES)
        return 1

    resolved_uri = ""
    try:
        if gen < 0:
            raise MpdProtocolError("invalid_argument", "Generation must be non-negative")
        timeout = float(args.timeout)
        if not math.isfinite(timeout) or timeout <= 0.0:
            raise MpdProtocolError("invalid_argument", "Artwork timeout must be a positive finite number")
        timeout = min(30.0, timeout)

        has_uri_arg = args.uri is not None and args.uri != ""
        has_uri_stdin = bool(getattr(args, "uri_stdin", False))
        has_album = args.album is not None and args.album != ""
        target_modes = int(has_uri_arg) + int(has_uri_stdin) + int(has_album)
        if target_modes != 1:
            raise MpdProtocolError("invalid_argument", "Exactly one of --uri, --uri-stdin, or --album must be provided")
        if has_uri_arg:
            resolved_uri = validate_mpd_identifier(args.uri, "Track URI", allow_empty=False)
        elif has_uri_stdin:
            resolved_uri = _read_stdin_single_uri()
        else:
            validate_mpd_identifier(args.album, "Album", allow_empty=False)
            if args.album_artist is not None:
                validate_mpd_identifier(args.album_artist, "Album artist", allow_empty=True)
            if args.genre is not None:
                validate_mpd_identifier(args.genre, "Genre", allow_empty=True)

        binary_limit = int(args.binary_limit)
        if binary_limit < 1024 or binary_limit > MAX_ARTWORK_BYTES:
            raise MpdProtocolError("invalid_argument", f"binary-limit must be between 1024 and {MAX_ARTWORK_BYTES}")
        max_art_bytes = int(args.max_bytes)
        if max_art_bytes < 1024 or max_art_bytes > MAX_ARTWORK_BYTES:
            raise MpdProtocolError("invalid_argument", f"max-bytes must be between 1024 and {MAX_ARTWORK_BYTES}")

        cache_dir = args.cache_dir if args.cache_dir else ma.default_mpd_cache_dir()
        ma._ensure_cache_dir(cache_dir)

        transfer_deadline = time.monotonic() + timeout
        connect_rem = max(0.05, min(float(args.connect_timeout), transfer_deadline - time.monotonic()))
        conn = connect_discovered(
            endpoint_id=args.endpoint or None,
            connect_timeout=connect_rem,
            command_timeout=max(0.05, transfer_deadline - time.monotonic()),
            max_response_bytes=DEFAULT_MAX_RESPONSE_BYTES,
            cancel=cancel,
        )
        secret_hint = conn._secret() or secret_hint
        ep_dict = conn.resolved_endpoint.to_public_dict()
        if args.endpoint and not args.endpoint.startswith("tcp:localhost:"):
            ok_gen, gen_reason = validate_generation_binding(args.endpoint, gen, conn.resolved_endpoint.id, gen)
            if not ok_gen:
                raise MpdError(gen_reason, "Endpoint/generation mismatch")

        rem = transfer_deadline - time.monotonic()
        if rem <= 0:
            raise MpdError("timeout", "Artwork transfer exceeded deadline")
        conn.probe_capabilities(timeout=rem, include_tagtypes=False)

        if not conn.capabilities.get("readpicture", False) and not conn.capabilities.get("albumart", False):
            raise MpdError("unsupported", "MPD server does not support readpicture or albumart")

        if has_album:
            resolved_uri = resolve_album_sample_uri(
                conn,
                album=args.album,
                album_artist=args.album_artist,
                artist_mode=args.artist_mode,
                genre=args.genre,
                deadline=transfer_deadline,
            )

        cache_key = f"mpd:{conn.resolved_endpoint.id}:{resolved_uri}"
        if not args.no_cache:
            hit = ma.lookup_cached_thumbnail(cache_dir, cache_key)
            if hit is not None:
                conn.close()
                payload: Dict[str, Any] = {
                    "ok": True,
                    "path": hit["path"],
                    "cached": True,
                    "expiresAt": hit["expiresAt"],
                    "endpoint": ep_dict,
                    "connectionGeneration": gen,
                }
                if resolved_uri and len(resolved_uri.encode("utf-8")) <= 512:
                    payload["uri"] = resolved_uri
                return 0 if _write_call_json(payload, ARTWORK_MAX_REPLY_BYTES) else 1

        raw_bytes, source = fetch_mpd_artwork_bytes(
            conn,
            resolved_uri,
            deadline=transfer_deadline,
            binary_limit=binary_limit,
            max_bytes=max_art_bytes,
        )
        # Close MPD socket immediately once binary transfer finishes so zero MPD
        # sockets stay open during isolated image decoding.
        conn.close()

        if cancel.cancelled:
            raise MpdError("cancelled", "Operation cancelled")

        decoded = ma.decode_and_cache_bytes(
            raw_bytes,
            cache_key=cache_key,
            cache_dir=cache_dir,
            max_files=ma.MPD_MAX_CACHE_FILES,
            max_bytes=ma.MPD_MAX_CACHE_TOTAL_BYTES,
            decoder_pref=args.decoder,
            cancel_state=cancel.state,
            cancel_fd=cancel.read_fd,
        )
        payload = {
            "ok": True,
            "path": decoded["path"],
            "cached": False,
            "source": source,
            "expiresAt": decoded["expiresAt"],
            "endpoint": ep_dict,
            "connectionGeneration": gen,
        }
        if resolved_uri and len(resolved_uri.encode("utf-8")) <= 512:
            payload["uri"] = resolved_uri
        return 0 if _write_call_json(payload, ARTWORK_MAX_REPLY_BYTES) else 1
    except ma.ArtworkError as exc:
        return _emit_art_err(exc.reason, f"Artwork error: {exc.reason}", uri=resolved_uri)
    except MpdAckError as exc:
        code = "not_found" if exc.ack_code == 50 else "mpd_ack"
        return _emit_art_err(code, exc.ack_message, uri=resolved_uri)
    except MpdUnknownOutcomeError as exc:
        return _emit_art_err(exc.code, exc.message, uri=resolved_uri)
    except MpdError as exc:
        return _emit_art_err(exc.code, exc.message, uri=resolved_uri)
    except Exception:
        return _emit_art_err("internal_error", "Unexpected artwork processing failure", uri=resolved_uri)
    finally:
        if conn is not None:
            conn.close()
        cancel.close()


