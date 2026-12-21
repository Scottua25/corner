const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const modelPath = path.join(__dirname, '..', 'music', 'Model.js');
const modelSource = fs.readFileSync(modelPath, 'utf8').replace(/^\.pragma library\s*/, '');
const modelModule = { exports: {} };
vm.runInThisContext('(function(module, exports) {\n' + modelSource + '\n})', { filename: modelPath })(modelModule, modelModule.exports);
const M = modelModule.exports;

// --- Basic normalizers and formatting ---
assert.strictEqual(M.fallbackTitleFromUri('AlbumA/01-alpha.flac'), '01-alpha');
assert.strictEqual(M.fallbackTitleFromUri('single.mp3'), 'single');
assert.strictEqual(M.fallbackTitleFromUri(''), '');
// Strip credentials, query strings, and fragments from stream/track URIs
assert.strictEqual(
  M.fallbackTitleFromUri('https://alice:topsecret@radio.example.com:8443/live/chill.mp3?u=alice&t=deadbeef&s=salt#frag'),
  'chill'
);
assert.strictEqual(
  M.fallbackTitleFromUri('https://alice:topsecret@radio.example.com:8443/?token=secret#frag'),
  'radio.example.com'
);
assert.strictEqual(
  M.fallbackTitleFromUri('https://alice:topsecret@radio.example.com?token=secret'),
  'radio.example.com'
);
assert.strictEqual(
  M.fallbackTitleFromUri('https://alice:topsecret@/?token=secret'),
  ''
);
assert.strictEqual(
  M.fallbackTitleFromUri('http://user:pass@[::1]:8000/stream?api_key=xyz#part'),
  'stream'
);
assert.strictEqual(
  M.fallbackTitleFromUri('http://user:pass@[::1]:8000/?api_key=xyz'),
  '[::1]'
);
assert.strictEqual(
  M.fallbackTitleFromUri('https://example.com/subsonic/rest/stream?id=42&u=alice&t=secret&s=salt'),
  'stream'
);
assert.strictEqual(
  M.fallbackTitleFromUri('file:///home/music/Track%201.flac?ignored=1#h'),
  'Track%201'
);
assert.strictEqual(M.fallbackTitleFromUri('Artist/my@song.mp3'), 'my@song');
var bareCredFallback = M.fallbackTitleFromUri('alice:topsecret@stream.example?token=secret#frag');
assert.strictEqual(bareCredFallback.indexOf('topsecret'), -1);
assert.strictEqual(bareCredFallback.indexOf('secret'), -1);
assert.strictEqual(bareCredFallback.indexOf('?'), -1);
assert.strictEqual(bareCredFallback.indexOf('#'), -1);
var credOnlyLibTrack = M.normalizeLibraryItem({ kind: 'track', uri: 'https://alice:topsecret@/?token=secret' });
assert.ok(credOnlyLibTrack);
assert.strictEqual(credOnlyLibTrack.displayName, 'Unknown track');
assert.strictEqual(credOnlyLibTrack.name, 'Unknown track');

assert.strictEqual(M.backoffDelayMs(0), 1000);
assert.strictEqual(M.backoffDelayMs(1), 2000);
assert.strictEqual(M.backoffDelayMs(2), 4000);
assert.strictEqual(M.backoffDelayMs(3), 8000);
assert.strictEqual(M.backoffDelayMs(4), 15000);
assert.strictEqual(M.backoffDelayMs(99), 15000);

const stPlaying = M.normalizeStatus({
  state: 'play',
  volume: 80,
  volumeSupported: true,
  playlistLength: 3,
  songId: 1,
  songPos: 0,
  elapsed: 12.5,
  duration: 180.0
}, { connected: true, available: true, endpointId: 'tcp:127.0.0.1:6600', endpointLabel: '127.0.0.1:6600' });
assert.strictEqual(stPlaying.connected, true);
assert.strictEqual(stPlaying.state, 'play');
assert.strictEqual(stPlaying.volume, 80);
assert.strictEqual(stPlaying.volumeSupported, true);
assert.strictEqual(M.mpdPlaybackState(stPlaying.state), 1);

const stPaused = M.normalizeStatus({ state: 'pause', playlistLength: 2, songId: 2, elapsed: 4.0, duration: 100.0 }, { connected: true });
assert.strictEqual(M.mpdPlaybackState(stPaused.state), 2);
assert.deepStrictEqual(M.mpdPlayCommand(stPaused), ['pause', '0']);

const stStoppedWithQueue = M.normalizeStatus({ state: 'stop', playlistLength: 5 }, { connected: true });
assert.strictEqual(M.mpdPlaybackState(stStoppedWithQueue.state), 0);
assert.deepStrictEqual(M.mpdPlayCommand(stStoppedWithQueue), ['play']);
assert.strictEqual(M.mpdDisplayTitle(stStoppedWithQueue, M.emptySong()), 'Music Player Daemon');
assert.strictEqual(M.mpdDisplayArtist(stStoppedWithQueue, M.emptySong()), 'Stopped · 5 in queue');

const stEmpty = M.normalizeStatus({ state: 'stop', playlistLength: 0 }, { connected: true });
assert.strictEqual(M.mpdPlayCommand(stEmpty), null);
assert.strictEqual(M.mpdDisplayTitle(stEmpty, M.emptySong()), 'Music Player Daemon');
assert.strictEqual(M.mpdDisplayArtist(stEmpty, M.emptySong()), 'Queue is empty · Open library');

const songA = M.normalizeSong({ id: 1, pos: 0, uri: 'AlbumA/01-alpha.wav', title: '', artist: '', album: '' });
assert.strictEqual(songA.title, '01-alpha');
assert.strictEqual(M.mpdDisplayTitle(stPlaying, songA), '01-alpha');
assert.strictEqual(M.mpdDisplayArtist(stPlaying, songA), 'Unknown artist');

const songTagged = M.normalizeSong({ id: 7, pos: 1, uri: 'Pink Floyd/Shine.flac', title: 'Shine On', artist: 'Pink Floyd', album: 'Wish You Were Here', duration: 180 });
assert.strictEqual(M.mpdDisplayTitle(stPlaying, songTagged), 'Shine On');
assert.strictEqual(M.mpdDisplayArtist(stPlaying, songTagged), 'Pink Floyd');

assert.strictEqual(M.formatSeekSeconds(42.1234, 180), '42.123');
assert.strictEqual(M.formatSeekSeconds(999, 180), '180.000');
assert.strictEqual(M.formatSeekSeconds(-1, 180), null);
assert.strictEqual(M.formatSeekSeconds(NaN, 180), null);

// --- Watch & RPC parsers reject malformed / oversized payloads ---
assert.strictEqual(M.parseWatchEvent('not json'), null);
assert.strictEqual(M.parseWatchEvent('{"type":"bogus"}'), null);
assert.strictEqual(M.parseWatchEvent('x'.repeat(M.WATCH_MAX_LINE_BYTES + 1)), null);
const snapEv = M.parseWatchEvent(JSON.stringify({
  type: 'snapshot',
  endpoint: { id: 'unix:/run/mpd/socket', kind: 'unix', label: 'Local socket' },
  connectionGeneration: 3,
  protocolVersion: '0.25.0',
  capabilities: { seekcur: true, setvol: true },
  status: { state: 'play', playlistLength: 1 },
  currentSong: { id: 1, uri: 'a.flac' }
}));
assert.strictEqual(snapEv.type, 'snapshot');
assert.strictEqual(snapEv.connectionGeneration, 3);
assert.strictEqual(snapEv.endpoint.id, 'unix:/run/mpd/socket');
assert.strictEqual(snapEv.hasCurrentSong, true);
assert.strictEqual(snapEv.hasStatus, true);

// Explicit null currentSong vs omitted currentSong
const evExplicitNullSong = M.parseWatchEvent(JSON.stringify({
  type: 'changed',
  endpoint: { id: 'unix:/run/mpd/socket', kind: 'unix', label: 'Local socket' },
  connectionGeneration: 3,
  subsystems: ['playlist', 'player'],
  status: { state: 'stop', playlistLength: 0 },
  currentSong: null
}));
assert.strictEqual(evExplicitNullSong.hasCurrentSong, true);
assert.strictEqual(evExplicitNullSong.currentSong, null);

const evOmittedSong = M.parseWatchEvent(JSON.stringify({
  type: 'changed',
  endpoint: { id: 'unix:/run/mpd/socket', kind: 'unix', label: 'Local socket' },
  connectionGeneration: 3,
  subsystems: ['output'],
  outputs: []
}));
assert.strictEqual(evOmittedSong.hasCurrentSong, false);
assert.strictEqual(evOmittedSong.currentSong, null);
assert.strictEqual(evOmittedSong.hasStatus, false);

const rpcNullSong = M.parseRpcResult(JSON.stringify({ ok: true, outcome: 'ok', status: { state: 'stop' }, currentSong: null }));
assert.strictEqual(rpcNullSong.hasCurrentSong, true);
assert.strictEqual(rpcNullSong.currentSong, null);

const rpcOmittedSong = M.parseRpcResult(JSON.stringify({ ok: true, outcome: 'ok', lines: [] }));
assert.strictEqual(rpcOmittedSong.hasCurrentSong, false);
assert.strictEqual(rpcOmittedSong.currentSong, null);

