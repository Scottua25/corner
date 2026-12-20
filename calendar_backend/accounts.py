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
web = load("corner_web_calendar", "web_calendar.py")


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
    return fe.validate_calendar_url(value, allow_webcal=True)


def same_resource(a, b):
    a, b = urlsplit(a), urlsplit(b)
    port_a = a.port if a.port is not None else 443
    port_b = b.port if b.port is not None else 443
    return (a.hostname or "").lower() == (b.hostname or "").lower() and port_a == port_b and a.path.rstrip("/") == b.path.rstrip("/")


def management_url(value):
    return fe.validate_calendar_url(value, allow_webcal=False)


def public_entry(entry):
    color = str(entry.get("color") or "")
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        color = "#4A90E2"
    return {"id": fe.stable_calendar_id(entry), "accountId": str(entry.get("accountId") or fe.stable_calendar_id(entry)),
            "name": safe_name(entry.get("name")), "provider": fe.calendar_kind(entry),
            "color": color, "enabled": bool(entry.get("enabled", True)),
            "writable": bool(entry.get("writable") or fe.calendar_kind(entry) in ("local", "caldav")),
            "webDestination": entry.get("webDestination", "none")}


def run(payload):
    action = payload.get("action")
    fe.migrate_secrets_to_keyring()
    entries = config()
    if action == "list":
        return {"status": "success", "calendars": [public_entry(e) for e in entries]}
    if action == "add_local":
        if any(fe.calendar_kind(e) == "local" for e in entries):
            raise ValueError("Only one local calendar is supported")
        identifier = "local:" + uuid.uuid4().hex
        entries.append({"id": identifier, "accountId": identifier, "name": safe_name(payload.get("name") or "Local Calendar"), "type": "local", "color": "#a6e3a1", "enabled": True})
    elif action == "add_ics":
        url = secure_url(payload.get("url"))
        destination = str(payload.get("webDestination") or "none")
        if destination not in ("none", "google", "browser"):
            raise ValueError("Invalid web destination")
        entry = {"id": "ics:" + uuid.uuid4().hex, "name": safe_name(payload.get("name")), "url": url, "color": "#4A90E2", "enabled": True, "webDestination": destination}
        if destination == "browser":
            entry["managementUrl"] = management_url(payload.get("managementUrl"))
            if same_resource(entry["managementUrl"], url):
                raise ValueError("A subscription URL cannot be used as a management destination")
        entry["accountId"] = entry["id"]
        now = datetime.now()
        if fe.fetch_calendar(entry, now - timedelta(days=45), now + timedelta(days=90)).get("status") != "ok":
            raise ValueError("Calendar subscription could not be reached")
        entries.append(entry)
    elif action == "add_caldav":
        provider = payload.get("provider")
        raw_url = fe.CALDAV_DEFAULT_HOST if provider == "icloud" else str(payload.get("url") or "").strip()
        url, account_origin = fe.validate_caldav_url(raw_url)
        origin_str = fe.format_caldav_origin(account_origin)
        username, password = str(payload.get("username") or ""), str(payload.get("password") or "")
        if not username or not password or len(username) > 256 or len(password) > 1024:
            raise ValueError("Username and app password are required")
        account_id = "caldav:" + uuid.uuid4().hex
        found = fe.caldav_discover({
            "name": "Account",
            "caldavUrl": url,
            "caldavOrigin": origin_str,
            "username": username,
            "password": password,
        })
        if not found:
            raise ValueError("No calendars were found")
        new_entries = []
        for item in found[:50]:
            coll_url, _ = fe.validate_caldav_url(str(item.get("caldavUrl") or "").strip(), account_origin)
            new_entries.append({
                "id": "calendar:" + uuid.uuid4().hex,
                "accountId": account_id,
                "name": safe_name(item.get("name")),
                "caldavUrl": coll_url,
                "caldavOrigin": origin_str,
                "username": username,
                "password": password,
                "color": "#4A90E2",
                "enabled": True,
            })
        entries.extend(new_entries)
    elif action == "reauth_caldav":
        account_id = str(payload.get("accountId") or "")
        targets = [e for e in entries if str(e.get("accountId") or fe.stable_calendar_id(e)) == account_id and fe.calendar_kind(e) == "caldav"]
        username, password = str(payload.get("username") or ""), str(payload.get("password") or "")
        if not targets or not username or not password or len(username) > 256 or len(password) > 1024:
            raise ValueError("Account and credentials are required")
        revealed_targets = [fe.reveal_secrets(entry, fe.CALENDAR_SECRET_FIELDS) for entry in targets]
        current = revealed_targets[0]
        trusted_origin = next(
            (origin for revealed in revealed_targets if (origin := fe.caldav_trusted_origin(revealed)) is not None),
            None,
        )
        if trusted_origin is None:
            _, trusted_origin = fe.validate_caldav_url(str(current.get("caldavUrl") or "").strip())
        for revealed in revealed_targets:
            entry_origin = fe.caldav_trusted_origin(revealed)
            if entry_origin is not None:
                fe.validate_caldav_url(fe.format_caldav_origin(entry_origin), trusted_origin)
            fe.validate_caldav_url(str(revealed.get("caldavUrl") or "").strip(), trusted_origin)
        origin_str = fe.format_caldav_origin(trusted_origin)
        fe.caldav_discover({
            "name": "Account",
            "caldavUrl": current.get("caldavUrl"),
            "caldavOrigin": origin_str,
            "username": username,
            "password": password,
        })
        # Persist the validated trusted origin onto legacy entries that lacked
        # one so future syncs/saves enforce origin pinning. Note: this pins the
        # currently stored origin going forward, but does not establish the
        # historical provenance of URLs stored before origin pinning existed.
        for entry, revealed in zip(targets, revealed_targets):
            entry["username"] = username
            entry["password"] = password
            if fe.caldav_trusted_origin(revealed) is None:
                entry["caldavOrigin"] = origin_str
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
    elif action == "rename":
        identifier = str(payload.get("id") or "")
        match = next((entry for entry in entries if fe.stable_calendar_id(entry) == identifier), None)
        if not match or fe.calendar_kind(match) != "ics":
            raise ValueError("Subscription not found")
        match["name"] = safe_name(payload.get("name"))
    elif action == "color":
        identifier, color = str(payload.get("id") or ""), str(payload.get("color") or "")
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ValueError("Invalid color")
        match = next((entry for entry in entries if fe.stable_calendar_id(entry) == identifier), None)
        if not match:
            raise ValueError("Calendar not found")
        match["color"] = color
    elif action == "destination":
        identifier, destination = str(payload.get("id") or ""), str(payload.get("destination") or "")
        match = next((entry for entry in entries if fe.stable_calendar_id(entry) == identifier), None)
        if not match or destination not in ("none", "google", "browser"):
            raise ValueError("Invalid calendar destination")
        if destination == "browser":
            destination_url = management_url(payload.get("managementUrl"))
            resolved = fe.reveal_secrets(match, fe.CALENDAR_SECRET_FIELDS)
            if resolved.get("url") and same_resource(destination_url, resolved["url"]):
                raise ValueError("A subscription URL cannot be used as a management destination")
            match["managementUrl"] = destination_url
        else:
            if match.get("managementUrl") == fe.KEYRING_MARK and match.get("secretId"):
                if fe._secret_tool(["clear", "application", fe.KEYRING_APP, "secret-id", str(match["secretId"]), "field", "managementUrl"]) is None:
                    raise RuntimeError("Calendar management URL could not be cleared")
            match.pop("managementUrl", None)
        match["webDestination"] = destination
    elif action == "open":
        identifier = str(payload.get("id") or "")
        match = next((entry for entry in entries if fe.stable_calendar_id(entry) == identifier), None)
        if not match:
            raise ValueError("Calendar not found")
        if match.get("webDestination") == "google":
            web.open_google()
        elif match.get("webDestination") == "browser":
            resolved = fe.reveal_secrets(match, fe.CALENDAR_SECRET_FIELDS)
            url = management_url(resolved.get("managementUrl"))
            if resolved.get("url") and same_resource(url, resolved["url"]):
                raise ValueError("Cannot open a subscription URL")
            web.open_browser(url)
        else:
            raise ValueError("No web destination configured")
        return {"status": "success"}
    else:
        raise ValueError("Unknown calendar operation")
    fe.save_calendars(entries)
    return {"status": "success", "calendars": [public_entry(e) for e in entries]}


