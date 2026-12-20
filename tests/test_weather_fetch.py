#!/usr/bin/env python3
"""Isolated local mock HTTP server tests for weather/Panel.qml and weather/BoundedFetch.qml."""

import http.server
import json
import os
import shutil
import socketserver
import stat
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


REPO_ROOT = Path(__file__).resolve().parent.parent
WEATHER_DIR = REPO_ROOT / "weather"

LIMITS = {
    "wttr": 262144,
    "open_meteo": 65536,
    "geocode": 65536,
    "location": 16384,
}


def pad_json_to_bytes(obj, target_bytes):
    """Return compact JSON for obj padded with trailing spaces to exact UTF-8 byte length."""
    raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    if len(raw) > target_bytes:
        raise ValueError(f"Base payload ({len(raw)} bytes) exceeds target ({target_bytes})")
    return raw + (b" " * (target_bytes - len(raw)))


def wttr_payload(temp_c, area="Paris", lat="48.85", lon="2.35", code="113"):
    return {
        "current_condition": [{
            "temp_C": str(temp_c),
            "temp_F": str(round(int(temp_c) * 9 / 5 + 32)),
            "FeelsLikeC": str(temp_c),
            "FeelsLikeF": str(round(int(temp_c) * 9 / 5 + 32)),
            "windspeedKmph": "12",
            "windspeedMiles": "7",
            "humidity": "55",
            "weatherCode": str(code),
        }],
        "nearest_area": [{
            "areaName": [{"value": area}],
            "country": [{"value": "France"}],
            "latitude": str(lat),
            "longitude": str(lon),
        }],
        "weather": [],
    }


def open_meteo_payload(temp_c, code=0, is_day=1):
    return {
        "current": {
            "temperature_2m": temp_c,
            "apparent_temperature": temp_c - 1,
            "relative_humidity_2m": 50,
            "wind_speed_10m": 10,
            "weather_code": code,
            "is_day": is_day,
        },
        "daily": {
            "time": ["2026-12-07", "2026-12-08", "2026-12-09"],
            "temperature_2m_max": [temp_c + 2, temp_c + 3, temp_c + 1],
            "temperature_2m_min": [temp_c - 4, temp_c - 3, temp_c - 5],
            "weather_code": [code, 1, 2],
        },
    }


def geocode_payload(name="Paris", country="France", lat=48.85, lon=2.35):
    return {
        "results": [{
            "name": name,
            "admin1": "Ile-de-France",
            "country": country,
            "latitude": lat,
            "longitude": lon,
        }]
    }


def location_payload(name="Paris", lat=48.85, lon=2.35):
    return {"name": name, "latitude": lat, "longitude": lon}


def write_executable(path, content):
    path = Path(path)
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return str(path)