// --- External frontend classification, validation, and argument-safe argv (DEC-04) ---
assert.deepStrictEqual(M.classifyExternalFrontend(''), { valid: true, kind: 'none', value: '', isTui: false });
assert.deepStrictEqual(M.classifyExternalFrontend('rmpc'), { valid: true, kind: 'executable', value: 'rmpc', isTui: true });
assert.deepStrictEqual(M.classifyExternalFrontend('cantata.desktop'), { valid: true, kind: 'desktop', value: 'cantata.desktop', isTui: false });
assert.deepStrictEqual(M.classifyExternalFrontend('/usr/bin/ncmpcpp'), { valid: true, kind: 'path', value: '/usr/bin/ncmpcpp', isTui: true });
assert.deepStrictEqual(M.classifyExternalFrontend('/usr/bin/my-player'), { valid: true, kind: 'path', value: '/usr/bin/my-player', isTui: false });
for (const bad of ['rmpc;id', 'rmpc | cat', '$(whoami)', 'rmpc --flag', '../bin/rmpc', '/usr//bin/rmpc', '/usr/bin/', 'a\nb', 'a'.repeat(129)]) {
  assert.strictEqual(M.classifyExternalFrontend(bad).valid, false, `Expected invalid: ${bad}`);
}

assert.deepStrictEqual(
  M.buildExternalFrontendLaunchArgv({ available: true, value: 'rmpc', resolvedPath: '/usr/bin/rmpc', terminalLauncher: '/usr/bin/xdg-terminal-exec' }),
  ['/usr/bin/xdg-terminal-exec', '-e', '/usr/bin/rmpc']
);
assert.deepStrictEqual(
  M.buildExternalFrontendLaunchArgv({ available: true, value: '/usr/bin/cantata', resolvedPath: '/usr/bin/cantata', terminalLauncher: '' }),
  ['/usr/bin/cantata']
);
assert.deepStrictEqual(
  M.buildExternalFrontendLaunchArgv({ available: true, value: 'cantata.desktop', resolvedPath: '/usr/share/applications/cantata.desktop', desktopLauncher: '/usr/bin/gtk-launch' }),
  ['/usr/bin/gtk-launch', 'cantata.desktop']
);
assert.deepStrictEqual(
  M.buildExternalFrontendLaunchArgv({ available: true, value: 'cantata.desktop', resolvedPath: '/usr/share/applications/cantata.desktop', desktopLauncher: '/usr/bin/gio' }),
  ['/usr/bin/gio', 'launch', '/usr/share/applications/cantata.desktop']
);
assert.strictEqual(M.buildExternalFrontendLaunchArgv({ available: false, value: 'rmpc', resolvedPath: '' }), null);
assert.strictEqual(M.buildExternalFrontendLaunchArgv({ available: true, value: 'rmpc', resolvedPath: '/usr/bin/rmpc', terminalLauncher: '' }), null);

assert.deepStrictEqual(
  M.buildFrontendPresetOptions([{ value: 'rmpc', label: 'rmpc (Terminal)' }], '/opt/custom-mpd'),
  { values: ['', 'rmpc', '/opt/custom-mpd'], labels: ['None', 'rmpc (Terminal)', 'Custom (/opt/custom-mpd)'] }
);
assert.strictEqual(M.libraryUpdateStatusText({ updatingDb: 0 }, false), 'Idle');
assert.strictEqual(M.libraryUpdateStatusText({ updatingDb: 0 }, true), 'Starting library update…');
assert.strictEqual(M.libraryUpdateStatusText({ updatingDb: 7 }, false), 'Updating library… (Job #7)');

assert.strictEqual(M.parseRpcResult('invalid'), null);
const rpcUnknown = M.parseRpcResult(JSON.stringify({ ok: false, outcome: 'unknown', code: 'timeout', connectionGeneration: 3 }));
assert.strictEqual(rpcUnknown.ok, false);
assert.strictEqual(rpcUnknown.outcome, 'unknown');
assert.strictEqual(rpcUnknown.connectionGeneration, 3);

// --- Endpoint identity parsing & comparison ---
assert.deepStrictEqual(M.parseMpdMprisIdentityEndpoint('MPD on /tmp/mpd.sock'), { kind: 'unix', path: '/tmp/mpd.sock' });
assert.deepStrictEqual(M.parseMpdMprisIdentityEndpoint('MPD on 127.0.0.1:6600'), { kind: 'tcp', host: '127.0.0.1', port: 6600 });
assert.deepStrictEqual(M.parseMpdMprisIdentityEndpoint('MPD on localhost:6600'), { kind: 'tcp', host: 'localhost', port: 6600 });
assert.deepStrictEqual(M.parseMpdMprisIdentityEndpoint('MPD on [::1]:6600'), { kind: 'tcp', host: '::1', port: 6600 });
assert.strictEqual(M.parseMpdMprisIdentityEndpoint('Music Player Daemon'), null);

assert.strictEqual(M.compareEndpointIdentity('MPD on /tmp/mpd.sock', 'unix:/tmp/mpd.sock'), 'exact');
assert.strictEqual(M.compareEndpointIdentity('MPD on /tmp/other.sock', 'unix:/tmp/mpd.sock'), 'mismatch');
assert.strictEqual(M.compareEndpointIdentity('MPD on 127.0.0.1:6600', 'tcp:127.0.0.1:6600'), 'exact');
assert.strictEqual(M.compareEndpointIdentity('MPD on [::1]:6600', 'tcp:[::1]:6600'), 'exact');
assert.strictEqual(M.compareEndpointIdentity('MPD on localhost:6600', 'tcp:127.0.0.1:6600'), 'ambiguous_loopback');
assert.strictEqual(M.compareEndpointIdentity('MPD on localhost:6600', 'tcp:[::1]:6600'), 'ambiguous_loopback');
assert.strictEqual(M.compareEndpointIdentity('MPD on 127.0.0.1:6601', 'tcp:127.0.0.1:6600'), 'mismatch');
assert.strictEqual(M.compareEndpointIdentity('MPD on 127.0.0.1:6600', 'tcp:[::1]:6600'), 'mismatch');
assert.strictEqual(M.compareEndpointIdentity('MPD on localhost:6600', 'unix:/run/mpd/socket'), 'mismatch');
assert.strictEqual(M.compareEndpointIdentity('Music Player Daemon', 'tcp:127.0.0.1:6600'), 'unknown');

// --- Evidence-based mpd-mpris correlation (REQ-MPD-07, Sec 7.3 & 13.1) ---
const spotify = {
  dbusName: 'org.mpris.MediaPlayer2.spotify',
  identity: 'Spotify',
  isPlaying: true,
  playbackState: 1,
  trackTitle: 'Shine On',
  trackArtist: 'Pink Floyd',
  trackAlbum: 'Wish You Were Here',
  lengthSupported: true,
  length: 180,
  positionSupported: true,
  position: 12.5
};
assert.strictEqual(M.isMpdMprisCandidate(spotify), false);

function makeBridge(overrides) {
  return Object.assign({
    dbusName: 'org.mpris.MediaPlayer2.mpd.instance43',
    identity: 'MPD on 127.0.0.1:6600',
    desktopEntry: 'mpd-mpris',
    isPlaying: true,
    playbackState: 1,
    trackTitle: 'Shine On',
    trackArtist: 'Pink Floyd',
    trackAlbum: 'Wish You Were Here',
    lengthSupported: true,
    length: 180.0,
    positionSupported: true,
    position: 12.8,
    metadata: { 'mpris:trackid': '/org/mpd/Tracks/7' }
  }, overrides || {});
}

// 1. Matched: exact TCP endpoint + state + track + timing
const bridgeExact = makeBridge();
const resMatched = M.evaluateMpdMprisCorrelation([spotify, bridgeExact], stPlaying, songTagged, 'tcp:127.0.0.1:6600', 1, true, null);
assert.strictEqual(resMatched.state, 'matched');
assert.strictEqual(resMatched.suppressedKey, bridgeExact.dbusName);
assert.ok(resMatched.latch);

// 2. Matched: untagged host mpd-mpris (file path as title, 'unknown artist', Unix socket)
const bridgeUntaggedUnix = makeBridge({
  identity: 'MPD on /tmp/mpd.sock',
  trackTitle: 'AlbumA/01-alpha.wav',
  trackArtist: 'unknown artist',
  trackAlbum: '',
  metadata: { 'mpris:trackid': '/org/mpd/Tracks/1' }
});
const resUntagged = M.evaluateMpdMprisCorrelation([bridgeUntaggedUnix], stPlaying, songA, 'unix:/tmp/mpd.sock', 2, true, null);
assert.strictEqual(resUntagged.state, 'matched');
assert.strictEqual(resUntagged.suppressedKey, bridgeUntaggedUnix.dbusName);

// 3. Latched bridge stays suppressed when both transition to Stopped (no flicker)
const bridgeStopped = makeBridge({ isPlaying: false, playbackState: 0, metadata: { 'mpris:trackid': '/org/mpris/MediaPlayer2/TrackList/NoTrack' } });
const resLatchedStop = M.evaluateMpdMprisCorrelation([bridgeStopped], stStoppedWithQueue, M.emptySong(), 'tcp:127.0.0.1:6600', 1, true, resMatched.latch);
assert.strictEqual(resLatchedStop.state, 'matched');
assert.strictEqual(resLatchedStop.suppressedKey, bridgeExact.dbusName);

// 4. Cold-start Stopped state (no prior latch) -> AMBIGUOUS, preserve both!
const resColdStop = M.evaluateMpdMprisCorrelation([bridgeStopped], stStoppedWithQueue, M.emptySong(), 'tcp:127.0.0.1:6600', 1, true, null);
assert.strictEqual(resColdStop.state, 'ambiguous');
assert.strictEqual(resColdStop.suppressedKey, '');
assert.strictEqual(resColdStop.latch, null);
assert.deepStrictEqual(resColdStop.ambiguousKeys, [bridgeStopped.dbusName]);

