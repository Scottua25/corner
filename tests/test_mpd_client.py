#!/usr/bin/env python3
"""Unit, mock-server, and subprocess lifecycle tests for music/mpd_client.py (M1)."""

from __future__ import annotations

import json
import os
import select
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from music import mpd_client as mpd  # noqa: E402
from tests.mock_mpd import MockMpdServer  # noqa: E402

CLIENT_SCRIPT = os.path.join(REPO_ROOT, "music", "mpd_client.py")


def _readline_with_timeout(proc: subprocess.Popen[str], timeout: float = 5.0) -> str:
    """Read one line from proc.stdout with a hard deadline so tests never hang."""
    assert proc.stdout is not None
    fd = proc.stdout.fileno()
    deadline = time.monotonic() + timeout
    buf = bytearray()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"Timed out waiting for subprocess stdout line after {timeout}s")
        ready, _, _ = select.select([fd], [], [], remaining)
        if not ready:
            continue
        ch = os.read(fd, 1)
        if not ch:
            return buf.decode("utf-8", errors="replace")
        buf.extend(ch)
        if ch == b"\n":
            return buf.decode("utf-8", errors="replace")


class TestDiscoveryAndLoopbackSecurity(unittest.TestCase):
    def test_remote_hosts_rejected_fail_closed(self) -> None:
        for bad in (
            "192.168.1.50",
            "10.0.0.5",
            "example.com",
            "secret@192.168.1.50",
            "2001:db8::1",
            "@abstract-socket",
            "pass@@abstract",
        ):
            with self.assertRaises(mpd.MpdRemoteRejectedError, msg=f"Should reject {bad!r}"):
                mpd.parse_mpd_host(bad)

    def test_mpd_host_remote_does_not_fall_back_to_default(self) -> None:
        with self.assertRaises(mpd.MpdRemoteRejectedError):
            mpd.discover_endpoints({"MPD_HOST": "192.168.1.99"})

    def test_resolved_non_loopback_localhost_fails_closed(self) -> None:
        def fake_resolver(_host: str, _port: int, _fam: int, _st: int):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("203.0.113.10", 6600))]

        with self.assertRaises(mpd.MpdRemoteRejectedError):
            mpd.resolve_verified_loopback("localhost", 6600, resolver=fake_resolver)

    def test_resolved_mixed_loopback_and_remote_fails_closed(self) -> None:
        def fake_resolver(_host: str, _port: int, _fam: int, _st: int):
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 6600)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.51.100.7", 6600)),
            ]

        with self.assertRaises(mpd.MpdRemoteRejectedError):
            mpd.resolve_verified_loopback("localhost", 6600, resolver=fake_resolver)

    def test_local_loopback_and_password_never_serialized(self) -> None:
        ep = mpd.parse_mpd_host("s3cr3t@p@ss@127.0.0.1", "6601")
        self.assertEqual(ep.kind, "tcp")
        self.assertEqual(ep.host, "127.0.0.1")
        self.assertEqual(ep.port, 6601)
        self.assertEqual(ep.password, "s3cr3t@p@ss")
        pub = json.dumps(ep.to_public_dict())
        self.assertNotIn("s3cr3t", pub)
        self.assertEqual(ep.id, "tcp:127.0.0.1:6601")

    def test_symlink_unix_socket_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            real_sock = os.path.join(td, "real.sock")
            link_sock = os.path.join(td, "link.sock")
            with MockMpdServer(kind="unix", unix_path=real_sock):
                os.symlink(real_sock, link_sock)
                ep = mpd.parse_mpd_host(link_sock)
                with self.assertRaises(mpd.MpdProtocolError) as ctx:
                    mpd.MpdConnection(ep).connect()
                self.assertEqual(ctx.exception.code, "symlink_socket_rejected")

    def test_discovery_priority_prefers_xdg_runtime_socket(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mpd_dir = os.path.join(td, "mpd")
            os.makedirs(mpd_dir)
            sock_path = os.path.join(mpd_dir, "socket")
            with MockMpdServer(kind="unix", unix_path=sock_path):
                eps = mpd.discover_endpoints({"XDG_RUNTIME_DIR": td})
                self.assertEqual(eps[0].kind, "unix")
                self.assertEqual(eps[0].host, sock_path)
                self.assertEqual(eps[-2].id, "tcp:127.0.0.1:6600")
                self.assertEqual(eps[-1].id, "tcp:[::1]:6600")


class TestEscapingAndFraming(unittest.TestCase):
    def test_escape_arg_and_command_injection_rejection(self) -> None:
        self.assertEqual(mpd.escape_arg('a"b\\c'), '"a\\"b\\\\c"')
        self.assertEqual(mpd.escape_filter_literal("O'Brien\\x"), "'O\\'Brien\\\\x'")
        for bad in ("foo\nplay", "foo\rplay", "foo\x00bar"):
            with self.assertRaises(mpd.MpdProtocolError):
                mpd.escape_arg(bad)
            with self.assertRaises(mpd.MpdProtocolError):
                mpd.escape_filter_literal(bad)
        with self.assertRaises(mpd.MpdProtocolError):
            mpd.format_command("play; rm")
        with self.assertRaises(mpd.MpdProtocolError):
            mpd.format_int(True)

    def test_generation_binding_contract(self) -> None:
        ok, reason = mpd.validate_generation_binding("tcp:127.0.0.1:6600", 3, "tcp:127.0.0.1:6600", 3)
        self.assertTrue(ok)
        self.assertEqual(reason, "")
        ok, reason = mpd.validate_generation_binding("unix:/a", 3, "tcp:127.0.0.1:6600", 3)
        self.assertFalse(ok)
        self.assertEqual(reason, "endpoint_changed")
        ok, reason = mpd.validate_generation_binding("tcp:127.0.0.1:6600", 2, "tcp:127.0.0.1:6600", 3)
        self.assertFalse(ok)
        self.assertEqual(reason, "generation_mismatch")


class TestMockMpdTransport(unittest.TestCase):
    def test_tcp_and_unix_connect_fragmented_utf8_and_capabilities(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sock_path = os.path.join(td, "mpd.sock")
            # Fragment at 3 bytes to split multi-byte UTF-8 ("Café René — テスト") across recv() calls.
            with MockMpdServer(kind="unix", unix_path=sock_path, version="0.25.0", fragment_bytes=3) as srv:
                ep = mpd.parse_mpd_host(sock_path)
                with mpd.MpdConnection(ep) as conn:
                    caps = conn.probe_capabilities()
                    self.assertEqual(caps["protocolVersion"], "0.25.0")
                    self.assertTrue(caps["capabilities"]["saveReplace"])
                    self.assertTrue(caps["capabilities"]["relativeAddId"])
                    song = mpd.normalize_song(mpd.parse_kv_pairs(conn.execute("currentsong")))
                    self.assertIsNotNone(song)
                    self.assertEqual(song["title"], "Café René — テスト")
                    self.assertIn("commands", srv.received_commands)

        with MockMpdServer(kind="tcp", version="0.22.11") as srv:
            ep = mpd.parse_mpd_host("127.0.0.1", str(srv.port))
            with mpd.MpdConnection(ep) as conn:
                caps = conn.probe_capabilities()
                self.assertEqual(caps["protocolVersion"], "0.22.11")
                self.assertFalse(caps["capabilities"]["saveReplace"])
                self.assertFalse(caps["capabilities"]["relativeAddId"])

    def test_password_authentication_success_and_failure(self) -> None:
        with MockMpdServer(kind="tcp", password="topsecret") as srv:
            ep_ok = mpd.parse_mpd_host(f"topsecret@127.0.0.1", str(srv.port))
            with mpd.MpdConnection(ep_ok) as conn:
                st = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))
                self.assertEqual(st["state"], "play")

            ep_bad = mpd.parse_mpd_host(f"wrong@127.0.0.1", str(srv.port))
            with self.assertRaises(mpd.MpdAckError) as ctx:
                mpd.MpdConnection(ep_bad).connect()
            self.assertEqual(ctx.exception.ack_code, 3)

    def test_malformed_greeting_and_ack_and_response_byte_cap(self) -> None:
        with MockMpdServer(kind="tcp", greeting_override=b"HTTP/1.1 200 OK\n") as srv:
            ep = mpd.parse_mpd_host("127.0.0.1", str(srv.port))
            with self.assertRaises(mpd.MpdProtocolError) as ctx:
                mpd.MpdConnection(ep).connect()
            self.assertEqual(ctx.exception.code, "invalid_greeting")

        with MockMpdServer(kind="tcp", malformed_ack_on_cmd="status") as srv:
            ep = mpd.parse_mpd_host("127.0.0.1", str(srv.port))
            with mpd.MpdConnection(ep) as conn:
                with self.assertRaises(mpd.MpdProtocolError) as ctx:
                    conn.execute("status")
                self.assertEqual(ctx.exception.code, "malformed_ack")

        with MockMpdServer(kind="tcp", oversized_on_cmd="status", oversized_bytes=32 * 1024) as srv:
            ep = mpd.parse_mpd_host("127.0.0.1", str(srv.port))
            with mpd.MpdConnection(ep, max_response_bytes=4096) as conn:
                with self.assertRaises(mpd.MpdProtocolError) as ctx:
                    conn.execute("status")
                self.assertEqual(ctx.exception.code, "response_too_large")

    def test_command_list_outcomes_ok_failed_partial_unknown_and_limit(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            ep = mpd.parse_mpd_host("127.0.0.1", str(srv.port))
            with mpd.MpdConnection(ep) as conn:
                # 1. All succeed
                res_ok = conn.execute_batch([("addid", ("a.flac",)), ("addid", ("b.flac",))])
                self.assertTrue(res_ok["ok"])
                self.assertEqual(res_ok["outcome"], "ok")
                self.assertEqual(res_ok["completedCount"], 2)

                # 2. Explicit failure at index 0 -> outcome "failed"
                res_fail = conn.execute_batch([("addid", ("BAD:0",)), ("addid", ("c.flac",))])
                self.assertFalse(res_fail["ok"])
                self.assertEqual(res_fail["outcome"], "failed")
                self.assertEqual(res_fail["completedCount"], 0)
                self.assertEqual(res_fail["failedIndex"], 0)
                self.assertFalse(res_fail["retrySafe"])

                # 3. Mid-list failure -> outcome "partial", non-transactional
                res_partial = conn.execute_batch([
                    ("addid", ("ok1.flac",)),
                    ("addid", ("ok2.flac",)),
                    ("addid", ("BAD:2",)),
                    ("addid", ("never.flac",)),
                ])
                self.assertFalse(res_partial["ok"])
                self.assertEqual(res_partial["outcome"], "partial")
                self.assertEqual(res_partial["completedCount"], 2)
                self.assertEqual(res_partial["failedIndex"], 2)
                self.assertEqual(len(res_partial["results"]), 2)
                self.assertFalse(res_partial["retrySafe"])

                # 4. Batch limit exceeded -> refused without silent truncation
                with self.assertRaises(mpd.MpdProtocolError) as ctx:
                    conn.execute_batch([("addid", (f"{i}.flac",)) for i in range(mpd.MAX_BATCH_COMMANDS + 1)])
                self.assertEqual(ctx.exception.code, "batch_limit_exceeded")

        # 5. Disconnect after send -> outcome "unknown"
        with MockMpdServer(kind="tcp", disconnect_on_cmd="addid") as srv:
            ep = mpd.parse_mpd_host("127.0.0.1", str(srv.port))
            with mpd.MpdConnection(ep) as conn:
                res_unk = conn.execute_batch([("addid", ("x.flac",))])
                self.assertFalse(res_unk["ok"])
                self.assertEqual(res_unk["outcome"], "unknown")
                self.assertFalse(res_unk["retrySafe"])

        # 6. Timeout after send -> outcome "unknown"
        with MockMpdServer(kind="tcp", hang_on_cmd="addid") as srv:
            ep = mpd.parse_mpd_host("127.0.0.1", str(srv.port))
            with mpd.MpdConnection(ep, command_timeout=0.25) as conn:
                res_to = conn.execute_batch([("addid", ("x.flac",))])
                self.assertFalse(res_to["ok"])
                self.assertEqual(res_to["outcome"], "unknown")
                self.assertFalse(res_to["retrySafe"])

    def test_batch_integrity_premature_ok_excess_list_ok_malformed_and_inconsistent_ack(self) -> None:
        cmds = [("addid", ("a.flac",)), ("addid", ("b.flac",))]

        # Premature OK (only 1 list_OK for 2 commands)
        with MockMpdServer(kind="tcp", raw_batch_reply=b"Id: 11\nlist_OK\nOK\n") as srv:
            with mpd.MpdConnection(mpd.parse_mpd_host("127.0.0.1", str(srv.port))) as conn:
                res = conn.execute_batch(cmds)
                self.assertFalse(res["ok"])
                self.assertEqual(res["outcome"], "unknown")
                self.assertEqual(res["code"], "premature_ok")
                self.assertEqual(res["completedCount"], 1)
                self.assertFalse(res["retrySafe"])

        # Excess list_OK (3 list_OK for 2 commands)
        with MockMpdServer(kind="tcp", raw_batch_reply=b"Id: 11\nlist_OK\nId: 12\nlist_OK\nlist_OK\nOK\n") as srv:
            with mpd.MpdConnection(mpd.parse_mpd_host("127.0.0.1", str(srv.port))) as conn:
                res = conn.execute_batch(cmds)
                self.assertFalse(res["ok"])
                self.assertEqual(res["outcome"], "unknown")
                self.assertEqual(res["code"], "excess_list_ok")
                self.assertEqual(res["completedCount"], 2)
                self.assertFalse(res["retrySafe"])

        # Malformed ACK inside batch
        with MockMpdServer(kind="tcp", raw_batch_reply=b"Id: 11\nlist_OK\nACK garbled\n") as srv:
            with mpd.MpdConnection(mpd.parse_mpd_host("127.0.0.1", str(srv.port))) as conn:
                res = conn.execute_batch(cmds)
                self.assertFalse(res["ok"])
                self.assertEqual(res["outcome"], "unknown")
                self.assertEqual(res["code"], "malformed_ack")
                self.assertEqual(res["completedCount"], 1)
                self.assertFalse(res["retrySafe"])

        # Inconsistent ACK command index (0 list_OK received, but ACK claims index 1)
        with MockMpdServer(kind="tcp", raw_batch_reply=b"ACK [50@1] {addid} mismatch\n") as srv:
            with mpd.MpdConnection(mpd.parse_mpd_host("127.0.0.1", str(srv.port))) as conn:
                res = conn.execute_batch(cmds)
                self.assertFalse(res["ok"])
                self.assertEqual(res["outcome"], "unknown")
                self.assertEqual(res["code"], "inconsistent_ack_index")
                self.assertEqual(res["completedCount"], 0)
                self.assertFalse(res["retrySafe"])

    def test_idle_stalled_mid_response_enforces_deadline_and_cancellation(self) -> None:
        # Stalled mid-idle response -> must time out after command_timeout once first byte arrives
        with MockMpdServer(kind="tcp", stall_mid_idle_bytes=b"changed: player\n") as srv:
            ep = mpd.parse_mpd_host("127.0.0.1", str(srv.port))
            with mpd.MpdConnection(ep, command_timeout=0.3) as conn:
                t = threading.Thread(target=lambda: srv.push_idle_event(["player"]), daemon=True)
                t.start()
                t0 = time.monotonic()
                with self.assertRaises(mpd.MpdUnknownOutcomeError) as ctx:
                    conn.idle_wait(["player"])
                elapsed = time.monotonic() - t0
                self.assertEqual(ctx.exception.code, "timeout")
                self.assertLess(elapsed, 2.0)

        # Cancellation while receiving fragmented/stalled idle response
        with MockMpdServer(kind="tcp", stall_mid_idle_bytes=b"changed: mix") as srv:
            proc = subprocess.Popen(
                [sys.executable, CLIENT_SCRIPT, "watch", "--endpoint", srv.endpoint_id, "--timeout", "5.0"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                snap = json.loads(_readline_with_timeout(proc, 3.0))
                self.assertEqual(snap["type"], "snapshot")
                srv.push_idle_event(["mixer"])
                time.sleep(0.08)  # allow partial "changed: mix" bytes to arrive
                t0 = time.monotonic()
                proc.send_signal(signal.SIGTERM)
                rc = proc.wait(timeout=2.0)
                self.assertEqual(rc, 0)
                self.assertLess(time.monotonic() - t0, 1.5)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2.0)
                if proc.stdout is not None:
                    proc.stdout.close()
                if proc.stderr is not None:
                    proc.stderr.close()

    def test_resolved_literal_loopback_binding_preserves_localhost_password(self) -> None:
        with MockMpdServer(kind="tcp", password="pw-localhost-123") as srv:
            env = dict(os.environ)
            env["MPD_HOST"] = "pw-localhost-123@localhost"
            env["MPD_PORT"] = str(srv.port)
            # Initial connect via "localhost" resolves to literal 127.0.0.1
            with mpd.connect_discovered(env=env) as conn:
                self.assertEqual(conn.resolved_endpoint.id, f"tcp:127.0.0.1:{srv.port}")
                resolved_id = conn.resolved_endpoint.id
            # Subsequent bound RPC using literal IP still authenticates via MPD_HOST=pw@localhost
            with mpd.connect_discovered(endpoint_id=resolved_id, env=env) as conn2:
                st = mpd.normalize_status(mpd.parse_kv_pairs(conn2.execute("status")))
                self.assertEqual(st["state"], "play")

    def test_password_echoed_by_server_is_redacted_everywhere(self) -> None:
        secret = "SuperSecretPwd_987!"
        with MockMpdServer(kind="tcp", password="correct", echo_password_on_fail=True) as srv:
            env = dict(os.environ)
            env["MPD_HOST"] = f"{secret}@127.0.0.1"
            env["MPD_PORT"] = str(srv.port)
            # Library exception must not contain password
            with self.assertRaises(mpd.MpdAckError) as ctx:
                mpd.connect_discovered(env=env)
            self.assertNotIn(secret, str(ctx.exception))
            self.assertIn("[REDACTED]", ctx.exception.ack_message)

            # CLI JSON output must not contain password
            proc = subprocess.run(
                [sys.executable, CLIENT_SCRIPT, "call", "probe"],
                capture_output=True,
                text=True,
                env=env,
                timeout=5.0,
                check=False,
            )
            self.assertEqual(proc.returncode, 1)
            self.assertNotIn(secret, proc.stdout)
            self.assertNotIn(secret, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertIn("[REDACTED]", payload["error"])

        # Daemon status error echoing password must also be redacted
        with MockMpdServer(kind="tcp", password=secret) as srv:
            srv.status_map["error"] = f"Output failed for token {secret} on device"
            env = dict(os.environ)
            env["MPD_HOST"] = f"{secret}@127.0.0.1"
            env["MPD_PORT"] = str(srv.port)
            proc = subprocess.run(
                [sys.executable, CLIENT_SCRIPT, "call", "status"],
                capture_output=True,
                text=True,
                env=env,
                timeout=5.0,
                check=False,
            )
            self.assertEqual(proc.returncode, 0)
            self.assertNotIn(secret, proc.stdout)
            payload = json.loads(proc.stdout)
            self.assertIn("[REDACTED]", payload["status"]["error"])

    def test_non_finite_numbers_normalized_and_strict_json_and_handshake_cleanup(self) -> None:
        st = mpd.normalize_status({"state": "play", "elapsed": "nan", "duration": "inf", "time": "inf:nan"})
        self.assertEqual(st["elapsed"], 0.0)
        self.assertEqual(st["duration"], 0.0)
        song = mpd.normalize_song({"file": "a.flac", "duration": "NaN", "Time": "-inf"})
        self.assertIsNotNone(song)
        self.assertEqual(song["duration"], 0.0)
        # Strict JSON serialization must succeed with allow_nan=False
        json.dumps({"status": st, "song": song}, allow_nan=False)

        # Failed greeting handshake (timeout + oversized greeting) must close socket cleanly
        with MockMpdServer(kind="tcp", stall_greeting=True) as srv:
            with self.assertRaises(mpd.MpdError) as ctx:
                mpd.MpdConnection(mpd.parse_mpd_host("127.0.0.1", str(srv.port)), connect_timeout=0.2).connect()
            self.assertEqual(ctx.exception.code, "timeout")

        with MockMpdServer(kind="tcp", greeting_override=b"OK MPD " + b"9" * 400 + b"\n") as srv:
            with self.assertRaises(mpd.MpdProtocolError) as ctx:
                mpd.MpdConnection(mpd.parse_mpd_host("127.0.0.1", str(srv.port))).connect()
            self.assertEqual(ctx.exception.code, "response_too_large")

        # Serialized JSON expansion exceeding --max-bytes emits bounded fallback
        with MockMpdServer(kind="tcp") as srv:
            srv.current_song["Title"] = "Y" * 1800
            proc = subprocess.run(
                [sys.executable, CLIENT_SCRIPT, "call", "--endpoint", srv.endpoint_id, "--max-bytes", "256", "status"],
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
            self.assertEqual(proc.returncode, 1)
            self.assertLessEqual(len(proc.stdout.encode("utf-8")), 256)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["code"], "response_too_large")
            self.assertEqual(payload["outcome"], "unknown")
            self.assertFalse(payload["retrySafe"])

    def test_serialized_json_overflow_preserves_mutation_outcome_and_completed_count(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            # 1. Partial batch whose JSON reply overflows --max-bytes preserves outcome="partial" + completedCount
            batch_partial = json.dumps([
                ["addid", "t1.flac"],
                ["addid", "t2.flac"],
                ["addid", "BAD:2"],
            ])
            proc = subprocess.run(
                [
                    sys.executable,
                    CLIENT_SCRIPT,
                    "call",
                    "--endpoint",
                    srv.endpoint_id,
                    "--max-bytes",
                    "160",
                    "batch",
                    "--batch-json",
                    batch_partial,
                ],
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
            self.assertEqual(proc.returncode, 1)
            self.assertLessEqual(len(proc.stdout.encode("utf-8")), 160)
            p_res = json.loads(proc.stdout)
            self.assertEqual(p_res["code"], "response_too_large")
            self.assertEqual(p_res["outcome"], "partial")
            self.assertEqual(p_res["completedCount"], 2)
            self.assertFalse(p_res["retrySafe"])

            # 2. Completed batch whose JSON reply overflows --max-bytes never downgrades to "failed"
            batch_ok = json.dumps([[f"addid", f"track-{i}.flac"] for i in range(6)])
            proc2 = subprocess.run(
                [
                    sys.executable,
                    CLIENT_SCRIPT,
                    "call",
                    "--endpoint",
                    srv.endpoint_id,
                    "--max-bytes",
                    "160",
                    "batch",
                    "--batch-json",
                    batch_ok,
                ],
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
            self.assertEqual(proc2.returncode, 1)
            self.assertLessEqual(len(proc2.stdout.encode("utf-8")), 160)
            ok_res = json.loads(proc2.stdout)
            self.assertEqual(ok_res["code"], "response_too_large")
            self.assertEqual(ok_res["outcome"], "unknown")
            self.assertEqual(ok_res["completedCount"], 6)
            self.assertFalse(ok_res["retrySafe"])

    def test_connection_invalidated_on_desync_but_reusable_after_ordinary_ack(self) -> None:
        # Ordinary framed ACK keeps connection reusable
        with MockMpdServer(kind="tcp") as srv:
            with mpd.MpdConnection(mpd.parse_mpd_host("127.0.0.1", str(srv.port))) as conn:
                with self.assertRaises(mpd.MpdAckError):
                    conn.execute("addid", ("BAD:0",))
                # Connection still open and synchronized
                st = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))
                self.assertEqual(st["state"], "play")

                # Properly framed partial batch ACK also keeps connection reusable
                bres = conn.execute_batch([("addid", ("ok.flac",)), ("addid", ("BAD:1",))])
                self.assertEqual(bres["outcome"], "partial")
                st2 = mpd.normalize_status(mpd.parse_kv_pairs(conn.execute("status")))
                self.assertEqual(st2["state"], "play")

        # Response overflow invalidates connection
        with MockMpdServer(kind="tcp", oversized_on_cmd="status", oversized_bytes=32 * 1024) as srv:
            with mpd.MpdConnection(mpd.parse_mpd_host("127.0.0.1", str(srv.port)), max_response_bytes=4096) as conn:
                with self.assertRaises(mpd.MpdProtocolError):
                    conn.execute("status")
                with self.assertRaises(mpd.MpdError) as ctx:
                    conn.execute("commands")
                self.assertEqual(ctx.exception.code, "not_connected")

        # Malformed ACK invalidates connection
        with MockMpdServer(kind="tcp", malformed_ack_on_cmd="status") as srv:
            with mpd.MpdConnection(mpd.parse_mpd_host("127.0.0.1", str(srv.port))) as conn:
                with self.assertRaises(mpd.MpdProtocolError):
                    conn.execute("status")
                with self.assertRaises(mpd.MpdError) as ctx:
                    conn.execute("commands")
                self.assertEqual(ctx.exception.code, "not_connected")

        # Premature OK in batch invalidates connection
        with MockMpdServer(kind="tcp", raw_batch_reply=b"Id: 11\nlist_OK\nOK\n") as srv:
            with mpd.MpdConnection(mpd.parse_mpd_host("127.0.0.1", str(srv.port))) as conn:
                res = conn.execute_batch([("addid", ("a.flac",)), ("addid", ("b.flac",))])
                self.assertEqual(res["outcome"], "unknown")
                with self.assertRaises(mpd.MpdError) as ctx:
                    conn.execute("status")
                self.assertEqual(ctx.exception.code, "not_connected")

    def test_password_redacted_in_generic_command_and_batch_raw_status(self) -> None:
        secret = "EchoedSecret_42!"
        with MockMpdServer(kind="tcp", password=secret) as srv:
            srv.status_map["error"] = f"Driver rejected credential {secret}"
            env = dict(os.environ)
            env["MPD_HOST"] = f"{secret}@127.0.0.1"
            env["MPD_PORT"] = str(srv.port)

            proc_cmd = subprocess.run(
                [sys.executable, CLIENT_SCRIPT, "call", "command", "status"],
                capture_output=True,
                text=True,
                env=env,
                timeout=5.0,
                check=False,
            )
            self.assertEqual(proc_cmd.returncode, 0)
            self.assertNotIn(secret, proc_cmd.stdout)
            self.assertIn("[REDACTED]", proc_cmd.stdout)

            proc_batch = subprocess.run(
                [sys.executable, CLIENT_SCRIPT, "call", "batch", "--batch-json", '[["status"]]'],
                capture_output=True,
                text=True,
                env=env,
                timeout=5.0,
                check=False,
            )
            self.assertEqual(proc_batch.returncode, 0)
            self.assertNotIn(secret, proc_batch.stdout)
            self.assertIn("[REDACTED]", proc_batch.stdout)

    def test_bound_endpoint_refuses_silent_failover(self) -> None:
        with MockMpdServer(kind="tcp") as srv_live:
            env = dict(os.environ)
            env["MPD_HOST"] = "127.0.0.1"
            env["MPD_PORT"] = str(srv_live.port)
            # Pick a closed ephemeral port for the bound endpoint
            tmp_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            tmp_sock.bind(("127.0.0.1", 0))
            dead_port = tmp_sock.getsockname()[1]
            tmp_sock.close()

            with self.assertRaises(mpd.MpdError):
                mpd.connect_discovered(endpoint_id=f"tcp:127.0.0.1:{dead_port}", env=env, connect_timeout=0.5)


class TestCliAndWatchLifecycle(unittest.TestCase):
    def test_cli_call_probe_and_generation_echo(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            proc = subprocess.run(
                [sys.executable, CLIENT_SCRIPT, "call", "--endpoint", srv.endpoint_id, "--generation", "7", "probe"],
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["endpoint"]["id"], srv.endpoint_id)
            self.assertEqual(payload["connectionGeneration"], 7)
            self.assertEqual(payload["status"]["state"], "play")

    def test_watch_snapshot_idle_event_and_sigterm_teardown(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            proc = subprocess.Popen(
                [sys.executable, CLIENT_SCRIPT, "watch", "--endpoint", srv.endpoint_id, "--generation", "4"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                line1 = _readline_with_timeout(proc, 3.0)
                snap = json.loads(line1)
                self.assertEqual(snap["type"], "snapshot")
                self.assertEqual(snap["connectionGeneration"], 4)
                self.assertEqual(snap["endpoint"]["id"], srv.endpoint_id)

                # Push idle event and verify immediate wakeup
                srv.status_map["volume"] = "55"
                srv.push_idle_event(["mixer"])
                line2 = _readline_with_timeout(proc, 3.0)
                chg = json.loads(line2)
                self.assertEqual(chg["type"], "changed")
                self.assertEqual(chg["subsystems"], ["mixer"])
                self.assertEqual(chg["status"]["volume"], 55)

                # Send SIGTERM while blocked in idle and verify prompt clean exit
                t0 = time.monotonic()
                proc.send_signal(signal.SIGTERM)
                rc = proc.wait(timeout=2.0)
                elapsed = time.monotonic() - t0
                self.assertEqual(rc, 0)
                self.assertLess(elapsed, 1.5)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2.0)
                if proc.stdout is not None:
                    proc.stdout.close()
                if proc.stderr is not None:
                    proc.stderr.close()

    def test_watch_bounded_event_output_cap(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            srv.current_song["Title"] = "X" * 4000
            proc = subprocess.run(
                [
                    sys.executable,
                    CLIENT_SCRIPT,
                    "watch",
                    "--endpoint",
                    srv.endpoint_id,
                    "--max-event-bytes",
                    "1024",
                ],
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
            # First emitted line must be bounded fallback error JSON, not oversized snapshot
            lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
            self.assertGreaterEqual(len(lines), 1)
            for ln in lines:
                self.assertLessEqual(len((ln + "\n").encode("utf-8")), 1024)
            first = json.loads(lines[0])
            self.assertEqual(first["type"], "error")
            self.assertEqual(first["code"], "event_too_large")

    def test_watch_disconnect_event_when_server_stops(self) -> None:
        srv = MockMpdServer(kind="tcp").start()
        proc = subprocess.Popen(
            [sys.executable, CLIENT_SCRIPT, "watch", "--endpoint", srv.endpoint_id, "--generation", "9"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            snap = json.loads(_readline_with_timeout(proc, 3.0))
            self.assertEqual(snap["type"], "snapshot")
            srv.stop()
            disc_line = _readline_with_timeout(proc, 3.0)
            disc = json.loads(disc_line)
            self.assertEqual(disc["type"], "disconnected")
            self.assertEqual(disc["connectionGeneration"], 9)
            rc = proc.wait(timeout=2.0)
            self.assertEqual(rc, 1)
        finally:
            srv.stop()
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=2.0)
            if proc.stdout is not None:
                proc.stdout.close()
            if proc.stderr is not None:
                proc.stderr.close()

    def test_watch_sigterm_teardown_under_stdout_pipe_backpressure(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            srv.current_song["Title"] = "Z" * 12000
            proc = subprocess.Popen(
                [
                    sys.executable,
                    CLIENT_SCRIPT,
                    "watch",
                    "--endpoint",
                    srv.endpoint_id,
                    "--max-event-bytes",
                    "32768",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            try:
                # Do NOT read proc.stdout so the OS pipe buffer (~64 KiB) fills completely.
                for _ in range(10):
                    if not srv.wait_for_idle(timeout=0.5):
                        break
                    srv.push_idle_event(["player"])
                # Now send SIGTERM while watcher is blocked writing to full stdout pipe
                t0 = time.monotonic()
                proc.send_signal(signal.SIGTERM)
                rc = proc.wait(timeout=2.0)
                self.assertEqual(rc, 0)
                self.assertLess(time.monotonic() - t0, 1.5)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2.0)
                if proc.stdout is not None:
                    proc.stdout.close()
                if proc.stderr is not None:
                    proc.stderr.close()


class TestM4QueueOperationsMock(unittest.TestCase):
    def _run_call(self, srv: MockMpdServer, extra_args: list[str]) -> tuple[int, dict]:
        proc = subprocess.run(
            [sys.executable, CLIENT_SCRIPT, "call", "--endpoint", srv.endpoint_id, "--generation", "7"] + extra_args,
            capture_output=True,
            text=True,
            timeout=10.0,
        )
        return proc.returncode, json.loads(proc.stdout)

    def test_bounded_queue_pagination_and_limits(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            srv.queue = [(100 + i, f"Track/{i:04d}.flac") for i in range(620)]
            srv.status_map["playlistlength"] = "620"
            srv.status_map["playlist"] = "42"
            srv.status_map["song"] = "0"
            srv.status_map["songid"] = "100"

            rc1, data1 = self._run_call(srv, ["--start", "0", "--limit", "500", "queue"])
            self.assertEqual(rc1, 0)
            self.assertTrue(data1["ok"])
            self.assertEqual(data1["queue"]["totalLength"], 620)
            self.assertEqual(data1["queue"]["start"], 0)
            self.assertEqual(data1["queue"]["end"], 500)
            self.assertTrue(data1["queue"]["hasMore"])
            self.assertEqual(len(data1["queue"]["items"]), 500)
            self.assertEqual(data1["queue"]["playlistVersion"], 42)

            rc2, data2 = self._run_call(srv, ["--start", "500", "--limit", "500", "queue"])
            self.assertEqual(rc2, 0)
            self.assertEqual(data2["queue"]["start"], 500)
            self.assertEqual(data2["queue"]["end"], 620)
            self.assertFalse(data2["queue"]["hasMore"])
            self.assertEqual(len(data2["queue"]["items"]), 120)

            # Reject limit > 500 fail-closed
            rc_bad, data_bad = self._run_call(srv, ["--start", "0", "--limit", "501", "queue"])
            self.assertNotEqual(rc_bad, 0)
            self.assertFalse(data_bad["ok"])
            self.assertEqual(data_bad["code"], "invalid_argument")

    def test_oversized_501_uri_batch_rejected_without_truncation(self) -> None:
        uris_501 = [f"Album/track-{i}.flac" for i in range(501)]
        with MockMpdServer(kind="tcp") as srv:
            for action in ("play_now", "play_next", "append"):
                before_cmds = len(srv.received_commands)
                rc, data = self._run_call(srv, [action, "--"] + uris_501)
                self.assertNotEqual(rc, 0)
                self.assertFalse(data["ok"])
                self.assertEqual(data["code"], "batch_limit_exceeded")
                self.assertEqual(len(srv.received_commands), before_cmds)

    def test_stale_queue_revision_songid_and_state_rejection_and_fresh_anchor(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            srv.queue = [(10, "A.flac"), (11, "B.flac"), (12, "C.flac"), (13, "D.flac")]
            srv.status_map.update({"playlistlength": "4", "playlist": "9", "state": "play", "song": "0", "songid": "10"})

            # Stale playlistVersion on reorder -> conservative abort without moveid
            rc, data = self._run_call(srv, ["--song-id", "11", "--target-pos", "2", "--expected-playlist", "8", "reorder"])
            self.assertNotEqual(rc, 0)
            self.assertEqual(data["code"], "stale_queue")
            self.assertNotIn("moveid", srv.received_commands)

            # Stale songId on play_now -> conservative abort without addid
            rc, data = self._run_call(
                srv,
                ["--expected-playlist", "9", "--expected-song-id", "99", "--expected-state", "play", "play_now", "--", "X.flac"],
            )
            self.assertNotEqual(rc, 0)
            self.assertEqual(data["code"], "stale_queue")
            self.assertNotIn("addid", srv.received_commands)

            # Stale playback state on play_next -> conservative abort without addid
            rc, data = self._run_call(
                srv,
                ["--expected-playlist", "9", "--expected-song-id", "10", "--expected-state", "pause", "play_next", "--", "X.flac"],
            )
            self.assertNotEqual(rc, 0)
            self.assertEqual(data["code"], "stale_queue")
            self.assertNotIn("addid", srv.received_commands)

            # Unchanged songId & state while playing even if unrelated queue shift bumped playlistVersion:
            # anchors multi-track insertion at freshly read status.song + 1 (Section 8.3).
            srv.queue = [(99, "Pre.flac"), (10, "A.flac"), (11, "B.flac")]
            srv.status_map.update({"playlistlength": "3", "playlist": "12", "state": "play", "song": "1", "songid": "10"})
            rc, data = self._run_call(
                srv,
                ["--expected-playlist", "9", "--expected-song-id", "10", "--expected-state", "play", "play_now", "--", "X1.flac", "X2.flac"],
            )
            self.assertEqual(rc, 0)
            self.assertTrue(data["ok"])
            self.assertEqual([u for _i, u in srv.queue], ["Pre.flac", "A.flac", "X1.flac", "X2.flac", "B.flac"])

    def test_partial_and_unknown_outcomes_without_blind_retry(self) -> None:
        # Multi-track play_now partial failure -> playid MUST NOT be called
        with MockMpdServer(kind="tcp") as srv:
            srv.queue = [(10, "A.flac"), (11, "B.flac")]
            srv.status_map.update({"playlistlength": "2", "playlist": "5", "state": "play", "song": "0", "songid": "10"})
            rc, data = self._run_call(
                srv,
                ["--expected-song-id", "10", "--expected-state", "play", "play_now", "--", "X1.flac", "BAD:missing.flac", "X3.flac"],
            )
            self.assertNotEqual(rc, 0)
            self.assertEqual(data["outcome"], "partial")
            self.assertEqual(data["completedCount"], 1)
            self.assertEqual(data["failedIndex"], 1)
            self.assertEqual(len(data["insertedIds"]), 1)
            self.assertFalse(data["retrySafe"])
            self.assertNotIn("playid", srv.received_commands)

        # Single-track play_now disconnect during playid -> outcome unknown, completedCount=1, insertedIds preserved
        with MockMpdServer(kind="tcp", disconnect_on_cmd="playid") as srv:
            srv.queue = [(10, "A.flac")]
            srv.status_map.update({"playlistlength": "1", "playlist": "5", "state": "play", "song": "0", "songid": "10"})
            rc, data = self._run_call(srv, ["play_now", "--", "X.flac"])
            self.assertNotEqual(rc, 0)
            self.assertEqual(data["outcome"], "unknown")
            self.assertEqual(data["completedCount"], 1)
            self.assertEqual(len(data["insertedIds"]), 1)
            self.assertFalse(data["retrySafe"])

    def test_mpd_pre_024_and_pre_023_compatibility_and_no_rm_fallback(self) -> None:
        with MockMpdServer(kind="tcp", version="0.22.11") as srv:
            srv.queue = [(10, "A.flac"), (11, "B.flac")]
            srv.status_map.update({"playlistlength": "2", "playlist": "3", "state": "play", "song": "0", "songid": "10"})
            srv.stored_playlists["Existing"] = ["Old.flac"]

            # Pre-0.23 play_now uses numeric pos+1 instead of +0
            rc_pn, data_pn = self._run_call(srv, ["play_now", "--", "X.flac"])
            self.assertEqual(rc_pn, 0)
            self.assertTrue(data_pn["ok"])
            add_calls = [args for cmd, args in srv.received_full_commands if cmd == "addid"]
            self.assertEqual(add_calls[-1], ["X.flac", "1"])

            # Pre-0.24 save_queue conflict MUST reject without ever sending rm!
            rc_s1, data_s1 = self._run_call(srv, ["save_queue", "--", "Existing"])
            self.assertNotEqual(rc_s1, 0)
            self.assertEqual(data_s1["code"], "replace_unsupported")
            self.assertFalse(data_s1["canReplace"])
            self.assertNotIn("rm", srv.received_commands)
            self.assertEqual(srv.stored_playlists["Existing"], ["Old.flac"])

            # Even with --replace on MPD < 0.24: NEVER rm + save!
            rc_s2, data_s2 = self._run_call(srv, ["--replace", "save_queue", "--", "Existing"])
            self.assertNotEqual(rc_s2, 0)
            self.assertEqual(data_s2["code"], "replace_unsupported")
            self.assertFalse(data_s2["canReplace"])
            self.assertNotIn("rm", srv.received_commands)
            self.assertEqual(srv.stored_playlists["Existing"], ["Old.flac"])

            # New playlist name on MPD < 0.24 saves cleanly with single-arg `save <name>`
            rc_s3, data_s3 = self._run_call(srv, ["save_queue", "--", "FreshList"])
            self.assertEqual(rc_s3, 0)
            self.assertTrue(data_s3["ok"])
            self.assertIn("FreshList", srv.stored_playlists)

    def test_playlist_name_validation_rejects_invalid_names(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            for bad in ("", "   ", ".", "..", "a/b", "a\\b", "bad\nname", "x" * 129):
                before = len(srv.received_commands)
                rc, data = self._run_call(srv, ["save_queue", "--", bad])
                self.assertNotEqual(rc, 0, f"Expected rejection for {bad!r}")
                self.assertEqual(data["code"], "invalid_playlist_name")
                self.assertEqual(len(srv.received_commands), before)

    def test_queue_snapshot_consistency_rejects_external_mutation_during_retrieval(self) -> None:
        mutated = {"done": False}

        def mutate_during_playlistinfo(cmd: str, args: list[str], srv: MockMpdServer):
            if cmd == "playlistinfo" and not mutated["done"]:
                mutated["done"] = True
                # Simulate an external client mutating the queue right as playlistinfo is served.
                srv.queue.append((999, "External/Injected.flac"))
                srv.status_map["playlistlength"] = str(len(srv.queue))
                srv.status_map["playlist"] = str(int(srv.status_map["playlist"]) + 1)
            return None

        with MockMpdServer(kind="tcp", custom_handler=mutate_during_playlistinfo) as srv:
            srv.queue = [(10, "A.flac"), (11, "B.flac"), (12, "C.flac")]
            srv.status_map.update({"playlistlength": "3", "playlist": "5", "state": "play", "song": "0", "songid": "10"})

            rc, data = self._run_call(srv, ["--start", "0", "--limit", "500", "queue"])
            self.assertNotEqual(rc, 0)
            self.assertFalse(data["ok"])
            self.assertEqual(data["code"], "inconsistent_queue_snapshot")
            self.assertNotIn("queue", data)
            self.assertNotIn("status", data)
            self.assertEqual(data["playlistVersionBefore"], 5)
            self.assertEqual(data["playlistVersionAfter"], 6)

            # Subsequent clean retrieval succeeds and omits playback status/currentSong
            rc2, data2 = self._run_call(srv, ["--start", "0", "--limit", "500", "queue"])
            self.assertEqual(rc2, 0)
            self.assertTrue(data2["ok"])
            self.assertEqual(data2["queue"]["playlistVersion"], 6)
            self.assertEqual(len(data2["queue"]["items"]), 4)
            self.assertNotIn("status", data2)
            self.assertNotIn("currentSong", data2)

    def test_play_next_external_change_during_priority_scan_exceeding_limit_and_unavailable_prioid(self) -> None:
        # 1. External queue mutation during priority scan -> final preflight aborts conservatively
        mutated_scan = {"done": False}

        def mutate_on_scan(cmd: str, args: list[str], srv: MockMpdServer):
            if cmd == "playlistinfo" and not mutated_scan["done"]:
                mutated_scan["done"] = True
                srv.queue.append((50, "Ext.flac"))
                srv.song_prios[50] = 200
                srv.status_map["playlistlength"] = str(len(srv.queue))
                srv.status_map["playlist"] = str(int(srv.status_map["playlist"]) + 1)
            return None

        with MockMpdServer(kind="tcp", custom_handler=mutate_on_scan) as srv:
            srv.queue = [(10, "A.flac"), (11, "B.flac")]
            srv.status_map.update({"playlistlength": "2", "playlist": "5", "state": "play", "song": "0", "songid": "10", "random": "1"})
            rc, data = self._run_call(
                srv,
                ["--expected-playlist", "5", "--expected-song-id", "10", "--expected-state", "play", "play_next", "--", "X.flac"],
            )
            self.assertNotEqual(rc, 0)
            self.assertFalse(data["ok"])
            self.assertEqual(data["code"], "stale_queue")
            self.assertIn("priority inspection", data["error"])
            self.assertNotIn("addid", srv.received_commands)
            self.assertNotIn("prioid", srv.received_commands)

        # 2. External random mode toggle (1 -> 0) during capability/priority scan -> aborts stale_queue
        flipped_mode = {"done": False}

        def flip_random_on_scan(cmd: str, args: list[str], srv: MockMpdServer):
            if cmd == "playlistinfo" and not flipped_mode["done"]:
                flipped_mode["done"] = True
                srv.status_map["random"] = "0"
            return None

        with MockMpdServer(kind="tcp", custom_handler=flip_random_on_scan) as srv:
            srv.queue = [(10, "A.flac"), (11, "B.flac")]
            srv.status_map.update({"playlistlength": "2", "playlist": "5", "state": "play", "song": "0", "songid": "10", "random": "1"})
            rc, data = self._run_call(
                srv,
                ["--expected-playlist", "5", "--expected-song-id", "10", "--expected-state", "play", "play_next", "--", "X.flac"],
            )
            self.assertNotEqual(rc, 0)
            self.assertEqual(data["code"], "stale_queue")
            self.assertNotIn("addid", srv.received_commands)

        # 3. Queue exceeding bounded priority inspection limit (--max-prio-scan-pages 1 on 620 tracks)
        with MockMpdServer(kind="tcp") as srv:
            srv.queue = [(100 + i, f"Track/{i:04d}.flac") for i in range(620)]
            srv.song_prios[105] = 4
            srv.song_prios[700] = 200  # Beyond page 1 scan window
            srv.status_map.update({"playlistlength": "620", "playlist": "10", "state": "play", "song": "0", "songid": "100", "random": "1"})
            rc, data = self._run_call(
                srv,
                [
                    "--expected-playlist", "10",
                    "--expected-song-id", "100",
                    "--expected-state", "play",
                    "--max-prio-scan-pages", "1",
                    "play_next", "--", "X.flac",
                ],
            )
            self.assertEqual(rc, 0)
            self.assertTrue(data["ok"])
            self.assertTrue(data["priorityScanIncomplete"])
            self.assertFalse(data["strictOrderGuaranteed"])
            self.assertEqual(data["shufflePriorityStatus"], "incomplete_scan")
            self.assertIn("500 of 620", data["warning"])

        # 4. Unavailable prioid command under random=1 -> inserts positionally and explicitly reports unsupported
        cmds_no_prioid = [c for c in MockMpdServer().commands if c != "prioid"]
        with MockMpdServer(kind="tcp", commands=cmds_no_prioid) as srv:
            srv.queue = [(10, "A.flac"), (11, "B.flac")]
            srv.status_map.update({"playlistlength": "2", "playlist": "5", "state": "play", "song": "0", "songid": "10", "random": "1"})
            rc, data = self._run_call(
                srv,
                ["--expected-playlist", "5", "--expected-song-id", "10", "--expected-state", "play", "play_next", "--", "X.flac"],
            )
            self.assertEqual(rc, 0)
            self.assertTrue(data["ok"])
            self.assertFalse(data["prioidSupported"])
            self.assertFalse(data["strictOrderGuaranteed"])
            self.assertEqual(data["shufflePriorityStatus"], "unsupported")
            self.assertIn("prioid", data["warning"])
            self.assertNotIn("prioid", srv.received_commands)
            self.assertEqual([u for _i, u in srv.queue], ["A.flac", "X.flac", "B.flac"])


class TestBridgeCorrelation(unittest.TestCase):
    def test_bus_name_and_busctl_pid_parsing(self) -> None:
        self.assertEqual(
            mpd._validate_mpris_bus_name("org.mpris.MediaPlayer2.mpd"),
            "org.mpris.MediaPlayer2.mpd",
        )
        self.assertEqual(
            mpd._validate_mpris_bus_name("org.mpris.MediaPlayer2.mpd.instance42"),
            "org.mpris.MediaPlayer2.mpd.instance42",
        )
        for bad in ("", "org.freedesktop.DBus", "org.mpris.MediaPlayer2.", "org.mpris.MediaPlayer2.mpd;id", "org.mpris.MediaPlayer2..mpd"):
            with self.assertRaises(mpd.MpdProtocolError):
                mpd._validate_mpris_bus_name(bad)
        self.assertEqual(mpd._parse_busctl_pid_output("u 1173\n"), 1173)
        self.assertIsNone(mpd._parse_busctl_pid_output("u 0"))
        self.assertIsNone(mpd._parse_busctl_pid_output("s error"))
        self.assertEqual(mpd._parse_busctl_owner_output('s ":1.11"\n'), ":1.11")
        self.assertIsNone(mpd._parse_busctl_owner_output('s "org.mpris.MediaPlayer2.mpd"'))
        self.assertIsNone(mpd._parse_busctl_owner_output("u 1173"))

    def test_proc_net_tcp_parsing_ipv4_and_ipv6(self) -> None:
        tcp4_sample = (
            "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
            "   0: 0100007F:19C8 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 10967 1\n"
            "   1: 0100007F:A1B2 0100007F:19C8 01 00000000:00000000 00:00000000 00000000  1000        0 20001 1\n"
        )
        rows4 = mpd._parse_proc_net_tcp_text(tcp4_sample, ipv6=False)
        self.assertEqual(len(rows4), 2)
        self.assertEqual(rows4[0]["localIp"], "127.0.0.1")
        self.assertEqual(rows4[0]["localPort"], 6600)
        self.assertEqual(rows4[0]["state"], "0A")
        self.assertEqual(rows4[0]["inode"], 10967)
        self.assertEqual(rows4[1]["remoteIp"], "127.0.0.1")
        self.assertEqual(rows4[1]["remotePort"], 6600)
        self.assertEqual(rows4[1]["state"], "01")

        # Line-limit truncation detection
        rows_trunc, was_trunc = mpd._parse_proc_net_tcp_bounded(tcp4_sample, ipv6=False, max_lines=1)
        self.assertTrue(was_trunc)
        self.assertEqual(len(rows_trunc), 1)

        tcp6_sample = (
            "  sl  local_address                         remote_address                        st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
            "   0: 00000000000000000000000001000000:19C8 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 10966 1\n"
            "   1: 00000000000000000000000001000000:B962 00000000000000000000000001000000:19C8 01 00000000:00000000 00:00000000 00000000  1000        0 20002 1\n"
        )
        rows6 = mpd._parse_proc_net_tcp_text(tcp6_sample, ipv6=True)
        self.assertEqual(len(rows6), 2)
        self.assertEqual(rows6[0]["localIp"], "::1")
        self.assertEqual(rows6[0]["localPort"], 6600)
        self.assertEqual(rows6[1]["remoteIp"], "::1")
        self.assertEqual(rows6[1]["remotePort"], 6600)

        # Byte-limit truncation detection on procfs reads
        with tempfile.NamedTemporaryFile("wb", delete=True) as tf:
            tf.write(b"x" * 128)
            tf.flush()
            text_ok, trunc_ok, read_ok = mpd._read_bounded_proc_text(tf.name, max_bytes=256)
            self.assertTrue(read_ok)
            self.assertFalse(trunc_ok)
            self.assertEqual(len(text_ok), 128)
            _text_big, trunc_big, read_big = mpd._read_bounded_proc_text(tf.name, max_bytes=64)
            self.assertTrue(read_big)
            self.assertTrue(trunc_big)

    def test_correlate_bridge_evidence_matrix(self) -> None:
        ep_v4 = mpd.parse_endpoint_id("tcp:127.0.0.1:6600")
        tcp_rows = [
            # MPD listeners on both 127.0.0.1:6600 (inode 10967) and [::1]:6600 (inode 10966)
            {"localIp": "127.0.0.1", "localPort": 6600, "remoteIp": "0.0.0.0", "remotePort": 0, "state": "0A", "inode": 10967, "ipv6": False},
            {"localIp": "::1", "localPort": 6600, "remoteIp": "::", "remotePort": 0, "state": "0A", "inode": 10966, "ipv6": True},
            # Bridge established client connection [::1]:47658 -> [::1]:6600 (inode 20002)
            {"localIp": "::1", "localPort": 47658, "remoteIp": "::1", "remotePort": 6600, "state": "01", "inode": 20002, "ipv6": True},
            # Reciprocal server established socket [::1]:6600 -> [::1]:47658 (inode 30002)
            {"localIp": "::1", "localPort": 6600, "remoteIp": "::1", "remotePort": 47658, "state": "01", "inode": 30002, "ipv6": True},
        ]

        # 1. Single MPD daemon PID 1082 owns Corner listener (10967) AND reciprocal server socket (30002) -> same_process
        ev_same = mpd.correlate_bridge_evidence(
            endpoint=ep_v4,
            bridge_inodes={20002, 99999},  # 99999 = D-Bus unix socket
            tcp_entries=tcp_rows,
            unix_entries=[],
            unix_peers={99999: 88888},
            unix_names={88888: "/run/user/1000/bus"},
            inode_to_pid={10967: {1082}, 10966: {1082}, 30002: {1082}, 88888: {700}},
        )
        self.assertEqual(ev_same["match"], "same_process")

        # 2. Listener-only trap / SO_REUSEPORT: PID 1082 owns [::1]:6600 listener (10966),
        #    BUT reciprocal established server socket (30002) is owned by DIFFERENT PID 2082 -> mismatch!
        ev_diff_recip = mpd.correlate_bridge_evidence(
            endpoint=ep_v4,
            bridge_inodes={20002},
            tcp_entries=tcp_rows,
            unix_entries=[],
            unix_peers={},
            unix_names={},
            inode_to_pid={10967: {1082}, 10966: {1082}, 30002: {2082}},
        )
        self.assertEqual(ev_diff_recip["match"], "mismatch")

        # 3. Missing reciprocal ESTABLISHED server socket (listener only, no reciprocal 01 row) -> ambiguous!
        tcp_listener_only = [r for r in tcp_rows if r["inode"] != 30002]
        ev_no_recip = mpd.correlate_bridge_evidence(
            endpoint=ep_v4,
            bridge_inodes={20002},
            tcp_entries=tcp_listener_only,
            unix_entries=[],
            unix_peers={},
            unix_names={},
            inode_to_pid={10967: {1082}, 10966: {1082}},
        )
        self.assertEqual(ev_no_recip["match"], "ambiguous")

        # 4. Unresolved reciprocal peer ownership (30002 missing from inode_to_pid) -> ambiguous!
        ev_unres_peer = mpd.correlate_bridge_evidence(
            endpoint=ep_v4,
            bridge_inodes={20002},
            tcp_entries=tcp_rows,
            unix_entries=[],
            unix_peers={},
            unix_names={},
            inode_to_pid={10967: {1082}, 10966: {1082}},
        )
        self.assertEqual(ev_unres_peer["match"], "ambiguous")

        # 5. Multiple owning PIDs on reciprocal server socket (forked/shared fd) -> ambiguous!
        ev_shared_peer = mpd.correlate_bridge_evidence(
            endpoint=ep_v4,
            bridge_inodes={20002},
            tcp_entries=tcp_rows,
            unix_entries=[],
            unix_peers={},
            unix_names={},
            inode_to_pid={10967: {1082}, 30002: {1082, 1083}},
        )
        self.assertEqual(ev_shared_peer["match"], "ambiguous")

        # 6. Multiple plausible listeners on Corner's endpoint (e.g. 127.0.0.1:6600 + 0.0.0.0:6600 owned by 2 PIDs) -> ambiguous!
        tcp_multi_listeners = tcp_rows + [
            {"localIp": "0.0.0.0", "localPort": 6600, "remoteIp": "0.0.0.0", "remotePort": 0, "state": "0A", "inode": 10999, "ipv6": False},
        ]
        ev_multi_corner = mpd.correlate_bridge_evidence(
            endpoint=ep_v4,
            bridge_inodes={20002},
            tcp_entries=tcp_multi_listeners,
            unix_entries=[],
            unix_peers={},
            unix_names={},
            inode_to_pid={10967: {1082}, 10999: {2082}, 30002: {1082}},
        )
        self.assertEqual(ev_multi_corner["match"], "ambiguous")

        # 7. Two listeners on Corner's endpoint where one is unresolved -> ambiguous (not even exact_endpoint)!
        ev_partial_corner = mpd.correlate_bridge_evidence(
            endpoint=ep_v4,
            bridge_inodes={20002},
            tcp_entries=tcp_multi_listeners,
            unix_entries=[],
            unix_peers={},
            unix_names={},
            inode_to_pid={10967: {1082}, 30002: {1082}},
        )
        self.assertEqual(ev_partial_corner["match"], "ambiguous")

        # 8. Incomplete inspection flag -> MUST fail closed as ambiguous!
        ev_incomplete = mpd.correlate_bridge_evidence(
            endpoint=ep_v4,
            bridge_inodes={20002},
            tcp_entries=tcp_rows,
            unix_entries=[],
            unix_peers={},
            unix_names={},
            inode_to_pid={10967: {1082}, 30002: {1082}},
            inspection_incomplete=True,
        )
        self.assertEqual(ev_incomplete["match"], "ambiguous")
        self.assertEqual(ev_incomplete["reason"], "incomplete_inspection")

        # 9. Unreadable server PIDs (system-user mpd): [::1]:6600 vs 127.0.0.1:6600 -> ambiguous (fail closed)
        ev_unreadable_cross = mpd.correlate_bridge_evidence(
            endpoint=ep_v4,
            bridge_inodes={20002},
            tcp_entries=tcp_rows,
            unix_entries=[],
            unix_peers={},
            unix_names={},
            inode_to_pid={},
        )
        self.assertEqual(ev_unreadable_cross["match"], "ambiguous")

        # 10. Unreadable server PIDs with single listener and exact (127.0.0.1, 6600) endpoint -> exact_endpoint
        tcp_exact = tcp_rows + [
            {"localIp": "127.0.0.1", "localPort": 49000, "remoteIp": "127.0.0.1", "remotePort": 6600, "state": "01", "inode": 20003, "ipv6": False},
            {"localIp": "127.0.0.1", "localPort": 6600, "remoteIp": "127.0.0.1", "remotePort": 49000, "state": "01", "inode": 30003, "ipv6": False},
        ]
        ev_exact = mpd.correlate_bridge_evidence(
            endpoint=ep_v4,
            bridge_inodes={20003},
            tcp_entries=tcp_exact,
            unix_entries=[],
            unix_peers={},
            unix_names={},
            inode_to_pid={},
        )
        self.assertEqual(ev_exact["match"], "exact_endpoint")

        # 11. Unreadable server PIDs with MULTIPLE plausible listeners on 127.0.0.1:6600 -> ambiguous (no exact_endpoint)!
        ev_exact_multi = mpd.correlate_bridge_evidence(
            endpoint=ep_v4,
            bridge_inodes={20003},
            tcp_entries=tcp_exact + [{"localIp": "0.0.0.0", "localPort": 6600, "remoteIp": "0.0.0.0", "remotePort": 0, "state": "0A", "inode": 10999, "ipv6": False}],
            unix_entries=[],
            unix_peers={},
            unix_names={},
            inode_to_pid={},
        )
        self.assertEqual(ev_exact_multi["match"], "ambiguous")

        # 12. Remote MPD bridge (192.168.1.50:6600) -> mismatch
        tcp_remote = [
            {"localIp": "127.0.0.1", "localPort": 6600, "remoteIp": "0.0.0.0", "remotePort": 0, "state": "0A", "inode": 10967, "ipv6": False},
            {"localIp": "192.168.1.10", "localPort": 50000, "remoteIp": "192.168.1.50", "remotePort": 6600, "state": "01", "inode": 20004, "ipv6": False},
        ]
        ev_remote = mpd.correlate_bridge_evidence(
            endpoint=ep_v4,
            bridge_inodes={20004},
            tcp_entries=tcp_remote,
            unix_entries=[],
            unix_peers={},
            unix_names={},
            inode_to_pid={10967: {1082}},
        )
        self.assertEqual(ev_remote["match"], "mismatch")

        # 13. Different local TCP port (6601 vs 6600) -> mismatch
        tcp_other_port = [
            {"localIp": "127.0.0.1", "localPort": 6600, "remoteIp": "0.0.0.0", "remotePort": 0, "state": "0A", "inode": 10967, "ipv6": False},
            {"localIp": "127.0.0.1", "localPort": 50001, "remoteIp": "127.0.0.1", "remotePort": 6601, "state": "01", "inode": 20005, "ipv6": False},
        ]
        ev_other_port = mpd.correlate_bridge_evidence(
            endpoint=ep_v4,
            bridge_inodes={20005},
            tcp_entries=tcp_other_port,
            unix_entries=[],
            unix_peers={},
            unix_names={},
            inode_to_pid={},
        )
        self.assertEqual(ev_other_port["match"], "mismatch")

        # 14. Incomplete Unix netlink inspection on Unix endpoint -> ambiguous!
        ep_unix = mpd.parse_endpoint_id("unix:/tmp/test-mpd.sock")
        ev_unix_inc = mpd.correlate_bridge_evidence(
            endpoint=ep_unix,
            bridge_inodes={50001},
            tcp_entries=[],
            unix_entries=[{"flags": 0x10000, "state": 1, "inode": 50000, "path": "/tmp/test-mpd.sock"}],
            unix_peers={50001: 50002},
            unix_names={50002: "/tmp/test-mpd.sock"},
            inode_to_pid={50000: {1082}, 50002: {1082}},
            unix_inspection_incomplete=True,
        )
        self.assertEqual(ev_unix_inc["match"], "ambiguous")

        # 15. Missing bridge PID -> op_correlate_bridge fails closed as ambiguous
        res_no_pid = mpd.op_correlate_bridge(ep_v4, "org.mpris.MediaPlayer2.mpd", pid_resolver=lambda _n, _t: None)
        self.assertTrue(res_no_pid["ok"])
        self.assertEqual(res_no_pid["bridgeMatch"], "ambiguous")

        # 16. D-Bus unique owner changes mid-probe -> op_correlate_bridge fails closed as ambiguous!
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as dummy_sock:
            dummy_sock.bind(("127.0.0.1", 0))
            owners_seq = iter([":1.11", ":1.99"])
            res_owner_swap = mpd.op_correlate_bridge(
                ep_v4,
                "org.mpris.MediaPlayer2.mpd",
                pid_resolver=lambda _n, _t: os.getpid(),
                owner_resolver=lambda _n, _t: next(owners_seq),
            )
            self.assertTrue(res_owner_swap["ok"])
            self.assertEqual(res_owner_swap["bridgeMatch"], "ambiguous")
            self.assertEqual(res_owner_swap["reason"], "dbus_owner_changed_during_probe")

    def test_cli_correlate_bridge_rejects_invalid_bus_name(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                CLIENT_SCRIPT,
                "call",
                "--endpoint",
                "tcp:127.0.0.1:6600",
                "--generation",
                "3",
                "--bus-name",
                "not.a.valid.bus",
                "correlate_bridge",
            ],
            capture_output=True,
            text=True,
            timeout=5.0,
        )
        self.assertNotEqual(proc.returncode, 0)
        data = json.loads(proc.stdout)
        self.assertFalse(data["ok"])
        self.assertEqual(data["code"], "invalid_bus_name")


class M5LibraryClientTests(unittest.TestCase):
    """M5 Library Browsing, Global Search, Bounded Overflow, and Container Batch Tests."""

    def _run_cli(self, args: List[str], timeout: float = 10.0) -> Tuple[int, Dict[str, Any]]:
        proc = subprocess.run(
            [sys.executable, CLIENT_SCRIPT] + args,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        data = json.loads(proc.stdout) if proc.stdout.strip() else {}
        return proc.returncode, data

    def test_filter_escaping_and_input_validation(self) -> None:
        self.assertEqual(mpd.escape_filter_value("Guns N' Roses"), r"Guns N\' Roses")
        self.assertEqual(mpd.escape_filter_value(r'a\b"c'), r'a\\b"c')
        with self.assertRaises(mpd.MpdProtocolError):
            mpd.escape_filter_value("bad\nline")
        with self.assertRaises(mpd.MpdProtocolError):
            mpd.validate_folder_path("/etc/passwd")
        with self.assertRaises(mpd.MpdProtocolError):
            mpd.validate_folder_path("Rock/../Secret")
        self.assertEqual(mpd.validate_folder_path("Rock/Guns N' Roses/"), "Rock/Guns N' Roses")
        with self.assertRaises(mpd.MpdProtocolError):
            mpd.validate_search_query("   ")
        with self.assertRaises(mpd.MpdProtocolError):
            mpd.validate_search_query("x" * 129)
        self.assertEqual(mpd.validate_search_query("  miles  "), "miles")

        # CLI fail-closed before socket connect on invalid folder / empty search
        rc, bad_dir = self._run_cli([
            "call", "--endpoint", "tcp:127.0.0.1:65530", "--generation", "1",
            "--tab", "folders", "--folder", "../escape", "browse",
        ])
        self.assertNotEqual(rc, 0)
        self.assertEqual(bad_dir.get("code"), "invalid_folder")

        rc2, bad_q = self._run_cli([
            "call", "--endpoint", "tcp:127.0.0.1:65530", "--generation", "1",
            "--query", "   ", "search",
        ])
        self.assertNotEqual(rc2, 0)
        self.assertEqual(bad_q.get("code"), "invalid_search_query")

    def test_synthetic_5200_track_library_all_tabs_and_search(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            stats = srv.populate_synthetic_library(5200)
            self.assertGreaterEqual(stats["totalTracks"], 5200)

            # 1. Artists root (AlbumArtist with Artist fallback, compilation grouped under Various Artists)
            rc, res = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "artists", "browse",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(res["ok"])
            artists = res["browse"]["items"]
            artist_names = [a["name"] for a in artists]
            self.assertIn("Guns N' Roses", artist_names)
            self.assertIn("Miles Davis", artist_names)
            self.assertIn("Various Artists", artist_names)
            self.assertIn("Massive Artist", artist_names)
            self.assertGreater(len(artists), 150)

            # Drill down Artists -> Miles Davis (albums + All tracks)
            rc, res = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "artists", "--artist", "Miles Davis", "browse",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual(res["browse"]["viewKind"], "albums")
            self.assertEqual(res["browse"]["items"][0]["kind"], "all_tracks")
            album_names = [x["name"] for x in res["browse"]["items"] if x["kind"] == "album"]
            self.assertEqual(album_names, ["Kind of Blue"])
            self.assertNotIn("Late Night Jazz", album_names)  # Compilation stays under Various Artists

            # Drill down Artists -> Guns N' Roses -> Use Your Illusion "I" (quotes + apostrophes!)
            rc, res = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "artists", "--artist", "Guns N' Roses",
                "--album", 'Use Your Illusion "I"', "browse",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual(res["browse"]["viewKind"], "tracks")
            self.assertEqual(len(res["browse"]["items"]), 2)
            self.assertEqual(res["browse"]["items"][0]["title"], "Right Next Door to Hell")

            # 2. Albums root
            rc, res = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "albums", "browse",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual(res["browse"]["viewKind"], "albums")
            self.assertGreater(len(res["browse"]["items"]), 300)
            self.assertTrue(any(x["name"] == 'Use Your Illusion "I"' and x.get("artist") == "Guns N' Roses" for x in res["browse"]["items"]))

            # 3. Folders root -> skips playlist: entries (M6 scope), drills down
            rc, res = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "folders", "--folder", "", "browse",
            ])
            self.assertEqual(rc, 0)
            folder_items = res["browse"]["items"]
            self.assertTrue(all(x["kind"] in ("folder", "track") for x in folder_items))
            self.assertIn("Rock", [x["name"] for x in folder_items])
            self.assertNotIn("Favorites", [x["name"] for x in folder_items])

            rc, res = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "folders", "--folder", "Rock/Guns N' Roses/Use Your Illusion", "browse",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual(len(res["browse"]["items"]), 2)
            self.assertEqual(res["browse"]["items"][0]["kind"], "track")

            # 4. Genres root -> Jazz -> All tracks paginated
            rc, res = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "genres", "browse",
            ])
            self.assertEqual(rc, 0)
            genre_names = [x["name"] for x in res["browse"]["items"]]
            self.assertIn("Jazz", genre_names)
            self.assertIn("Rock", genre_names)

            rc, page1 = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "genres", "--genre", "Jazz", "--all-tracks",
                "--start", "0", "--limit", "50", "browse",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(page1["browse"]["windowed"])
            self.assertEqual(len(page1["browse"]["items"]), 50)
            self.assertTrue(page1["browse"]["hasMore"])

            rc, page2 = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "genres", "--genre", "Jazz", "--all-tracks",
                "--start", "50", "--limit", "50", "browse",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual(len(page2["browse"]["items"]), 50)
            self.assertNotEqual(page1["browse"]["items"][0]["uri"], page2["browse"]["items"][0]["uri"])

            # 5. Global server-side search (case-insensitive + pagination + grouped artists/albums)
            rc, s_res = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--query", "guns n'", "--start", "0", "--limit", "50", "search",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(s_res["ok"])
            self.assertEqual(len(s_res["search"]["tracks"]), 2)
            self.assertEqual([a["name"] for a in s_res["search"]["artists"]], ["Guns N' Roses"])
            self.assertEqual([a["name"] for a in s_res["search"]["albums"]], ['Use Your Illusion "I"'])

            rc, big_search = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--query", "Song", "--start", "0", "--limit", "200", "search",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual(len(big_search["search"]["tracks"]), 200)
            self.assertTrue(big_search["search"]["hasMore"])
            self.assertTrue(big_search["search"]["truncated"])
            self.assertIn("Showing tracks 1–200", big_search["search"]["warning"])

    def test_legacy_non_fallback_albumartist_server_merges_artist_fallback(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            srv.native_albumartist_fallback = False
            srv.populate_synthetic_library(100)
            rc, res = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "artists", "browse",
            ])
            self.assertEqual(rc, 0)
            by_name = {a["name"]: a for a in res["browse"]["items"]}
            self.assertIn("Miles Davis", by_name)
            self.assertEqual(by_name["Miles Davis"]["artistMode"], "artist_fallback")
            self.assertIn("Various Artists", by_name)
            self.assertEqual(by_name["Various Artists"]["artistMode"], "albumartist")

            # Drill down using artist_fallback mode -> returns Kind of Blue, NOT Late Night Jazz
            rc, albs = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "artists", "--artist", "Miles Davis", "--artist-mode", "artist_fallback",
                "browse",
            ])
            self.assertEqual(rc, 0)
            album_names = [x["name"] for x in albs["browse"]["items"] if x["kind"] == "album"]
            self.assertEqual(album_names, ["Kind of Blue"])

    def test_non_windowed_overflow_disclosure_item_and_byte_caps(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            srv.populate_synthetic_library(5200)
            # Item cap overflow on `list albumartist`
            rc, item_cap = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "artists", "--max-items", "25", "browse",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(item_cap["ok"])
            self.assertTrue(item_cap["browse"]["truncated"])
            self.assertEqual(item_cap["browse"]["overflowReason"], "item_limit")
            self.assertEqual(len(item_cap["browse"]["items"]), 25)
            self.assertIn("display cap", item_cap["browse"]["warning"].lower())

            # Byte cap overflow on `list album group albumartist`
            rc, byte_cap = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "albums", "--max-bytes", "4096", "browse",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(byte_cap["ok"])
            self.assertTrue(byte_cap["browse"]["truncated"])
            self.assertEqual(byte_cap["browse"]["overflowReason"], "byte_limit")
            self.assertIn("byte limit", byte_cap["browse"]["warning"].lower())

    def test_container_batch_actions_and_500_uri_non_truncating_rejection(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            srv.populate_synthetic_library(5200)
            srv.queue = [(10, "A.flac"), (11, "B.flac")]
            srv.next_song_id = 12
            srv.status_map.update({"state": "play", "song": "0", "songid": "10", "playlist": "5", "playlistlength": "2"})

            # Play Now on album (2 tracks) inserts immediately after A and plays first track: [A, X1*, X2, B]
            rc, res = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--container-kind", "album",
                "--album", 'Use Your Illusion "I"',
                "--album-artist", "Guns N' Roses",
                "--expected-playlist", "5", "--expected-song-id", "10", "--expected-state", "play",
                "play_now",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(res["ok"])
            self.assertEqual(len(res["insertedIds"]), 2)
            self.assertEqual([u for _sid, u in srv.queue], [
                "A.flac",
                "Rock/Guns N' Roses/Use Your Illusion/01 - Right Next Door.flac",
                "Rock/Guns N' Roses/Use Your Illusion/02 - Dust N' Bones.flac",
                "B.flac",
            ])
            self.assertEqual(srv.status_map["songid"], str(res["insertedIds"][0]))

            # Append folder (Compilations/Late Night Jazz -> 2 tracks)
            rc, app_res = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--container-kind", "folder", "--folder", "Compilations/Late Night Jazz",
                "append",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(app_res["ok"])
            self.assertEqual(len(app_res["insertedIds"]), 2)
            self.assertEqual(len(srv.queue), 6)

            # Massive Artist has 520 tracks (>500 cap): MUST reject with batch_limit_exceeded and NEVER truncate!
            before_len = len(srv.queue)
            rc, rej = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--container-kind", "artist", "--artist", "Massive Artist",
                "append",
            ])
            self.assertNotEqual(rc, 0)
            self.assertFalse(rej["ok"])
            self.assertEqual(rej["code"], "batch_limit_exceeded")
            self.assertIn("500", rej["error"])
            self.assertEqual(len(srv.queue), before_len)

    def test_finding1_legacy_mixed_tag_fallback_search_and_compilation_isolation(self) -> None:
        """Finding 1: Legacy non-fallback server with mixed AlbumArtist/Artist-only tracks
        must not omit Artist-only albums/tracks, must keep Search artists/albums actionable,
        and must preserve compilations under their actual AlbumArtist."""
        with MockMpdServer(kind="tcp") as srv:
            srv.native_albumartist_fallback = False
            srv.library = [
                # Miles Davis explicit AlbumArtist album
                {
                    "file": "Jazz/Miles/Bitches Brew/01 - Pharaoh.flac",
                    "Title": "Pharaoh's Dance",
                    "Artist": "Miles Davis",
                    "AlbumArtist": "Miles Davis",
                    "Album": "Bitches Brew",
                    "Genre": "Jazz",
                    "Track": "1",
                    "duration": "300.0",
                },
                # Miles Davis Artist-only fallback album (NO AlbumArtist!)
                {
                    "file": "Jazz/Miles/Kind of Blue/01 - So What.flac",
                    "Title": "So What",
                    "Artist": "Miles Davis",
                    "AlbumArtist": "",
                    "Album": "Kind of Blue",
                    "Genre": "Jazz",
                    "Track": "1",
                    "duration": "562.0",
                },
                # Mixed-tag album: track 1 has AlbumArtist, track 2 has Artist-only!
                {
                    "file": "Jazz/Miles/Mixed Session/01 - Part A.flac",
                    "Title": "Part A",
                    "Artist": "Miles Davis",
                    "AlbumArtist": "Miles Davis",
                    "Album": "Mixed Session",
                    "Genre": "Jazz",
                    "Track": "1",
                    "duration": "210.0",
                },
                {
                    "file": "Jazz/Miles/Mixed Session/02 - Part B.flac",
                    "Title": "Part B",
                    "Artist": "Miles Davis",
                    "AlbumArtist": "",
                    "Album": "Mixed Session",
                    "Genre": "Jazz",
                    "Track": "2",
                    "duration": "220.0",
                },
                # Compilation album: Artist=Miles Davis, AlbumArtist=Various Artists
                {
                    "file": "Compilations/Late Night Jazz/01 - Blue in Green.flac",
                    "Title": "Blue in Green",
                    "Artist": "Miles Davis",
                    "AlbumArtist": "Various Artists",
                    "Album": "Late Night Jazz",
                    "Genre": "Jazz",
                    "Track": "1",
                    "duration": "327.0",
                },
                # Pure fallback-only artist (no AlbumArtist anywhere)
                {
                    "file": "Jazz/Bill Evans/Waltz/01 - Waltz for Debby.flac",
                    "Title": "Waltz for Debby",
                    "Artist": "Bill Evans",
                    "AlbumArtist": "",
                    "Album": "Waltz for Debby",
                    "Genre": "Jazz",
                    "Track": "1",
                    "duration": "410.0",
                },
            ]

            # 1. Artists root: Miles Davis gets `dec06` (mixed), Bill Evans gets `artist_fallback`, Various Artists gets `albumartist`
            rc, art_res = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "artists", "browse",
            ])
            self.assertEqual(rc, 0)
            by_art = {x["value"]: x for x in art_res["browse"]["items"]}
            self.assertEqual(by_art["Miles Davis"]["artistMode"], "dec06")
            self.assertEqual(by_art["Bill Evans"]["artistMode"], "artist_fallback")
            self.assertEqual(by_art["Various Artists"]["artistMode"], "albumartist")

            # 2. Drill into Artists -> Miles Davis (dec06): returns ALL 3 Miles albums, NEVER Late Night Jazz
            rc, m_albs = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "artists", "--artist", "Miles Davis", "--artist-mode", "dec06", "browse",
            ])
            self.assertEqual(rc, 0)
            alb_names = [x["value"] for x in m_albs["browse"]["items"] if x["kind"] == "album"]
            self.assertEqual(alb_names, ["Bitches Brew", "Kind of Blue", "Mixed Session"])

            # 3. Paginated All tracks across f1 + f2 boundary (4 Miles tracks total, limit=2 -> 2 pages, 0 compilation tracks)
            rc, p1 = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "artists", "--artist", "Miles Davis", "--artist-mode", "dec06",
                "--all-tracks", "--start", "0", "--limit", "2", "browse",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual(len(p1["browse"]["items"]), 2)
            self.assertTrue(p1["browse"]["hasMore"])

            rc, p2 = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "artists", "--artist", "Miles Davis", "--artist-mode", "dec06",
                "--all-tracks", "--start", "2", "--limit", "2", "browse",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual(len(p2["browse"]["items"]), 2)
            self.assertFalse(p2["browse"]["hasMore"])
            all_miles_uris = [x["uri"] for x in p1["browse"]["items"] + p2["browse"]["items"]]
            self.assertEqual(len(set(all_miles_uris)), 4)
            self.assertNotIn("Compilations/Late Night Jazz/01 - Blue in Green.flac", all_miles_uris)

            # 4. Albums root AND Genres -> Jazz merge fallback artists & upgrade Mixed Session to dec06
            for extra_args in (["--tab", "albums"], ["--tab", "genres", "--genre", "Jazz"]):
                rc, a_res = self._run_cli([
                    "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                ] + extra_args + ["browse"])
                self.assertEqual(rc, 0)
                a_map = {(x["album"], x["artist"]): x for x in a_res["browse"]["items"] if x["kind"] == "album"}
                self.assertIn(("Kind of Blue", "Miles Davis"), a_map)
                self.assertEqual(a_map[("Mixed Session", "Miles Davis")]["artistMode"], "dec06")
                self.assertIn(("Late Night Jazz", "Various Artists"), a_map)
                self.assertNotIn(("Late Night Jazz", "Miles Davis"), a_map)

            # Drilling into Mixed Session with dec06 returns BOTH explicit and fallback tracks!
            rc, mix_tr = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "albums", "--album", "Mixed Session",
                "--album-artist", "Miles Davis", "--artist-mode", "dec06", "browse",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual({x["title"] for x in mix_tr["browse"]["items"]}, {"Part A", "Part B"})

            # 5. Search on fallback artist ("waltz") and compilation ("blue in green")
            rc, s_fb = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--query", "waltz", "search",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual(s_fb["search"]["artists"][0]["value"], "Bill Evans")
            self.assertEqual(s_fb["search"]["artists"][0]["artistMode"], "dec06")

            # Container append using the exact artistMode returned by search MUST succeed on legacy server!
            srv.queue = []
            rc, app_fb = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--container-kind", "artist", "--artist", "Bill Evans", "--artist-mode", "dec06",
                "append",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual(len(app_fb["insertedIds"]), 1)

            rc, s_comp = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--query", "blue in green", "search",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual([a["value"] for a in s_comp["search"]["artists"]], ["Various Artists"])

    def test_finding3_long_unicode_quoted_and_shared_prefix_identifiers(self) -> None:
        """Finding 3: Distinct >280-char Unicode/quoted identifiers sharing an identical
        260-char display prefix must remain independently browsable and playable."""
        with MockMpdServer(kind="tcp") as srv:
            prefix = "Symphony No. 9 'Choral' \"Live\" — Café René " + ("A" * 240)
            alb1 = prefix + " [Disc 1]"
            alb2 = prefix + " [Disc 2]"
            art = "Orchester 'München' \"Philharmonie\" " + ("B" * 240)
            srv.library = [
                {
                    "file": "Classical/Disc1/01.flac",
                    "Title": "Movement I",
                    "Artist": art,
                    "AlbumArtist": art,
                    "Album": alb1,
                    "Genre": "Classical " + ("G" * 160),
                    "Track": "1",
                    "duration": "600.0",
                },
                {
                    "file": "Classical/Disc2/01.flac",
                    "Title": "Movement IV",
                    "Artist": art,
                    "AlbumArtist": art,
                    "Album": alb2,
                    "Genre": "Classical " + ("G" * 160),
                    "Track": "1",
                    "duration": "900.0",
                },
            ]
            rc, albs = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "albums", "browse",
            ])
            self.assertEqual(rc, 0)
            exact_vals = [x["value"] for x in albs["browse"]["items"]]
            self.assertEqual(exact_vals, [alb1, alb2])

            # Browse specifically alb2 using exact full operational value
            rc, tr2 = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "albums", "--album", alb2, "--album-artist", art, "browse",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual([x["uri"] for x in tr2["browse"]["items"]], ["Classical/Disc2/01.flac"])

            # Container append specifically alb2
            srv.queue = []
            rc, app2 = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--container-kind", "album", "--album", alb2, "--album-artist", art,
                "append",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual([u for _sid, u in srv.queue], ["Classical/Disc2/01.flac"])

    def test_rereview1_artistless_album_identity_mixed_with_tagged_same_title(self) -> None:
        """Re-review Issue 1: Genuinely artist-less albums must remain independent of
        identically named albums belonging to tagged artists across browsing, search,
        and container actions on both legacy and native-fallback servers."""
        for native_fb in (False, True):
            with self.subTest(native_albumartist_fallback=native_fb):
                with MockMpdServer(kind="tcp") as srv:
                    srv.native_albumartist_fallback = native_fb
                    srv.library = [
                        {
                            "file": "Rock/Queen/GH/01.flac",
                            "Title": "Bohemian Rhapsody",
                            "Artist": "Queen",
                            "AlbumArtist": "Queen",
                            "Album": "Greatest Hits",
                            "Genre": "Rock",
                            "Track": "1",
                            "duration": "355.0",
                        },
                        {
                            "file": "Rock/Miles/GH/01.flac",
                            "Title": "So What (Rock Mix)",
                            "Artist": "Miles Davis",
                            "AlbumArtist": "",
                            "Album": "Greatest Hits",
                            "Genre": "Rock",
                            "Track": "1",
                            "duration": "300.0",
                        },
                        {
                            "file": "Untagged/GH/01.flac",
                            "Title": "Mystery Track",
                            "Artist": "",
                            "AlbumArtist": "",
                            "Album": "Greatest Hits",
                            "Genre": "Rock",
                            "Track": "1",
                            "duration": "180.0",
                        },
                    ]

                    # Albums root and Genres -> Rock both preserve all 3 albums independently
                    for tab_args in (["--tab", "albums"], ["--tab", "genres", "--genre", "Rock"]):
                        rc, res = self._run_cli([
                            "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                        ] + tab_args + ["browse"])
                        self.assertEqual(rc, 0)
                        albs = [x for x in res["browse"]["items"] if x["kind"] == "album"]
                        by_artist = {a["artist"]: a for a in albs}
                        self.assertEqual(set(by_artist.keys()), {"Queen", "Miles Davis", ""})
                        self.assertEqual(by_artist[""]["artistMode"], "untagged")

                    # Browsing explicitly untagged album selects ONLY Untagged/GH/01.flac
                    rc, untagged_tr = self._run_cli([
                        "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                        "--tab", "albums", "--album", "Greatest Hits", "--artist-mode", "untagged", "browse",
                    ])
                    self.assertEqual(rc, 0)
                    self.assertEqual([t["uri"] for t in untagged_tr["browse"]["items"]], ["Untagged/GH/01.flac"])

                    # Unrestricted album filter (no artist, mode=albumartist) still matches all 3
                    rc, all_tr = self._run_cli([
                        "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                        "--tab", "albums", "--album", "Greatest Hits", "browse",
                    ])
                    self.assertEqual(rc, 0)
                    self.assertEqual(len(all_tr["browse"]["items"]), 3)

                    # Search separates tagged and untagged albums with exact artistMode
                    rc, s_res = self._run_cli([
                        "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                        "--query", "greatest hits", "search",
                    ])
                    self.assertEqual(rc, 0)
                    s_by_artist = {a["artist"]: a for a in s_res["search"]["albums"]}
                    self.assertEqual(set(s_by_artist.keys()), {"Queen", "Miles Davis", ""})
                    self.assertEqual(s_by_artist[""]["artistMode"], "untagged")
                    self.assertEqual(s_by_artist["Queen"]["artistMode"], "dec06")

                    # Container append on untagged album adds ONLY Untagged/GH/01.flac
                    srv.queue = []
                    rc, app = self._run_cli([
                        "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                        "--container-kind", "album", "--album", "Greatest Hits", "--artist-mode", "untagged",
                        "append",
                    ])
                    self.assertEqual(rc, 0)
                    self.assertEqual([u for _sid, u in srv.queue], ["Untagged/GH/01.flac"])

    def test_rereview2_dec06_pagination_over_2000_tracks_without_count_capability(self) -> None:
        """Re-review Issue 2: Legacy mixed-tag library >2,000 tracks with `count` unavailable
        must paginate accurately across the boundary and post-boundary pages via bounded
        O(log N) binary search, and fail conservatively (never computing a bogus offset)
        when the offset exceeds the bounded probe horizon."""
        def _deny_count(cmd: str, _args: List[str], _srv: MockMpdServer):
            if cmd == "count":
                return (False, ['you don\'t have permission for "count"'])
            return None

        with MockMpdServer(kind="tcp", custom_handler=_deny_count) as srv:
            srv.native_albumartist_fallback = False
            srv.commands = [c for c in srv.commands if c != "count"]
            tracks: List[Dict[str, str]] = []
            # 2,150 explicit AlbumArtist tracks (f1)
            for i in range(2150):
                tracks.append({
                    "file": f"Prolific/Explicit/E{i:04d}.flac",
                    "Title": f"Explicit {i:04d}",
                    "Artist": "Prolific",
                    "AlbumArtist": "Prolific",
                    "Album": "Mega Catalog",
                    "Genre": "Electronic",
                    "Track": str(i + 1),
                    "duration": "120.0",
                })
            # 120 Artist-only fallback tracks (f2)
            for j in range(120):
                tracks.append({
                    "file": f"Prolific/Fallback/F{j:04d}.flac",
                    "Title": f"Fallback {j:04d}",
                    "Artist": "Prolific",
                    "AlbumArtist": "",
                    "Album": "Loose Singles",
                    "Genre": "Electronic",
                    "Track": str(j + 1),
                    "duration": "120.0",
                })
            srv.library = tracks

            # 1. Pre-boundary page (start=1800, limit=200) -> E1800..E1999
            rc, p_pre = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "artists", "--artist", "Prolific", "--artist-mode", "dec06",
                "--all-tracks", "--start", "1800", "--limit", "200", "browse",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual(len(p_pre["browse"]["items"]), 200)
            self.assertEqual(p_pre["browse"]["items"][0]["uri"], "Prolific/Explicit/E1800.flac")
            self.assertEqual(p_pre["browse"]["items"][-1]["uri"], "Prolific/Explicit/E1999.flac")
            self.assertTrue(p_pre["browse"]["hasMore"])

            # 2. Boundary page (start=2000, limit=200) -> 150 explicit (E2000..E2149) + 50 fallback (F0000..F0049)
            rc, p_bnd = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "artists", "--artist", "Prolific", "--artist-mode", "dec06",
                "--all-tracks", "--start", "2000", "--limit", "200", "browse",
            ])
            self.assertEqual(rc, 0)
            bnd_uris = [x["uri"] for x in p_bnd["browse"]["items"]]
            self.assertEqual(len(bnd_uris), 200)
            self.assertEqual(bnd_uris[0], "Prolific/Explicit/E2000.flac")
            self.assertEqual(bnd_uris[149], "Prolific/Explicit/E2149.flac")
            self.assertEqual(bnd_uris[150], "Prolific/Fallback/F0000.flac")
            self.assertEqual(bnd_uris[199], "Prolific/Fallback/F0049.flac")
            self.assertTrue(p_bnd["browse"]["hasMore"])

            # 3. Post-boundary page (start=2200, limit=200) -> MUST establish exact count1=2150 via binary search
            #    and return exact F0050..F0119 (70 tracks), NEVER using an incomplete 2000-track prefix cap!
            rc, p_post = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--tab", "artists", "--artist", "Prolific", "--artist-mode", "dec06",
                "--all-tracks", "--start", "2200", "--limit", "200", "browse",
            ])
            self.assertEqual(rc, 0)
            post_uris = [x["uri"] for x in p_post["browse"]["items"]]
            self.assertEqual(len(post_uris), 70)
            self.assertEqual(post_uris[0], "Prolific/Fallback/F0050.flac")
            self.assertEqual(post_uris[-1], "Prolific/Fallback/F0119.flac")
            self.assertFalse(p_post["browse"]["hasMore"])
            self.assertFalse(p_post["browse"]["truncated"])

            # 4. Horizon exceeded (max_count_probe_steps=8 -> horizon 256 < start=2200):
            #    MUST fail conservatively with explicit warning and NEVER compute a bogus f2 offset!
            with mpd.connect_discovered(endpoint_id=srv.endpoint_id) as conn:
                filts = mpd._artist_filters_for_mode("Prolific", "dec06")
                lim_tracks, lim_more, lim_trunc, lim_reason, lim_warn = mpd._windowed_find_tracks_multi(
                    conn, filts, start=2200, limit=200, timeout=5.0,
                    max_bytes=mpd.DEFAULT_MAX_RESPONSE_BYTES,
                    max_count_probe_steps=8,
                )
                self.assertEqual(lim_tracks, [])
                self.assertFalse(lim_more)
                self.assertTrue(lim_trunc)
                self.assertEqual(lim_reason, "count_unavailable")
                self.assertIn("count", lim_warn.lower())


class M6StoredPlaylistTests(unittest.TestCase):
    """Comprehensive M6 mock-MPD tests covering REQ-PL-01..06, Section 8.4, and Section 13.1."""

    def _run_cli(self, argv: List[str]) -> Tuple[int, Dict[str, Any]]:
        proc = subprocess.run(
            [sys.executable, str(CLIENT_SCRIPT), *argv],
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
        data = json.loads(proc.stdout.strip()) if proc.stdout.strip() else {}
        return proc.returncode, data

    def test_list_playlists_bounded_overflow_and_exact_identifiers(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            exact_unicode = 'Café "Late Night" — テスト'
            exact_spaced = "  Spaced Playlist  "
            srv.stored_playlists = {
                exact_unicode: ["a.flac"],
                exact_spaced: ["b.flac"],
                "Chill Mix": ["c.flac"],
            }
            rc, data = self._run_cli(["call", "--endpoint", srv.endpoint_id, "--generation", "1", "playlists"])
            self.assertEqual(rc, 0)
            self.assertTrue(data["ok"])
            names = [x["name"] for x in data["playlists"]["items"]]
            self.assertIn(exact_unicode, names)
            self.assertIn(exact_spaced, names)
            self.assertIn("Chill Mix", names)
            self.assertFalse(data["playlists"]["truncated"])

            # Bounded item_limit disclosure
            for i in range(15):
                srv.stored_playlists[f"PL_{i:02d}"] = ["a.flac"]
            rc2, data2 = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--max-items", "5", "playlists",
            ])
            self.assertEqual(rc2, 0)
            self.assertTrue(data2["playlists"]["truncated"])
            self.assertEqual(data2["playlists"]["overflowReason"], "item_limit")
            self.assertLessEqual(len(data2["playlists"]["items"]), 5)
            self.assertTrue(bool(data2["playlists"]["warning"]))

    def test_playlist_tracks_windowed_legacy_fallback_and_consistency(self) -> None:
        # 1. MPD 0.25 windowed pagination + duplicates preserved
        with MockMpdServer(kind="tcp", version="0.25.0") as srv:
            srv.populate_synthetic_library(50)
            tracks = ["Rock/Guns N' Roses/Use Your Illusion/01 - Right Next Door.flac", "Jazz/Miles Davis/Kind of Blue/01 - So What.flac"]
            srv.stored_playlists["Dups"] = [tracks[0], tracks[1], tracks[0], tracks[1], tracks[0]]
            rc, p0 = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Dups", "--start", "0", "--limit", "2", "playlist_tracks",
            ])
            self.assertEqual(rc, 0)
            det0 = p0["playlistDetail"]
            self.assertTrue(det0["windowed"])
            self.assertTrue(det0["verifiable"])
            self.assertEqual(det0["totalLength"], 5)
            self.assertTrue(det0["hasMore"])
            self.assertEqual([x["pos"] for x in det0["items"]], [0, 1])
            self.assertEqual([x["uri"] for x in det0["items"]], [tracks[0], tracks[1]])

            rc2, p1 = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Dups", "--start", "2", "--limit", "2", "playlist_tracks",
            ])
            self.assertEqual(rc2, 0)
            det1 = p1["playlistDetail"]
            self.assertEqual([x["pos"] for x in det1["items"]], [2, 3])
            self.assertEqual([x["uri"] for x in det1["items"]], [tracks[0], tracks[1]])
            self.assertEqual(det0["fingerprint"], det1["fingerprint"])

        # 2. Legacy MPD 0.22 (no RANGE support -> graceful bounded stream fallback)
        with MockMpdServer(kind="tcp", version="0.22.0") as srv:
            srv.stored_playlists["OldPl"] = [f"dir/t{i}.flac" for i in range(6)]
            rc, data = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "OldPl", "--start", "2", "--limit", "2", "playlist_tracks",
            ])
            self.assertEqual(rc, 0)
            det = data["playlistDetail"]
            self.assertFalse(det["windowed"])
            self.assertTrue(det["verifiable"])
            self.assertEqual(det["totalLength"], 6)
            self.assertEqual([x["uri"] for x in det["items"]], ["dir/t2.flac", "dir/t3.flac"])
            self.assertTrue(det["hasMore"])

        # 3. External edit between listplaylistinfo and listplaylist -> inconsistent_playlist_snapshot
        mutated = {"done": False}
        def _mutate_between(cmd: str, _args: List[str], s: MockMpdServer) -> Optional[Tuple[bool, List[str]]]:
            if cmd == "listplaylist" and not mutated["done"]:
                mutated["done"] = True
                s.stored_playlists["RacePl"][0] = "dir/mutated.flac"
            return None

        with MockMpdServer(kind="tcp", custom_handler=_mutate_between) as srv:
            srv.stored_playlists["RacePl"] = ["dir/a.flac", "dir/b.flac"]
            rc, data = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "RacePl", "--start", "0", "--limit", "10", "playlist_tracks",
            ])
            self.assertNotEqual(rc, 0)
            self.assertEqual(data["code"], "inconsistent_playlist_snapshot")

    def test_empty_playlist_creation_modes_conflicts_and_partial_failure(self) -> None:
        # 1. Empty queue -> staged `save <tmp> create` + verify empty + native `rename <tmp> <dest>`
        with MockMpdServer(kind="tcp", version="0.25.0") as srv:
            srv.queue.clear()
            srv.status_map["playlistlength"] = "0"
            rc, data = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Empty One", "playlist_create",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(data["ok"])
            self.assertEqual(data["method"], "temp_save_rename")
            self.assertEqual(srv.stored_playlists["Empty One"], [])
            self.assertEqual(list(srv.stored_playlists.keys()), ["Empty One"])

            # Duplicate name rejected cleanly without modifying existing playlist
            srv.stored_playlists["Empty One"] = ["keep.flac"]
            rc_dup, data_dup = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Empty One", "playlist_create",
            ])
            self.assertNotEqual(rc_dup, 0)
            self.assertEqual(data_dup["code"], "playlist_exists")
            self.assertEqual(srv.stored_playlists["Empty One"], ["keep.flac"])

        # 2. Non-empty queue + indexed library -> temp seed + delete + verify empty + native rename; queue untouched!
        with MockMpdServer(kind="tcp", version="0.25.0") as srv:
            srv.populate_synthetic_library(10)
            orig_queue = list(srv.queue)
            rc, data = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Brand New", "playlist_create",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(data["ok"])
            self.assertEqual(data["method"], "temp_seed_rename")
            self.assertEqual(srv.stored_playlists["Brand New"], [])
            self.assertEqual(srv.queue, orig_queue)
            # Never appended directly to "Brand New" and no temp playlist remains!
            for cmd_name, cmd_args in srv.received_full_commands:
                if cmd_name == "playlistadd":
                    self.assertNotEqual(cmd_args[0], "Brand New")
                    self.assertTrue(cmd_args[0].startswith(mpd.TEMP_PLAYLIST_PREFIX))
            self.assertFalse(any(k.startswith(mpd.TEMP_PLAYLIST_PREFIX) for k in srv.stored_playlists))

        # 3. Non-empty queue + empty library -> honest empty_playlist_unsupported
        with MockMpdServer(kind="tcp", version="0.25.0") as srv:
            srv.library = []
            rc, data = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "NoSeed", "playlist_create",
            ])
            self.assertNotEqual(rc, 0)
            self.assertEqual(data["code"], "empty_playlist_unsupported")
            self.assertNotIn("NoSeed", srv.stored_playlists)

        # 4. Missing required `rename` capability -> fail conservatively
        with MockMpdServer(kind="tcp", version="0.25.0") as srv:
            srv.commands = [c for c in srv.commands if c != "rename"]
            rc, data = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "NoRename", "playlist_create",
            ])
            self.assertNotEqual(rc, 0)
            self.assertEqual(data["code"], "empty_playlist_unsupported")
            self.assertNotIn("NoRename", srv.stored_playlists)

        # 5. Concurrent queue addition between `status` and `save <tmp>` -> MUST NOT promote non-empty playlist!
        q_raced = {"done": False}
        def _race_queue_before_save(cmd: str, _args: List[str], s: MockMpdServer) -> Optional[Tuple[bool, List[str]]]:
            if cmd == "save" and not q_raced["done"]:
                q_raced["done"] = True
                s.queue.append((99, "concurrent_track.flac"))
                s.status_map["playlistlength"] = str(len(s.queue))
            return None

        with MockMpdServer(kind="tcp", custom_handler=_race_queue_before_save) as srv:
            srv.queue.clear()
            srv.status_map["playlistlength"] = "0"
            rc, data = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "MustStayEmpty", "playlist_create",
            ])
            self.assertNotEqual(rc, 0)
            self.assertEqual(data["code"], "concurrent_queue_change")
            self.assertTrue(data.get("tempCleaned"))
            self.assertNotIn("MustStayEmpty", srv.stored_playlists)
            self.assertFalse(any(k.startswith(mpd.TEMP_PLAYLIST_PREFIX) for k in srv.stored_playlists))

        # 6. Concurrent destination creation (both NON-EMPTY and EMPTY) right before `rename` ->
        #    destination untouched, no seed ever appended to destination, temp cleaned cleanly!
        for conflict_contents in (["other_client_track.flac"], []):
            injected = {"done": False}
            def _inject_before_rename(cmd: str, _args: List[str], s: MockMpdServer, c=conflict_contents) -> Optional[Tuple[bool, List[str]]]:
                if cmd == "rename" and not injected["done"]:
                    injected["done"] = True
                    s.stored_playlists["RaceCreate"] = list(c)
                return None

            with MockMpdServer(kind="tcp", custom_handler=_inject_before_rename) as srv:
                srv.populate_synthetic_library(10)
                rc, data = self._run_cli([
                    "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                    "--playlist-name", "RaceCreate", "playlist_create",
                ])
                self.assertNotEqual(rc, 0)
                self.assertEqual(data["code"], "playlist_exists")
                self.assertEqual(data["outcome"], "failed")
                self.assertTrue(data.get("tempCleaned"))
                self.assertEqual(srv.stored_playlists["RaceCreate"], conflict_contents)
                self.assertFalse(any(k.startswith(mpd.TEMP_PLAYLIST_PREFIX) for k in srv.stored_playlists))
                for cmd_name, cmd_args in srv.received_full_commands:
                    if cmd_name == "playlistadd":
                        self.assertNotEqual(cmd_args[0], "RaceCreate")

        # 7. Cleanup failure on conflict (`rm` denied) MUST NOT be suppressed -> reports outcome='partial'!
        injected_rm = {"done": False}
        def _inject_and_deny_rm(cmd: str, _args: List[str], s: MockMpdServer) -> Optional[Tuple[bool, List[str]]]:
            if cmd == "rename" and not injected_rm["done"]:
                injected_rm["done"] = True
                s.stored_playlists["RaceNoRm"] = ["keep.flac"]
                s.denied_cmds.add("rm")
            return None

        with MockMpdServer(kind="tcp", custom_handler=_inject_and_deny_rm) as srv:
            srv.populate_synthetic_library(10)
            rc, data = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "RaceNoRm", "playlist_create",
            ])
            self.assertNotEqual(rc, 0)
            self.assertEqual(data["outcome"], "partial")
            self.assertEqual(data["code"], "playlist_exists_cleanup_failed")
            self.assertFalse(data.get("tempCleaned"))
            self.assertTrue(data.get("tempPlaylistName", "").startswith(mpd.TEMP_PLAYLIST_PREFIX))
            self.assertFalse(data["retrySafe"])
            self.assertEqual(srv.stored_playlists["RaceNoRm"], ["keep.flac"])

        # 8. Cleanup NEVER deletes unverified content modified externally in temp playlist!
        tamper_state = {"done": False, "tmp": ""}
        def _tamper_tmp_on_conflict(cmd: str, args: List[str], s: MockMpdServer) -> Optional[Tuple[bool, List[str]]]:
            if cmd == "rename" and not tamper_state["done"]:
                tamper_state["done"] = True
                tamper_state["tmp"] = args[0]
                s.stored_playlists["TamperDest"] = ["dest.flac"]
                # Another client writes unexpected content into the temp playlist before cleanup!
                s.stored_playlists[args[0]] = ["unverified_foreign_track.flac"]
            return None

        with MockMpdServer(kind="tcp", custom_handler=_tamper_tmp_on_conflict) as srv:
            srv.populate_synthetic_library(10)
            rc, data = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "TamperDest", "playlist_create",
            ])
            self.assertNotEqual(rc, 0)
            self.assertEqual(data["outcome"], "partial")
            self.assertFalse(data.get("tempCleaned"))
            self.assertNotIn("rm", srv.received_commands)
            self.assertEqual(srv.stored_playlists[tamper_state["tmp"]], ["unverified_foreign_track.flac"])

        # 9. Failed playlistdelete + denied rm -> partial outcome reported accurately; if rm succeeds -> cleaned!
        with MockMpdServer(kind="tcp") as srv:
            srv.populate_synthetic_library(10)
            srv.denied_cmds.add("playlistdelete")
            srv.denied_cmds.add("rm")
            rc, data = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "PartialNew", "playlist_create",
            ])
            self.assertNotEqual(rc, 0)
            self.assertEqual(data["outcome"], "partial")
            self.assertEqual(data["completedCount"], 1)
            self.assertFalse(data.get("tempCleaned"))
            self.assertFalse(data["retrySafe"])
            self.assertNotIn("PartialNew", srv.stored_playlists)

        # 10. Disconnect during `rename` -> outcome="unknown", retrySafe=False
        with MockMpdServer(kind="tcp", disconnect_on_cmd="rename") as srv:
            srv.populate_synthetic_library(10)
            rc, data = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "UnkCreate", "playlist_create",
            ])
            self.assertNotEqual(rc, 0)
            self.assertEqual(data["outcome"], "unknown")
            self.assertFalse(data["retrySafe"])

    def test_finding2_add_to_new_conflict_safety_and_add_to_deleted_existing_rejected(self) -> None:
        """Finding 2: Add to New Playlist uses temp+rename so concurrent empty/non-empty
        destinations stay untouched; Add to Existing Playlist rejects deleted destinations."""
        # 1. Add to New Playlist succeeds cleanly via temp_add_rename with zero leftover temp playlists
        with MockMpdServer(kind="tcp", version="0.25.0") as srv:
            rc, data = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Fresh Mix", "--create-new",
                "playlist_add", "--", "t1.flac", "t2.flac", "t1.flac",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(data["ok"])
            self.assertEqual(data["method"], "temp_add_rename")
            self.assertEqual(data["addedCount"], 3)
            self.assertEqual(srv.stored_playlists["Fresh Mix"], ["t1.flac", "t2.flac", "t1.flac"])
            self.assertFalse(any(k.startswith(mpd.TEMP_PLAYLIST_PREFIX) for k in srv.stored_playlists))

        # 2. Concurrent destination creation (both NON-EMPTY and EMPTY) before `rename` ->
        #    destination NEVER appended to, temp cleaned cleanly!
        for conflict_contents in (["existing_other.flac"], []):
            raced = {"done": False}
            def _race_dest(cmd: str, _args: List[str], s: MockMpdServer, c=conflict_contents) -> Optional[Tuple[bool, List[str]]]:
                if cmd == "rename" and not raced["done"]:
                    raced["done"] = True
                    s.stored_playlists["RacedNew"] = list(c)
                return None

            with MockMpdServer(kind="tcp", custom_handler=_race_dest) as srv:
                rc, data = self._run_cli([
                    "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                    "--playlist-name", "RacedNew", "--create-new",
                    "playlist_add", "--", "a.flac", "b.flac",
                ])
                self.assertNotEqual(rc, 0)
                self.assertEqual(data["code"], "playlist_exists")
                self.assertEqual(data["outcome"], "failed")
                self.assertTrue(data.get("tempCleaned"))
                self.assertEqual(srv.stored_playlists["RacedNew"], conflict_contents)
                self.assertFalse(any(k.startswith(mpd.TEMP_PLAYLIST_PREFIX) for k in srv.stored_playlists))
                for cmd_name, cmd_args in srv.received_full_commands:
                    if cmd_name == "playlistadd":
                        self.assertNotEqual(cmd_args[0], "RacedNew")

        # 3. Failed cleanup on Add-to-New conflict (`rm` denied) -> outcome='partial', cleanup failure reported!
        raced_rm = {"done": False}
        def _race_dest_deny_rm(cmd: str, _args: List[str], s: MockMpdServer) -> Optional[Tuple[bool, List[str]]]:
            if cmd == "rename" and not raced_rm["done"]:
                raced_rm["done"] = True
                s.stored_playlists["RacedNoRm"] = []
                s.denied_cmds.add("rm")
            return None

        with MockMpdServer(kind="tcp", custom_handler=_race_dest_deny_rm) as srv:
            rc, data = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "RacedNoRm", "--create-new",
                "playlist_add", "--", "a.flac",
            ])
            self.assertNotEqual(rc, 0)
            self.assertEqual(data["outcome"], "partial")
            self.assertEqual(data["code"], "playlist_exists_cleanup_failed")
            self.assertFalse(data.get("tempCleaned"))
            self.assertTrue(data.get("tempPlaylistName", "").startswith(mpd.TEMP_PLAYLIST_PREFIX))
            self.assertEqual(srv.stored_playlists["RacedNoRm"], [])

        # 4. Permission failure on `rename` during Add-to-New cleans up temp and reports ACK 4
        with MockMpdServer(kind="tcp") as srv:
            srv.denied_cmds.add("rename")
            rc, data = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "PermDenyNew", "--create-new",
                "playlist_add", "--", "a.flac",
            ])
            self.assertNotEqual(rc, 0)
            self.assertEqual(data["outcome"], "failed")
            self.assertEqual(data["ackCode"], 4)
            self.assertTrue(data.get("tempCleaned"))
            self.assertNotIn("PermDenyNew", srv.stored_playlists)
            self.assertFalse(any(k.startswith(mpd.TEMP_PLAYLIST_PREFIX) for k in srv.stored_playlists))

        # 5. Interrupted `rename` on Add-to-New -> outcome='unknown', retrySafe=False
        with MockMpdServer(kind="tcp", disconnect_on_cmd="rename") as srv:
            rc, data = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "InterruptedNew", "--create-new",
                "playlist_add", "--", "a.flac", "b.flac",
            ])
            self.assertNotEqual(rc, 0)
            self.assertEqual(data["outcome"], "unknown")
            self.assertFalse(data["retrySafe"])

        # 6. Add to Existing Playlist MUST reject an already-deleted destination rather than recreating it!
        with MockMpdServer(kind="tcp", version="0.25.0") as srv:
            srv.stored_playlists = {"Other": ["keep.flac"]}
            rc, data = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "AlreadyDeleted",
                "playlist_add", "--", "a.flac", "b.flac",
            ])
            self.assertNotEqual(rc, 0)
            self.assertEqual(data["code"], "no_such_playlist")
            self.assertEqual(data["ackCode"], 50)
            self.assertNotIn("AlreadyDeleted", srv.stored_playlists)
            self.assertNotIn("playlistadd", srv.received_commands)

    def test_rename_conflict_safety_and_delete(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            srv.stored_playlists["Source"] = ["a.flac", "b.flac"]
            srv.stored_playlists["ExistingTarget"] = ["keep_me.flac"]

            # Rename onto existing target MUST fail cleanly and NEVER invoke `rm`
            rc, data = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Source", "--new-name", "ExistingTarget", "playlist_rename",
            ])
            self.assertNotEqual(rc, 0)
            self.assertEqual(data["code"], "playlist_exists")
            self.assertEqual(srv.stored_playlists["ExistingTarget"], ["keep_me.flac"])
            self.assertEqual(srv.stored_playlists["Source"], ["a.flac", "b.flac"])
            self.assertNotIn("rm", srv.received_commands)

            # Valid rename
            rc2, data2 = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Source", "--new-name", "Renamed Mix", "playlist_rename",
            ])
            self.assertEqual(rc2, 0)
            self.assertTrue(data2["ok"])
            self.assertNotIn("Source", srv.stored_playlists)
            self.assertEqual(srv.stored_playlists["Renamed Mix"], ["a.flac", "b.flac"])

            # Delete playlist
            rc3, data3 = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Renamed Mix", "playlist_delete",
            ])
            self.assertEqual(rc3, 0)
            self.assertNotIn("Renamed Mix", srv.stored_playlists)

    def test_playlist_add_batch_limit_partial_unknown_and_permissions(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            srv.populate_synthetic_library(550)
            srv.stored_playlists["Mix"] = ["a.flac"]

            # 1. Container add (album with quotes)
            rc, data = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Mix",
                "--container-kind", "album", "--album", 'Use Your Illusion "I"', "--album-artist", "Guns N' Roses",
                "playlist_add",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual(data["addedCount"], 2)
            self.assertEqual(len(srv.stored_playlists["Mix"]), 3)

            # 2. Oversized container (>500 tracks) rejected WITHOUT silent truncation
            rc_big, data_big = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Mix",
                "--container-kind", "artist", "--artist", "Massive Artist",
                "playlist_add",
            ])
            self.assertNotEqual(rc_big, 0)
            self.assertEqual(data_big["code"], "batch_limit_exceeded")
            self.assertEqual(len(srv.stored_playlists["Mix"]), 3)

            # 3. Direct URI batch >500 rejected fail-closed before socket
            rc_over, data_over = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Mix", "playlist_add", "--", *[f"t{i}.flac" for i in range(501)],
            ])
            self.assertNotEqual(rc_over, 0)
            self.assertEqual(data_over["code"], "batch_limit_exceeded")

            # 4. Partial command_list_ok_begin failure -> exact completedCount & failedIndex, retrySafe=False
            rc_part, data_part = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Mix", "playlist_add", "--", "ok1.flac", "ok2.flac", "BAD:missing.flac", "ok3.flac",
            ])
            self.assertNotEqual(rc_part, 0)
            self.assertEqual(data_part["outcome"], "partial")
            self.assertEqual(data_part["completedCount"], 2)
            self.assertEqual(data_part["failedIndex"], 2)
            self.assertFalse(data_part["retrySafe"])

            # 5. Permission failure (ACK [4@0])
            srv.denied_cmds.add("playlistadd")
            rc_perm, data_perm = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Mix", "playlist_add", "--", "perm_test.flac",
            ])
            self.assertNotEqual(rc_perm, 0)
            self.assertEqual(data_perm["outcome"], "failed")
            self.assertEqual(data_perm["ackCode"], 4)
            srv.denied_cmds.discard("playlistadd")

        # 6. Disconnect mid-command -> outcome="unknown", retrySafe=False
        with MockMpdServer(kind="tcp", disconnect_on_cmd="playlistadd") as srv:
            srv.stored_playlists["Mix"] = ["a.flac"]
            rc_unk, data_unk = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Mix", "playlist_add", "--", "x.flac", "y.flac",
            ])
            self.assertNotEqual(rc_unk, 0)
            self.assertEqual(data_unk["outcome"], "unknown")
            self.assertFalse(data_unk["retrySafe"])

    def test_mandatory_ordered_uri_fingerprint_stale_and_unverifiable_guards(self) -> None:
        """Section 4: Entry count, source URI, timestamps, and visible-page contents alone
        are insufficient; test same-count swap, duplicate shifts, off-page edits, and oversized refusal."""
        with MockMpdServer(kind="tcp") as srv:
            entries = [f"dir/track_{i:02d}.flac" for i in range(30)]
            # Intentional duplicates inside visible page (page size 10)
            entries[1] = "dir/dup.flac"
            entries[3] = "dir/dup.flac"
            srv.stored_playlists["Guarded"] = list(entries)

            rc, p0 = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Guarded", "--start", "0", "--limit", "10", "playlist_tracks",
            ])
            self.assertEqual(rc, 0)
            fp = p0["playlistDetail"]["fingerprint"]
            self.assertTrue(p0["playlistDetail"]["verifiable"])

            # Case A: Concurrent modification OUTSIDE visible page (index 25 changed; same length, same visible page 0..9!)
            srv.stored_playlists["Guarded"][25] = "dir/external_offpage.flac"
            rc_a, data_a = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Guarded", "--source-pos", "1", "--target-pos", "4",
                "--expected-fingerprint", fp, "playlist_move_entry",
            ])
            self.assertNotEqual(rc_a, 0)
            self.assertEqual(data_a["code"], "stale_playlist")
            self.assertNotIn("playlistmove", srv.received_commands)

            # Refresh fingerprint
            rc, p1 = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Guarded", "--start", "0", "--limit", "10", "playlist_tracks",
            ])
            fp1 = p1["playlistDetail"]["fingerprint"]

            # Case B: Concurrent external reorder preserving entry count AND source URI at index 1
            srv.stored_playlists["Guarded"][2], srv.stored_playlists["Guarded"][4] = (
                srv.stored_playlists["Guarded"][4],
                srv.stored_playlists["Guarded"][2],
            )
            rc_b, data_b = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Guarded", "--source-pos", "1",
                "--expected-fingerprint", fp1, "playlist_remove_entry",
            ])
            self.assertNotEqual(rc_b, 0)
            self.assertEqual(data_b["code"], "stale_playlist")
            self.assertNotIn("playlistdelete", srv.received_commands)

            # Case C: Duplicate URI shifted while preserving multiset & count
            rc, p2 = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Guarded", "--start", "0", "--limit", "10", "playlist_tracks",
            ])
            fp2 = p2["playlistDetail"]["fingerprint"]
            srv.stored_playlists["Guarded"][3], srv.stored_playlists["Guarded"][5] = (
                srv.stored_playlists["Guarded"][5],
                srv.stored_playlists["Guarded"][3],
            )
            rc_c, data_c = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Guarded", "--source-pos", "1", "--target-pos", "0",
                "--expected-fingerprint", fp2, "playlist_move_entry",
            ])
            self.assertNotEqual(rc_c, 0)
            self.assertEqual(data_c["code"], "stale_playlist")
            self.assertNotIn("playlistmove", srv.received_commands)

            # Case D: Valid fingerprint executes move & delete accurately
            rc, p3 = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Guarded", "--start", "0", "--limit", "10", "playlist_tracks",
            ])
            fp3 = p3["playlistDetail"]["fingerprint"]
            moved_uri = srv.stored_playlists["Guarded"][1]
            rc_d, data_d = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Guarded", "--source-pos", "1", "--target-pos", "0",
                "--expected-fingerprint", fp3, "playlist_move_entry",
            ])
            self.assertEqual(rc_d, 0)
            self.assertTrue(data_d["ok"])
            self.assertEqual(srv.stored_playlists["Guarded"][0], moved_uri)

            # Case E: Oversized playlist exceeding bounded verification limit -> unverifiable on inspect & refused on edit
            rc_ov, data_ov = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Guarded", "--start", "0", "--limit", "10", "--max-items", "15",
                "playlist_tracks",
            ])
            self.assertEqual(rc_ov, 0)
            self.assertFalse(data_ov["playlistDetail"]["verifiable"])
            self.assertEqual(data_ov["playlistDetail"]["fingerprint"], "")
            self.assertTrue(bool(data_ov["playlistDetail"]["editDisabledReason"]))

            rc_ref, data_ref = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--playlist-name", "Guarded", "--source-pos", "0",
                "--expected-fingerprint", fp3, "--max-items", "15",
                "playlist_remove_entry",
            ])
            self.assertNotEqual(rc_ref, 0)
            self.assertEqual(data_ref["code"], "playlist_unverifiable")

    def test_play_now_play_next_append_stored_playlist_preserves_duplicates_and_enforces_500_limit(self) -> None:
        with MockMpdServer(kind="tcp") as srv:
            srv.queue = [(10, "A.flac"), (11, "B.flac")]
            srv.status_map.update({"state": "play", "song": "0", "songid": "10", "playlist": "5", "playlistlength": "2"})
            srv.stored_playlists["DupMix"] = ["X1.flac", "X2.flac", "X1.flac"]
            srv.stored_playlists["Mega501"] = [f"M{i:03d}.flac" for i in range(501)]
            srv.stored_playlists["EmptyPl"] = []

            # Play Now preserves exact order AND intentional duplicate X1.flac!
            rc, data = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--container-kind", "playlist", "--playlist-name", "DupMix",
                "--expected-playlist", "5", "--expected-song-id", "10", "--expected-state", "play",
                "play_now",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(data["ok"])
            self.assertEqual([u for _sid, u in srv.queue], ["A.flac", "X1.flac", "X2.flac", "X1.flac", "B.flac"])
            self.assertEqual(srv.current_song["file"], "X1.flac")

            # Append preserves duplicates
            rc_app, data_app = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--container-kind", "playlist", "--playlist-name", "DupMix",
                "append",
            ])
            self.assertEqual(rc_app, 0)
            self.assertEqual([u for _sid, u in srv.queue[-3:]], ["X1.flac", "X2.flac", "X1.flac"])

            # 501-track playlist rejected cleanly without silent truncation
            q_len_before = len(srv.queue)
            rc_501, data_501 = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--container-kind", "playlist", "--playlist-name", "Mega501",
                "append",
            ])
            self.assertNotEqual(rc_501, 0)
            self.assertEqual(data_501["code"], "batch_limit_exceeded")
            self.assertEqual(len(srv.queue), q_len_before)

            # Empty playlist rejected cleanly
            rc_emp, data_emp = self._run_cli([
                "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                "--container-kind", "playlist", "--playlist-name", "EmptyPl",
                "play_now",
            ])
            self.assertNotEqual(rc_emp, 0)
            self.assertEqual(data_emp["code"], "empty_selection")

    def test_stdin_uris_and_stream_fallback_title_sanitization(self) -> None:
        # Fallback titles must never expose credentials, query strings, or fragments
        self.assertEqual(
            mpd.fallback_title_from_uri(
                "https://alice:topsecret@radio.example.com:8443/live/jazz.mp3?u=alice&t=deadbeef#frag"
            ),
            "jazz",
        )
        self.assertEqual(
            mpd.fallback_title_from_uri(
                "https://alice:topsecret@radio.example.com:8443/?token=secret#frag"
            ),
            "radio.example.com",
        )
        self.assertEqual(
            mpd.fallback_title_from_uri("https://alice:topsecret@/?token=secret"),
            "",
        )
        song = mpd.normalize_song({
            "file": "https://alice:topsecret@radio.example.com:8443/stream?token=secret#frag",
            "Id": "7",
            "Pos": "0",
        })
        assert song is not None
        self.assertEqual(song["title"], "stream")
        self.assertNotIn("topsecret", song["title"])
        self.assertNotIn("secret", song["title"])

        # CLI --uris-stdin delivers track/stream URIs privately without CLI argv exposure
        with MockMpdServer(kind="tcp") as srv:
            srv.queue = [(10, "A.flac")]
            srv.status_map.update({"state": "play", "song": "0", "songid": "10", "playlist": "5", "playlistlength": "1"})
            secret_uri = "https://alice:topsecret@stream.example.invalid/live.mp3?token=secret123"

            def _run_with_stdin(args_list, stdin_text):
                p = subprocess.run(
                    [sys.executable, "-B", CLIENT_SCRIPT] + args_list,
                    input=stdin_text,
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
                return p.returncode, json.loads(p.stdout.strip())

            rc_app, data_app = _run_with_stdin(
                ["call", "--endpoint", srv.endpoint_id, "--generation", "1", "--uris-stdin", "append"],
                json.dumps({"uris": [secret_uri]}) + "\n",
            )
            self.assertEqual(rc_app, 0, data_app)
            self.assertTrue(data_app["ok"], data_app)
            self.assertEqual(srv.queue[-1][1], secret_uri)

            rc_pl, data_pl = _run_with_stdin(
                [
                    "call", "--endpoint", srv.endpoint_id, "--generation", "1",
                    "--playlist-name", "StreamMix", "--create-new", "--uris-stdin",
                    "playlist_add",
                ],
                json.dumps({"uris": [secret_uri]}) + "\n",
            )
            self.assertEqual(rc_pl, 0, data_pl)
            self.assertTrue(data_pl["ok"], data_pl)
            self.assertEqual(srv.stored_playlists.get("StreamMix"), [secret_uri])

            # Reject missing stdin or conflicting positional URI
            rc_empty, data_empty = _run_with_stdin(
                ["call", "--endpoint", srv.endpoint_id, "--generation", "1", "--uris-stdin", "append"],
                "",
            )
            self.assertNotEqual(rc_empty, 0)
            self.assertEqual(data_empty["code"], "invalid_argument")

            rc_conf, data_conf = _run_with_stdin(
                ["call", "--endpoint", srv.endpoint_id, "--generation", "1", "--uris-stdin", "append", "--", "A.flac"],
                json.dumps({"uris": [secret_uri]}) + "\n",
            )
            self.assertNotEqual(rc_conf, 0)
            self.assertEqual(data_conf["code"], "invalid_argument")


if __name__ == "__main__":
    unittest.main()
