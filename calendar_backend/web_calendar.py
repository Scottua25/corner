#!/usr/bin/env python3
"""Open the user's existing Google Calendar web app, or their browser."""
import configparser
import os
from pathlib import Path
import shlex
import shutil
import subprocess
from urllib.parse import urlsplit
import webbrowser

GOOGLE_CALENDAR = "https://calendar.google.com/"


def google_webapp():
    roots = [os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")]
    roots += (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    for root in roots:
        directory = Path(root) / "applications"
        try:
            files = sorted(directory.glob("*.desktop"))
        except OSError:
            continue
        for path in files:
            try:
                data = configparser.ConfigParser(interpolation=None, strict=False)
                data.read(path, encoding="utf-8")
                entry = data["Desktop Entry"]
                if entry.getboolean("Hidden", fallback=False) or entry.getboolean("NoDisplay", fallback=False):
                    continue
                args = shlex.split(entry.get("Exec", ""))
                if len(args) < 2 or os.path.basename(args[0]) != "omarchy-launch-webapp":
                    continue
                url = urlsplit(args[1])
                if (url.scheme == "https" and url.hostname == "calendar.google.com" and not url.username and not url.password
                        and "/ical/" not in url.path.lower() and "private-" not in args[1].lower()):
                    return path.name
            except (OSError, ValueError, KeyError, configparser.Error):
                continue
    return None


def open_browser(url):
    value = str(url or "").strip()
    if not value or len(value) > 4096 or any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch.isspace() for ch in value):
        raise ValueError("Only HTTPS calendar destinations are supported")
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError("Only HTTPS calendar destinations are supported")
    _ = parsed.port
    if not webbrowser.open(value):
        raise RuntimeError("Could not open the browser")


def open_google():
    app = google_webapp()
    if app and shutil.which("gtk-launch"):
        subprocess.Popen(["gtk-launch", app], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    else:
        open_browser(GOOGLE_CALENDAR)


if __name__ == "__main__":
    try:
        open_google()
    except Exception:
        raise SystemExit(1)