// 5. Independent MPD instances playing IDENTICAL tracks, songId, metadata, and timing!
//    5a. Different TCP port in Identity -> UNMATCHED, preserve both!
const bridgeOtherPort = makeBridge({ identity: 'MPD on 127.0.0.1:6601' });
const resOtherPort = M.evaluateMpdMprisCorrelation([bridgeOtherPort], stPlaying, songTagged, 'tcp:127.0.0.1:6600', 1, true, null);
assert.strictEqual(resOtherPort.state, 'unmatched');
assert.strictEqual(resOtherPort.suppressedKey, '');

//    5b. Different Unix socket in Identity -> UNMATCHED, preserve both!
const bridgeOtherUnix = makeBridge({ identity: 'MPD on /tmp/instance2/mpd.sock' });
const resOtherUnix = M.evaluateMpdMprisCorrelation([bridgeOtherUnix], stPlaying, songTagged, 'unix:/tmp/instance1/mpd.sock', 1, true, null);
assert.strictEqual(resOtherUnix.state, 'unmatched');
assert.strictEqual(resOtherUnix.suppressedKey, '');

//    5c. Generic bridge without endpoint in Identity (mpDris2) playing identical track/timing -> AMBIGUOUS, preserve both!
const bridgeGeneric = makeBridge({ dbusName: 'org.mpris.MediaPlayer2.mpdris2', identity: 'Music Player Daemon' });
const resGeneric = M.evaluateMpdMprisCorrelation([bridgeGeneric], stPlaying, songTagged, 'tcp:127.0.0.1:6600', 1, true, null);
assert.strictEqual(resGeneric.state, 'ambiguous');
assert.strictEqual(resGeneric.suppressedKey, '');

//    5d. Unresolved loopback alias (`localhost:6600`) vs literal 127.0.0.1:6600 or [::1]:6600 -> AMBIGUOUS, preserve both!
const bridgeLocalhost = makeBridge({ identity: 'MPD on localhost:6600' });
const resLocalhostV4 = M.evaluateMpdMprisCorrelation([bridgeLocalhost], stPlaying, songTagged, 'tcp:127.0.0.1:6600', 1, true, null);
assert.strictEqual(resLocalhostV4.state, 'ambiguous');
assert.strictEqual(resLocalhostV4.suppressedKey, '');
const resLocalhostV6 = M.evaluateMpdMprisCorrelation([bridgeLocalhost], stPlaying, songTagged, 'tcp:[::1]:6600', 1, true, null);
assert.strictEqual(resLocalhostV6.state, 'ambiguous');
assert.strictEqual(resLocalhostV6.suppressedKey, '');

//    5e. Sustained playback uses interpolated elapsed (effectiveElapsedSec), not stale status.elapsed!
const bridgeSustained = makeBridge({ position: 42.3 });
const resSustained = M.evaluateMpdMprisCorrelation([bridgeSustained], stPlaying, songTagged, 'tcp:127.0.0.1:6600', 1, true, resMatched.latch, 42.0);
assert.strictEqual(resSustained.state, 'matched');
assert.strictEqual(resSustained.suppressedKey, bridgeSustained.dbusName);
const resSustainedDiverged = M.evaluateMpdMprisCorrelation([bridgeExact], stPlaying, songTagged, 'tcp:127.0.0.1:6600', 1, true, resMatched.latch, 42.0);
assert.strictEqual(resSustainedDiverged.state, 'unmatched');
assert.strictEqual(resSustainedDiverged.suppressedKey, '');
assert.strictEqual(resSustainedDiverged.latch, null);

// 6. Multiple MPD bridges -> AMBIGUOUS, clear latch and preserve all!
const bridgeSecond = makeBridge({ dbusName: 'org.mpris.MediaPlayer2.mpd.instance44' });
const resMulti = M.evaluateMpdMprisCorrelation([bridgeExact, bridgeSecond], stPlaying, songTagged, 'tcp:127.0.0.1:6600', 1, true, resMatched.latch);
assert.strictEqual(resMulti.state, 'ambiguous');
assert.strictEqual(resMulti.suppressedKey, '');
assert.strictEqual(resMulti.latch, null);
assert.strictEqual(resMulti.ambiguousKeys.length, 2);

// 7. Bridge restart (bus name changes from instance43 -> instance44 while stopped) -> latch cleared!
const bridgeRestartedStopped = makeBridge({ dbusName: 'org.mpris.MediaPlayer2.mpd.instance44', isPlaying: false, playbackState: 0 });
const resRestart = M.evaluateMpdMprisCorrelation([bridgeRestartedStopped], stStoppedWithQueue, M.emptySong(), 'tcp:127.0.0.1:6600', 1, true, resMatched.latch);
assert.strictEqual(resRestart.state, 'ambiguous');
assert.strictEqual(resRestart.suppressedKey, '');
assert.strictEqual(resRestart.latch, null);

// 8. Playback divergence on latched bridge (> 2.0s position drift) -> latch cleared!
const bridgeDivergedPos = makeBridge({ position: 20.0 });
const resDivPos = M.evaluateMpdMprisCorrelation([bridgeDivergedPos], stPlaying, songTagged, 'tcp:127.0.0.1:6600', 1, true, resMatched.latch);
assert.strictEqual(resDivPos.state, 'unmatched');
assert.strictEqual(resDivPos.suppressedKey, '');
assert.strictEqual(resDivPos.latch, null);

// 9. Playback state divergence on latched bridge (MPRIS still playing while MPD stopped) -> latch cleared!
const resDivState = M.evaluateMpdMprisCorrelation([bridgeExact], stStoppedWithQueue, M.emptySong(), 'tcp:127.0.0.1:6600', 1, true, resMatched.latch);
assert.strictEqual(resDivState.suppressedKey, '');
assert.strictEqual(resDivState.latch, null);

// 10. Connection generation change -> latch cleared on stopped!
const resGenChanged = M.evaluateMpdMprisCorrelation([bridgeStopped], stStoppedWithQueue, M.emptySong(), 'tcp:127.0.0.1:6600', 2, true, resMatched.latch);
assert.strictEqual(resGenChanged.state, 'ambiguous');
assert.strictEqual(resGenChanged.suppressedKey, '');
assert.strictEqual(resGenChanged.latch, null);

// 11. Disconnected & Disabled states -> suppress nothing, clear latch!
// 11a. Kernel-verified bridge correlation (`same_process`, `exact_endpoint`, `mismatch`, `ambiguous`)
const bridgeNoInstance = makeBridge({
  dbusName: 'org.mpris.MediaPlayer2.mpd',
  identity: 'MPD',
  position: 210.0 // drifted relative to MPD elapsed=12.5
});
// Without kernel verification, Identity "MPD" stays AMBIGUOUS
const resNoInstUnverified = M.evaluateMpdMprisCorrelation([spotify, bridgeNoInstance], stPlaying, songTagged, 'tcp:127.0.0.1:6600', 1, true, null, 12.5, {});
assert.strictEqual(resNoInstUnverified.state, 'ambiguous');
assert.strictEqual(resNoInstUnverified.suppressedKey, '');

// With kernel `same_process` verification: suppresses `mpd-mpris -no-instance` even when D-Bus position drifts,
// while preserving unrelated players (Spotify) and still enforcing track/duration/state corroboration.
const sameProcMap = { 'org.mpris.MediaPlayer2.mpd': 'same_process' };
const resSameProcPlay = M.evaluateMpdMprisCorrelation([spotify, bridgeNoInstance], stPlaying, songTagged, 'tcp:127.0.0.1:6600', 1, true, null, 12.5, sameProcMap);
assert.strictEqual(resSameProcPlay.state, 'matched');
assert.strictEqual(resSameProcPlay.suppressedKey, 'org.mpris.MediaPlayer2.mpd');
assert.ok(resSameProcPlay.latch);

// Cold-start Stopped state with `same_process` + matching Stopped state -> matched!
const bridgeNoInstStopped = makeBridge({
  dbusName: 'org.mpris.MediaPlayer2.mpd',
  identity: 'MPD',
  isPlaying: false,
  playbackState: 0,
  metadata: { 'mpris:trackid': '/org/mpris/MediaPlayer2/TrackList/NoTrack' }
});
const resSameProcStop = M.evaluateMpdMprisCorrelation([bridgeNoInstStopped], stStoppedWithQueue, M.emptySong(), 'tcp:127.0.0.1:6600', 1, true, null, 0, sameProcMap);
assert.strictEqual(resSameProcStop.state, 'matched');
assert.strictEqual(resSameProcStop.suppressedKey, 'org.mpris.MediaPlayer2.mpd');

// `same_process` still rejects contradicted track or mismatched duration or mismatched playback state!
const bridgeWrongTrack = makeBridge({ dbusName: 'org.mpris.MediaPlayer2.mpd', identity: 'MPD', trackTitle: 'Different Song', metadata: { 'mpris:trackid': '/org/mpd/Tracks/99' } });
const resSameProcWrongTrack = M.evaluateMpdMprisCorrelation([bridgeWrongTrack], stPlaying, songTagged, 'tcp:127.0.0.1:6600', 1, true, resSameProcPlay.latch, 12.5, sameProcMap);
assert.strictEqual(resSameProcWrongTrack.state, 'unmatched');
assert.strictEqual(resSameProcWrongTrack.suppressedKey, '');

const bridgeWrongDur = makeBridge({ dbusName: 'org.mpris.MediaPlayer2.mpd', identity: 'MPD', length: 99.0 });
const resSameProcWrongDur = M.evaluateMpdMprisCorrelation([bridgeWrongDur], stPlaying, songTagged, 'tcp:127.0.0.1:6600', 1, true, null, 12.5, sameProcMap);
assert.strictEqual(resSameProcWrongDur.state, 'unmatched');
assert.strictEqual(resSameProcWrongDur.suppressedKey, '');

