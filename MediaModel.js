// Session selection follows Omarchy's preference for a real playing source.
function key(player) { return player ? String(player.dbusName || player.uniqueId || '') : '' }
function isProxy(player) { return String(player && player.dbusName || '').toLowerCase().indexOf('playerctld') !== -1 }
function isMpdMprisCandidate(player) {
  if (!player || player.isNativeMpd === true) return false
  var dbusName = String(player.dbusName || '')
  if (/^org\.mpris\.MediaPlayer2\.(mpd|mpdris2|mpd2mpris)(\.|$)/i.test(dbusName)) return true
  if (dbusName.toLowerCase().indexOf('mpd') !== -1) {
    var identity = String(player.identity || '')
    if (/(^|\b)(mpd|music player daemon)(\b|$)/i.test(identity)) return true
  }
  return false
}
function isMpdHandoffConflict(selected, other) {
  if (!selected || !other) return false
  return (selected.isNativeMpd === true && isMpdMprisCandidate(other)) ||
    (isMpdMprisCandidate(selected) && other.isNativeMpd === true)
}
function candidates(players) {
  var all = []
  for (var i = 0; i < (players || []).length; i++) if (players[i]) all.push(players[i])
  return all
}
function choose(players, selected, preferred) {
  var list = candidates(players), i
  for (i = 0; i < list.length; i++) if (selected && key(list[i]) === selected) return list[i]
  if (preferred && list.indexOf(preferred) >= 0 && preferred.isPlaying && !isProxy(preferred)) return preferred
  for (i = 0; i < list.length; i++) if (list[i].isPlaying && !isProxy(list[i])) return list[i]
  for (i = 0; i < list.length; i++) if (list[i].isPlaying) return list[i]
  if (preferred && list.indexOf(preferred) >= 0 && preferred.playbackState === 2 && !isProxy(preferred)) return preferred
  for (i = 0; i < list.length; i++) if (list[i].playbackState === 2 && !isProxy(list[i])) return list[i]
  for (i = 0; i < list.length; i++) if (list[i].playbackState === 2) return list[i]
  for (i = 0; i < list.length; i++) if (list[i].isNativeMpd === true) return list[i]
  return null
}
function state(player) { return player && player.isPlaying ? 'Playing' : player && player.playbackState === 2 ? 'Paused' : 'Stopped' }
function playerName(player) { return String(player && (player.identity || player.desktopEntry) || 'Media player') }
function rows(players) {
  return candidates(players).map(function(p) { return { key: key(p), name: playerName(p), state: state(p), desktopEntry: String(p.desktopEntry || '') } })
}
function contains(players, selected) { return candidates(players).some(function(p) { return key(p) === selected }) }
function time(value) {
  if (typeof value !== 'number' || !isFinite(value) || value < 0) return '--:--'
  var seconds = Math.floor(value), hours = Math.floor(seconds / 3600), minutes = Math.floor(seconds / 60) % 60, rest = seconds % 60
  return (hours ? hours + ':' + String(minutes).padStart(2, '0') : String(minutes)) + ':' + String(rest).padStart(2, '0')
}
var ARTWORK_MAX_URL_LENGTH = 2048
var ARTWORK_MAX_REPLY_BYTES = 4096
var ARTWORK_REMOTE_TTL_MS = 7 * 24 * 3600 * 1000

