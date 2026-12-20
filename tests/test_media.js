const assert = require('assert');
const M = require('../MediaModel.js');
const playing = {dbusName:'org.mpris.MediaPlayer2.fixture1', isPlaying:true, playbackState:1};
const paused = {dbusName:'org.mpris.MediaPlayer2.fixture2', isPlaying:false, playbackState:2};
const stopped = {dbusName:'org.mpris.MediaPlayer2.fixture3', isPlaying:false, playbackState:0};
const proxy = {dbusName:'org.mpris.MediaPlayer2.playerctld', isPlaying:true, playbackState:1};
assert.strictEqual(M.choose([], '', null), null);
assert.strictEqual(M.choose([playing, paused], '', null), playing);
assert.strictEqual(M.choose([playing, paused], M.key(paused), playing), paused);
assert.strictEqual(M.choose([paused], '', null), paused);
assert.strictEqual(M.choose([stopped], '', null), null);
assert.strictEqual(M.choose([stopped], M.key(stopped), null), stopped);
assert.strictEqual(M.choose([playing], M.key(paused), null), playing);
assert.strictEqual(M.choose([proxy, playing], '', null), playing);
assert.strictEqual(M.choose([proxy], '', null), proxy);
assert.strictEqual(M.candidates([proxy, playing, paused, stopped]).length, 4);
assert.strictEqual(M.state(playing), 'Playing');
assert.strictEqual(M.state(paused), 'Paused');
assert.strictEqual(M.state(stopped), 'Stopped');
assert.strictEqual(M.contains([playing, paused], M.key(paused)), true);
assert.strictEqual(M.contains([playing], M.key(paused)), false);
assert.deepStrictEqual(M.rows([playing, paused]).map(row => row.state), ['Playing', 'Paused']);
assert.strictEqual(M.time(-1), '--:--');
assert.strictEqual(M.time(NaN), '--:--');
assert.strictEqual(M.time(65), '1:05');
assert.strictEqual(M.time(3661), '1:01:01');
assert.strictEqual(M.artUrl('https://example.invalid/cover.png'), 'https://example.invalid/cover.png');
assert.strictEqual(M.artUrl('file:///tmp/cover.png'), 'file:///tmp/cover.png');
assert.strictEqual(M.artUrl('file:///tmp/Album Cover/cover.png'), 'file:///tmp/Album Cover/cover.png');
assert.strictEqual(M.artUrl('file://evil.invalid/share/cover.png'), '');
assert.strictEqual(M.artUrl('http://example.invalid/cover.png'), '');
assert.strictEqual(M.artUrl('http://127.0.0.1:8080/cover.png'), '');
assert.strictEqual(M.artUrl('http://127.0.0.1:8080/cover.png', true), 'http://127.0.0.1:8080/cover.png');
assert.strictEqual(M.artUrl('http://example.invalid/cover.png', true), '');
assert.strictEqual(M.artUrl('https://user:pass@example.invalid/cover.png'), '');
assert.strictEqual(M.artUrl('https://example.invalid/cover.png\nX: y'), '');
assert.strictEqual(M.artUrl('https://example.invalid/cover with space.png'), '');
assert.strictEqual(M.artUrl('https://example.invalid/' + 'a'.repeat(2100)), '');
assert.strictEqual(M.artUrl('data:image/png;base64,AAAA'), '');
assert.strictEqual(M.artUrl(''), '');
assert.strictEqual(M.isLocalArtUrl('file:///tmp/cover.png'), true);
assert.strictEqual(M.isLocalArtUrl('https://example.invalid/cover.png'), false);
assert.strictEqual(M.artworkRequestKey('https://example.invalid/cover.png', {dbusName:'p1', trackTitle:'A'}), 'https://example.invalid/cover.png');
assert.notStrictEqual(
  M.artworkRequestKey('file:///tmp/cover.png', {dbusName:'p1', trackTitle:'A', trackArtist:'X'}),
  M.artworkRequestKey('file:///tmp/cover.png', {dbusName:'p1', trackTitle:'B', trackArtist:'X'})
);
const validHex = 'a'.repeat(64);
const fixedNow = 1700000000000;
assert.strictEqual(M.parseArtworkReply(JSON.stringify({ok:true, path:`/tmp/cache/${validHex}.png`}), '/tmp/cache'), `/tmp/cache/${validHex}.png`);
assert.deepStrictEqual(
  M.parseArtworkResult(JSON.stringify({ok:true, path:`/tmp/cache/${validHex}.png`, expiresAt: fixedNow + 60000}), '/tmp/cache', fixedNow),
  { path: `/tmp/cache/${validHex}.png`, expiresAt: fixedNow + 60000 }
);
// Future expiresAt values beyond the 7-day remote TTL must be clamped.
assert.strictEqual(
  M.parseArtworkResult(JSON.stringify({ok:true, path:`/tmp/cache/${validHex}.png`, expiresAt: fixedNow + M.ARTWORK_REMOTE_TTL_MS * 10}), '/tmp/cache', fixedNow).expiresAt,
  fixedNow + M.ARTWORK_REMOTE_TTL_MS
);
assert.strictEqual(M.parseArtworkReply(JSON.stringify({ok:true, path:`/tmp/other/${validHex}.png`}), '/tmp/cache'), '');
assert.strictEqual(M.parseArtworkReply(JSON.stringify({ok:true, path:`/tmp/cache/nested/${validHex}.png`}), '/tmp/cache'), '');
assert.strictEqual(M.parseArtworkReply(JSON.stringify({ok:true, path:`/tmp/cache/../other/${validHex}.png`}), '/tmp/cache'), '');
assert.strictEqual(M.parseArtworkReply(JSON.stringify({ok:true, path:'/tmp/cache/not-hex.png'}), '/tmp/cache'), '');
assert.strictEqual(M.parseArtworkReply(JSON.stringify({ok:false, path:`/tmp/cache/${validHex}.png`}), '/tmp/cache'), '');
assert.strictEqual(M.parseArtworkReply('x'.repeat(5000), '/tmp/cache'), '');
assert.strictEqual(M.fileUrlFromPath('/tmp/my cache/#1%20.png'), 'file:///tmp/my%20cache/%231%2520.png');
// Trusted desktop-entry icons may use paths/URLs/theme names, never http(s)://.
assert.deepStrictEqual(M.playerIconSpec('/usr/share/icons/app.svg', 'ignored'), { kind: 'path', value: '/usr/share/icons/app.svg' });
assert.deepStrictEqual(M.playerIconSpec('file:///usr/share/icons/app.png', 'ignored'), { kind: 'url', value: 'file:///usr/share/icons/app.png' });
assert.deepStrictEqual(M.playerIconSpec('image://icon/app', 'ignored'), { kind: 'url', value: 'image://icon/app' });
assert.deepStrictEqual(M.playerIconSpec('spotify', 'ignored'), { kind: 'theme', value: 'spotify' });
assert.deepStrictEqual(M.playerIconSpec('https://evil.invalid/icon.png', 'spotify'), { kind: 'theme', value: 'spotify' });
// Untrusted MPRIS fallback metadata must NEVER load file://, image://, http(s)://, or filesystem paths.
assert.deepStrictEqual(M.playerIconSpec('', 'org.gnome.Music'), { kind: 'theme', value: 'org.gnome.Music' });
assert.deepStrictEqual(M.playerIconSpec('', 'file:///tmp/bomb.png'), { kind: 'none', value: '' });
assert.deepStrictEqual(M.playerIconSpec('', '/tmp/bomb.png'), { kind: 'none', value: '' });
assert.deepStrictEqual(M.playerIconSpec('', 'image://provider/bomb'), { kind: 'none', value: '' });
assert.deepStrictEqual(M.playerIconSpec('', 'https://evil.invalid/bomb.png'), { kind: 'none', value: '' });
assert.deepStrictEqual(M.playerIconSpec('', '../etc/passwd'), { kind: 'none', value: '' });
assert.deepStrictEqual(M.playerIconSpec('', 'sub/dir'), { kind: 'none', value: '' });
let calls = [];
let control = {canControl:true, canGoPrevious:true, canGoNext:false, canPause:true, canPlay:true,
  canSeek:true, positionSupported:true, lengthSupported:true, length:100, isPlaying:true,
  previous(){calls.push('previous')}, next(){calls.push('next')}, pause(){calls.push('pause')}, play(){calls.push('play')}};