// Multiple MPD bridges remain AMBIGUOUS even if one is in verifiedBridgeMatches
const resSameProcMulti = M.evaluateMpdMprisCorrelation([bridgeNoInstance, bridgeSecond], stPlaying, songTagged, 'tcp:127.0.0.1:6600', 1, true, resSameProcPlay.latch, 12.5, sameProcMap);
assert.strictEqual(resSameProcMulti.state, 'ambiguous');
assert.strictEqual(resSameProcMulti.suppressedKey, '');

// `exact_endpoint` upgrades unknown/ambiguous_loopback identity to exact, still requiring active play/pause + timing corroboration
const exactEpMap = { 'org.mpris.MediaPlayer2.mpd': 'exact_endpoint' };
const bridgeNoInstExactTiming = makeBridge({ dbusName: 'org.mpris.MediaPlayer2.mpd', identity: 'MPD', position: 12.8 });
const resExactEpPlay = M.evaluateMpdMprisCorrelation([bridgeNoInstExactTiming], stPlaying, songTagged, 'tcp:127.0.0.1:6600', 1, true, null, 12.5, exactEpMap);
assert.strictEqual(resExactEpPlay.state, 'matched');
assert.strictEqual(resExactEpPlay.suppressedKey, 'org.mpris.MediaPlayer2.mpd');
// Cold-start Stopped with `exact_endpoint` (no PID proof) stays AMBIGUOUS
const resExactEpStop = M.evaluateMpdMprisCorrelation([bridgeNoInstStopped], stStoppedWithQueue, M.emptySong(), 'tcp:127.0.0.1:6600', 1, true, null, 0, exactEpMap);
assert.strictEqual(resExactEpStop.state, 'ambiguous');
assert.strictEqual(resExactEpStop.suppressedKey, '');
// Drifted position with `exact_endpoint` (no PID proof) fails timing corroboration
const resExactEpDrift = M.evaluateMpdMprisCorrelation([bridgeNoInstance], stPlaying, songTagged, 'tcp:127.0.0.1:6600', 1, true, null, 12.5, exactEpMap);
assert.strictEqual(resExactEpDrift.state, 'unmatched');
assert.strictEqual(resExactEpDrift.suppressedKey, '');

// `mismatch` preserves BOTH entries even with identical metadata/timing and breaks an existing latch!
const mismatchMap = { 'org.mpris.MediaPlayer2.mpd.instance43': 'mismatch' };
const resMismatch = M.evaluateMpdMprisCorrelation([bridgeExact], stPlaying, songTagged, 'tcp:127.0.0.1:6600', 1, true, resMatched.latch, 12.5, mismatchMap);
assert.strictEqual(resMismatch.state, 'unmatched');
assert.strictEqual(resMismatch.suppressedKey, '');
assert.strictEqual(resMismatch.latch, null);

// Structured verifiedBridgeMatches bound to bridge instanceToken + owner:
// Same-name bridge replacement (`b1` -> `b2`) while Corner's generation stays 1 MUST invalidate
// both the cached correlation record and the prior latch!
const structuredTok1 = {
  'org.mpris.MediaPlayer2.mpd': {
    match: 'same_process',
    instanceToken: 'b1',
    bridgeOwner: ':1.11',
    endpointId: 'tcp:127.0.0.1:6600',
    generation: 1
  }
};
const resTok1 = M.evaluateMpdMprisCorrelation([bridgeNoInstance], stPlaying, songTagged, 'tcp:127.0.0.1:6600', 1, true, null, 12.5, structuredTok1, { 'org.mpris.MediaPlayer2.mpd': 'b1' });
assert.strictEqual(resTok1.state, 'matched');
assert.strictEqual(resTok1.suppressedKey, 'org.mpris.MediaPlayer2.mpd');
assert.strictEqual(resTok1.latch.instanceToken, 'b1');
assert.strictEqual(resTok1.latch.bridgeOwner, ':1.11');

// Now bridge is replaced under the EXACT SAME dbusName with new token `b2` (generation still 1):
// Stale `b1` verified record and `b1` latch are BOTH ignored -> fails closed to `ambiguous`!
const resTok2Stale = M.evaluateMpdMprisCorrelation([bridgeNoInstance], stPlaying, songTagged, 'tcp:127.0.0.1:6600', 1, true, resTok1.latch, 12.5, structuredTok1, { 'org.mpris.MediaPlayer2.mpd': 'b2' });
assert.strictEqual(resTok2Stale.state, 'ambiguous');
assert.strictEqual(resTok2Stale.suppressedKey, '');
assert.strictEqual(resTok2Stale.latch, null);

// Stale generation in structured verified record is also rejected!
const resWrongGenRec = M.evaluateMpdMprisCorrelation([bridgeNoInstance], stPlaying, songTagged, 'tcp:127.0.0.1:6600', 2, true, null, 12.5, structuredTok1, { 'org.mpris.MediaPlayer2.mpd': 'b1' });
assert.strictEqual(resWrongGenRec.state, 'ambiguous');
assert.strictEqual(resWrongGenRec.suppressedKey, '');

// Qt QML QList/UntypedObjectModel array-like wrapper (`Array.isArray === false`) MUST work
// for correlation and playback handoff (matches real Quickshell Mpris.players.values).
const qtLikePlayers = { length: 2, 0: spotify, 1: bridgeExact };
assert.strictEqual(Array.isArray(qtLikePlayers), false);
const resQtLike = M.evaluateMpdMprisCorrelation(qtLikePlayers, stPlaying, songTagged, 'tcp:127.0.0.1:6600', 1, true, null, 12.5);
assert.strictEqual(resQtLike.state, 'matched');
assert.strictEqual(resQtLike.suppressedKey, bridgeExact.dbusName);
let pausedSpotify = false;
const spotifyPausable = Object.assign({}, spotify, { canControl: true, canPause: true, pause: () => { pausedSpotify = true; } });
const qtLikeHandoff = { length: 2, 0: spotifyPausable, 1: bridgeExact };
const hQt = M.beginMpdPlaybackHandoff(qtLikeHandoff);
assert.strictEqual(pausedSpotify, true);
assert.deepStrictEqual(hQt.waiting, ['org.mpris.MediaPlayer2.spotify']);
assert.strictEqual(M.mpdPlaybackHandoffStatus(qtLikeHandoff, hQt, false), 'waiting');

const stDisconnected = M.normalizeStatus({}, { connected: false });
const resDisc = M.evaluateMpdMprisCorrelation([bridgeExact], stDisconnected, M.emptySong(), '', 2, true, resMatched.latch);
assert.strictEqual(resDisc.state, 'disconnected');
assert.strictEqual(resDisc.suppressedKey, '');
assert.strictEqual(resDisc.latch, null);

const resDis = M.evaluateMpdMprisCorrelation([bridgeExact], stPlaying, songTagged, 'tcp:127.0.0.1:6600', 1, false, resMatched.latch);
assert.strictEqual(resDis.state, 'disabled');
assert.strictEqual(resDis.suppressedKey, '');
assert.strictEqual(resDis.latch, null);

// ---------------------------------------------------------------------------
// M4: Queue, Playlist Name Validation, Shuffle Priorities, Session & Handoff
// ---------------------------------------------------------------------------

// Playlist name validation (Section 8.4)
assert.strictEqual(M.validatePlaylistName('Favorites').valid, true);
assert.strictEqual(M.validatePlaylistName('  Road Trip 2026  ').name, 'Road Trip 2026');
assert.strictEqual(M.validatePlaylistName('Café — テスト').valid, true);
assert.strictEqual(M.validatePlaylistName('').valid, false);
assert.strictEqual(M.validatePlaylistName('   ').valid, false);
assert.strictEqual(M.validatePlaylistName('.').valid, false);
assert.strictEqual(M.validatePlaylistName('..').valid, false);
assert.strictEqual(M.validatePlaylistName('a/b').valid, false);
assert.strictEqual(M.validatePlaylistName('a\\b').valid, false);
assert.strictEqual(M.validatePlaylistName('bad\nname').valid, false);
assert.strictEqual(M.validatePlaylistName('bad\x00name').valid, false);
assert.strictEqual(M.validatePlaylistName('x'.repeat(129)).valid, false);
assert.strictEqual(M.validatePlaylistName('x'.repeat(128)).valid, true);

// 500-URI batch limit without silent truncation
assert.strictEqual(M.validateUriBatch([]).valid, false);
assert.strictEqual(M.validateUriBatch(['a.flac']).valid, true);
var exactly500 = [];
for (var bi = 0; bi < 500; bi++) exactly500.push('t/' + bi + '.flac');
assert.strictEqual(M.validateUriBatch(exactly500).valid, true);
var over500 = exactly500.concat(['t/500.flac']);
var overRes = M.validateUriBatch(over500);
assert.strictEqual(overRes.valid, false);
assert.strictEqual(overRes.code, 'batch_limit_exceeded');
assert.strictEqual(overRes.uris.length, 0);
assert.strictEqual(M.validateUriBatch(['bad\nuri.flac']).valid, false);

// Shuffle prioid strategy preserving existing priorities & 255 ceiling (DEC-03)
assert.deepStrictEqual(M.computeShufflePriorities(0, 1), { priorities: [1], ceilingReached: false });
assert.deepStrictEqual(M.computeShufflePriorities(10, 1), { priorities: [11], ceilingReached: false });
assert.deepStrictEqual(M.computeShufflePriorities(255, 1), { priorities: [255], ceilingReached: true });
assert.deepStrictEqual(M.computeShufflePriorities(10, 3), { priorities: [13, 12, 11], ceilingReached: false });
assert.deepStrictEqual(M.computeShufflePriorities(252, 3), { priorities: [255, 254, 253], ceilingReached: false });
assert.deepStrictEqual(M.computeShufflePriorities(253, 3), { priorities: [255, 255, 255], ceilingReached: true });