MAX_STDOUT_REPLY_BYTES = 65_536


def _write_bounded_json_stdout(payload_obj, max_bytes=MAX_STDOUT_REPLY_BYTES):
    encoded = (json.dumps(payload_obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    if len(encoded) > max_bytes:
        fallback = json.dumps(
            {"status": "error", "message": "Calendar reply exceeded size limit."},
            separators=(",", ":"),
        ) + "\n"
        sys.stdout.buffer.write(fallback.encode("utf-8"))
        sys.stdout.buffer.flush()
        return False
    sys.stdout.buffer.write(encoded)
    sys.stdout.buffer.flush()
    return True


if __name__ == "__main__":
    try:
        if len(sys.argv) != 1:
            raise ValueError("Command arguments are not accepted")
        payload = json.loads(sys.stdin.readline(fe.MAX_CONFIG_BYTES + 1))
        if not isinstance(payload, dict):
            raise ValueError("Invalid request")
        with fe.open_operation_lock(blocking=False):
            result = run(payload)
        if not _write_bounded_json_stdout(result):
            sys.exit(1)
    except Exception:
        # Provider errors may contain private URLs or credentials.
        _write_bounded_json_stdout(
            {"status": "error", "message": "Calendar operation failed; check the account, connection and credential store."}
        )
        sys.exit(1)