assert.strictEqual(M.perform(control, 'previous'), true);
assert.strictEqual(M.perform(control, 'next'), false);
assert.strictEqual(M.perform(control, 'playPause'), true);
control.isPlaying = false;
assert.strictEqual(M.perform(control, 'playPause'), true);
assert.deepStrictEqual(calls, ['previous','pause','play']);
assert.strictEqual(M.seek(control, 1.4), true); assert.strictEqual(control.position, 100);
control.canSeek = false; assert.strictEqual(M.seek(control, 0.5), false); assert.strictEqual(control.position, 100);
control.canControl = false; assert.strictEqual(M.perform(control, 'previous'), false);
let untouched = 0;
const one = {dbusName:'one', isPlaying:true, playbackState:1, pause(){untouched++}, play(){untouched++}};
const two = {dbusName:'two', isPlaying:false, playbackState:2, pause(){untouched++}, play(){untouched++}};
assert.strictEqual(M.choose([one, two], 'two', one), two);
one.isPlaying = false; one.playbackState = 2;
assert.strictEqual(M.choose([one, two], 'two', one), two);
assert.strictEqual(untouched, 0);
let events = [];
const selected = {dbusName:'selected', isPlaying:true, playbackState:1, canControl:true, canPause:true, pause(){events.push('selected.pause')}};
const other = {dbusName:'other', isPlaying:false, playbackState:2, canControl:true, canPlay:true, play(){events.push('other.play')}};
assert.strictEqual(M.perform(M.choose([selected, other], 'selected', null), 'playPause'), true);
selected.isPlaying = false; selected.playbackState = 2;
assert.strictEqual(M.choose([selected, other], 'selected', other), selected);
assert.deepStrictEqual(events, ['selected.pause']);
events = [];
const destination = {dbusName:'destination', isPlaying:false, canControl:true, canPlay:true, play(){events.push('destination.play')}};
const delayed = {dbusName:'delayed', isPlaying:true, canControl:true, canPause:true, pause(){events.push('delayed.pause')}};
const unsupported = {dbusName:'unsupported', isPlaying:true, canControl:true, canPause:false, canTogglePlaying:false};
let transaction = M.beginHandoff([destination, delayed, unsupported], destination);
assert.deepStrictEqual(events, ['delayed.pause']);
assert.deepStrictEqual(transaction.waiting, ['delayed']);
assert.strictEqual(M.handoffStatus([destination, delayed, unsupported], transaction, false), 'waiting');
assert.strictEqual(M.handoffStatus([destination, delayed], transaction, true), 'timeout');
delayed.isPlaying = false;
assert.strictEqual(M.handoffStatus([destination, delayed], transaction, false), 'ready');
assert.strictEqual(M.playSelected(destination), true);
assert.deepStrictEqual(events, ['delayed.pause', 'destination.play']);
assert.strictEqual(M.handoffStatus([delayed], transaction, false), 'cancelled');
assert.strictEqual(M.handoffStatus([destination], transaction, false), 'ready');
destination.isPlaying = true;
assert.strictEqual(M.beginHandoff([destination, delayed], destination), null);
assert.strictEqual(M.playSelected(destination), true);
assert.deepStrictEqual(events, ['delayed.pause', 'destination.play']);
destination.isPlaying = false; delayed.isPlaying = true; events = [];
const duplicate = {dbusName:'org.mpris.MediaPlayer2.playerctld', isPlaying:true, canControl:true, canTogglePlaying:true, togglePlaying(){events.push('proxy.toggle')}};
transaction = M.beginHandoff([destination, delayed, duplicate], destination);
assert.deepStrictEqual(transaction.waiting, ['delayed']);
assert.deepStrictEqual(events, ['delayed.pause']);
const external = {dbusName:'started-externally', isPlaying:true, canControl:true, canPause:true, pause(){events.push('external.pause')}};
delayed.isPlaying = false;
assert.strictEqual(M.handoffStatus([destination, delayed, external], transaction, false), 'ready');
assert.deepStrictEqual(events, ['delayed.pause']);
// Raise is preferred and never touches playback or starts a process.
let opened = [];
const raisable = {dbusName:'raisable', desktopEntry:'org.example.Player', canRaise:true, raise(){opened.push('raise')}, play(){opened.push('play')}};
const windowA = {appId:'org.example.Player', activate(){opened.push('window')}};
const windowB = {appId:'org.example.Player', activate(){opened.push('other')}};
const top = w => ({wayland:w});
assert.strictEqual(M.openMethod(raisable, [raisable], [top(windowA)]), 'raise');
assert.strictEqual(M.openPlayer(raisable, [raisable], [top(windowA)]), true);
assert.deepStrictEqual(opened, ['raise']);
raisable.canRaise = false;
assert.strictEqual(M.openMethod(raisable, [raisable], [top(windowA)]), 'window');
assert.strictEqual(M.openPlayer(raisable, [raisable], [top(windowA)]), true);
assert.deepStrictEqual(opened, ['raise', 'window']);
assert.strictEqual(M.openMethod(raisable, [raisable], [top(windowA), top(windowB)]), '');
assert.strictEqual(M.openMethod(raisable, [raisable, {desktopEntry:'org.example.Player.desktop'}], [top(windowA)]), '');
assert.strictEqual(M.openMethod(raisable, [raisable], [top({appId:'terminal', activate(){}})]), '');
assert.strictEqual(M.openMethod({canRaise:false}, [], [top(windowA)]), '');
assert.strictEqual(M.openPlayer(raisable, [raisable], []), false);
assert.deepStrictEqual(opened, ['raise', 'window']);
// A terminal-based player can use an explicitly matching, unique window.
const terminalPlayer = {desktopEntry:'terminal.desktop', canRaise:false};
const terminal = {appId:'terminal', activate(){opened.push('terminal')}};
assert.strictEqual(M.openPlayer(terminalPlayer, [terminalPlayer], [top(terminal)]), true);
assert.strictEqual(opened.at(-1), 'terminal');