class WeatherMockServer:
    """Thread-safe local HTTP/1.1 mock server supporting scripted responses."""

    def __init__(self):
        self.lock = threading.Lock()
        self.routes = {}
        self.requests = []
        self.request_headers = {}
        self.bytes_written = {}

        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                pass

            def do_GET(self):
                parsed = urlsplit(self.path)
                path = parsed.path
                query = parse_qs(parsed.query)
                ua = self.headers.get("User-Agent", "")
                with outer.lock:
                    outer.requests.append(self.path)
                    outer.request_headers[path] = ua
                    spec = outer.routes.get(path)
                    if isinstance(spec, list):
                        spec = spec.pop(0) if len(spec) > 1 else spec[0]
                    if callable(spec):
                        spec = spec(path, query, ua)

                if spec is None:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return

                status = spec.get("status", 200)
                mode = spec.get("mode", "content-length")
                body = spec.get("body", b"")
                if isinstance(body, str):
                    body = body.encode("utf-8")
                delay = spec.get("delay", 0)
                chunk_size = spec.get("chunk_size", 16384)
                declared_length = spec.get("declared_length")

                written = 0
                try:
                    if mode == "content-length":
                        self.send_response(status)
                        self.send_header("Content-Type", "application/json")
                        if status not in (204, 304):
                            self.send_header("Content-Length", str(declared_length if declared_length is not None else len(body)))
                        self.send_header("Connection", "close")
                        self.end_headers()
                        if body and status not in (204, 304):
                            for i in range(0, len(body), chunk_size):
                                part = body[i:i + chunk_size]
                                self.wfile.write(part)
                                self.wfile.flush()
                                written += len(part)
                        if delay:
                            time.sleep(delay)
                    elif mode == "chunked":
                        self.send_response(status)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Transfer-Encoding", "chunked")
                        self.send_header("Connection", "close")
                        self.end_headers()
                        for i in range(0, len(body), chunk_size):
                            part = body[i:i + chunk_size]
                            self.wfile.write(f"{len(part):x}\r\n".encode("ascii") + part + b"\r\n")
                            self.wfile.flush()
                            written += len(part)
                        if delay:
                            time.sleep(delay)
                        if not spec.get("omit_final_chunk", False):
                            self.wfile.write(b"0\r\n\r\n")
                            self.wfile.flush()
                    elif mode == "redirect":
                        self.send_response(status)
                        self.send_header("Location", spec.get("location", "/"))
                        self.send_header("Content-Length", str(len(body)))
                        self.send_header("Connection", "close")
                        self.end_headers()
                        if body:
                            self.wfile.write(body)
                            self.wfile.flush()
                            written += len(body)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    with outer.lock:
                        outer.bytes_written[path] = outer.bytes_written.get(path, 0) + written

        class ThreadingServer(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.server = ThreadingServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base_url(self):
        return f"http://127.0.0.1:{self.port}"

    def set_route(self, path, spec):
        with self.lock:
            self.routes[path] = spec

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def create_quickshell_harness(tmpdir, shell_qml_content):
    """Prepare an isolated Quickshell project with minimal qs.Commons/qs.Ui stubs and hostile .curlrc."""
    tmp = Path(tmpdir)
    home_dir = tmp / "home"
    curl_home = tmp / "curl_home"
    cache_dir = tmp / "cache"
    runtime_dir = tmp / "runtime"
    qs_dir = tmp / "qs_harness"
    for d in (home_dir, curl_home, cache_dir, runtime_dir, qs_dir / "Commons", qs_dir / "Ui"):
        d.mkdir(parents=True, exist_ok=True)

    # Plant a hostile .curlrc in both HOME and CURL_HOME to prove -q blocks config bypasses.
    hostile_curlrc = (
        "max-filesize = 0\n"
        "verbose\n"
        "include\n"
        "location\n"
        "compressed\n"
        "stderr = -\n"
    )
    (home_dir / ".curlrc").write_text(hostile_curlrc, encoding="utf-8")
    (curl_home / ".curlrc").write_text(hostile_curlrc, encoding="utf-8")

    os.symlink(str(WEATHER_DIR), str(qs_dir / "weather"))
    os.symlink(str(REPO_ROOT / "BoundedProcess.qml"), str(qs_dir / "BoundedProcess.qml"))

    (qs_dir / "Commons" / "qmldir").write_text(
        "singleton Style 1.0 Style.qml\n"
        "singleton Color 1.0 Color.qml\n"
        "singleton I18n 1.0 I18n.qml\n",
        encoding="utf-8",
    )
    (qs_dir / "Commons" / "Style.qml").write_text(
        "pragma Singleton\n"
        "import QtQuick\n"
        "QtObject {\n"
        "  readonly property real cornerRadius: 8\n"
        "  readonly property bool reduceMotion: true\n"
        "  readonly property var font: ({ display: 24, title: 16, body: 14, bodySmall: 12, caption: 11 })\n"
        "  readonly property var spacing: ({ hairline: 1 })\n"
        "  function space(v) { return v }\n"
        "  function duration(ms) { return 0 }\n"
        "  function hoverFillFor(fg, accent) { return 'transparent' }\n"
        "  function hoverStateColor(fg, accent) { return fg }\n"
        "}\n",
        encoding="utf-8",
    )
    (qs_dir / "Commons" / "Color.qml").write_text(
        "pragma Singleton\n"
        "import QtQuick\n"
        "QtObject {\n"
        "  readonly property color accent: '#89b4fa'\n"
        "  readonly property color foreground: '#cdd6f4'\n"
        "}\n",
        encoding="utf-8",
    )
    (qs_dir / "Commons" / "I18n.qml").write_text(
        "pragma Singleton\n"
        "import QtQuick\n"
        "QtObject {\n"
        "  readonly property string formatLocale: 'en_US'\n"
        "  function formatNumber(v) { return String(v) }\n"
        "  function t(k) { return k }\n"
        "}\n",
        encoding="utf-8",
    )

    (qs_dir / "Ui" / "qmldir").write_text(
        "Panel 1.0 Panel.qml\n"
        "PanelKeyCatcher 1.0 PanelKeyCatcher.qml\n"
        "TextField 1.0 TextField.qml\n",
        encoding="utf-8",
    )
    (qs_dir / "Ui" / "Panel.qml").write_text(
        "import QtQuick\n"
        "Item {\n"
        "  id: base\n"
        "  property QtObject bar: QtObject {\n"
        "    property color foreground: '#cdd6f4'\n"
        "    property string fontFamily: 'sans'\n"
        "  }\n"
        "  property string moduleName: ''\n"
        "  property var settings: ({})\n"
        "  property string ipcTarget: ''\n"
        "  property bool manageIpc: false\n"
        "  property bool opened: false\n"
        "  property var controller: QtObject {\n"
        "    function show() { base.opened = true }\n"
        "    function hide() { base.opened = false }\n"
        "  }\n"
        "  function setting(name, fallback) {\n"
        "    var v = settings ? settings[name] : undefined\n"
        "    return v === undefined || v === null ? fallback : v\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    (qs_dir / "Ui" / "PanelKeyCatcher.qml").write_text(
        "import QtQuick\n"
        "FocusScope {\n"
        "  property bool blocked: false\n"
        "  signal returnRequested()\n"
        "  signal closeRequested()\n"
        "  signal tabRequested(int direction)\n"
        "}\n",
        encoding="utf-8",
    )
    (qs_dir / "Ui" / "TextField.qml").write_text(
        "import QtQuick\n"
        "TextInput {\n"
        "  property string placeholderText: ''\n"
        "  property color foreground: '#cdd6f4'\n"
        "}\n",
        encoding="utf-8",
    )

    shell_path = qs_dir / "shell.qml"
    shell_path.write_text(shell_qml_content, encoding="utf-8")

    env = os.environ.copy()
    env["HOME"] = str(home_dir)
    env["CURL_HOME"] = str(curl_home)
    env["XDG_CACHE_HOME"] = str(cache_dir)
    env["XDG_RUNTIME_DIR"] = str(runtime_dir)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["QT_QPA_PLATFORMTHEME"] = ""
    env["NO_COLOR"] = "1"
    return shell_path, env, cache_dir


def run_quickshell_scenario(qml_source, timeout=20):
    """Run an isolated headless Quickshell scenario and return parsed JSON result."""
    with tempfile.TemporaryDirectory(prefix="corner-weather-test-") as td:
        shell_path, env, cache_dir = create_quickshell_harness(td, qml_source)
        res = subprocess.run(
            ["quickshell", "--no-duplicate", "-p", str(shell_path)],
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        result_line = None
        for line in res.stdout.splitlines():
            idx = line.find("TEST_RESULT=")
            if idx != -1:
                result_line = line[idx + len("TEST_RESULT="):]
        if res.returncode != 0 or result_line is None:
            raise AssertionError(
                f"Quickshell scenario failed (rc={res.returncode})\n"
                f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
            )
        cache_path = cache_dir / "omarchy-corner" / "weather.json"
        cache_text = cache_path.read_text(encoding="utf-8") if cache_path.exists() else None
        return json.loads(result_line), cache_text


@unittest.skipUnless(shutil.which("curl") and shutil.which("quickshell"), "requires curl and quickshell")
class WeatherFetchIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.mock = WeatherMockServer()

    def tearDown(self):
        self.mock.close()

    def test_curl_enforces_limits_zero_stderr_and_blocks_curlrc(self):
        limit = 1024
        exact = pad_json_to_bytes({"ok": True}, limit)
        over_one = pad_json_to_bytes({"ok": True}, limit + 1)
        huge = b"{" + (b" " * (4 * 1024 * 1024)) + b"}"

        self.mock.set_route("/cl-exact", {"mode": "content-length", "body": exact})
        self.mock.set_route("/cl-over", {"mode": "content-length", "body": over_one})
        self.mock.set_route("/cl-huge", {"mode": "content-length", "body": huge})
        self.mock.set_route("/chunked-exact", {"mode": "chunked", "body": exact, "chunk_size": 256})
        self.mock.set_route("/chunked-over", {"mode": "chunked", "body": over_one, "chunk_size": 256})
        self.mock.set_route("/chunked-huge", {"mode": "chunked", "body": huge, "chunk_size": 16384})
        self.mock.set_route("/truncated-cl", {"mode": "content-length", "body": b'{"ok":true}', "declared_length": 512})
        self.mock.set_route("/truncated-chunked", {"mode": "chunked", "body": b'{"ok":true}', "omit_final_chunk": True})
        self.mock.set_route("/http-302", {"status": 302, "mode": "redirect", "location": "/cl-exact", "body": b'{"ok":true}\n200'})
        self.mock.set_route("/http-500", {"status": 500, "mode": "content-length", "body": b'{"ok":true}'})
        self.mock.set_route("/timeout", {"mode": "content-length", "body": b'{"ok":true}', "declared_length": 512, "delay": 2.5})

        with tempfile.TemporaryDirectory() as td:
            rc_file = Path(td) / ".curlrc"
            rc_file.write_text("max-filesize = 0\nverbose\ninclude\nlocation\nstderr = -\n", encoding="utf-8")
            env = os.environ.copy()
            env["HOME"] = td
            env["CURL_HOME"] = td

            def run_curl(path, timeout=2):
                cmd = [
                    "curl", "-q", "-fs", "--stderr", "/dev/null",
                    "--proto", "=http", "--max-time", str(timeout),
                    "--max-filesize", str(limit), "--write-out", "\n%{http_code}",
                    "--", f"{self.mock.base_url}{path}",
                ]
                return subprocess.run(cmd, env=env, capture_output=True)

            p = run_curl("/cl-exact")
            self.assertEqual(p.returncode, 0)
            self.assertEqual(len(p.stdout), limit + 4)
            self.assertTrue(p.stdout.endswith(b"\n200"))
            self.assertEqual(len(p.stderr), 0)

            p = run_curl("/cl-over")
            self.assertEqual(p.returncode, 63)
            self.assertLessEqual(len(p.stdout), 4)
            self.assertEqual(len(p.stderr), 0)

            p = run_curl("/cl-huge")
            self.assertEqual(p.returncode, 63)
            self.assertLessEqual(len(p.stdout), 4)
            self.assertEqual(len(p.stderr), 0)

            p = run_curl("/chunked-exact")
            self.assertEqual(p.returncode, 0)
            self.assertEqual(len(p.stdout), limit + 4)
            self.assertTrue(p.stdout.endswith(b"\n200"))
            self.assertEqual(len(p.stderr), 0)

            p = run_curl("/chunked-over")
            self.assertEqual(p.returncode, 63)
            self.assertLessEqual(len(p.stdout), limit + 4)
            self.assertEqual(len(p.stderr), 0)

            p = run_curl("/chunked-huge")
            self.assertEqual(p.returncode, 63)
            self.assertLessEqual(len(p.stdout), limit + 4)
            self.assertEqual(len(p.stderr), 0)
            self.assertLess(self.mock.bytes_written["/chunked-huge"], 2 * 1024 * 1024)

            p = run_curl("/http-302")
            self.assertEqual(p.returncode, 0)
            self.assertTrue(p.stdout.endswith(b"\n302"))
            self.assertEqual(len(p.stderr), 0)

            p = run_curl("/truncated-cl")
            self.assertEqual(p.returncode, 18)
            self.assertEqual(len(p.stderr), 0)

            p = run_curl("/truncated-chunked")
            self.assertEqual(p.returncode, 18)
            self.assertEqual(len(p.stderr), 0)

            p = run_curl("/http-500")
            self.assertEqual(p.returncode, 22)
            self.assertEqual(len(p.stderr), 0)

            p = run_curl("/timeout", timeout=1)
            self.assertEqual(p.returncode, 28)
            self.assertEqual(len(p.stderr), 0)

    def test_curl_version_gate_caches_check_and_fails_closed_when_unsupported(self):
        self.mock.set_route("/wttr/vcheck", {"body": json.dumps(wttr_payload(25))})
        self.mock.set_route("/om/vcheck", {"body": json.dumps(open_meteo_payload(25))})
        self.mock.set_route("/geo/vcheck", {"body": json.dumps(geocode_payload("Paris"))})
        self.mock.set_route("/loc/vcheck", {"body": json.dumps(location_payload("Lyon", 45.75, 4.85))})

        real_curl = shutil.which("curl")
        with tempfile.TemporaryDirectory(prefix="corner-curl-wrap-") as td:
            old_count = Path(td) / "old_count"
            old_curl = write_executable(
                Path(td) / "curl-8.3.0",
                f"#!/bin/sh\n"
                f"if [ \"$4\" = \"--version\" ]; then\n"
                f"  echo x >> \"{old_count}\"\n"
                f"  printf 'curl 8.3.0 (x86_64-pc-linux-gnu)\\n'\n"
                f"  exit 0\n"
                f"fi\n"
                f"echo 'unexpected network call' >&2\n"
                f"exit 99\n",
            )

            ok_count = Path(td) / "ok_count"
            ok_curl = write_executable(
                Path(td) / "curl-8.4.0",
                f"#!/bin/sh\n"
                f"if [ \"$4\" = \"--version\" ]; then\n"
                f"  echo x >> \"{ok_count}\"\n"
                f"  printf 'curl 8.4.0 (x86_64-pc-linux-gnu)\\n'\n"
                f"  exit 0\n"
                f"fi\n"
                f"exec \"{real_curl}\" \"$@\"\n",
            )

            # Part A: curl 8.3.0 must fail closed before any HTTP request and cache the failure.
            qml_old = f'''import QtQuick
import Quickshell
import "./weather" as Weather

ShellRoot {{
  id: harness
  Weather.Panel {{
    id: panel
    weatherEnabled: true
    curlBinary: "{old_curl}"
    wttrBaseUrl: "{self.mock.base_url}/wttr/vcheck?q="
    openMeteoForecastBaseUrl: "{self.mock.base_url}/om/vcheck"
    openMeteoGeocodeBaseUrl: "{self.mock.base_url}/geo/vcheck"
    locationServiceUrl: "{self.mock.base_url}/loc/vcheck"
    configuredLocationState: ({{ name: "Paris", latitude: 48.85, longitude: 2.35 }})
  }}

  Timer {{
    id: t1; interval: 40; running: true
    onTriggered: {{
      panel.report = {{ current_condition: [{{ temp_C: "19" }}] }}
      panel.startForecast()
      panel.refreshDailyForecast(null)
      t2.start()
    }}
  }}
  Timer {{
    id: t2; interval: 180
    onTriggered: {{
      // Subsequent requests after unsupported state is cached must not re-probe curl --version.
      panel.startForecast()
      panel.detectLocation()
      panel.editingLocation = true
      panel.geocodePendingQuery = "Pa"
      panel.startGeocode()
      t3.start()
    }}
  }}
  Timer {{
    id: t3; interval: 180
    onTriggered: {{
      console.log("TEST_RESULT=" + JSON.stringify({{
        state: panel.curlSupportState,
        lastFailure: panel.lastFailure,
        retries: panel.forecastRetries,
        temp: panel.report.current_condition[0].temp_C,
        detecting: panel.detectingLocation
      }}))
      Qt.quit()
    }}
  }}
}}
'''
            res_old, _ = run_quickshell_scenario(qml_old, timeout=15)
            self.assertEqual(res_old["state"], "unsupported")
            self.assertTrue(res_old["lastFailure"])
            self.assertEqual(res_old["retries"], 0)
            self.assertEqual(res_old["temp"], "19")
            self.assertFalse(res_old["detecting"])
            self.assertEqual(len(self.mock.requests), 0)
            self.assertEqual(len(old_count.read_text(encoding="utf-8").splitlines()), 1)

            # Part B: curl 8.4.0 probes --version once across all 4 endpoints and caches "supported".
            qml_ok = f'''import QtQuick
import Quickshell
import "./weather" as Weather

ShellRoot {{
  id: harness
  Weather.Panel {{
    id: panel
    weatherEnabled: true
    curlBinary: "{ok_curl}"
    wttrBaseUrl: "{self.mock.base_url}/wttr/vcheck?q="
    openMeteoForecastBaseUrl: "{self.mock.base_url}/om/vcheck"
    openMeteoGeocodeBaseUrl: "{self.mock.base_url}/geo/vcheck"
    locationServiceUrl: "{self.mock.base_url}/loc/vcheck"
    configuredLocationState: ({{ name: "Paris", latitude: 48.85, longitude: 2.35 }})
  }}

  Timer {{
    id: s1; interval: 40; running: true
    onTriggered: {{
      panel.startForecast()
      panel.refreshDailyForecast(null)
      s2.start()
    }}
  }}
  Timer {{
    id: s2; interval: 250
    onTriggered: {{
      panel.editingLocation = true
      panel.geocodePendingQuery = "Pa"
      panel.startGeocode()
      panel.detectLocation()
      s3.start()
    }}
  }}
  Timer {{
    id: s3; interval: 250
    onTriggered: {{
      console.log("TEST_RESULT=" + JSON.stringify({{
        state: panel.curlSupportState,
        wttrTemp: panel.report && panel.report.current_condition ? panel.report.current_condition[0].temp_C : null,
        omTemp: panel.dailyForecastReport && panel.dailyForecastReport.current ? panel.dailyForecastReport.current.temperature_2m : null,
        geoCount: panel.locationSuggestions.length,
        detected: panel.detectedLocationState.name
      }}))
      Qt.quit()
    }}
  }}
}}
'''
            res_ok, _ = run_quickshell_scenario(qml_ok, timeout=15)
            self.assertEqual(res_ok["state"], "supported")
            self.assertEqual(res_ok["wttrTemp"], "25")
            self.assertEqual(res_ok["omTemp"], 25)
            self.assertEqual(res_ok["geoCount"], 1)
            self.assertEqual(res_ok["detected"], "Lyon")
            self.assertEqual(len(ok_count.read_text(encoding="utf-8").splitlines()), 1)

            # Part C: missing curl binary fails closed with zero HTTP requests.
            before_missing = len(self.mock.requests)
            qml_missing = f'''import QtQuick
import Quickshell
import "./weather" as Weather

ShellRoot {{
  Weather.Panel {{
    id: panel
    weatherEnabled: true
    curlBinary: "/nonexistent/curl-missing"
    wttrBaseUrl: "{self.mock.base_url}/wttr/vcheck?q="
    configuredLocationState: ({{ name: "Paris", latitude: 48.85, longitude: 2.35 }})
  }}
  Timer {{ interval: 40; running: true; onTriggered: {{ panel.startForecast(); done.start() }} }}
  Timer {{
    id: done; interval: 200
    onTriggered: {{
      console.log("TEST_RESULT=" + JSON.stringify({{ state: panel.curlSupportState, lastFailure: panel.lastFailure }}))
      Qt.quit()
    }}
  }}
}}
'''
            res_missing, _ = run_quickshell_scenario(qml_missing, timeout=15)
            self.assertEqual(res_missing["state"], "unsupported")
            self.assertTrue(res_missing["lastFailure"])
            self.assertEqual(len(self.mock.requests), before_missing)

    def test_wttr_forecast_limits_http_statuses_schema_and_lkg_preservation(self):
        limit = LIMITS["wttr"]
        self.mock.set_route("/wttr/normal", {"body": json.dumps(wttr_payload(21))})
        self.mock.set_route("/wttr/below_cl", {"body": pad_json_to_bytes(wttr_payload(22), limit - 1)})
        self.mock.set_route("/wttr/exact_cl", {"body": pad_json_to_bytes(wttr_payload(23), limit)})
        self.mock.set_route("/wttr/over_cl", {"body": pad_json_to_bytes(wttr_payload(91), limit + 1)})
        self.mock.set_route("/wttr/exact_chunked", {"mode": "chunked", "body": pad_json_to_bytes(wttr_payload(24), limit)})
        self.mock.set_route("/wttr/over_chunked", {"mode": "chunked", "body": pad_json_to_bytes(wttr_payload(92), limit + 1)})
        self.mock.set_route("/wttr/huge_cl", {"body": b"{" + b" " * (2 * 1024 * 1024) + b"}"})
        self.mock.set_route("/wttr/huge_chunked", {"mode": "chunked", "body": b"{" + b" " * (4 * 1024 * 1024) + b"}"})
        self.mock.set_route("/wttr/truncated_cl", {"body": json.dumps(wttr_payload(93)), "declared_length": 4096})
        self.mock.set_route("/wttr/truncated_chunked", {"mode": "chunked", "body": json.dumps(wttr_payload(94)), "omit_final_chunk": True})
        self.mock.set_route("/wttr/malformed", {"body": '{"current_condition":[{"temp_C":'})
        self.mock.set_route("/wttr/null_json", {"body": "null"})
        self.mock.set_route("/wttr/empty_obj", {"body": "{}"})
        self.mock.set_route("/wttr/bad_temp", {"body": json.dumps({"current_condition": [{"temp_C": "NaN"}]})})
        self.mock.set_route("/wttr/bad_coord", {"body": json.dumps({"current_condition": [{"temp_C": "88"}], "nearest_area": [{"latitude": "999", "longitude": "2.35"}]})})
        self.mock.set_route("/wttr/dos_weather", {"body": json.dumps({"current_condition": [{"temp_C": "88"}], "weather": {"length": 1000000000}})})
        self.mock.set_route("/wttr/http_302", {"status": 302, "mode": "redirect", "location": "/wttr/normal", "body": json.dumps(wttr_payload(95)) + "\n200"})
        self.mock.set_route("/wttr/http_204", {"status": 204, "body": ""})
        self.mock.set_route("/wttr/http_206", {"status": 206, "body": json.dumps(wttr_payload(95))})
        self.mock.set_route("/wttr/http_500", {"status": 500, "body": json.dumps(wttr_payload(95))})
        self.mock.set_route("/wttr/http_404", {"status": 404, "body": "not found"})
        self.mock.set_route("/wttr/timeout", {"body": json.dumps(wttr_payload(96)), "declared_length": 4096, "delay": 2.5})
        self.mock.set_route("/open-meteo", {"status": 404})

        qml = f'''import QtQuick
import Quickshell
import "./weather" as Weather

ShellRoot {{
  id: harness
  property var cases: [
    "normal", "below_cl", "exact_cl", "over_cl",
    "exact_chunked", "over_chunked", "huge_cl", "huge_chunked",
    "truncated_cl", "truncated_chunked", "malformed",
    "null_json", "empty_obj", "bad_temp", "bad_coord", "dos_weather",
    "http_302", "http_204", "http_206", "http_500", "http_404", "timeout"
  ]
  property int idx: 0
  property var results: ({{}})

  Weather.Panel {{
    id: panel
    weatherEnabled: true
    wttrTimeoutSeconds: 1
    openMeteoForecastBaseUrl: "{self.mock.base_url}/open-meteo"
    locationServiceUrl: "{self.mock.base_url}/geo"
    configuredLocationState: ({{ name: "Paris", latitude: 48.85, longitude: 2.35 }})
  }}

  function runNext() {{
    if (idx >= cases.length) {{
      console.log("TEST_RESULT=" + JSON.stringify(results))
      Qt.quit()
      return
    }}
    var name = cases[idx]
    panel.wttrBaseUrl = "{self.mock.base_url}/wttr/" + name + "?q="
    panel.startForecast()
    pollTimer.start()
  }}

  Timer {{
    id: pollTimer
    interval: 25
    repeat: true
    onTriggered: {{
      if (panel.fetching) return
      pollTimer.stop()
      settleTimer.start()
    }}
  }}

  Timer {{
    id: settleTimer
    interval: 40
    onTriggered: {{
      var name = harness.cases[harness.idx]
      harness.results[name] = {{
        temp: panel.report && panel.report.current_condition ? panel.report.current_condition[0].temp_C : null,
        lastFailure: panel.lastFailure,
        retries: panel.forecastRetries,
        updatedAt: panel.updatedAt
      }}
      harness.idx += 1
      harness.runNext()
    }}
  }}

  Timer {{
    interval: 50
    running: true
    onTriggered: harness.runNext()
  }}
}}
'''
        results, cache_text = run_quickshell_scenario(qml, timeout=30)

        self.assertEqual(results["normal"]["temp"], "21")
        self.assertFalse(results["normal"]["lastFailure"])
        self.assertEqual(results["below_cl"]["temp"], "22")
        self.assertEqual(results["exact_cl"]["temp"], "23")

        self.assertEqual(results["over_cl"]["temp"], "23")
        self.assertTrue(results["over_cl"]["lastFailure"])
        self.assertEqual(results["over_cl"]["retries"], 1)

        self.assertEqual(results["exact_chunked"]["temp"], "24")
        self.assertFalse(results["exact_chunked"]["lastFailure"])
        self.assertEqual(results["exact_chunked"]["retries"], 0)

        for bad in (
            "over_chunked", "huge_cl", "huge_chunked",
            "truncated_cl", "truncated_chunked", "malformed",
            "null_json", "empty_obj", "bad_temp", "bad_coord", "dos_weather",
            "http_302", "http_204", "http_206", "http_500", "http_404", "timeout",
        ):
            with self.subTest(case=bad):
                self.assertEqual(results[bad]["temp"], "24")
                self.assertTrue(results[bad]["lastFailure"])

        self.assertLess(self.mock.bytes_written.get("/wttr/huge_chunked", 0), 2 * 1024 * 1024)
        self.assertIsNotNone(cache_text)
        self.assertEqual(json.loads(cache_text)["report"]["current_condition"][0]["temp_C"], "24")

    def test_open_meteo_forecast_limits_http_statuses_schema_and_lkg_preservation(self):
        limit = LIMITS["open_meteo"]
        self.mock.set_route("/om/normal", {"body": json.dumps(open_meteo_payload(18, code=0))})
        self.mock.set_route("/om/below_cl", {"body": pad_json_to_bytes(open_meteo_payload(19, code=1), limit - 1)})
        self.mock.set_route("/om/exact_cl", {"body": pad_json_to_bytes(open_meteo_payload(20, code=2), limit)})
        self.mock.set_route("/om/over_cl", {"body": pad_json_to_bytes(open_meteo_payload(91, code=95), limit + 1)})
        self.mock.set_route("/om/exact_chunked", {"mode": "chunked", "body": pad_json_to_bytes(open_meteo_payload(21, code=3), limit)})
        self.mock.set_route("/om/over_chunked", {"mode": "chunked", "body": pad_json_to_bytes(open_meteo_payload(92, code=95), limit + 1)})
        self.mock.set_route("/om/huge_chunked", {"mode": "chunked", "body": b"{" + b" " * (4 * 1024 * 1024) + b"}"})
        self.mock.set_route("/om/truncated_cl", {"body": json.dumps(open_meteo_payload(93)), "declared_length": 4096})
        self.mock.set_route("/om/truncated_chunked", {"mode": "chunked", "body": json.dumps(open_meteo_payload(94)), "omit_final_chunk": True})
        self.mock.set_route("/om/malformed", {"body": '{"current":{"temperature_2m":'})
        self.mock.set_route("/om/error_obj", {"body": '{"error":true,"reason":"too many requests"}'})
        self.mock.set_route("/om/dos_daily", {"body": json.dumps({"current": {"temperature_2m": 88}, "daily": {"time": {"length": 1000000000}}})})
        self.mock.set_route("/om/bad_date", {"body": json.dumps({"daily": {"time": ["not-a-date"], "temperature_2m_max": [20]}})})
        self.mock.set_route("/om/dates_only", {"body": json.dumps({"daily": {"time": ["2026-12-07", "2026-12-08"]}})})
        self.mock.set_route("/om/all_null_daily", {"body": json.dumps({"daily": {"time": ["2026-12-07"], "temperature_2m_max": [None], "temperature_2m_min": [None], "weather_code": [None]}})})
        self.mock.set_route("/om/http_302", {"status": 302, "mode": "redirect", "location": "/om/normal", "body": json.dumps(open_meteo_payload(95)) + "\n200"})
        self.mock.set_route("/om/http_206", {"status": 206, "body": json.dumps(open_meteo_payload(95))})
        self.mock.set_route("/om/http_500", {"status": 500, "body": json.dumps(open_meteo_payload(95))})
        self.mock.set_route("/om/timeout", {"body": json.dumps(open_meteo_payload(96)), "declared_length": 4096, "delay": 2.5})

        qml = f'''import QtQuick
import Quickshell
import "./weather" as Weather

ShellRoot {{
  id: harness
  property var cases: [
    "normal", "below_cl", "exact_cl", "over_cl",
    "exact_chunked", "over_chunked", "huge_chunked",
    "truncated_cl", "truncated_chunked", "malformed",
    "error_obj", "dos_daily", "bad_date", "dates_only", "all_null_daily", "http_302", "http_206", "http_500", "timeout"
  ]
  property int idx: 0
  property var results: ({{}})

  Weather.Panel {{
    id: panel
    weatherEnabled: true
    openMeteoTimeoutSeconds: 1
    configuredLocationState: ({{ name: "Paris", latitude: 48.85, longitude: 2.35 }})
  }}

  function runNext() {{
    if (idx >= cases.length) {{
      console.log("TEST_RESULT=" + JSON.stringify(results))
      Qt.quit()
      return
    }}
    var name = cases[idx]
    panel.openMeteoForecastBaseUrl = "{self.mock.base_url}/om/" + name
    panel.refreshDailyForecast(null)
    pollTimer.start()
  }}

  Timer {{
    id: pollTimer
    interval: 25
    repeat: true
    onTriggered: {{
      if (panel.fetching) return
      pollTimer.stop()
      settleTimer.start()
    }}
  }}

  Timer {{
    id: settleTimer
    interval: 40
    onTriggered: {{
      var name = harness.cases[harness.idx]
      harness.results[name] = {{
        temp: panel.dailyForecastReport && panel.dailyForecastReport.current ? panel.dailyForecastReport.current.temperature_2m : null,
        lastFailure: panel.lastFailure,
        retries: panel.dailyForecastRetries,
        label: panel.label
      }}
      harness.idx += 1
      harness.runNext()
    }}
  }}

  Timer {{
    interval: 50
    running: true
    onTriggered: harness.runNext()
  }}
}}
'''
        results, cache_text = run_quickshell_scenario(qml, timeout=30)

        self.assertEqual(results["normal"]["temp"], 18)
        self.assertEqual(results["below_cl"]["temp"], 19)
        self.assertEqual(results["exact_cl"]["temp"], 20)
        self.assertEqual(results["over_cl"]["temp"], 20)
        self.assertTrue(results["over_cl"]["lastFailure"])
        self.assertEqual(results["exact_chunked"]["temp"], 21)
        self.assertFalse(results["exact_chunked"]["lastFailure"])
        expected_label = results["exact_chunked"]["label"]
        self.assertNotEqual(expected_label, "")

        for bad in (
            "over_chunked", "huge_chunked", "truncated_cl", "truncated_chunked",
            "malformed", "error_obj", "dos_daily", "bad_date", "dates_only", "all_null_daily", "http_302", "http_206", "http_500", "timeout",
        ):
            with self.subTest(case=bad):
                self.assertEqual(results[bad]["temp"], 21)
                self.assertEqual(results[bad]["label"], expected_label)
                self.assertTrue(results[bad]["lastFailure"])

        self.assertLess(self.mock.bytes_written.get("/om/huge_chunked", 0), 2 * 1024 * 1024)
        self.assertIsNotNone(cache_text)
        self.assertEqual(json.loads(cache_text)["daily"]["current"]["temperature_2m"], 21)

    def test_geocode_limits_http_statuses_dos_and_failure_rejection(self):
        limit = LIMITS["geocode"]
        self.mock.set_route("/geo/normal", {"body": json.dumps(geocode_payload("Paris"))})
        self.mock.set_route("/geo/below_cl", {"body": pad_json_to_bytes(geocode_payload("Lyon"), limit - 1)})
        self.mock.set_route("/geo/exact_cl", {"body": pad_json_to_bytes(geocode_payload("Nice"), limit)})
        self.mock.set_route("/geo/over_cl", {"body": pad_json_to_bytes(geocode_payload("Oversized"), limit + 1)})
        self.mock.set_route("/geo/exact_chunked", {"mode": "chunked", "body": pad_json_to_bytes(geocode_payload("Bordeaux"), limit)})
        self.mock.set_route("/geo/over_chunked", {"mode": "chunked", "body": pad_json_to_bytes(geocode_payload("OversizedChunk"), limit + 1)})
        self.mock.set_route("/geo/dos_results", {"body": '{"results":{"length":1000000000}}'})
        self.mock.set_route("/geo/bad_coord", {"body": json.dumps(geocode_payload("BadCoord", lat=95.0, lon=2.35))})
        self.mock.set_route("/geo/http_302", {"status": 302, "mode": "redirect", "location": "/geo/normal", "body": json.dumps(geocode_payload("Redirected")) + "\n200"})
        self.mock.set_route("/geo/truncated_cl", {"body": json.dumps(geocode_payload("Truncated")), "declared_length": 4096})
        self.mock.set_route("/geo/truncated_chunked", {"mode": "chunked", "body": json.dumps(geocode_payload("TruncChunk")), "omit_final_chunk": True})
        self.mock.set_route("/geo/malformed", {"body": '{"results":[{"name":'})
        self.mock.set_route("/geo/http_500", {"status": 500, "body": json.dumps(geocode_payload("ServerErr"))})
        self.mock.set_route("/geo/timeout", {"body": json.dumps(geocode_payload("Slow")), "declared_length": 4096, "delay": 2.5})

        qml = f'''import QtQuick
import Quickshell
import "./weather" as Weather

ShellRoot {{
  id: harness
  property var cases: [
    "normal", "below_cl", "exact_cl", "over_cl",
    "exact_chunked", "over_chunked", "dos_results", "bad_coord", "http_302",
    "truncated_cl", "truncated_chunked", "malformed", "http_500", "timeout"
  ]
  property int idx: 0
  property var results: ({{}})

  Weather.Panel {{
    id: panel
    weatherEnabled: true
    geocodeTimeoutSeconds: 1
    editingLocation: true
  }}

  function runNext() {{
    if (idx >= cases.length) {{
      console.log("TEST_RESULT=" + JSON.stringify(results))
      Qt.quit()
      return
    }}
    var name = cases[idx]
    panel.openMeteoGeocodeBaseUrl = "{self.mock.base_url}/geo/" + name
    panel.geocodePendingQuery = "Pa"
    panel.startGeocode()
    settlePoll.start()
  }}

  Timer {{
    id: settlePoll
    interval: 25
    repeat: true
    property int waited: 0
    onTriggered: {{
      waited += interval
      var name = harness.cases[harness.idx]
      var expectedWait = name === "timeout" ? 1300 : 120
      if (waited < expectedWait) return
      settlePoll.stop()
      waited = 0
      harness.results[name] = panel.locationSuggestions.map(function(s) {{ return s.name }})
      harness.idx += 1
      harness.runNext()
    }}
  }}

  Timer {{
    interval: 50
    running: true
    onTriggered: harness.runNext()
  }}
}}
'''
        results, _ = run_quickshell_scenario(qml, timeout=25)
        self.assertEqual(results["normal"], ["Paris"])
        self.assertEqual(results["below_cl"], ["Lyon"])
        self.assertEqual(results["exact_cl"], ["Nice"])
        self.assertEqual(results["over_cl"], [])
        self.assertEqual(results["exact_chunked"], ["Bordeaux"])
        for bad in (
            "over_chunked", "dos_results", "bad_coord", "http_302",
            "truncated_cl", "truncated_chunked", "malformed", "http_500", "timeout",
        ):
            with self.subTest(case=bad):
                self.assertEqual(results[bad], [])

    def test_ip_location_limits_http_statuses_schema_and_lkg_preservation(self):
        limit = LIMITS["location"]
        self.mock.set_route("/loc/normal", {"body": json.dumps(location_payload("Paris", 48.85, 2.35))})
        self.mock.set_route("/loc/below_cl", {"body": pad_json_to_bytes(location_payload("Lyon", 45.75, 4.85), limit - 1)})
        self.mock.set_route("/loc/exact_cl", {"body": pad_json_to_bytes(location_payload("Nice", 43.70, 7.26), limit)})
        self.mock.set_route("/loc/over_cl", {"body": pad_json_to_bytes(location_payload("TooBigCL", 1.0, 2.0), limit + 1)})
        self.mock.set_route("/loc/exact_chunked", {"mode": "chunked", "body": pad_json_to_bytes(location_payload("Lille", 50.63, 3.06), limit)})
        self.mock.set_route("/loc/over_chunked", {"mode": "chunked", "body": pad_json_to_bytes(location_payload("TooBigChunk", 1.0, 2.0), limit + 1)})
        self.mock.set_route("/loc/huge_chunked", {"mode": "chunked", "body": b"{" + b" " * (4 * 1024 * 1024) + b"}"})
        self.mock.set_route("/loc/bad_coord", {"body": json.dumps(location_payload("BadLat", 95.0, 2.0))})
        self.mock.set_route("/loc/bad_name", {"body": json.dumps({"name": 123, "latitude": 48.85, "longitude": 2.35})})
        self.mock.set_route("/loc/http_302", {"status": 302, "mode": "redirect", "location": "/loc/normal", "body": json.dumps(location_payload("Redirected", 1.0, 2.0)) + "\n200"})
        self.mock.set_route("/loc/truncated_cl", {"body": json.dumps(location_payload("TruncCL", 1.0, 2.0)), "declared_length": 4096})
        self.mock.set_route("/loc/truncated_chunked", {"mode": "chunked", "body": json.dumps(location_payload("TruncChunk", 1.0, 2.0)), "omit_final_chunk": True})
        self.mock.set_route("/loc/malformed", {"body": '{"name":'})
        self.mock.set_route("/loc/http_500", {"status": 500, "body": json.dumps(location_payload("Err500", 1.0, 2.0))})
        self.mock.set_route("/loc/timeout", {"body": json.dumps(location_payload("Slow", 1.0, 2.0)), "declared_length": 4096, "delay": 2.5})

        qml = f'''import QtQuick
import Quickshell
import "./weather" as Weather

ShellRoot {{
  id: harness
  property var cases: [
    "normal", "below_cl", "exact_cl", "over_cl",
    "exact_chunked", "over_chunked", "huge_chunked",
    "bad_coord", "bad_name", "http_302",
    "truncated_cl", "truncated_chunked", "malformed",
    "http_500", "timeout"
  ]
  property int idx: 0
  property var results: ({{}})

  Weather.Panel {{
    id: panel
    weatherEnabled: true
    locationTimeoutSeconds: 1
    wttrBaseUrl: "{self.mock.base_url}/noop-wttr/"
    openMeteoForecastBaseUrl: "{self.mock.base_url}/noop-om"
  }}

  function runNext() {{
    if (idx >= cases.length) {{
      console.log("TEST_RESULT=" + JSON.stringify(results))
      Qt.quit()
      return
    }}
    var name = cases[idx]
    panel.locationServiceUrl = "{self.mock.base_url}/loc/" + name
    panel.detectLocation()
    pollTimer.start()
  }}

  Timer {{
    id: pollTimer
    interval: 25
    repeat: true
    onTriggered: {{
      if (panel.detectingLocation) return
      pollTimer.stop()
      settleTimer.start()
    }}
  }}

  Timer {{
    id: settleTimer
    interval: 40
    onTriggered: {{
      var name = harness.cases[harness.idx]
      harness.results[name] = {{
        name: panel.detectedLocationState.name,
        detecting: panel.detectingLocation
      }}
      harness.idx += 1
      harness.runNext()
    }}
  }}

  Timer {{
    interval: 50
    running: true
    onTriggered: harness.runNext()
  }}
}}
'''
        results, _ = run_quickshell_scenario(qml, timeout=25)
        self.assertEqual(results["normal"]["name"], "Paris")
        self.assertEqual(results["below_cl"]["name"], "Lyon")
        self.assertEqual(results["exact_cl"]["name"], "Nice")
        self.assertEqual(results["over_cl"]["name"], "Nice")
        self.assertEqual(results["exact_chunked"]["name"], "Lille")

        for bad in (
            "over_chunked", "huge_chunked", "bad_coord", "bad_name", "http_302",
            "truncated_cl", "truncated_chunked", "malformed", "http_500", "timeout",
        ):
            with self.subTest(case=bad):
                self.assertEqual(results[bad]["name"], "Lille")
                self.assertFalse(results[bad]["detecting"])

        self.assertLess(self.mock.bytes_written.get("/loc/huge_chunked", 0), 2 * 1024 * 1024)

    def test_weather_disabled_makes_no_requests_and_cancels_inflight(self):
        self.mock.set_route("/wttr/slow", {"body": json.dumps(wttr_payload(99)), "declared_length": 4096, "delay": 2.0})
        self.mock.set_route("/loc/slow", {"body": json.dumps(location_payload("Slow")), "declared_length": 4096, "delay": 2.0})

        qml = f'''import QtQuick
import Quickshell
import "./weather" as Weather

ShellRoot {{
  id: harness
  Weather.Panel {{
    id: panel
    weatherEnabled: false
    wttrBaseUrl: "{self.mock.base_url}/wttr/slow?q="
    openMeteoForecastBaseUrl: "{self.mock.base_url}/om/slow"
    openMeteoGeocodeBaseUrl: "{self.mock.base_url}/geo/slow"
    locationServiceUrl: "{self.mock.base_url}/loc/slow"
    configuredLocationState: ({{ name: "Paris", latitude: 48.85, longitude: 2.35 }})
  }}

  Timer {{
    id: step1
    interval: 40
    running: true
    onTriggered: {{
      panel.report = {{ current_condition: [{{ temp_C: "15" }}] }}
      panel.refresh()
      panel.detectLocation()
      panel.refreshDailyForecast(null)
      panel.startGeocode()
      step2.start()
    }}
  }}

  Timer {{
    id: step2
    interval: 120
    onTriggered: {{
      panel.weatherEnabled = true
      panel.startForecast()
      step3.start()
    }}
  }}

  Timer {{
    id: step3
    interval: 120
    onTriggered: {{
      panel.weatherEnabled = false
      step4.start()
    }}
  }}

  Timer {{
    id: step4
    interval: 180
    onTriggered: {{
      console.log("TEST_RESULT=" + JSON.stringify({{
        fetching: panel.fetching,
        detecting: panel.detectingLocation,
        lastFailure: panel.lastFailure,
        temp: panel.report.current_condition[0].temp_C
      }}))
      Qt.quit()
    }}
  }}
}}
'''
        result, _ = run_quickshell_scenario(qml, timeout=15)
        self.assertFalse(result["fetching"])
        self.assertFalse(result["detecting"])
        self.assertFalse(result["lastFailure"])
        self.assertEqual(result["temp"], "15")
        self.assertLessEqual(len(self.mock.requests), 1)
        if self.mock.requests:
            self.assertTrue(self.mock.requests[0].startswith("/wttr/slow"))

    def test_production_bounded_fetch_lifecycle_and_signal_orderings(self):
        """Exercise the ACTUAL production weather/BoundedFetch.qml directly (no duplicate state machine)."""
        with tempfile.TemporaryDirectory(prefix="corner-bf-bin-") as td:
            # Tiny mock curl executables dispatched by the last argument (URL path).
            fake_curl = write_executable(
                Path(td) / "fake-curl",
                "#!/bin/sh\n"
                "url=''\n"
                "for arg in \"$@\"; do url=\"$arg\"; done\n"
                "case \"$url\" in\n"
                "  */stdout-before-exit-ok)\n"
                "    printf '{\"ok\":1}\\n200'\n"
                "    exec 1>&-\n"
                "    sleep 0.05\n"
                "    exit 0\n"
                "    ;;\n"
                "  */stdout-before-exit-63)\n"
                "    printf '{\"bad\":true}\\n200'\n"
                "    exec 1>&-\n"
                "    sleep 0.05\n"
                "    exit 63\n"
                "    ;;\n"
                "  */http-302)\n"
                "    printf '{\"redirect\":true}\\n200\\n302'\n"
                "    exit 0\n"
                "    ;;\n"
                "  */secondary-oversize)\n"
                "    printf '123456\\n200'\n"
                "    exit 0\n"
                "    ;;\n"
                "  */slow-stale)\n"
                "    printf 'stale\\n200'\n"
                "    sleep 5\n"
                "    exit 0\n"
                "    ;;\n"
                "  */fresh-fast)\n"
                "    printf 'fresh\\n200'\n"
                "    exit 0\n"
                "    ;;\n"
                "  */stale-callback-first)\n"
                "    printf 'first\\n200'\n"
                "    exit 0\n"
                "    ;;\n"
                "  */stale-callback-second)\n"
                "    printf 'second\\n200'\n"
                "    exit 0\n"
                "    ;;\n"
                "esac\n"
                "exit 1\n",
            )

            qml = f'''import QtQuick
import Quickshell
import "./weather" as Weather

ShellRoot {{
  id: harness
  property var results: ({{}})

  // 1. Real subprocess: stdout closes BEFORE exit(0)
  Weather.BoundedFetch {{
    id: f1
    curlBinary: "{fake_curl}"
    maxBytes: 128
    onCompleted: function(ok, body, code) {{
      harness.results.stdoutBeforeExitOk = {{ ok: ok, body: body, code: code }}
      f2.startUrl("http://127.0.0.1/stdout-before-exit-63")
    }}
  }}

  // 2. Real subprocess: stdout closes with valid JSON + 200 BEFORE exit(63)
  Weather.BoundedFetch {{
    id: f2
    curlBinary: "{fake_curl}"
    maxBytes: 128
    onCompleted: function(ok, body, code) {{
      harness.results.stdoutBeforeExitFail = {{ ok: ok, body: body, code: code }}
      f3.startUrl("http://127.0.0.1/http-302")
    }}
  }}

  // 3. Real subprocess: HTTP 302 with exit(0) and spoofed body rejected
  Weather.BoundedFetch {{
    id: f3
    curlBinary: "{fake_curl}"
    maxBytes: 128
    onCompleted: function(ok, body, code) {{
      harness.results.non200Reject = {{ ok: ok, body: body, code: code }}
      f4.startUrl("http://127.0.0.1/secondary-oversize")
    }}
  }}

  // 4. Real subprocess: secondary byte-limit rejection on exit(0)
  Weather.BoundedFetch {{
    id: f4
    curlBinary: "{fake_curl}"
    maxBytes: 5
    onCompleted: function(ok, body, code) {{
      harness.results.secondaryLimitReject = {{ ok: ok, body: body, code: code }}
      f5.startUrl("http://127.0.0.1/missing")
    }}
  }}

  // 5. Real spawn failure (missing executable)
  Weather.BoundedFetch {{
    id: f5
    curlBinary: "/nonexistent/curl-missing"
    maxBytes: 128
    onCompleted: function(ok, body, code) {{
      harness.results.spawnFailure = {{ ok: ok, body: body, code: code }}
      fCancel.startUrl("http://127.0.0.1/slow-stale")
      cancelTimer.start()
    }}
  }}

  // 6. Real cancellation mid-flight produces ZERO completed callbacks
  Weather.BoundedFetch {{
    id: fCancel
    curlBinary: "{fake_curl}"
    maxBytes: 128
    property int completions: 0
    onCompleted: completions += 1
  }}
  Timer {{
    id: cancelTimer
    interval: 60
    onTriggered: {{
      fCancel.cancel()
      cancelVerifyTimer.start()
    }}
  }}
  Timer {{
    id: cancelVerifyTimer
    interval: 120
    onTriggered: {{
      harness.results.cancelCompletions = fCancel.completions
      fRestart.startUrl("http://127.0.0.1/slow-stale")
      restartTimer.start()
    }}
  }}

  // 7. Immediate restart ignores stale run stdout/exit and only delivers fresh run
  Weather.BoundedFetch {{
    id: fRestart
    curlBinary: "{fake_curl}"
    maxBytes: 128
    property var seen: []
    onCompleted: function(ok, body, code) {{
      seen.push({{ ok: ok, body: body, code: code }})
      harness.results.immediateRestart = seen
      fStaleDeferred.startUrl("http://127.0.0.1/stale-callback-first")
    }}
  }}
  Timer {{
    id: restartTimer
    interval: 60
    onTriggered: fRestart.startUrl("http://127.0.0.1/fresh-fast")
  }}

  // 8. Stale deferred Qt.callLater callback suppression when restarted on exit tick
  Weather.BoundedFetch {{
    id: fStaleDeferred
    curlBinary: "{fake_curl}"
    maxBytes: 128
    property bool restartedOnce: false
    property var seen: []
    onExited: {{
      // Fires right after finish() queues Qt.callLater for run 1; immediately
      // restarting increments runId so run 1's queued callback must be suppressed.
      if (!restartedOnce) {{
        restartedOnce = true
        fStaleDeferred.startUrl("http://127.0.0.1/stale-callback-second")
      }}
    }}
    onCompleted: function(ok, body, code) {{
      seen.push({{ ok: ok, body: body, code: code }})
      harness.results.staleDeferred = seen
      // 9. Exercise real production handleExit BEFORE handleStdout (reverse signal order)
      fRevOk.prepareRun()
      fRevOk.hasStarted = true
      fRevOk.handleExit(0, 0)
      fRevOk.handleStdout('{{"exitFirst":true}}\\n200', null)
    }}
  }}

  // 9a. Reverse signal order on real production BoundedFetch: exit(0) BEFORE stdout
  Weather.BoundedFetch {{
    id: fRevOk
    maxBytes: 128
    onCompleted: function(ok, body, code) {{
      harness.results.exitBeforeStdoutOk = {{ ok: ok, body: body, code: code }}
      fRevFail.prepareRun()
      fRevFail.hasStarted = true
      fRevFail.handleExit(63, 0)
      fRevFail.handleStdout('{{"exitFirst":false}}\\n200', null)
    }}
  }}

  // 9b. Reverse signal order on real production BoundedFetch: exit(63) BEFORE stdout
  Weather.BoundedFetch {{
    id: fRevFail
    maxBytes: 128
    onCompleted: function(ok, body, code) {{
      harness.results.exitBeforeStdoutFail = {{ ok: ok, body: body, code: code }}
      fRev302.prepareRun()
      fRev302.hasStarted = true
      fRev302.handleExit(0, 0)
      fRev302.handleStdout('{{"redirect":true}}\\n302', null)
    }}
  }}

  // 9c. Reverse signal order on real production BoundedFetch: exit(0) BEFORE stdout with HTTP 302
  Weather.BoundedFetch {{
    id: fRev302
    maxBytes: 128
    onCompleted: function(ok, body, code) {{
      harness.results.exitBeforeStdout302 = {{ ok: ok, body: body, code: code }}
      console.log("TEST_RESULT=" + JSON.stringify(harness.results))
      Qt.quit()
    }}
  }}

  Component.onCompleted: f1.startUrl("http://127.0.0.1/stdout-before-exit-ok")
}}
'''
            results, _ = run_quickshell_scenario(qml, timeout=20)
            self.assertEqual(results["stdoutBeforeExitOk"], {"ok": True, "body": '{"ok":1}', "code": 0})
            self.assertEqual(results["stdoutBeforeExitFail"], {"ok": False, "body": "", "code": 63})
            self.assertEqual(results["non200Reject"], {"ok": False, "body": "", "code": 0})
            self.assertEqual(results["secondaryLimitReject"], {"ok": False, "body": "", "code": 0})
            self.assertEqual(results["spawnFailure"], {"ok": False, "body": "", "code": -1})
            self.assertEqual(results["cancelCompletions"], 0)
            self.assertEqual(results["immediateRestart"], [{"ok": True, "body": "fresh", "code": 0}])
            self.assertEqual(results["staleDeferred"], [{"ok": True, "body": "second", "code": 0}])
            self.assertEqual(results["exitBeforeStdoutOk"], {"ok": True, "body": '{"exitFirst":true}', "code": 0})
            self.assertEqual(results["exitBeforeStdoutFail"], {"ok": False, "body": "", "code": 63})
            self.assertEqual(results["exitBeforeStdout302"], {"ok": False, "body": "", "code": 0})

    def test_open_meteo_sends_explicit_user_agent_and_other_endpoints_do_not(self):
        expected_ua = "corner (+https://github.com/Scottua25/corner)"

        def require_corner_ua(payload_dict):
            def responder(path, query, ua):
                if ua != expected_ua:
                    return {"status": 403, "body": "<html><title>403 Forbidden</title></html>"}
                return {"status": 200, "body": json.dumps(payload_dict)}
            return responder

        self.mock.set_route("/om/ua-forecast", require_corner_ua(open_meteo_payload(19, code=1)))
        self.mock.set_route("/geo/ua-search", require_corner_ua(geocode_payload("London", country="United Kingdom", lat=51.5, lon=-0.12)))
        self.mock.set_route("/wttr/ua-check", {"body": json.dumps(wttr_payload(19, area="London", lat="51.5", lon="-0.12"))})
        self.mock.set_route("/loc/ua-check", {"body": json.dumps(location_payload("Lyon", 45.75, 4.85))})

        qml = f'''import QtQuick
import Quickshell
import "./weather" as Weather

ShellRoot {{
  id: harness
  Weather.Panel {{
    id: panel
    weatherEnabled: true
    wttrBaseUrl: "{self.mock.base_url}/wttr/ua-check?q="
    openMeteoForecastBaseUrl: "{self.mock.base_url}/om/ua-forecast"
    openMeteoGeocodeBaseUrl: "{self.mock.base_url}/geo/ua-search"
    locationServiceUrl: "{self.mock.base_url}/loc/ua-check"
    configuredLocationState: ({{ name: "London", latitude: 51.5, longitude: -0.12 }})
  }}

  Timer {{
    id: s1; interval: 40; running: true
    onTriggered: {{
      panel.startForecast()
      panel.refreshDailyForecast(null)
      panel.detectLocation()
      panel.editingLocation = true
      panel.geocodePendingQuery = "London"
      panel.startGeocode()
      waitDone.start()
    }}
  }}

  Timer {{
    id: waitDone; interval: 40; repeat: true
    property int elapsed: 0
    onTriggered: {{
      elapsed += interval
      if ((panel.report && panel.dailyForecastReport && panel.locationSuggestions.length > 0 && panel.detectedLocationState.name === "Lyon") || elapsed >= 4000) {{
        waitDone.stop()
        console.log("TEST_RESULT=" + JSON.stringify({{
          wttrTemp: panel.report && panel.report.current_condition ? panel.report.current_condition[0].temp_C : null,
          omTemp: panel.dailyForecastReport && panel.dailyForecastReport.current ? panel.dailyForecastReport.current.temperature_2m : null,
          geoFirst: panel.locationSuggestions.length > 0 ? panel.locationSuggestions[0].name : "",
          detected: panel.detectedLocationState.name,
          lastFailure: panel.lastFailure
        }}))
        Qt.quit()
      }}
    }}
  }}
}}
'''
        result, _ = run_quickshell_scenario(qml, timeout=15)
        self.assertEqual(result["wttrTemp"], "19")
        self.assertEqual(result["omTemp"], 19)
        self.assertEqual(result["geoFirst"], "London")
        self.assertEqual(result["detected"], "Lyon")
        self.assertFalse(result["lastFailure"])
        self.assertEqual(self.mock.request_headers.get("/om/ua-forecast"), expected_ua)
        self.assertEqual(self.mock.request_headers.get("/geo/ua-search"), expected_ua)
        self.assertNotEqual(self.mock.request_headers.get("/wttr/ua-check"), expected_ua)
        self.assertNotEqual(self.mock.request_headers.get("/loc/ua-check"), expected_ua)

    def test_initial_ip_location_failure_falls_back_to_wttr(self):
        self.mock.set_route("/loc-fail", {"status": 500, "body": "unavailable"})
        self.mock.set_route("/wttr-fallback/", {"body": json.dumps(wttr_payload(17, area="FallbackCity"))})
        self.mock.set_route("/om-fallback", {"body": json.dumps(open_meteo_payload(17, code=0))})

        qml = f'''import QtQuick
import Quickshell
import "./weather" as Weather

ShellRoot {{
  id: harness
  Weather.Panel {{
    id: panel
    weatherEnabled: true
    locationTimeoutSeconds: 1
    wttrTimeoutSeconds: 1
    openMeteoTimeoutSeconds: 1
    locationServiceUrl: "{self.mock.base_url}/loc-fail"
    wttrBaseUrl: "{self.mock.base_url}/wttr-fallback/"
    openMeteoForecastBaseUrl: "{self.mock.base_url}/om-fallback"
  }}

  Timer {{
    id: kick
    interval: 50
    running: true
    onTriggered: {{
      panel.detectLocation()
      waitDone.start()
    }}
  }}

  Timer {{
    id: waitDone
    interval: 40
    repeat: true
    property int elapsed: 0
    onTriggered: {{
      elapsed += interval
      if ((panel.report && panel.dailyForecastReport) || elapsed >= 4000) {{
        waitDone.stop()
        console.log("TEST_RESULT=" + JSON.stringify({{
          detecting: panel.detectingLocation,
          wttrTemp: panel.report && panel.report.current_condition ? panel.report.current_condition[0].temp_C : null,
          omTemp: panel.dailyForecastReport && panel.dailyForecastReport.current ? panel.dailyForecastReport.current.temperature_2m : null,
          location: panel.reportLocation
        }}))
        Qt.quit()
      }}
    }}
  }}
}}
'''
        result, _ = run_quickshell_scenario(qml, timeout=15)
        self.assertFalse(result["detecting"])
        self.assertEqual(result["wttrTemp"], "17")
        self.assertEqual(result["omTemp"], 17)
        self.assertEqual(result["location"], "FallbackCity")


if __name__ == "__main__":
    unittest.main()
