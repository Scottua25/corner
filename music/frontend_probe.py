#!/usr/bin/env python3
"""On-demand external MPD frontend detector and path resolver (DEC-04).

Python 3 standard library only. Never executes shell commands or launches
applications; inspects $PATH and XDG application directories and emits a
single bounded JSON reply on stdout.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from typing import Any, Dict, List, Optional

DESKTOP_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.desktop$")
EXEC_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
ABS_PATH_RE = re.compile(r"^/[A-Za-z0-9._+/-]{1,127}$")
FORBIDDEN_RE = re.compile(r"""[\x00-\x1f\x7f\s;|&$`'"\\<>()\[\]{}*?~!#]""")

KNOWN_TUI_CLIENTS = frozenset({"rmpc", "ncmpcpp", "ncmpc", "vimpc"})

PRESET_CANDIDATES = (
    ("rmpc", "rmpc (Terminal)", "executable"),
    ("ncmpcpp", "ncmpcpp (Terminal)", "executable"),
    ("ncmpc", "ncmpc (Terminal)", "executable"),
    ("cantata.desktop", "Cantata", "desktop"),
    ("mpdevil.desktop", "mpdevil", "desktop"),
    ("ymuse.desktop", "Ymuse", "desktop"),
    ("sonata.desktop", "Sonata", "desktop"),
    ("ario.desktop", "Ario", "desktop"),
)


def _desktop_search_dirs(env: Dict[str, str]) -> List[str]:
    dirs: List[str] = []
    home = env.get("HOME", "")
    xdg_data_home = env.get("XDG_DATA_HOME", "") or (os.path.join(home, ".local", "share") if home else "")
    if xdg_data_home:
        dirs.append(os.path.join(xdg_data_home, "applications"))
    xdg_data_dirs = env.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share")
    for entry in xdg_data_dirs.split(":"):
        entry = entry.strip()
        if entry:
            dirs.append(os.path.join(entry, "applications"))
    return dirs


def _find_desktop_file(desktop_id: str, env: Dict[str, str]) -> Optional[str]:
    for base in _desktop_search_dirs(env):
        candidate = os.path.join(base, desktop_id)
        if os.path.isfile(candidate) and os.access(candidate, os.R_OK):
            return candidate
    return None


def _is_valid_executable_file(path: str) -> bool:
    return bool(path) and os.path.isfile(path) and os.access(path, os.X_OK)


def _find_binary(name: str, env: Dict[str, str]) -> Optional[str]:
    found = shutil.which(name, path=env.get("PATH"))
    if found and _is_valid_executable_file(found):
        return found
    return None


def _resolve_frontend(value: str, env: Dict[str, str]) -> Dict[str, Any]:
    if not isinstance(value, str) or value == "":
        return {"value": "", "available": False, "kind": "none", "error": "No external frontend configured"}
    if len(value) > 128 or FORBIDDEN_RE.search(value) or ".." in value or "//" in value:
        return {"value": value[:128], "available": False, "kind": "invalid", "error": "Invalid external frontend identifier"}

    if DESKTOP_RE.fullmatch(value):
        desktop_path = _find_desktop_file(value, env)
        if not desktop_path:
            return {"value": value, "available": False, "kind": "desktop", "error": f"Desktop entry '{value}' not found"}
        launcher = _find_binary("gtk-launch", env) or _find_binary("gio", env)
        if not launcher:
            return {
                "value": value,
                "available": False,
                "kind": "desktop",
                "resolvedPath": desktop_path,
                "error": "No desktop launcher (gtk-launch or gio) available",
            }
        return {
            "value": value,
            "available": True,
            "kind": "desktop",
            "resolvedPath": desktop_path,
            "desktopLauncher": launcher,
            "error": "",
        }

    if EXEC_TOKEN_RE.fullmatch(value):
        bin_path = _find_binary(value, env)
        if not bin_path:
            return {"value": value, "available": False, "kind": "executable", "error": f"Executable '{value}' not found on PATH"}
        is_tui = value.lower() in KNOWN_TUI_CLIENTS
        term = _find_binary("xdg-terminal-exec", env) if is_tui else ""
        if is_tui and not term:
            return {
                "value": value,
                "available": False,
                "kind": "executable",
                "resolvedPath": bin_path,
                "error": "Terminal launcher (xdg-terminal-exec) not found",
            }
        return {
            "value": value,
            "available": True,
            "kind": "executable",
            "resolvedPath": bin_path,
            "terminalLauncher": term or "",
            "error": "",
        }

    if ABS_PATH_RE.fullmatch(value) and not value.endswith("/"):
        if not _is_valid_executable_file(value):
            return {"value": value, "available": False, "kind": "path", "error": f"Executable '{value}' not found or not executable"}
        base = os.path.basename(value).lower()
        is_tui = base in KNOWN_TUI_CLIENTS
        term = _find_binary("xdg-terminal-exec", env) if is_tui else ""
        if is_tui and not term:
            return {
                "value": value,
                "available": False,
                "kind": "path",
                "resolvedPath": value,
                "error": "Terminal launcher (xdg-terminal-exec) not found",
            }
        return {
            "value": value,
            "available": True,
            "kind": "path",
            "resolvedPath": value,
            "terminalLauncher": term or "",
            "error": "",
        }

    return {"value": value, "available": False, "kind": "invalid", "error": "Invalid external frontend identifier"}


def _detect_presets(env: Dict[str, str]) -> List[Dict[str, str]]:
    found: List[Dict[str, str]] = []
    for value, label, kind in PRESET_CANDIDATES:
        info = _resolve_frontend(value, env)
        if info.get("available"):
            found.append({"value": value, "label": label, "kind": kind})
    return found


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Corner external MPD frontend probe")
    sub = parser.add_subparsers(dest="mode", required=True)
    sub.add_parser("list", help="Detect installed MPD frontend presets")
    p_res = sub.add_parser("resolve", help="Validate and resolve a configured external frontend")
    p_res.add_argument("target", help="Configured desktop ID, executable token, or absolute path")

    args = parser.parse_args(argv)
    env = dict(os.environ)

    if args.mode == "list":
        payload: Dict[str, Any] = {"ok": True, "presets": _detect_presets(env)}
    else:
        resolved = _resolve_frontend(args.target, env)
        payload = {"ok": bool(resolved.get("available")), "presets": [], "resolved": resolved}

    sys.stdout.write(json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