function artUrl(url, allowLoopbackHttp) {
  if (typeof url !== 'string') return ''
  var s = url.trim()
  if (!s || s.length > ARTWORK_MAX_URL_LENGTH) return ''
  if (/[\x00-\x1f\x7f]/.test(s)) return ''
  if (/^file:\/\//i.test(s)) {
    return /^file:\/\/\//i.test(s) ? s : ''
  }
  if (/[\s\\]/.test(s)) return ''
  var isHttps = /^https:\/\//i.test(s)
  var isLoopbackHttp = allowLoopbackHttp === true && /^http:\/\/(127\.0\.0\.1|localhost|\[::1\])(?::\d+)?(\/|\?|#|$)/i.test(s)
  if (!isHttps && !isLoopbackHttp) return ''
  var rest = s.substring(isHttps ? 8 : 7)
  var endIdx = rest.search(/[/?#]/)
  var authority = endIdx >= 0 ? rest.substring(0, endIdx) : rest
  if (!authority || authority.indexOf('@') >= 0) return ''
  return s
}

function isLocalArtUrl(url) {
  return /^file:\/\/\//i.test(String(url || '').trim())
}

function artworkRequestKey(url, player) {
  var clean = String(url || '')
  if (!clean) return ''
  if (!isLocalArtUrl(clean)) return clean
  return clean + '\n' + key(player) + '\n' + String(player && player.trackTitle || '') + '\n' + String(player && player.trackArtist || '')
}

function parseArtworkResult(raw, expectedCacheDir, nowMs) {
  if (typeof raw !== 'string' || !raw || raw.length > ARTWORK_MAX_REPLY_BYTES) return null
  var parsed
  try { parsed = JSON.parse(raw) } catch (e) { return null }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed) || parsed.ok !== true) return null
  if (typeof parsed.path !== 'string') return null
  var p = parsed.path
  if (!p || p.length > 4096 || p.charAt(0) !== '/' || /[\x00-\x1f\x7f]/.test(p)) return null
  if (/(^|\/)\.\.(\/|$)/.test(p)) return null
  if (!/\/[0-9a-f]{64}\.png$/.test(p)) return null
  if (expectedCacheDir) {
    var prefix = String(expectedCacheDir).replace(/\/+$/, '') + '/'
    if (p.indexOf(prefix) !== 0) return null
    if (p.indexOf('/', prefix.length) >= 0) return null
  }
  var now = typeof nowMs === 'number' && isFinite(nowMs) ? nowMs : Date.now()
  var expiresAt = 0
  if (typeof parsed.expiresAt === 'number' && isFinite(parsed.expiresAt) && parsed.expiresAt > 0) {
    expiresAt = Math.min(parsed.expiresAt, now + ARTWORK_REMOTE_TTL_MS)
  }
  return { path: p, expiresAt: expiresAt }
}

function parseArtworkReply(raw, expectedCacheDir) {
  var result = parseArtworkResult(raw, expectedCacheDir)
  return result ? result.path : ''
}

function playerIconSpec(desktopIcon, fallbackName) {
  var trusted = typeof desktopIcon === 'string' ? desktopIcon.trim() : ''
  if (trusted !== '' && trusted.length <= 512 && !/[\x00-\x1f\x7f]/.test(trusted)) {
    if (/^file:\/\/\//i.test(trusted) || /^image:\/\//i.test(trusted)) {
      return { kind: 'url', value: trusted }
    }
    if (trusted.charAt(0) === '/') {
      return { kind: 'path', value: trusted }
    }
    if (!/^[a-z][a-z0-9+.-]*:/i.test(trusted) && trusted.indexOf('..') < 0 && trusted.indexOf('\\') < 0) {
      return { kind: 'theme', value: trusted }
    }
  }
  // Untrusted MPRIS metadata (desktopEntry / identity) must NEVER load
  // file://, image://, http(s)://, or filesystem paths directly; restrict
  // strictly to safe theme icon names.
  var raw = typeof fallbackName === 'string' ? fallbackName.trim() : ''
  if (raw !== '' && raw.indexOf('..') < 0 && /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(raw)) {
    return { kind: 'theme', value: raw }
  }
  return { kind: 'none', value: '' }
}

function fileUrlFromPath(absPath) {
  var p = String(absPath || '')
  if (!p || p.charAt(0) !== '/') return ''
  return 'file://' + p.split('/').map(encodeURIComponent).join('/')
}
// Never start a process: use MPRIS Raise, or an unambiguous existing window.
function desktopId(value) { return String(value || '').trim().replace(/\.desktop$/i, '').toLowerCase() }
function playerWindow(player, players, toplevels) {
  var id = desktopId(player && player.desktopEntry)
  if (!id) return null
  var matches = 0, i, window = null
  for (i = 0; i < (players || []).length; i++) if (players[i] && desktopId(players[i].desktopEntry) === id) matches++
  if (matches !== 1) return null
  for (i = 0; i < (toplevels || []).length; i++) {
    var t = toplevels[i], wayland = t && t.wayland
    if (!wayland || wayland.parent || typeof wayland.activate !== 'function') continue
    var appId = desktopId(wayland.appId || (t.lastIpcObject && t.lastIpcObject.class))
    if (appId !== id) continue
    if (window) return null
    window = wayland
  }
  return window
}
function openMethod(player, players, toplevels) {
  if (!player) return ''
  if (player.canRaise && typeof player.raise === 'function') return 'raise'
  return playerWindow(player, players, toplevels) ? 'window' : ''
}
function openPlayer(player, players, toplevels) {
  var method = openMethod(player, players, toplevels)
  if (method === 'raise') player.raise()
  else if (method === 'window') playerWindow(player, players, toplevels).activate()
  else return false
  return true
}
function canAct(player, action) {
  if (!player || !player.canControl) return false
  if (action === 'previous') return !!player.canGoPrevious
  if (action === 'next') return !!player.canGoNext
  if (action === 'playPause') return player.isPlaying ? !!(player.canPause || player.canTogglePlaying) : !!(player.canPlay || player.canTogglePlaying)
  return false
}
function perform(player, action) {
  if (!canAct(player, action)) return false
  if (action === 'previous') player.previous()
  else if (action === 'next') player.next()
  else if (player.isPlaying && player.canPause) player.pause()
  else if (!player.isPlaying && player.canPlay) player.play()
  else player.togglePlaying()
  return true
}
function find(players, id) {
  var list = candidates(players)
  for (var i = 0; i < list.length; i++) if (key(list[i]) === id) return list[i]
  return null
}
// Snapshot only players already playing when the user presses Play. A player
// started externally later is not policed by Corner.
function beginHandoff(players, selected) {
  if (!selected || selected.isPlaying || !canAct(selected, 'playPause')) return null
  var waiting = [], selectedId = key(selected), list = candidates(players)
  if (!selectedId) return null
  for (var i = 0; i < list.length; i++) {
    var other = list[i], id = key(other)
    // A toggle can resume a player if its state changes before delivery.
    // Only the idempotent Pause operation is safe for other sessions.
    // Never pause an ambiguous MPD MPRIS bridge when starting native MPD (or
    // vice versa), as both may control the same MPD daemon (Section 7.3 / 13.1).
    if (!id || id === selectedId || !other.isPlaying || !other.canControl || !other.canPause) continue
    if (isMpdHandoffConflict(selected, other)) continue
    try {
      other.pause()
      waiting.push(id)
    } catch (e) { waiting.push(id) }
  }
  return { selected: selectedId, waiting: waiting }
}
function handoffStatus(players, handoff, expired) {
  if (!handoff || !find(players, handoff.selected)) return 'cancelled'
  for (var i = 0; i < handoff.waiting.length; i++) {
    var other = find(players, handoff.waiting[i])
    if (other && other.isPlaying) return expired ? 'timeout' : 'waiting'
  }
  return 'ready'
}
function playSelected(player) {
  if (!player || player.isPlaying) return !!player
  if (!player.canControl) return false
  if (player.canPlay) player.play()
  else if (player.canTogglePlaying) player.togglePlaying()
  else return false
  return true
}
function seek(player, fraction) {
  if (!player || !player.canControl || !player.canSeek || !player.positionSupported || !player.lengthSupported || !isFinite(player.length) || player.length <= 0 || !isFinite(fraction)) return false
  var target = Math.max(0, Math.min(1, fraction)) * player.length
  if (typeof player.seekTo === 'function') player.seekTo(target)
  else player.position = target
  return true
}
if (typeof module !== 'undefined') module.exports = { key: key, isMpdMprisCandidate: isMpdMprisCandidate, isMpdHandoffConflict: isMpdHandoffConflict, candidates: candidates, choose: choose, state: state, playerName: playerName, rows: rows, contains: contains, time: time, artUrl: artUrl, isLocalArtUrl: isLocalArtUrl, artworkRequestKey: artworkRequestKey, parseArtworkResult: parseArtworkResult, parseArtworkReply: parseArtworkReply, playerIconSpec: playerIconSpec, fileUrlFromPath: fileUrlFromPath, ARTWORK_MAX_URL_LENGTH: ARTWORK_MAX_URL_LENGTH, ARTWORK_MAX_REPLY_BYTES: ARTWORK_MAX_REPLY_BYTES, ARTWORK_REMOTE_TTL_MS: ARTWORK_REMOTE_TTL_MS, playerWindow: playerWindow, openMethod: openMethod, openPlayer: openPlayer, canAct: canAct, perform: perform, find: find, beginHandoff: beginHandoff, handoffStatus: handoffStatus, playSelected: playSelected, seek: seek }