// --- Native MPD selection, seekTo, and bidirectional / ambiguous-bridge handoff ---
const nativeMpdStopped = {dbusName:'corner.mpd.local', uniqueId:'corner:mpd:local', identity:'MPD', isNativeMpd:true, isPlaying:false, playbackState:0, canControl:true, canPlay:true, canPause:false};
assert.strictEqual(M.choose([nativeMpdStopped], '', null), nativeMpdStopped);
assert.strictEqual(M.choose([stopped, nativeMpdStopped], '', null), nativeMpdStopped);
assert.strictEqual(M.choose([paused, nativeMpdStopped], '', null), paused);
assert.strictEqual(M.choose([playing, nativeMpdStopped], '', null), playing);

let seekTargets = [];
const nativeMpdSeekable = {
  dbusName:'corner.mpd.local', isNativeMpd:true, canControl:true, canSeek:true,
  positionSupported:true, lengthSupported:true, length:200, position:10,
  seekTo(sec){ seekTargets.push(sec); }
};
assert.strictEqual(M.seek(nativeMpdSeekable, 0.25), true);
assert.deepStrictEqual(seekTargets, [50]);
assert.strictEqual(nativeMpdSeekable.position, 10);

// Bidirectional handoff: native MPD <-> regular MPRIS player
let handoffEvents = [];
const spotifyPlaying = {dbusName:'org.mpris.MediaPlayer2.spotify', identity:'Spotify', isPlaying:true, playbackState:1, canControl:true, canPause:true, canPlay:true, pause(){handoffEvents.push('spotify.pause')}, play(){handoffEvents.push('spotify.play')}};
const mpdPaused = {dbusName:'corner.mpd.local', identity:'MPD', isNativeMpd:true, isPlaying:false, playbackState:2, canControl:true, canPause:true, canPlay:true, pause(){handoffEvents.push('mpd.pause')}, play(){handoffEvents.push('mpd.play')}};
let tx1 = M.beginHandoff([spotifyPlaying, mpdPaused], mpdPaused);
assert.deepStrictEqual(handoffEvents, ['spotify.pause']);
assert.deepStrictEqual(tx1.waiting, ['org.mpris.MediaPlayer2.spotify']);