// Play Now / Play Next / Append command planning across Section 8.1 scenarios
var playingSt = M.normalizeStatus({ state: 'play', songPos: 0, songId: 10, playlistLength: 4, playlistVersion: 5 });
var pausedSt = M.normalizeStatus({ state: 'pause', songPos: 0, songId: 10, playlistLength: 4, playlistVersion: 5 });
var stoppedSt = M.normalizeStatus({ state: 'stop', songPos: -1, songId: -1, playlistLength: 4, playlistVersion: 5 });
var emptySt = M.normalizeStatus({ state: 'stop', songPos: -1, songId: -1, playlistLength: 0, playlistVersion: 5 });
var shuffleSt = M.normalizeStatus({ state: 'play', songPos: 0, songId: 10, playlistLength: 4, random: true, repeat: true, single: '1', consume: '1' });

assert.deepStrictEqual(M.planPlayNow(playingSt, ['X.flac'], { relativeAddId: true }).commands, [['addid', 'X.flac', '+0']]);
assert.deepStrictEqual(M.planPlayNow(playingSt, ['X.flac'], { relativeAddId: false }).commands, [['addid', 'X.flac', '1']]);
assert.deepStrictEqual(M.planPlayNow(pausedSt, ['X.flac'], { relativeAddId: true }).commands, [['addid', 'X.flac', '+0']]);
assert.deepStrictEqual(M.planPlayNow(stoppedSt, ['X.flac'], { relativeAddId: true }).commands, [['addid', 'X.flac', '0']]);
assert.deepStrictEqual(M.planPlayNow(emptySt, ['X.flac'], { relativeAddId: true }).commands, [['addid', 'X.flac']]);
assert.deepStrictEqual(
  M.planPlayNow(playingSt, ['X1.flac', 'X2.flac', 'X3.flac'], { relativeAddId: true }).commands,
  [['addid', 'X1.flac', '1'], ['addid', 'X2.flac', '2'], ['addid', 'X3.flac', '3']]
);
assert.strictEqual(M.planPlayNow(shuffleSt, ['X.flac'], { relativeAddId: true }).preservesModes, true);
assert.strictEqual(M.planPlayNow(playingSt, over500, { relativeAddId: true }).ok, false);

var pnShuffle = M.planPlayNext(shuffleSt, ['X1.flac', 'X2.flac'], [{ id: 10, prio: 0 }, { id: 11, prio: 7 }], { relativeAddId: true, prioid: true });
assert.strictEqual(pnShuffle.ok, true);
assert.deepStrictEqual(pnShuffle.priorities, [9, 8]);
assert.strictEqual(pnShuffle.ceilingReached, false);

var pnCeiling = M.planPlayNext(shuffleSt, ['X1.flac', 'X2.flac'], [{ id: 11, prio: 255 }], { relativeAddId: true, prioid: true });
assert.deepStrictEqual(pnCeiling.priorities, [255, 255]);
assert.strictEqual(pnCeiling.ceilingReached, true);

assert.deepStrictEqual(M.planAppend(['A.flac', 'B.flac']).commands, [['addid', 'A.flac'], ['addid', 'B.flac']]);
assert.strictEqual(M.planAppend(over500).code, 'batch_limit_exceeded');

// Queue summary formatting & pagination honesty
assert.strictEqual(M.formatQueueSummary(0, [], 0, 0), 'Queue empty');
assert.strictEqual(M.formatQueueSummary(1, [{ duration: 125 }], 0, 1), '1 track · 2:05');
assert.strictEqual(M.formatQueueSummary(620, new Array(500).fill({ duration: 10 }), 0, 500), '620 tracks · showing 1–500');

// Passive Single & Consume indicators
assert.deepStrictEqual(M.passiveModeBadges(playingSt), []);
assert.deepStrictEqual(
  M.passiveModeBadges({ single: '1', consume: 'oneshot' }),
  [{ id: 'single', label: 'Single' }, { id: 'consume', label: 'Consume (1)' }]
);

// Bounded session navigation state (REQ-UI-07, REQ-PERF-01)
var hugeBreadcrumbs = [];
for (var ci = 0; ci < 30; ci++) hugeBreadcrumbs.push('Level ' + ci);
var sess = M.sanitizeSessionState({
  activeTab: 'albums',
  breadcrumbStack: hugeBreadcrumbs,
  albumLayoutMode: 'invalid',
  scrollOffsets: { queue: 120.5, artists: -5, invalidTab: 99, playlists: 40 },
  searchQuery: 'q'.repeat(200)
}, 'grid');
assert.strictEqual(sess.activeTab, 'albums');
assert.strictEqual(sess.breadcrumbStack.length, 16);
assert.strictEqual(sess.albumLayoutMode, 'grid');
assert.strictEqual(sess.scrollOffsets.queue, 120.5);
assert.strictEqual(sess.scrollOffsets.artists, 0);
assert.strictEqual(sess.scrollOffsets.invalidTab, undefined);
assert.strictEqual(sess.searchQuery.length, 128);

// Expanded-panel playback handoff & ambiguous-bridge safeguard (M2 + M4)
var pausedCalls = [];
var spotifyMock = {
  dbusName: 'org.mpris.MediaPlayer2.spotify',
  identity: 'Spotify',
  isPlaying: true,
  canControl: true,
  canPause: true,
  pause: function() { pausedCalls.push('spotify'); this.isPlaying = false; }
};
var ambigMpdBridge = {
  dbusName: 'org.mpris.MediaPlayer2.mpd',
  identity: 'MPD on localhost:6600',
  isPlaying: true,
  canControl: true,
  canPause: true,
  pause: function() { pausedCalls.push('mpd-bridge'); this.isPlaying = false; }
};
var handoffObj = M.beginMpdPlaybackHandoff([spotifyMock, ambigMpdBridge]);
assert.deepStrictEqual(pausedCalls, ['spotify']);
assert.deepStrictEqual(handoffObj.waiting, ['org.mpris.MediaPlayer2.spotify']);
assert.strictEqual(M.mpdPlaybackHandoffStatus([spotifyMock, ambigMpdBridge], handoffObj, false), 'ready');

// =========================================================================
// M5 Library Browsing & Global Search unit tests
// =========================================================================

// normalizeLibraryItem / normalizeBrowseResult / normalizeSearchResult
var normArtist = M.normalizeLibraryItem({ kind: 'artist', name: 'Miles Davis', artistMode: 'artist_fallback' });
assert.strictEqual(normArtist.kind, 'artist');
assert.strictEqual(normArtist.name, 'Miles Davis');
assert.strictEqual(normArtist.artistMode, 'artist_fallback');
assert.strictEqual(M.normalizeLibraryItem({ kind: 'playlist', name: 'ShouldDrop' }), null);

var browseRpc = M.parseRpcResult(JSON.stringify({
  ok: true,
  browse: {
    tab: 'artists',
    viewKind: 'artists',
    items: [
      { kind: 'artist', name: 'Miles Davis', artistMode: 'artist_fallback' },
      { kind: 'artist', name: "Guns N' Roses", artistMode: 'albumartist' }
    ],
    start: 0,
    end: 2,
    hasMore: false,
    truncated: true,
    overflowReason: 'item_limit',
    warning: 'Showing first 2000 artists (truncated).',
    windowed: false
  }
}));
assert.strictEqual(browseRpc.ok, true);
assert.strictEqual(browseRpc.browse.tab, 'artists');
assert.strictEqual(browseRpc.browse.items.length, 2);
assert.strictEqual(browseRpc.browse.truncated, true);
assert.strictEqual(browseRpc.browse.overflowReason, 'item_limit');

var searchRpc = M.parseRpcResult(JSON.stringify({
  ok: true,
  search: {
    query: 'miles',
    tracks: [{ kind: 'track', uri: 'Jazz/01.flac', title: 'So What', artist: 'Miles Davis', album: 'Kind of Blue', duration: 562 }],
    artists: [{ kind: 'artist', name: 'Miles Davis', artistMode: 'albumartist' }],
    albums: [{ kind: 'album', name: 'Kind of Blue', artist: 'Miles Davis', albumArtist: 'Miles Davis' }],
    start: 0,
    end: 1,
    hasMore: true,
    truncated: true,
    warning: 'Showing search results 1–1; more matches available.'
  }
}));
assert.strictEqual(searchRpc.search.query, 'miles');
assert.strictEqual(searchRpc.search.tracks.length, 1);
assert.strictEqual(searchRpc.search.artists.length, 1);
assert.strictEqual(searchRpc.search.albums.length, 1);
assert.strictEqual(searchRpc.search.hasMore, true);

// Breadcrumb sanitization preserves artist/artistMode/genre
var objSess = M.sanitizeSessionState({
  activeTab: 'artists',
  breadcrumbStack: [
    { kind: 'artist', value: 'Miles Davis', label: 'Miles Davis', artistMode: 'artist_fallback' },
    { kind: 'album', value: 'Kind of Blue', label: 'Kind of Blue', artist: 'Miles Davis', artistMode: 'artist_fallback' }
  ]
}, 'list');
assert.strictEqual(objSess.breadcrumbStack.length, 2);
assert.strictEqual(objSess.breadcrumbStack[0].artistMode, 'artist_fallback');
assert.strictEqual(objSess.breadcrumbStack[1].artist, 'Miles Davis');

