#!/usr/bin/env python3
"""One-shot Corner account operations, adapted from Chronica's MIT setup.py.

Requests arrive on stdin; secrets and private URLs never appear in arguments
or replies. The existing fetcher owns credential storage and discovery.
"""
import importlib.util
import fcntl
import json
import os
import re
import sys
import uuid
from datetime import datetime, timedelta
from urllib.parse import urlsplit


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(os.path.dirname(__file__), filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fe = load("corner_fetch", "fetch-events.py")
ga = load("corner_google_auth", "google-auth.py")


def config():
    value = fe.safe_load_json(fe.CONFIG_PATH, max_bytes=fe.MAX_CONFIG_BYTES)
    if value is None:
        value = []
    if not isinstance(value, list):
        raise ValueError("Invalid calendar configuration")
    result = []
    for item in value:
        if not isinstance(item, dict):
            continue
        revealed = fe.reveal_secrets(item, fe.CALENDAR_SECRET_FIELDS)
        if any(item.get(f) == fe.KEYRING_MARK and not revealed.get(f) for f in fe.CALENDAR_SECRET_FIELDS):
            raise RuntimeError("Credential store unavailable")
        if fe.calendar_kind(revealed):
            copy = dict(item)
            copy.setdefault("id", fe.stable_calendar_id(revealed))
            result.append(copy)
    return result


def safe_name(value):
    value = str(value or "Calendar").strip()
    if not value or len(value) > 100 or any(ord(ch) < 32 for ch in value):
        raise ValueError("Invalid calendar name")
    return value


def secure_url(value):
    value = str(value or "").strip()
    parsed = urlsplit(value)
    if parsed.scheme not in ("https", "webcal", "webcals") or not parsed.hostname or parsed.username or parsed.password or len(value) > 4096:
        raise ValueError("An HTTPS calendar URL without embedded credentials is required")
    return value


def public_entry(entry):
    color = str(entry.get("color") or "")
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        color = "#4A90E2"
    return {"id": fe.stable_calendar_id(entry), "accountId": str(entry.get("accountId") or fe.stable_calendar_id(entry)),
            "name": safe_name(entry.get("name")), "provider": fe.calendar_kind(entry),
            "color": color, "enabled": bool(entry.get("enabled", True)),
            "writable": bool(entry.get("writable") or fe.calendar_kind(entry) in ("local", "caldav"))}


def run(payload):
    action = payload.get("action")
    fe.migrate_secrets_to_keyring()
    entries = config()
    if action == "list":
        return {"status": "success", "calendars": [public_entry(e) for e in entries], "google": fe.google_auth_summary()["state"]}
    if action == "add_local":
        if any(fe.calendar_kind(e) == "local" for e in entries):
            raise ValueError("Only one local calendar is supported")
        identifier = "local:" + uuid.uuid4().hex
        entries.append({"id": identifier, "accountId": identifier, "name": safe_name(payload.get("name") or "Local Calendar"), "type": "local", "color": "#a6e3a1", "enabled": True})
    elif action == "add_ics":
        url = secure_url(payload.get("url"))
        entry = {"id": "ics:" + uuid.uuid4().hex, "name": safe_name(payload.get("name")), "url": url, "color": "#4A90E2", "enabled": True}
        entry["accountId"] = entry["id"]
        now = datetime.now()
        if fe.fetch_calendar(entry, now - timedelta(days=45), now + timedelta(days=90)).get("status") != "ok":
            raise ValueError("Calendar subscription could not be reached")
        entries.append(entry)
    elif action == "add_caldav":
        provider = payload.get("provider")
        url = fe.CALDAV_DEFAULT_HOST if provider == "icloud" else secure_url(payload.get("url"))
        username, password = str(payload.get("username") or ""), str(payload.get("password") or "")
        if not username or not password or len(username) > 256 or len(password) > 1024:
            raise ValueError("Username and app password are required")
        account_id = "caldav:" + uuid.uuid4().hex
        found = fe.caldav_discover({"name": "Account", "caldavUrl": url, "username": username, "password": password})
        if not found:
            raise ValueError("No calendars were found")
        for item in found[:50]:
            entries.append({"id": "calendar:" + uuid.uuid4().hex, "accountId": account_id, "name": safe_name(item.get("name")), "caldavUrl": secure_url(item.get("caldavUrl")), "username": username, "password": password, "color": "#4A90E2", "enabled": True})
    elif action == "reauth_caldav":
        account_id = str(payload.get("accountId") or "")
        targets = [e for e in entries if str(e.get("accountId") or fe.stable_calendar_id(e)) == account_id and fe.calendar_kind(e) == "caldav"]
        username, password = str(payload.get("username") or ""), str(payload.get("password") or "")
        if not targets or not username or not password or len(username) > 256 or len(password) > 1024:
            raise ValueError("Account and credentials are required")
        current = fe.reveal_secrets(targets[0], fe.CALENDAR_SECRET_FIELDS)
        fe.caldav_discover({"name": "Account", "caldavUrl": current.get("caldavUrl"), "username": username, "password": password})
        for entry in targets:
            entry["username"] = username
            entry["password"] = password
    elif action == "google_connect":
        path = str(payload.get("clientPath") or "")
        if path:
            data = fe.safe_load_json(path, max_bytes=fe.MAX_CONFIG_BYTES)
            client = data.get("installed", {}) if isinstance(data, dict) else {}
        else:
            client = ga.load_saved_auth()
        if not client.get("client_id") or not client.get("client_secret"):
            raise ValueError("A project OAuth Desktop client is not configured")
        # Verify the keyring before asking the user to authorize.
        sid = "probe-" + uuid.uuid4().hex
        if fe._secret_tool(["store", "--label", "Corner credential-store check", "application", fe.KEYRING_APP, "secret-id", sid, "field", "probe"], "test") is None:
            raise RuntimeError("Credential store unavailable")
        fe._secret_tool(["clear", "application", fe.KEYRING_APP, "secret-id", sid])
        ga.authorize(client["client_id"], client["client_secret"])
        token = fe.get_google_access_token()
        if not token:
            raise RuntimeError("Google authorization could not be verified")
        calendars = fe.google_list("https://www.googleapis.com/calendar/v3/users/me/calendarList", {"minAccessRole": "reader"}, token)
        existing = {e.get("googleCalendarId") for e in entries}
        for item in calendars[:50]:
            cid = str(item.get("id") or "")
            if cid and cid not in existing:
                entries.append({"id": "google:" + uuid.uuid4().hex, "accountId": "google", "name": safe_name(item.get("summaryOverride") or item.get("summary") or "Google Calendar"), "googleCalendarId": cid, "color": item.get("backgroundColor") if re.fullmatch(r"#[0-9a-fA-F]{6}", str(item.get("backgroundColor") or "")) else "#4A90E2", "enabled": True, "writable": item.get("accessRole") in ("owner", "writer")})
    elif action == "remove":
        account_id = str(payload.get("accountId") or "")
        if not account_id or not any(str(e.get("accountId") or fe.stable_calendar_id(e)) == account_id for e in entries):
            raise ValueError("Account not found")
        removed_ids = {str(e.get("secretId")) for e in entries if str(e.get("accountId") or fe.stable_calendar_id(e)) == account_id and e.get("secretId")}
        entries = [e for e in entries if str(e.get("accountId") or fe.stable_calendar_id(e)) != account_id]
        for secret_id in removed_ids:
            if fe._secret_tool(["clear", "application", fe.KEYRING_APP, "secret-id", secret_id]) is None:
                raise RuntimeError("Calendar credentials could not be removed")
        if account_id == "google":
            if fe._secret_tool(["clear", "application", fe.KEYRING_APP, "secret-id", "google"]) is None:
                raise RuntimeError("Google credentials could not be removed")
        fe.save_calendars(entries)
        if account_id == "google":
            try:
                os.unlink(fe.AUTH_FILE)
            except FileNotFoundError:
                pass
        return {"status": "success"}
    elif action == "color":
        identifier, color = str(payload.get("id") or ""), str(payload.get("color") or "")
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ValueError("Invalid color")
        match = next((entry for entry in entries if fe.stable_calendar_id(entry) == identifier), None)
        if not match:
            raise ValueError("Calendar not found")
        match["color"] = color
    else:
        raise ValueError("Unknown calendar operation")
    fe.save_calendars(entries)
    return {"status": "success", "calendars": [public_entry(e) for e in entries]}


if __name__ == "__main__":
    try:
        if len(sys.argv) != 1:
            raise ValueError("Command arguments are not accepted")
        payload = json.loads(sys.stdin.readline(fe.MAX_CONFIG_BYTES + 1))
        if not isinstance(payload, dict):
            raise ValueError("Invalid request")
        os.makedirs(fe.STATE_DIR, mode=0o700, exist_ok=True)
        with open(os.path.join(fe.STATE_DIR, "operation.lock"), "a") as lock:
            os.chmod(lock.name, 0o600)
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = run(payload)
        print(json.dumps(result, ensure_ascii=False))
    except Exception:
        # Provider errors may contain private URLs or credentials.
        print(json.dumps({"status": "error", "message": "Calendar operation failed; check the account, connection and credential store."}))
        sys.exit(1)