handoffEvents = [];
spotifyPlaying.isPlaying = false; spotifyPlaying.playbackState = 2;
mpdPaused.isPlaying = true; mpdPaused.playbackState = 1;
let tx2 = M.beginHandoff([spotifyPlaying, mpdPaused], spotifyPlaying);
assert.deepStrictEqual(handoffEvents, ['mpd.pause']);
assert.deepStrictEqual(tx2.waiting, ['corner.mpd.local']);

// Ambiguous MPD MPRIS bridge handoff safety (Section 13.1):
// Starting native MPD MUST NOT pause an ambiguous MPD MPRIS bridge, and vice versa.
handoffEvents = [];
const ambiguousBridge = {dbusName:'org.mpris.MediaPlayer2.mpd.instance99', identity:'Music Player Daemon', isPlaying:true, playbackState:1, canControl:true, canPause:true, canPlay:true, pause(){handoffEvents.push('bridge.pause')}, play(){handoffEvents.push('bridge.play')}};
mpdPaused.isPlaying = false; mpdPaused.playbackState = 2;
spotifyPlaying.isPlaying = true; spotifyPlaying.playbackState = 1;
let tx3 = M.beginHandoff([spotifyPlaying, ambiguousBridge, mpdPaused], mpdPaused);
assert.deepStrictEqual(handoffEvents, ['spotify.pause']);
assert.deepStrictEqual(tx3.waiting, ['org.mpris.MediaPlayer2.spotify']);

handoffEvents = [];
ambiguousBridge.isPlaying = false; ambiguousBridge.playbackState = 2;
mpdPaused.isPlaying = true; mpdPaused.playbackState = 1;
let tx4 = M.beginHandoff([spotifyPlaying, ambiguousBridge, mpdPaused], ambiguousBridge);
assert.deepStrictEqual(handoffEvents, ['spotify.pause']);
assert.deepStrictEqual(tx4.waiting, ['org.mpris.MediaPlayer2.spotify']);

console.log('Media session and metadata tests passed');