// buildBrowseArgs across all 4 tabs and drill-down levels
assert.deepStrictEqual(
  M.buildBrowseArgs('artists', [], 0, 200),
  ['--tab', 'artists', '--start', '0', '--limit', '200']
);
assert.deepStrictEqual(
  M.buildBrowseArgs('artists', [
    { kind: 'artist', value: 'Miles Davis', label: 'Miles Davis', artistMode: 'artist_fallback' },
    { kind: 'album', value: 'Kind of Blue', label: 'Kind of Blue', artist: 'Miles Davis', artistMode: 'artist_fallback' }
  ], 200, 100),
  ['--tab', 'artists', '--start', '200', '--limit', '100', '--artist', 'Miles Davis', '--artist-mode', 'artist_fallback', '--album', 'Kind of Blue', '--album-artist', 'Miles Davis', '--artist-mode', 'artist_fallback']
);
assert.deepStrictEqual(
  M.buildBrowseArgs('folders', M.buildFolderBreadcrumbs('Rock/Guns N\' Roses/Use Your Illusion'), 0, 200),
  ['--tab', 'folders', '--start', '0', '--limit', '200', '--folder', "Rock/Guns N' Roses/Use Your Illusion"]
);
assert.deepStrictEqual(
  M.buildBrowseArgs('genres', [
    { kind: 'genre', value: 'Jazz', label: 'Jazz' },
    { kind: 'all_tracks', value: 'all', label: 'All tracks' }
  ], 0, 50),
  ['--tab', 'genres', '--start', '0', '--limit', '50', '--genre', 'Jazz', '--all-tracks']
);
assert.strictEqual(M.buildBrowseArgs('playlists', [], 0, 200), null);

// buildContainerActionArgs & containerSpecForBreadcrumb
var cSpec = M.containerSpecForBreadcrumb('genres', [
  { kind: 'genre', value: 'Jazz', label: 'Jazz' },
  { kind: 'album', value: 'Kind of Blue', label: 'Kind of Blue', artist: 'Miles Davis' }
]);
assert.deepStrictEqual(M.buildContainerActionArgs(cSpec), [
  '--container-kind', 'album', '--album', 'Kind of Blue', '--album-artist', 'Miles Davis', '--artist-mode', 'albumartist', '--genre', 'Jazz'
]);
assert.deepStrictEqual(M.buildContainerActionArgs({ kind: 'playlist', value: 'x' }), ['--container-kind', 'playlist', '--playlist-name', 'x']);
assert.strictEqual(M.buildContainerActionArgs({ kind: 'unknown', value: 'x' }), null);

// filterSearchEntries & summaries
var allSearch = M.filterSearchEntries(searchRpc.search.artists, searchRpc.search.albums, searchRpc.search.tracks, 'all');
assert.strictEqual(allSearch[0].kind, 'section');
assert.strictEqual(allSearch[1].kind, 'artist');
assert.strictEqual(M.filterSearchEntries(searchRpc.search.artists, searchRpc.search.albums, searchRpc.search.tracks, 'tracks').length, 1);
assert.strictEqual(M.formatLibrarySummary('artists', [{ kind: 'artist' }, { kind: 'artist' }], 0, 2, false, true), '2 artists (capped)');
assert.strictEqual(M.formatLibrarySummary('tracks', [{ kind: 'track' }], 200, 201, true, false), 'Showing 201–201+ tracks');
assert.strictEqual(M.formatSearchSummary(searchRpc.search.tracks, searchRpc.search.artists, searchRpc.search.albums, 0, 1, true), 'Tracks 1–1+ · 1 artist · 1 album');

// =========================================================================
// M5 Review Findings 1–4 unit tests
// =========================================================================

// Finding 1: artistMode 'dec06' preserved through normalization, breadcrumbs, and args
var dec06Artist = M.normalizeLibraryItem({ kind: 'artist', value: 'Miles Davis', name: 'Miles Davis', artist: 'Miles Davis', artistMode: 'dec06' });
assert.strictEqual(dec06Artist.artistMode, 'dec06');
assert.deepStrictEqual(
  M.buildContainerActionArgs({ kind: 'artist', artist: 'Miles Davis', artistMode: 'dec06' }),
  ['--container-kind', 'artist', '--artist', 'Miles Davis', '--artist-mode', 'dec06']
);

// Finding 2: Canonical context keys distinguish endpoint, generation, tab, breadcrumbs, and page start
var k1 = M.libraryContextKey('genres', [{ kind: 'genre', value: 'Jazz' }], 0, 'tcp:127.0.0.1:6600', 1);
var k2 = M.libraryContextKey('genres', [{ kind: 'genre', value: 'Rock' }], 0, 'tcp:127.0.0.1:6600', 1);
var k3 = M.libraryContextKey('genres', [{ kind: 'genre', value: 'Jazz' }], 50, 'tcp:127.0.0.1:6600', 1);
var k4 = M.libraryContextKey('genres', [{ kind: 'genre', value: 'Jazz' }], 0, 'tcp:127.0.0.1:6600', 2);
assert.notStrictEqual(k1, k2);
assert.notStrictEqual(k1, k3);
assert.notStrictEqual(k1, k4);
assert.notStrictEqual(
  M.searchContextKey('miles', 0, 'tcp:127.0.0.1:6600', 1),
  M.searchContextKey('miles', 50, 'tcp:127.0.0.1:6600', 1)
);

// Finding 3: Exact operational identifiers separated from truncated/sanitized display labels
var sharedPrefix = 'Symphony No. 9 in D minor, Op. 125 "Choral" — Café René \'Live\' ' + 'X'.repeat(230);
var longAlb1 = sharedPrefix + ' [Disc 1]';
var longAlb2 = sharedPrefix + ' [Disc 2]';
var spacedArtist = '  Lead Space Artist  ';
var item1 = M.normalizeLibraryItem({
  kind: 'album',
  value: longAlb1,
  name: longAlb1,
  album: longAlb1,
  artist: spacedArtist,
  artistMode: 'dec06'
});
var item2 = M.normalizeLibraryItem({
  kind: 'album',
  value: longAlb2,
  name: longAlb2,
  album: longAlb2,
  artist: spacedArtist,
  artistMode: 'dec06'
});
// Display labels are truncated and identical after 256 chars, while operational IDs remain exact & distinct!
assert.strictEqual(item1.displayName.length, 256);
assert.strictEqual(item1.displayName, item2.displayName);
assert.strictEqual(item1.value, longAlb1);
assert.strictEqual(item2.value, longAlb2);
assert.notStrictEqual(item1.value, item2.value);
assert.strictEqual(item1.artist, spacedArtist);
assert.strictEqual(item1.displayArtist, 'Lead Space Artist');

// Breadcrumb sanitization preserves exact operational value & artist while bounding display label
var longSess = M.sanitizeSessionState({
  activeTab: 'albums',
  breadcrumbStack: [{
    kind: 'album',
    value: longAlb2,
    label: item2.displayName,
    artist: spacedArtist,
    artistMode: 'dec06'
  }],
  pageStarts: { queue: 100, genres: 50, search: 200, invalid: 10 },
  scrollOffsets: { queue: 160, search: 240.5, invalid: 99 }
}, 'list');
assert.strictEqual(longSess.breadcrumbStack.length, 1);
assert.strictEqual(longSess.breadcrumbStack[0].value, longAlb2);
assert.strictEqual(longSess.breadcrumbStack[0].artist, spacedArtist);
assert.strictEqual(longSess.breadcrumbStack[0].label.length, 128);
// buildBrowseArgs & buildContainerActionArgs use exact operational IDs, never truncated display labels!
var longBrowseArgs = M.buildBrowseArgs('albums', longSess.breadcrumbStack, 0, 50);
assert.strictEqual(longBrowseArgs[longBrowseArgs.indexOf('--album') + 1], longAlb2);
assert.strictEqual(longBrowseArgs[longBrowseArgs.indexOf('--album-artist') + 1], spacedArtist);
var longContainerArgs = M.buildContainerActionArgs(M.containerSpecForBreadcrumb('albums', longSess.breadcrumbStack));
assert.strictEqual(longContainerArgs[longContainerArgs.indexOf('--album') + 1], longAlb2);
assert.strictEqual(longContainerArgs[longContainerArgs.indexOf('--album-artist') + 1], spacedArtist);

// Control chars and oversized >4096 operational IDs are rejected fail-closed
assert.strictEqual(M.normalizeLibraryItem({ kind: 'artist', value: 'bad\nartist', name: 'bad' }), null);
assert.strictEqual(M.normalizeLibraryItem({ kind: 'artist', value: 'A'.repeat(4097), name: 'too long' }), null);

// Finding 4: Bounded pageStarts and search scrollOffsets preserved cleanly
assert.strictEqual(longSess.pageStarts.queue, 100);
assert.strictEqual(longSess.pageStarts.genres, 50);
assert.strictEqual(longSess.pageStarts.search, 200);
assert.strictEqual(longSess.pageStarts.invalid, undefined);
assert.strictEqual(longSess.scrollOffsets.search, 240.5);

// Re-review Issue 1: Artist-less album ('untagged') vs unrestricted album filter
var untaggedAlb = M.normalizeLibraryItem({
  kind: 'album',
  value: 'Greatest Hits',
  name: 'Greatest Hits',
  album: 'Greatest Hits',
  artist: '',
  artistMode: 'untagged'
});
assert.strictEqual(untaggedAlb.artistMode, 'untagged');
assert.strictEqual(untaggedAlb.artist, '');
assert.deepStrictEqual(
  M.buildBrowseArgs('albums', [{ kind: 'album', value: 'Greatest Hits', label: 'Greatest Hits', artist: '', artistMode: 'untagged' }], 0, 50),
  ['--tab', 'albums', '--start', '0', '--limit', '50', '--album', 'Greatest Hits', '--artist-mode', 'untagged']
);
assert.deepStrictEqual(
  M.buildBrowseArgs('albums', [{ kind: 'album', value: 'Greatest Hits', label: 'Greatest Hits', artist: '', artistMode: 'albumartist' }], 0, 50),
  ['--tab', 'albums', '--start', '0', '--limit', '50', '--album', 'Greatest Hits']
);
assert.deepStrictEqual(
  M.buildContainerActionArgs({ kind: 'album', album: 'Greatest Hits', albumArtist: '', artistMode: 'untagged', genre: 'Rock' }),
  ['--container-kind', 'album', '--album', 'Greatest Hits', '--artist-mode', 'untagged', '--genre', 'Rock']
);
var untaggedCrumbSpec = M.containerSpecForBreadcrumb('genres', [
  { kind: 'genre', value: 'Rock', label: 'Rock' },
  { kind: 'album', value: 'Greatest Hits', label: 'Greatest Hits', artist: '', artistMode: 'untagged' }
]);
assert.strictEqual(untaggedCrumbSpec.artistMode, 'untagged');
assert.strictEqual(untaggedCrumbSpec.albumArtist, '');

