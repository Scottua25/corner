"""Reusable local Unix-socket and loopback-TCP mock MPD server for M1+ tests."""

from __future__ import annotations

import os
import select
import shlex
import socket
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple


class MockMpdServer:
    """Thread-backed mock MPD server with fault-injection hooks."""

    def __init__(
        self,
        kind: str = "tcp",
        unix_path: Optional[str] = None,
        version: str = "0.25.0",
        password: Optional[str] = None,
        commands: Optional[List[str]] = None,
        tagtypes: Optional[List[str]] = None,
        greeting_override: Optional[bytes] = None,
        fragment_bytes: int = 0,
        command_delay: float = 0.0,
        disconnect_on_cmd: Optional[str] = None,
        hang_on_cmd: Optional[str] = None,
        oversized_on_cmd: Optional[str] = None,
        oversized_bytes: int = 128 * 1024,
        malformed_ack_on_cmd: Optional[str] = None,
        raw_batch_reply: Optional[bytes] = None,
        stall_mid_idle_bytes: Optional[bytes] = None,
        echo_password_on_fail: bool = False,
        stall_greeting: bool = False,
        custom_handler: Optional[Callable[[str, List[str], "MockMpdServer"], Optional[Tuple[bool, List[str]]]]] = None,
    ) -> None:
        self.kind = kind
        self.unix_path = unix_path
        self.version = version
        self.password = password
        self.commands = list(commands) if commands is not None else [
            "addid", "albumart", "binarylimit", "clear", "close", "commands",
            "count", "currentsong", "deleteid", "disableoutput", "enableoutput", "find",
            "getvol", "idle", "list", "listplaylist", "listplaylistinfo",
            "listplaylists", "lsinfo", "moveid", "next", "noidle", "outputs",
            "password", "pause", "play", "playid", "playlistadd", "playlistdelete",
            "playlistinfo", "playlistmove", "previous", "prioid", "random",
            "readpicture", "rename", "repeat", "rm", "save", "search", "seekcur",
            "setvol", "status", "stop", "tagtypes", "update",
        ]
        self.tagtypes = list(tagtypes) if tagtypes is not None else ["Artist", "AlbumArtist", "Album", "Title", "Genre"]
        self.greeting_override = greeting_override
        self.fragment_bytes = fragment_bytes
        self.command_delay = command_delay
        self.disconnect_on_cmd = disconnect_on_cmd
        self.hang_on_cmd = hang_on_cmd
        self.oversized_on_cmd = oversized_on_cmd
        self.oversized_bytes = oversized_bytes
        self.malformed_ack_on_cmd = malformed_ack_on_cmd
        self.raw_batch_reply = raw_batch_reply
        self.stall_mid_idle_bytes = stall_mid_idle_bytes
        self.echo_password_on_fail = echo_password_on_fail
        self.stall_greeting = stall_greeting
        self.custom_handler = custom_handler

        self._sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._idle_waiters: List[Tuple[threading.Event, List[str]]] = []
        self._client_socks: List[socket.socket] = []

        self.port: int = 0
        self.received_commands: List[str] = []
        self.status_map: Dict[str, str] = {
            "volume": "75",
            "repeat": "0",
            "random": "0",
            "single": "0",
            "consume": "0",
            "playlist": "1",
            "playlistlength": "1",
            "state": "play",
            "song": "0",
            "songid": "10",
            "elapsed": "12.5",
            "duration": "240.0",
        }
        self.current_song: Dict[str, str] = {
            "file": "Artist/Album/01 - Track.flac",
            "Id": "10",
            "Pos": "0",
            "Title": "Café René — テスト",
            "Artist": "Mock Artist",
            "AlbumArtist": "Mock Album Artist",
            "Album": "Mock Album",
            "duration": "240.0",
        }
        self.outputs: List[Dict[str, str]] = [
            {"outputid": "0", "outputname": "Null Output", "plugin": "null", "outputenabled": "1"},
        ]
        self.next_song_id = 11
        self.queue: List[Tuple[int, str]] = [(10, self.current_song["file"])]
        self.song_prios: Dict[int, int] = {}
        self.stored_playlists: Dict[str, List[str]] = {}
        self.stored_playlist_mtimes: Dict[str, str] = {}
        self.denied_cmds: set[str] = set()
        self.library: List[Dict[str, str]] = []
        self.native_albumartist_fallback: bool = True
        self.received_full_commands: List[Tuple[str, List[str]]] = []
        self.readpicture_map: Dict[str, Tuple[bytes, str]] = {}
        self.albumart_map: Dict[str, bytes] = {}
        self.binary_delay_sec: float = 0.0
        self.binary_chunk_size_override: Optional[int] = None
        self.binary_fault_hook: Optional[Any] = None
        self.auto_idle_on_mutations: bool = False

    def populate_synthetic_library(self, num_tracks: int = 5200) -> Dict[str, Any]:
        """Populate a deterministic 5,000+ track mock library covering M5 edge cases."""
        tracks: List[Dict[str, str]] = []

        # 1. Curated edge-case fixtures (quotes, AlbumArtist fallback, compilation, nested folders)
        curated = [
            {
                "file": "Rock/Guns N' Roses/Use Your Illusion/01 - Right Next Door.flac",
                "Title": "Right Next Door to Hell",
                "Artist": "Guns N' Roses",
                "AlbumArtist": "Guns N' Roses",
                "Album": 'Use Your Illusion "I"',
                "Genre": "Rock",
                "Track": "1",
                "duration": "182.0",
            },
            {
                "file": "Rock/Guns N' Roses/Use Your Illusion/02 - Dust N' Bones.flac",
                "Title": "Dust N' Bones",
                "Artist": "Guns N' Roses",
                "AlbumArtist": "Guns N' Roses",
                "Album": 'Use Your Illusion "I"',
                "Genre": "Rock",
                "Track": "2",
                "duration": "298.0",
            },
            {
                "file": "Jazz/Miles Davis/Kind of Blue/01 - So What.flac",
                "Title": "So What",
                "Artist": "Miles Davis",
                "AlbumArtist": "",  # Artist-only fallback!
                "Album": "Kind of Blue",
                "Genre": "Jazz",
                "Track": "1",
                "duration": "562.0",
            },
            {
                "file": "Jazz/Miles Davis/Kind of Blue/02 - Freddie Freeloader.flac",
                "Title": "Freddie Freeloader",
                "Artist": "Miles Davis",
                "AlbumArtist": "",
                "Album": "Kind of Blue",
                "Genre": "Jazz",
                "Track": "2",
                "duration": "586.0",
            },
            {
                "file": "Compilations/Late Night Jazz/01 - Blue in Green.flac",
                "Title": "Blue in Green (Comp)",
                "Artist": "Miles Davis",
                "AlbumArtist": "Various Artists",  # Must group under Various Artists, NOT Miles Davis
                "Album": "Late Night Jazz",
                "Genre": "Jazz",
                "Track": "1",
                "duration": "327.0",
            },
            {
                "file": "Compilations/Late Night Jazz/02 - Café René.flac",
                "Title": "Café René",
                "Artist": "Bill Evans",
                "AlbumArtist": "Various Artists",
                "Album": "Late Night Jazz",
                "Genre": "Jazz",
                "Track": "2",
                "duration": "245.0",
            },
        ]
        tracks.extend(curated)

        # 2. Oversized container (>500 tracks) to verify non-truncating 500-URI rejection
        for i in range(1, 521):
            alb_num = ((i - 1) // 260) + 1
            tracks.append({
                "file": f"Archive/Massive Artist/Mega Box {alb_num}/Track {i:03d}.flac",
                "Title": f"Mega Track {i:03d}",
                "Artist": "Massive Artist",
                "AlbumArtist": "Massive Artist",
                "Album": f"Mega Box {alb_num}",
                "Genre": "Ambient",
                "Track": str(i),
                "duration": "200.0",
            })

        # 3. Bulk synthetic catalog to exceed num_tracks (default 5200+)
        genres = ["Rock", "Jazz", "Electronic", "Ambient", "Classical", "Soundtrack"]
        remaining = max(0, num_tracks - len(tracks))
        artist_idx = 0
        created = 0
        while created < remaining:
            artist_idx += 1
            genre = genres[artist_idx % len(genres)]
            artist_name = f"Artist {artist_idx:03d}"
            # Every 10th artist uses Artist-only (no AlbumArtist) to exercise fallback
            use_fallback = (artist_idx % 10 == 0)
            for alb in range(1, 3):
                album_name = f"Album {artist_idx:03d}-{alb}"
                for trk in range(1, 13):
                    if created >= remaining:
                        break
                    tracks.append({
                        "file": f"{genre}/{artist_name}/{album_name}/{trk:02d} - Song {artist_idx:03d}-{alb}-{trk:02d}.flac",
                        "Title": f"Song {artist_idx:03d}-{alb}-{trk:02d}",
                        "Artist": artist_name,
                        "AlbumArtist": "" if use_fallback else artist_name,
                        "Album": album_name,
                        "Genre": genre,
                        "Track": str(trk),
                        "duration": str(150 + (trk * 11)),
                    })
                    created += 1

        with self._lock:
            self.library = tracks
            self.stored_playlists.setdefault("Favorites", [curated[0]["file"]])
        return {
            "totalTracks": len(tracks),
            "artistCount": len({t["AlbumArtist"] or t["Artist"] for t in tracks}),
            "albumCount": len({(t["Album"], t["AlbumArtist"] or t["Artist"]) for t in tracks}),
        }

    def _unescape_filter_literal(self, raw: str) -> str:
        out: List[str] = []
        i = 0
        n = len(raw)
        while i < n:
            ch = raw[i]
            if ch == "\\" and i + 1 < n:
                out.append(raw[i + 1])
                i += 2
            else:
                out.append(ch)
                i += 1
        return "".join(out)

    def _split_top_and(self, expr: str) -> List[str]:
        parts: List[str] = []
        depth = 0
        in_sq = False
        esc = False
        start = 0
        i = 0
        n = len(expr)
        while i < n:
            ch = expr[i]
            if in_sq:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == "'":
                    in_sq = False
                i += 1
                continue
            if ch == "'":
                in_sq = True
                i += 1
                continue
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif depth == 0 and expr[i : i + 5] == " AND ":
                parts.append(expr[start:i].strip())
                start = i + 5
                i += 5
                continue
            i += 1
        tail = expr[start:].strip()
        if tail:
            parts.append(tail)
        return parts

    def _strip_outer_parens(self, expr: str) -> str:
        s = expr.strip()
        while s.startswith("(") and s.endswith(")"):
            depth = 0
            in_sq = False
            esc = False
            wraps_all = True
            for i, ch in enumerate(s):
                if in_sq:
                    if esc:
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == "'":
                        in_sq = False
                    continue
                if ch == "'":
                    in_sq = True
                elif ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0 and i < len(s) - 1:
                        wraps_all = False
                        break
            if not wraps_all:
                break
            s = s[1:-1].strip()
        return s

    def _track_tag_value(self, track: Dict[str, str], tag_lower: str) -> str:
        if tag_lower == "albumartist":
            raw = track.get("AlbumArtist", "")
            if raw:
                return raw
            return track.get("Artist", "") if self.native_albumartist_fallback else ""
        mapping = {
            "artist": "Artist",
            "album": "Album",
            "title": "Title",
            "genre": "Genre",
            "file": "file",
        }
        key = mapping.get(tag_lower)
        return track.get(key, "") if key else ""

    def _eval_filter(self, track: Dict[str, str], expr: str) -> bool:
        s = self._strip_outer_parens(expr)
        if not s:
            return True
        parts = self._split_top_and(s)
        if len(parts) > 1:
            return all(self._eval_filter(track, p) for p in parts)
        if s.startswith("!"):
            return not self._eval_filter(track, s[1:])
        # base '<dir>'
        if s.startswith("base '") and s.endswith("'"):
            base_val = self._unescape_filter_literal(s[6:-1]).strip("/")
            if not base_val:
                return True
            fpath = track.get("file", "")
            return fpath == base_val or fpath.startswith(base_val + "/")
        # any contains '<q>'
        if s.lower().startswith("any contains '") and s.endswith("'"):
            needle = self._unescape_filter_literal(s[14:-1]).lower()
            hay = " ".join([
                track.get("Title", ""),
                track.get("Artist", ""),
                track.get("AlbumArtist", ""),
                track.get("Album", ""),
                track.get("Genre", ""),
                track.get("file", ""),
            ]).lower()
            return needle in hay
        # <Tag> != '<val>'
        if " != '" in s and s.endswith("'"):
            idx = s.index(" != '")
            tag = s[:idx].strip().lower()
            val = self._unescape_filter_literal(s[idx + 5 : -1])
            return self._track_tag_value(track, tag) != val
        # <Tag> == '<val>'
        if " == '" in s and s.endswith("'"):
            idx = s.index(" == '")
            tag = s[:idx].strip().lower()
            val = self._unescape_filter_literal(s[idx + 5 : -1])
            return self._track_tag_value(track, tag) == val
        return False

    def _format_track_lines(self, track: Dict[str, str]) -> List[str]:
        lines = [f"file: {track.get('file', '')}"]
        for key in ("Title", "Artist", "AlbumArtist", "Album", "Genre", "Track", "Disc", "duration"):
            val = track.get(key, "")
            if val != "":
                lines.append(f"{key}: {val}")
        return lines

    def _find_library_track(self, uri: str) -> Optional[Dict[str, str]]:
        for t in self.library:
            if t.get("file") == uri:
                return t
        return None

    @property
    def endpoint_id(self) -> str:
        if self.kind == "unix":
            return f"unix:{self.unix_path}"
        return f"tcp:127.0.0.1:{self.port}"

    def start(self) -> "MockMpdServer":
        if self.kind == "unix":
            assert self.unix_path
            if os.path.exists(self.unix_path):
                os.unlink(self.unix_path)
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.bind(self.unix_path)
        else:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        s.listen(16)
        s.settimeout(0.1)
        self._sock = s
        self._stop.clear()
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            for ev, _subs in self._idle_waiters:
                ev.set()
            for cs in list(self._client_socks):
                try:
                    cs.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    cs.close()
                except OSError:
                    pass
            self._client_socks.clear()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        if self.kind == "unix" and self.unix_path and os.path.exists(self.unix_path):
            try:
                os.unlink(self.unix_path)
            except OSError:
                pass

    def __enter__(self) -> "MockMpdServer":
        return self.start()

    def __exit__(self, _t: Any, _e: Any, _tb: Any) -> None:
        self.stop()

    def wait_for_idle(self, timeout: float = 2.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                if self._idle_waiters:
                    return True
            time.sleep(0.01)
        return False

    def push_idle_event(self, subsystems: List[str]) -> None:
        self.wait_for_idle(timeout=2.0)
        with self._lock:
            waiters = list(self._idle_waiters)
            self._idle_waiters.clear()
        for ev, sub_box in waiters:
            sub_box.extend(subsystems)
            ev.set()

    def _send_bytes(self, conn: socket.socket, data: bytes) -> None:
        if self.fragment_bytes > 0:
            for i in range(0, len(data), self.fragment_bytes):
                conn.sendall(data[i : i + self.fragment_bytes])
                time.sleep(0.001)
        else:
            conn.sendall(data)

    def _accept_loop(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                conn, _addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with self._lock:
                self._client_socks.append(conn)
            t = threading.Thread(target=self._handle_client, args=(conn,), daemon=True)
            t.start()

    def _parse_cmd_line(self, line: str) -> Tuple[str, List[str]]:
        try:
            tokens = shlex.split(line)
        except ValueError:
            tokens = line.split()
        if not tokens:
            return "", []
        return tokens[0], tokens[1:]

    def _exec_single(self, cmd: str, args: List[str], authed: bool) -> Tuple[bool, List[str], Optional[Tuple[int, str]]]:
        if self.command_delay > 0:
            time.sleep(self.command_delay)
        with self._lock:
            self.received_commands.append(cmd)
            self.received_full_commands.append((cmd, list(args)))

        if self.custom_handler is not None:
            res = self.custom_handler(cmd, args, self)
            if res is not None:
                ok, lines = res
                if ok:
                    return True, lines, None
                return False, [], (50, lines[0] if lines else "Custom error")

        if cmd == "password":
            if self.password is None or (args and args[0] == self.password):
                return True, [], None
            if self.echo_password_on_fail and args:
                return False, [], (3, f"incorrect password '{args[0]}'")
            return False, [], (3, "incorrect password")

        if self.password is not None and not authed:
            return False, [], (4, f'you don\'t have permission for "{cmd}"')

        if cmd in self.denied_cmds:
            return False, [], (4, f'you don\'t have permission for "{cmd}"')

        if cmd == "commands":
            return True, [f"command: {c}" for c in self.commands], None
        if cmd == "tagtypes":
            return True, [f"tagtype: {t}" for t in self.tagtypes], None
        if cmd == "status":
            with self._lock:
                return True, [f"{k}: {v}" for k, v in self.status_map.items()], None
        if cmd == "currentsong":
            with self._lock:
                return True, [f"{k}: {v}" for k, v in self.current_song.items()], None
        if cmd == "outputs":
            lines: List[str] = []
            with self._lock:
                for o in self.outputs:
                    for k, v in o.items():
                        lines.append(f"{k}: {v}")
            return True, lines, None
        if cmd == "addid":
            if not args or args[0].startswith("BAD:"):
                return False, [], (50, "No such directory")
            with self._lock:
                sid = self.next_song_id
                self.next_song_id += 1
                uri = args[0]
                if len(args) >= 2:
                    raw_pos = args[1]
                    if raw_pos.startswith("+"):
                        cur_pos = int(self.status_map.get("song", "-1"))
                        ins_pos = max(0, min(len(self.queue), cur_pos + 1 + int(raw_pos[1:])))
                    else:
                        ins_pos = max(0, min(len(self.queue), int(raw_pos)))
                    self.queue.insert(ins_pos, (sid, uri))
                    cur_id = int(self.status_map.get("songid", "-1"))
                    if cur_id >= 0:
                        for idx, (qid, _quri) in enumerate(self.queue):
                            if qid == cur_id:
                                self.status_map["song"] = str(idx)
                                self.current_song["Pos"] = str(idx)
                                break
                else:
                    self.queue.append((sid, uri))
                self.status_map["playlistlength"] = str(len(self.queue))
                self.status_map["playlist"] = str(int(self.status_map["playlist"]) + 1)
            return True, [f"Id: {sid}"], None
        if cmd == "playlistinfo":
            with self._lock:
                start = 0
                end = len(self.queue)
                if args and ":" in args[0]:
                    s_part, e_part = args[0].split(":", 1)
                    start = int(s_part) if s_part else 0
                    end = int(e_part) if e_part else len(self.queue)
                start = max(0, min(len(self.queue), start))
                end = max(start, min(len(self.queue), end))
                lines = []
                for idx in range(start, end):
                    sid, uri = self.queue[idx]
                    lib_track = self._find_library_track(uri)
                    lines.append(f"file: {uri}")
                    lines.append(f"Title: {lib_track['Title']}" if lib_track and lib_track.get("Title") else f"Title: Track {sid}")
                    lines.append(f"Artist: {lib_track['Artist']}" if lib_track and lib_track.get("Artist") else "Artist: Mock Artist")
                    if lib_track and lib_track.get("AlbumArtist"):
                        lines.append(f"AlbumArtist: {lib_track['AlbumArtist']}")
                    lines.append(f"Album: {lib_track['Album']}" if lib_track and lib_track.get("Album") else "Album: Mock Album")
                    lines.append(f"duration: {lib_track['duration']}" if lib_track and lib_track.get("duration") else "duration: 180.0")
                    lines.append(f"Pos: {idx}")
                    lines.append(f"Id: {sid}")
                    prio = self.song_prios.get(sid, 0)
                    if prio > 0:
                        lines.append(f"Prio: {prio}")
            return True, lines, None
        if cmd == "list":
            if not args:
                return False, [], (2, "wrong number of arguments")
            tag = args[0].lower()
            filter_expr = ""
            group_tag = ""
            idx = 1
            if idx < len(args) and args[idx].lower() != "group":
                filter_expr = args[idx]
                idx += 1
            if idx + 1 < len(args) and args[idx].lower() == "group":
                group_tag = args[idx + 1].lower()
            tag_label_map = {
                "albumartist": "AlbumArtist",
                "artist": "Artist",
                "album": "Album",
                "genre": "Genre",
                "title": "Title",
            }
            tag_label = tag_label_map.get(tag, args[0])
            group_label = tag_label_map.get(group_tag, group_tag) if group_tag else ""
            with self._lock:
                matched = [t for t in self.library if (not filter_expr or self._eval_filter(t, filter_expr))]
                lines = []
                if group_tag:
                    grouped: Dict[str, List[str]] = {}
                    for t in matched:
                        gv = self._track_tag_value(t, group_tag)
                        tv = self._track_tag_value(t, tag)
                        bucket = grouped.setdefault(gv, [])
                        if tv not in bucket:
                            bucket.append(tv)
                    for gv in sorted(grouped.keys()):
                        lines.append(f"{group_label}: {gv}")
                        for tv in sorted(grouped[gv]):
                            lines.append(f"{tag_label}: {tv}")
                else:
                    vals = sorted({self._track_tag_value(t, tag) for t in matched})
                    for v in vals:
                        lines.append(f"{tag_label}: {v}")
            return True, lines, None
        if cmd == "count":
            if not args:
                return False, [], (2, "wrong number of arguments")
            filter_expr = args[0]
            with self._lock:
                matched = [t for t in self.library if self._eval_filter(t, filter_expr)]
                total_playtime = int(sum(float(t.get("duration", "0") or 0) for t in matched))
            return True, [f"songs: {len(matched)}", f"playtime: {total_playtime}"], None
        if cmd in ("find", "search"):
            if not args:
                return False, [], (2, "wrong number of arguments")
            filter_expr = args[0]
            start = 0
            end: Optional[int] = None
            if len(args) >= 3 and args[1].lower() == "window" and ":" in args[2]:
                s_part, e_part = args[2].split(":", 1)
                start = int(s_part) if s_part else 0
                end = int(e_part) if e_part else None
            with self._lock:
                matched = [t for t in self.library if self._eval_filter(t, filter_expr)]
                sliced = matched[start:end] if end is not None else matched[start:]
                lines = []
                for t in sliced:
                    lines.extend(self._format_track_lines(t))
            return True, lines, None
        if cmd == "lsinfo":
            target_dir = args[0].strip("/") if args else ""
            with self._lock:
                dirs: set[str] = set()
                files: List[Dict[str, str]] = []
                prefix = (target_dir + "/") if target_dir else ""
                for t in self.library:
                    fpath = t.get("file", "")
                    if prefix and not fpath.startswith(prefix):
                        continue
                    rel = fpath[len(prefix):] if prefix else fpath
                    if "/" in rel:
                        child = rel.split("/", 1)[0]
                        dirs.add((prefix + child) if prefix else child)
                    elif rel:
                        files.append(t)
                lines = []
                for d in sorted(dirs):
                    lines.append(f"directory: {d}")
                for t in sorted(files, key=lambda x: x.get("file", "")):
                    lines.extend(self._format_track_lines(t))
                if not target_dir:
                    for pl_name in sorted(self.stored_playlists.keys()):
                        lines.append(f"playlist: {pl_name}")
            return True, lines, None
        if cmd == "playid":
            if not args:
                return False, [], (2, "wrong number of arguments")
            target_id = int(args[0])
            with self._lock:
                for idx, (sid, uri) in enumerate(self.queue):
                    if sid == target_id:
                        lib_track = self._find_library_track(uri)
                        self.status_map["state"] = "play"
                        self.status_map["song"] = str(idx)
                        self.status_map["songid"] = str(sid)
                        self.current_song = {
                            "file": uri,
                            "Id": str(sid),
                            "Pos": str(idx),
                            "Title": lib_track["Title"] if lib_track and lib_track.get("Title") else f"Track {sid}",
                            "Artist": lib_track["Artist"] if lib_track and lib_track.get("Artist") else "Mock Artist",
                            "Album": lib_track["Album"] if lib_track and lib_track.get("Album") else "Mock Album",
                            "duration": lib_track["duration"] if lib_track and lib_track.get("duration") else "180.0",
                        }
                        if self.auto_idle_on_mutations:
                            waiters = list(self._idle_waiters)
                            self._idle_waiters.clear()
                            for ev, sub_box in waiters:
                                sub_box.append("player")
                                ev.set()
                        return True, [], None
            return False, [], (50, "No such song")
        if cmd == "deleteid":
            if not args:
                return False, [], (2, "wrong number of arguments")
            target_id = int(args[0])
            with self._lock:
                for idx, (sid, _uri) in enumerate(self.queue):
                    if sid == target_id:
                        self.queue.pop(idx)
                        self.song_prios.pop(sid, None)
                        self.status_map["playlistlength"] = str(len(self.queue))
                        self.status_map["playlist"] = str(int(self.status_map["playlist"]) + 1)
                        if not self.queue:
                            self.status_map["state"] = "stop"
                            self.status_map.pop("song", None)
                            self.status_map.pop("songid", None)
                            self.current_song = {}
                        if self.auto_idle_on_mutations:
                            waiters = list(self._idle_waiters)
                            self._idle_waiters.clear()
                            for ev, sub_box in waiters:
                                sub_box.append("player")
                                ev.set()
                        return True, [], None
            return False, [], (50, "No such song")
        if cmd == "moveid":
            if len(args) < 2:
                return False, [], (2, "wrong number of arguments")
            target_id = int(args[0])
            to_pos = int(args[1])
            with self._lock:
                found = -1
                for idx, (sid, _uri) in enumerate(self.queue):
                    if sid == target_id:
                        found = idx
                        break
                if found < 0:
                    return False, [], (50, "No such song")
                if to_pos < 0 or to_pos >= len(self.queue):
                    return False, [], (2, "Bad song index")
                item = self.queue.pop(found)
                self.queue.insert(to_pos, item)
                self.status_map["playlist"] = str(int(self.status_map["playlist"]) + 1)
                cur_id = int(self.status_map.get("songid", "-1"))
                for idx, (qid, _quri) in enumerate(self.queue):
                    if qid == cur_id:
                        self.status_map["song"] = str(idx)
                        self.current_song["Pos"] = str(idx)
                        break
            return True, [], None
        if cmd == "prioid":
            if len(args) < 2:
                return False, [], (2, "wrong number of arguments")
            prio = int(args[0])
            with self._lock:
                valid_ids = {sid for sid, _u in self.queue}
                for raw_sid in args[1:]:
                    sid = int(raw_sid)
                    if sid not in valid_ids:
                        return False, [], (50, "No such song")
                    self.song_prios[sid] = prio
                self.status_map["playlist"] = str(int(self.status_map["playlist"]) + 1)
            return True, [], None
        if cmd == "random":
            if not args:
                return False, [], (2, "wrong number of arguments")
            with self._lock:
                self.status_map["random"] = "1" if args[0] == "1" else "0"
            return True, [], None
        if cmd == "repeat":
            if not args:
                return False, [], (2, "wrong number of arguments")
            with self._lock:
                self.status_map["repeat"] = "1" if args[0] == "1" else "0"
            return True, [], None
        if cmd == "single":
            if not args:
                return False, [], (2, "wrong number of arguments")
            with self._lock:
                self.status_map["single"] = args[0]
            return True, [], None
        if cmd == "consume":
            if not args:
                return False, [], (2, "wrong number of arguments")
            with self._lock:
                self.status_map["consume"] = args[0]
            return True, [], None
        if cmd == "listplaylists":
            with self._lock:
                pl_lines: List[str] = []
                for name in sorted(self.stored_playlists.keys()):
                    pl_lines.append(f"playlist: {name}")
                    mtime = self.stored_playlist_mtimes.get(name, "2026-12-13T12:00:00Z")
                    if mtime:
                        pl_lines.append(f"Last-Modified: {mtime}")
                return True, pl_lines, None
        if cmd == "listplaylist":
            if not args:
                return False, [], (2, "wrong number of arguments")
            name = args[0]
            ver_parts = tuple(int(x) for x in self.version.split(".")[:3])
            start = 0
            end: Optional[int] = None
            if len(args) > 1:
                if ver_parts < (0, 24, 0):
                    return False, [], (2, "wrong number of arguments for \"listplaylist\"")
                if ":" in args[1]:
                    s_part, e_part = args[1].split(":", 1)
                    start = int(s_part) if s_part else 0
                    end = int(e_part) if e_part else None
                else:
                    start = int(args[1])
                    end = start + 1
            with self._lock:
                if name not in self.stored_playlists:
                    return False, [], (50, "No such playlist")
                entries = self.stored_playlists[name]
                sliced = entries[start:end] if end is not None else entries[start:]
                return True, [f"file: {u}" for u in sliced], None
        if cmd == "listplaylistinfo":
            if not args:
                return False, [], (2, "wrong number of arguments")
            name = args[0]
            ver_parts = tuple(int(x) for x in self.version.split(".")[:3])
            start = 0
            end = None
            if len(args) > 1:
                if ver_parts < (0, 24, 0):
                    return False, [], (2, "wrong number of arguments for \"listplaylistinfo\"")
                if ":" in args[1]:
                    s_part, e_part = args[1].split(":", 1)
                    start = int(s_part) if s_part else 0
                    end = int(e_part) if e_part else None
                else:
                    start = int(args[1])
                    end = start + 1
            with self._lock:
                if name not in self.stored_playlists:
                    return False, [], (50, "No such playlist")
                entries = self.stored_playlists[name]
                sliced = entries[start:end] if end is not None else entries[start:]
                info_lines: List[str] = []
                for idx, uri in enumerate(sliced):
                    lib_track = self._find_library_track(uri)
                    if lib_track:
                        info_lines.extend(self._format_track_lines(lib_track))
                    else:
                        info_lines.append(f"file: {uri}")
                        info_lines.append(f"Title: Track {start + idx + 1}")
                        info_lines.append("Artist: Mock Artist")
                        info_lines.append("duration: 180.0")
                return True, info_lines, None
        if cmd == "playlistadd":
            if len(args) < 2:
                return False, [], (2, "wrong number of arguments")
            name, uri = args[0], args[1]
            if not uri or uri.startswith("BAD:"):
                return False, [], (50, "No such directory")
            with self._lock:
                self.stored_playlists.setdefault(name, []).append(uri)
                self.stored_playlist_mtimes[name] = "2026-12-13T12:00:01Z"
            return True, [], None
        if cmd == "playlistdelete":
            if len(args) < 2:
                return False, [], (2, "wrong number of arguments")
            name = args[0]
            pos = int(args[1])
            with self._lock:
                if name not in self.stored_playlists:
                    return False, [], (50, "No such playlist")
                entries = self.stored_playlists[name]
                if pos < 0 or pos >= len(entries):
                    return False, [], (2, "Bad song index")
                entries.pop(pos)
                self.stored_playlist_mtimes[name] = "2026-12-13T12:00:02Z"
            return True, [], None
        if cmd == "playlistmove":
            if len(args) < 3:
                return False, [], (2, "wrong number of arguments")
            name = args[0]
            from_pos = int(args[1])
            to_pos = int(args[2])
            with self._lock:
                if name not in self.stored_playlists:
                    return False, [], (50, "No such playlist")
                entries = self.stored_playlists[name]
                if from_pos < 0 or from_pos >= len(entries) or to_pos < 0 or to_pos >= len(entries):
                    return False, [], (2, "Bad range")
                item = entries.pop(from_pos)
                entries.insert(to_pos, item)
                self.stored_playlist_mtimes[name] = "2026-12-13T12:00:03Z"
            return True, [], None
        if cmd == "rename":
            if len(args) < 2:
                return False, [], (2, "wrong number of arguments")
            old_name, new_name = args[0], args[1]
            with self._lock:
                if old_name not in self.stored_playlists:
                    return False, [], (50, "No such playlist")
                if new_name in self.stored_playlists:
                    return False, [], (56, "Playlist exists already")
                self.stored_playlists[new_name] = self.stored_playlists.pop(old_name)
                if old_name in self.stored_playlist_mtimes:
                    self.stored_playlist_mtimes[new_name] = self.stored_playlist_mtimes.pop(old_name)
            return True, [], None
        if cmd == "save":
            if not args:
                return False, [], (2, "wrong number of arguments")
            name = args[0]
            mode = args[1] if len(args) > 1 else "create"
            ver_parts = tuple(int(x) for x in self.version.split(".")[:3])
            if len(args) > 1 and ver_parts < (0, 24, 0):
                return False, [], (2, "wrong number of arguments")
            with self._lock:
                exists = name in self.stored_playlists
                if exists and mode != "replace":
                    return False, [], (56, "Playlist already exists")
                self.stored_playlists[name] = [uri for _sid, uri in self.queue]
            return True, [], None
        if cmd == "rm":
            if not args:
                return False, [], (2, "wrong number of arguments")
            with self._lock:
                if args[0] not in self.stored_playlists:
                    return False, [], (50, "No such playlist")
                del self.stored_playlists[args[0]]
                self.stored_playlist_mtimes.pop(args[0], None)
            return True, [], None
        if cmd == "clear":
            with self._lock:
                self.queue.clear()
                self.song_prios.clear()
                self.status_map["playlistlength"] = "0"
                self.status_map["playlist"] = str(int(self.status_map["playlist"]) + 1)
                self.status_map["state"] = "stop"
                self.status_map.pop("song", None)
                self.status_map.pop("songid", None)
                self.current_song = {}
            return True, [], None
        if cmd == "setvol":
            if not args:
                return False, [], (2, "wrong number of arguments")
            with self._lock:
                self.status_map["volume"] = args[0]
            return True, [], None
        if cmd == "update":
            if self.auto_idle_on_mutations:
                with self._lock:
                    waiters = list(self._idle_waiters)
                    self._idle_waiters.clear()
                for ev, sub_box in waiters:
                    sub_box.append("database")
                    ev.set()
            return True, ["updating_db: 1"], None
        if cmd in ("play", "pause", "stop", "next", "previous"):
            return True, [], None
        return False, [], (5, f'unknown command "{cmd}"')

    def _handle_client(self, conn: socket.socket) -> None:
        authed = self.password is None
        conn_binary_limit = 8192
        try:
            if self.stall_greeting:
                self._stop.wait(timeout=10.0)
                return
            greeting = self.greeting_override if self.greeting_override is not None else f"OK MPD {self.version}\n".encode("utf-8")
            self._send_bytes(conn, greeting)

            buf = bytearray()
            in_list = False
            list_ok_mode = False
            batch: List[Tuple[str, List[str]]] = []

            conn.settimeout(0.2)
            while not self._stop.is_set():
                while b"\n" not in buf:
                    try:
                        chunk = conn.recv(4096)
                    except socket.timeout:
                        if self._stop.is_set():
                            return
                        continue
                    except OSError:
                        return
                    if not chunk:
                        return
                    buf.extend(chunk)

                nl = buf.index(b"\n")
                raw = bytes(buf[:nl]).rstrip(b"\r").decode("utf-8", errors="replace")
                del buf[: nl + 1]
                cmd, args = self._parse_cmd_line(raw)
                if not cmd:
                    continue
                if cmd == "close":
                    return

                if cmd == "command_list_ok_begin":
                    in_list = True
                    list_ok_mode = True
                    batch = []
                    continue
                if cmd == "command_list_begin":
                    in_list = True
                    list_ok_mode = False
                    batch = []
                    continue
                if cmd == "command_list_end" and in_list:
                    in_list = False
                    if self.raw_batch_reply is not None:
                        self._send_bytes(conn, self.raw_batch_reply)
                        continue
                    out_lines: List[str] = []
                    failed = False
                    for idx, (bcmd, bargs) in enumerate(batch):
                        if self.disconnect_on_cmd == bcmd:
                            return
                        if self.hang_on_cmd == bcmd:
                            self._stop.wait(timeout=10.0)
                            return
                        ok, lines, err = self._exec_single(bcmd, bargs, authed)
                        if bcmd == "password" and ok:
                            authed = True
                        if not ok:
                            assert err is not None
                            out_lines.append(f"ACK [{err[0]}@{idx}] {{{bcmd}}} {err[1]}")
                            failed = True
                            break
                        out_lines.extend(lines)
                        if list_ok_mode:
                            out_lines.append("list_OK")
                    if not failed:
                        out_lines.append("OK")
                    self._send_bytes(conn, ("\n".join(out_lines) + "\n").encode("utf-8"))
                    continue

                if in_list:
                    batch.append((cmd, args))
                    continue

                if self.disconnect_on_cmd == cmd:
                    return
                if self.hang_on_cmd == cmd:
                    self._stop.wait(timeout=10.0)
                    return
                if self.oversized_on_cmd == cmd:
                    blob = ("Title: " + ("A" * 1000) + "\n") * max(1, (self.oversized_bytes // 1008) + 2) + "OK\n"
                    self._send_bytes(conn, blob.encode("utf-8"))
                    continue
                if self.malformed_ack_on_cmd == cmd:
                    self._send_bytes(conn, b"ACK broken_format\n")
                    continue

                if cmd == "idle":
                    ev = threading.Event()
                    sub_box: List[str] = []
                    with self._lock:
                        self._idle_waiters.append((ev, sub_box))
                    while not self._stop.is_set() and not ev.is_set():
                        try:
                            ready_r, _, _ = select.select([conn], [], [], 0.05)
                        except OSError:
                            return
                        if ready_r:
                            try:
                                peek = conn.recv(1, socket.MSG_PEEK)
                            except OSError:
                                return
                            if not peek:
                                return
                        ev.wait(timeout=0.01)
                    if self._stop.is_set():
                        return
                    if self.stall_mid_idle_bytes is not None:
                        self._send_bytes(conn, self.stall_mid_idle_bytes)
                        self._stop.wait(timeout=10.0)
                        return
                    lines = [f"changed: {s}" for s in sub_box] + ["OK"]
                    self._send_bytes(conn, ("\n".join(lines) + "\n").encode("utf-8"))
                    continue

                if cmd == "binarylimit":
                    with self._lock:
                        self.received_commands.append(cmd)
                        self.received_full_commands.append((cmd, list(args)))
                        denied = cmd in self.denied_cmds
                    if not authed:
                        self._send_bytes(conn, b"ACK [4@0] {binarylimit} you don't have permission for \"binarylimit\"\n")
                        continue
                    if denied:
                        self._send_bytes(conn, b"ACK [4@0] {binarylimit} you don't have permission for \"binarylimit\"\n")
                        continue
                    if len(args) != 1 or not args[0].isdigit() or int(args[0]) < 1:
                        self._send_bytes(conn, b"ACK [2@0] {binarylimit} invalid binarylimit\n")
                        continue
                    conn_binary_limit = int(args[0])
                    self._send_bytes(conn, b"OK\n")
                    continue

                if cmd in ("readpicture", "albumart"):
                    with self._lock:
                        self.received_commands.append(cmd)
                        self.received_full_commands.append((cmd, list(args)))
                        denied = cmd in self.denied_cmds
                    if not authed:
                        self._send_bytes(conn, f'ACK [4@0] {{{cmd}}} you don\'t have permission for "{cmd}"\n'.encode("utf-8"))
                        continue
                    if denied:
                        self._send_bytes(conn, f'ACK [4@0] {{{cmd}}} you don\'t have permission for "{cmd}"\n'.encode("utf-8"))
                        continue
                    if len(args) != 2 or not args[1].isdigit():
                        self._send_bytes(conn, f"ACK [2@0] {{{cmd}}} wrong arguments\n".encode("utf-8"))
                        continue
                    uri = args[0]
                    offset = int(args[1])
                    if self.binary_delay_sec > 0:
                        if self._stop.wait(timeout=self.binary_delay_sec):
                            return
                    if self.binary_fault_hook is not None:
                        injected = self.binary_fault_hook(cmd, uri, offset, conn_binary_limit)
                        if injected == b"__DISCONNECT__":
                            return
                        if isinstance(injected, tuple) and len(injected) == 2:
                            raw_part, close_after = injected
                            if raw_part:
                                self._send_bytes(conn, raw_part)
                            if close_after:
                                return
                            continue
                        if injected is not None:
                            self._send_bytes(conn, injected)
                            continue
                    with self._lock:
                        if cmd == "readpicture":
                            entry = self.readpicture_map.get(uri)
                        else:
                            raw_art = self.albumart_map.get(uri)
                            entry = (raw_art, "") if raw_art is not None else None
                    if entry is None:
                        if cmd == "readpicture":
                            self._send_bytes(conn, b"OK\n")
                        else:
                            self._send_bytes(conn, b"ACK [50@0] {albumart} No file exists\n")
                        continue
                    raw_blob, mime_type = entry
                    total_len = len(raw_blob)
                    if offset > total_len:
                        self._send_bytes(conn, f"ACK [2@0] {{{cmd}}} Offset too large\n".encode("utf-8"))
                        continue
                    chunk_cap = self.binary_chunk_size_override if self.binary_chunk_size_override is not None else conn_binary_limit
                    chunk = raw_blob[offset : offset + chunk_cap]
                    hdr = f"size: {total_len}\n"
                    if cmd == "readpicture" and mime_type:
                        hdr += f"type: {mime_type}\n"
                    hdr += f"binary: {len(chunk)}\n"
                    self._send_bytes(conn, hdr.encode("utf-8") + chunk + b"\nOK\n")
                    continue

                ok, lines, err = self._exec_single(cmd, args, authed)
                if cmd == "password" and ok:
                    authed = True
                if ok:
                    lines.append("OK")
                else:
                    assert err is not None
                    lines = [f"ACK [{err[0]}@0] {{{cmd}}} {err[1]}"]
                self._send_bytes(conn, ("\n".join(lines) + "\n").encode("utf-8"))
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass
            with self._lock:
                if conn in self._client_socks:
                    self._client_socks.remove(conn)