// =========================================================================
// M6 Stored Playlist Model & Context Unit Tests
// =========================================================================

// Exact operational playlist identifier validation (preserves spaces, quotes, Unicode, >128 chars)
var exactSpacedPl = '  Café "Late Night" — テスト ' + 'Z'.repeat(160) + '  ';
assert.strictEqual(M.validateExistingPlaylistName(exactSpacedPl), exactSpacedPl);
assert.strictEqual(M.validateExistingPlaylistName(''), null);
assert.strictEqual(M.validateExistingPlaylistName('.'), null);
assert.strictEqual(M.validateExistingPlaylistName('..'), null);
assert.strictEqual(M.validateExistingPlaylistName('bad/slash'), null);
assert.strictEqual(M.validateExistingPlaylistName('bad\\slash'), null);
assert.strictEqual(M.validateExistingPlaylistName('bad\nline'), null);
assert.strictEqual(M.validateExistingPlaylistName('A'.repeat(4097)), null);

// Fingerprint validation (strict 64-char lowercase hex SHA-256)
var validFp = 'a'.repeat(64);
assert.strictEqual(M.validatePlaylistFingerprint(validFp), validFp);
assert.strictEqual(M.validatePlaylistFingerprint('A'.repeat(64)), '');
assert.strictEqual(M.validatePlaylistFingerprint('abc123'), '');

// parseRpcResult for playlists and playlistDetail preserves exact names, order, duplicates, and fingerprint
var plListRpc = M.parseRpcResult(JSON.stringify({
  ok: true,
  outcome: 'ok',
  playlists: {
    items: [
      { kind: 'playlist', name: exactSpacedPl, displayName: exactSpacedPl, lastModified: '2026-12-13T12:00:00Z' },
      { kind: 'playlist', name: 'bad/name', displayName: 'bad/name', lastModified: '' }
    ],
    start: 0,
    end: 1,
    hasMore: false,
    truncated: true,
    overflowReason: 'item_limit',
    warning: 'Showing first 2000 playlists',
    windowed: false
  }
}));
assert.strictEqual(plListRpc.playlists.items.length, 1);
assert.strictEqual(plListRpc.playlists.items[0].name, exactSpacedPl);
assert.strictEqual(plListRpc.playlists.items[0].displayName.length <= 256, true);
assert.strictEqual(plListRpc.playlists.truncated, true);

var plDetailRpc = M.parseRpcResult(JSON.stringify({
  ok: true,
  outcome: 'ok',
  playlistDetail: {
    name: exactSpacedPl,
    displayName: exactSpacedPl,
    items: [
      { kind: 'playlist_track', pos: 0, uri: 'a/01.flac', title: 'Track 1', artist: 'A', duration: 120 },
      { kind: 'playlist_track', pos: 1, uri: 'a/01.flac', title: 'Track 1', artist: 'A', duration: 120 }
    ],
    start: 0,
    end: 2,
    totalLength: 2,
    hasMore: false,
    truncated: false,
    windowed: true,
    fingerprint: validFp,
    verifiable: true,
    editDisabledReason: ''
  }
}));
assert.strictEqual(plDetailRpc.playlistDetail.name, exactSpacedPl);
assert.strictEqual(plDetailRpc.playlistDetail.items.length, 2);
assert.strictEqual(plDetailRpc.playlistDetail.items[0].pos, 0);
assert.strictEqual(plDetailRpc.playlistDetail.items[1].pos, 1);
assert.strictEqual(plDetailRpc.playlistDetail.items[0].uri, 'a/01.flac');
assert.strictEqual(plDetailRpc.playlistDetail.items[1].uri, 'a/01.flac');
assert.strictEqual(plDetailRpc.playlistDetail.verifiable, true);
assert.strictEqual(plDetailRpc.playlistDetail.fingerprint, validFp);

// Missing/invalid fingerprint forces verifiable=false
var unverDetail = M.normalizePlaylistDetailResult({
  name: 'Big',
  items: [],
  verifiable: true,
  fingerprint: 'not-a-sha256'
});
assert.strictEqual(unverDetail.verifiable, false);
assert.strictEqual(unverDetail.fingerprint, '');

// Canonical playlistsContextKey distinguishes playlist name, page start, endpoint, generation
var pkRoot = M.playlistsContextKey([], 0, 'tcp:127.0.0.1:6600', 1);
var pkA0 = M.playlistsContextKey([{ kind: 'playlist', value: 'Mix A' }], 0, 'tcp:127.0.0.1:6600', 1);
var pkA1 = M.playlistsContextKey([{ kind: 'playlist', value: 'Mix A' }], 200, 'tcp:127.0.0.1:6600', 1);
var pkB0 = M.playlistsContextKey([{ kind: 'playlist', value: 'Mix B' }], 0, 'tcp:127.0.0.1:6600', 1);
assert.notStrictEqual(pkRoot, pkA0);
assert.notStrictEqual(pkA0, pkA1);
assert.notStrictEqual(pkA0, pkB0);

// Summaries & container args for playlists
assert.strictEqual(M.formatPlaylistsSummary([], false), 'No stored playlists');
assert.strictEqual(M.formatPlaylistsSummary([{ name: 'A' }, { name: 'B' }], true), '2 playlists (capped)');
assert.strictEqual(M.formatPlaylistDetailSummary([{ duration: 60 }, { duration: 90 }], 0, 2, 2, false, false), '2 tracks · 2:30');
assert.strictEqual(M.formatPlaylistDetailSummary([{ duration: 60 }], 200, 201, 450, true, false), '450 tracks · showing 201–201');
assert.deepStrictEqual(
  M.buildContainerActionArgs({ kind: 'playlist', playlistName: exactSpacedPl }),
  ['--container-kind', 'playlist', '--playlist-name', exactSpacedPl]
);

// --- M7: MPD Binary Artwork scheduling, metadata, and visible-grid helpers ---
assert.strictEqual(M.ARTWORK_MAX_CONCURRENT, 2);
assert.strictEqual(M.ARTWORK_MAX_CACHE_ENTRIES, 128);
assert.strictEqual(M.trackArtworkKey('Artist/Album/01.flac'), 'track:Artist/Album/01.flac');
assert.strictEqual(M.trackArtworkKey(''), '');
assert.strictEqual(M.trackArtworkKey('bad\nuri.flac'), '');
assert.strictEqual(M.trackArtworkKey('bad\x00uri.flac'), '');

var albSpec1 = M.albumArtworkSpec({
  kind: 'album',
  value: 'Dark Side',
  albumArtist: 'Pink Floyd',
  artistMode: 'albumartist',
  genre: 'Rock'
});
assert.ok(albSpec1);
assert.strictEqual(albSpec1.album, 'Dark Side');
assert.strictEqual(albSpec1.albumArtist, 'Pink Floyd');
assert.strictEqual(albSpec1.artistMode, 'albumartist');
assert.strictEqual(albSpec1.genre, 'Rock');
assert.strictEqual(M.albumArtworkKey({ kind: 'track', uri: 'a.flac' }), '');
assert.strictEqual(M.albumArtworkSpec({ kind: 'album', value: 'Bad\nAlbum' }), null);

var untaggedAlbSpec = M.albumArtworkSpec({
  kind: 'album',
  value: 'Shared Title',
  albumArtist: 'Ignored',
  artistMode: 'untagged'
});
assert.ok(untaggedAlbSpec);
assert.strictEqual(untaggedAlbSpec.albumArtist, '');
assert.notStrictEqual(untaggedAlbSpec.key, M.albumArtworkKey({ kind: 'album', value: 'Shared Title', albumArtist: 'Artist A', artistMode: 'albumartist' }));

// Permanent vs transient artwork failure classification for negative caching
assert.strictEqual(M.isPermanentArtworkFailure('not_found'), true);
assert.strictEqual(M.isPermanentArtworkFailure('dimensions_exceeded'), true);
assert.strictEqual(M.isPermanentArtworkFailure('unsupported_format'), true);
assert.strictEqual(M.isPermanentArtworkFailure('size_limit'), true);
assert.strictEqual(M.isPermanentArtworkFailure('malformed_binary_framing'), true);
assert.strictEqual(M.isPermanentArtworkFailure('timeout'), false);
assert.strictEqual(M.isPermanentArtworkFailure('decode_timeout'), false);
assert.strictEqual(M.isPermanentArtworkFailure('cancelled'), false);
assert.strictEqual(M.isPermanentArtworkFailure('disconnect'), false);
assert.strictEqual(M.isPermanentArtworkFailure('connect_failed'), false);

// Artwork metadata parsing & argument building
var artMetaOk = M.parseMpdArtworkMetadata(JSON.stringify({
  ok: true,
  path: '/tmp/mpd-art/' + 'a'.repeat(64) + '.png',
  cached: false,
  source: 'readpicture',
  uri: 'Artist/Album/01.flac',
  endpoint: { id: 'tcp:127.0.0.1:6600', kind: 'tcp', label: '127.0.0.1:6600' },
  connectionGeneration: 7
}));
assert.ok(artMetaOk);
assert.strictEqual(artMetaOk.ok, true);
assert.strictEqual(artMetaOk.source, 'readpicture');
assert.strictEqual(artMetaOk.uri, 'Artist/Album/01.flac');
assert.strictEqual(artMetaOk.connectionGeneration, 7);
assert.strictEqual(artMetaOk.endpoint.id, 'tcp:127.0.0.1:6600');
assert.strictEqual(M.hasValidArtworkBinding(artMetaOk, 'tcp:127.0.0.1:6600', 7), true);
// Strict fail-closed artwork binding checks (missing, empty, zero, negative, float, string, mismatched)
assert.strictEqual(M.hasValidArtworkBinding(artMetaOk, 'tcp:127.0.0.1:6600', 8), false);
assert.strictEqual(M.hasValidArtworkBinding(artMetaOk, 'tcp:127.0.0.1:6601', 7), false);
assert.strictEqual(M.hasValidArtworkBinding(artMetaOk, '', 7), false);
assert.strictEqual(M.hasValidArtworkBinding(artMetaOk, 'tcp:127.0.0.1:6600', 0), false);
var badBindingPayloads = [
  { ok: true, path: '/tmp/a.png', connectionGeneration: 7 },                                        // missing endpoint
  { ok: true, path: '/tmp/a.png', endpoint: null, connectionGeneration: 7 },                        // null endpoint
  { ok: true, path: '/tmp/a.png', endpoint: {}, connectionGeneration: 7 },                          // empty endpoint id
  { ok: true, path: '/tmp/a.png', endpoint: { id: 'http://evil' }, connectionGeneration: 7 },       // invalid endpoint scheme
  { ok: true, path: '/tmp/a.png', endpoint: { id: 'tcp:127.0.0.1:6600' } },                         // missing generation
  { ok: true, path: '/tmp/a.png', endpoint: { id: 'tcp:127.0.0.1:6600' }, connectionGeneration: 0 }, // zero generation
  { ok: true, path: '/tmp/a.png', endpoint: { id: 'tcp:127.0.0.1:6600' }, connectionGeneration: -1 },
  { ok: true, path: '/tmp/a.png', endpoint: { id: 'tcp:127.0.0.1:6600' }, connectionGeneration: 7.5 },
  { ok: true, path: '/tmp/a.png', endpoint: { id: 'tcp:127.0.0.1:6600' }, connectionGeneration: '7' },
  { ok: true, path: '/tmp/a.png', endpoint: { id: 'tcp:127.0.0.1:6600' }, connectionGeneration: true }
];
for (var bi = 0; bi < badBindingPayloads.length; bi++) {
  var parsedBad = M.parseMpdArtworkMetadata(JSON.stringify(badBindingPayloads[bi]));
  assert.ok(parsedBad, 'Expected JSON object parse for case ' + bi);
  assert.strictEqual(M.hasValidArtworkBinding(parsedBad, 'tcp:127.0.0.1:6600', 7), false, 'Should reject binding case ' + bi);
}
assert.strictEqual(M.parseMpdArtworkMetadata('x'.repeat(5000)), null);
assert.strictEqual(M.parseMpdArtworkMetadata('{bad json'), null);

assert.deepStrictEqual(
  M.buildMpdArtworkArgs({ kind: 'current', uri: 'A/01.flac' }, 'tcp:127.0.0.1:6600', 3, '/tmp/mpd-art', 'auto', 5),
  ['art', '--endpoint', 'tcp:127.0.0.1:6600', '--generation', '3', '--timeout', '5', '--cache-dir', '/tmp/mpd-art', '--uri-stdin']
);
assert.strictEqual(
  M.buildMpdArtworkStdin({ kind: 'current', uri: 'https://u:p@stream.invalid/track?token=secret' }),
  '{"uri":"https://u:p@stream.invalid/track?token=secret"}\n'
);
assert.strictEqual(
  M.buildMpdArtworkArgs({ kind: 'current', uri: 'https://u:p@stream.invalid/track?token=secret' }, 'tcp:127.0.0.1:6600', 3, '/tmp/mpd-art', 'auto', 5).join(' ').indexOf('secret'),
  -1
);
assert.strictEqual(M.buildMpdArtworkStdin(albSpec1), '');
assert.strictEqual(M.buildMpdArtworkStdin({ kind: 'current', uri: 'bad\nuri' }), null);
assert.deepStrictEqual(
  M.buildMpdArtworkArgs(albSpec1, 'unix:/run/mpd/socket', 4, '/tmp/mpd-art', 'ffmpeg', 5),
  ['art', '--endpoint', 'unix:/run/mpd/socket', '--generation', '4', '--timeout', '5', '--cache-dir', '/tmp/mpd-art', '--decoder', 'ffmpeg', '--album', 'Dark Side', '--artist-mode', 'albumartist', '--album-artist', 'Pink Floyd', '--genre', 'Rock']
);
assert.strictEqual(M.buildMpdArtworkArgs({ kind: 'current', uri: 'bad\nuri' }, 'tcp:127.0.0.1:6600', 1, '/tmp/mpd-art', 'auto', 5), null);
assert.strictEqual(M.buildMpdArtworkArgs({ kind: 'current', uri: 'ok.flac' }, 'tcp:127.0.0.1:6600', 0, '/tmp/mpd-art', 'auto', 5), null);

// Visible grid range strictly selects viewport-intersecting indices (excludes cacheBuffer off-screen tiles)
assert.deepStrictEqual(M.computeVisibleGridRange(0, 296, 448, 149, 148, 24), { firstIndex: 0, lastIndex: 5 });
assert.deepStrictEqual(M.computeVisibleGridRange(148, 296, 448, 149, 148, 24), { firstIndex: 3, lastIndex: 8 });
assert.deepStrictEqual(M.computeVisibleGridRange(200, 296, 448, 149, 148, 24), { firstIndex: 3, lastIndex: 11 });
assert.deepStrictEqual(M.computeVisibleGridRange(0, 0, 448, 149, 148, 24), { firstIndex: 0, lastIndex: -1 });
assert.deepStrictEqual(M.computeVisibleGridRange(0, 296, 448, 149, 148, 0), { firstIndex: 0, lastIndex: -1 });

// M8: Visible Albums list delegate selection uses live ListView viewport & delegate geometry
// (supports variable delegate heights, nonzero negative/positive originY, out-of-order children,
// context filtering, and strict exclusion of off-screen cacheBuffer & hidden delegates).
var listCtx = '["lib","tcp:127.0.0.1:6600",1,"albums",0,[]]';
var albItems = [
  { kind: 'album', value: 'Alb0', name: 'Alb0', albumArtist: 'A0', _contextKey: listCtx },
  { kind: 'album', value: 'Alb1', name: 'Alb1', albumArtist: '', _contextKey: listCtx },
  { kind: 'album', value: 'Alb2', name: 'Alb2', albumArtist: 'A2', _contextKey: listCtx },
  { kind: 'album', value: 'Alb3', name: 'Alb3', albumArtist: 'A3', _contextKey: listCtx },
  { kind: 'album', value: 'Alb4', name: 'Alb4', albumArtist: '', _contextKey: listCtx },
  { kind: 'album', value: 'Alb5', name: 'Alb5', albumArtist: 'A5', _contextKey: '["lib","stale"]' }
];
// Negative originY (e.g. deep-scrolled ListView where contentY = -140, viewport = [-140, -40))
var negOriginDelegates = [
  { visible: true, index: 3, y: -60, height: 48, item: albItems[3] },   // intersects [-140, -40)
  { visible: true, index: 0, y: -220, height: 40, item: albItems[0] },  // off-screen above (cacheBuffer)
  { visible: true, index: 2, y: -102, height: 40, item: albItems[2] },  // intersects [-140, -40)
  { visible: true, index: 1, y: -138, height: 34, item: albItems[1] },  // intersects [-140, -40)
  { visible: true, index: 4, y: -40, height: 34, item: albItems[4] },   // off-screen below (dy === botY)
  { visible: false, index: 2, y: -100, height: 40, item: albItems[2] }, // hidden pooled delegate
  { visible: true, index: 5, y: -90, height: 40, item: albItems[5] }    // stale contextKey excluded
];
var visNeg = M.selectVisibleListDelegates(negOriginDelegates, -140, 100, albItems.length, listCtx);
assert.deepStrictEqual(visNeg.map(function(x) { return x.value }), ['Alb1', 'Alb2', 'Alb3']);

// Positive nonzero originY (e.g. contentY = 1200, viewport = [1200, 1280))
var posOriginDelegates = [
  { visible: true, index: 0, y: 1158, height: 42, item: albItems[0] }, // dy+dh === 1200 -> excluded
  { visible: true, index: 1, y: 1202, height: 34, item: albItems[1] }, // included
  { visible: true, index: 2, y: 1238, height: 50, item: albItems[2] }, // included (variable 50px height)
  { visible: true, index: 3, y: 1290, height: 40, item: albItems[3] }  // off-screen below
];
var visPos = M.selectVisibleListDelegates(posOriginDelegates, 1200, 80, albItems.length, listCtx);
assert.deepStrictEqual(visPos.map(function(x) { return x.value }), ['Alb1', 'Alb2']);
assert.deepStrictEqual(M.selectVisibleListDelegates([], 0, 100, 5, listCtx), []);
assert.deepStrictEqual(M.selectVisibleListDelegates(posOriginDelegates, 1200, 0, 5, listCtx), []);

console.log('Music model and mpd-mpris correlation tests passed');
