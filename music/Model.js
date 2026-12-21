.pragma library
// Pure JS models, normalizers, adapter helpers, and evidence-based mpd-mpris
// correlation logic for Corner v1.3.0 native MPD integration.

var NATIVE_MPD_KEY = 'corner.mpd.local'
var NATIVE_MPD_UNIQUE_ID = 'corner:mpd:local'
var RECONNECT_BACKOFF_MS = [1000, 2000, 4000, 8000, 15000]
var TEARDOWN_GRACE_MS = 2000
var WATCH_MAX_LINE_BYTES = 262144
var LENGTH_TOLERANCE_SEC = 1.5
var POSITION_TOLERANCE_SEC = 3.0
var DIVERGENCE_TOLERANCE_SEC = 2.0
var MAX_BATCH_URIS = 500
var QUEUE_PAGE_SIZE = 500
var LIBRARY_PAGE_SIZE = 200
var PLAYLIST_PAGE_SIZE = 200
var MAX_NON_WINDOWED_ITEMS = 2000
var SEARCH_DEBOUNCE_MS = 250
var MAX_BREADCRUMB_DEPTH = 16
var MAX_SCROLL_TABS = 7
var MAX_SEARCH_QUERY_LEN = 128
var MAX_PLAYLIST_NAME_LEN = 128
var MAX_MPD_IDENTIFIER_LEN = 4096
var PLAYLIST_FINGERPRINT_RE = /^[0-9a-f]{64}$/
var MUSIC_TABS = ['queue', 'artists', 'albums', 'folders', 'genres', 'playlists']
var LIBRARY_TABS = ['artists', 'albums', 'folders', 'genres']
var SESSION_VIEW_KEYS = ['queue', 'artists', 'albums', 'folders', 'genres', 'playlists', 'search']
var VALID_ARTIST_MODES = ['albumartist', 'artist_fallback', 'artist', 'dec06', 'untagged']
var ARTWORK_MAX_CONCURRENT = 2
var ARTWORK_MAX_CACHE_ENTRIES = 128
var ARTWORK_MAX_NEGATIVE_ENTRIES = 256
var ARTWORK_MAX_PENDING_REQUESTS = 24
var ARTWORK_MAX_RETRY_ENTRIES = 64
var ARTWORK_MAX_REPLY_BYTES = 4096
var ARTWORK_TRANSFER_TIMEOUT_SEC = 5
var ARTWORK_PROCESS_TIMEOUT_MS = 11000
var PERMANENT_ARTWORK_FAILURE_CODES = [
  'not_found',
  'unsupported',
  'unsupported_format',
  'size_limit',
  'dimensions_exceeded',
  'invalid_dimensions',
  'invalid_image',
  'invalid_png',
  'invalid_jpeg',
  'invalid_webp',
  'invalid_gif',
  'decode_failed',
  'invalid_thumbnail',
  'malformed_binary_framing',
  'inconsistent_size',
  'incomplete_transfer',
  'chunk_too_large',
  'too_many_chunks'
]

function sanitizeString(value, maxLen) {
  var s = value === undefined || value === null ? '' : String(value)
  s = s.replace(/[\x00-\x1f\x7f]/g, ' ').trim()
  var limit = typeof maxLen === 'number' && maxLen > 0 ? maxLen : 512
  if (s.length > limit) return s.substring(0, limit - 1) + '…'
  return s
}

// Validate an exact MPD operational identifier (artist, album, genre, folder, track URI)
// WITHOUT trimming, normalizing, or truncating it. Rejects control chars or oversize values.
function validateMpdIdentifier(value, maxLen) {
  if (typeof value !== 'string') return null
  var limit = typeof maxLen === 'number' && maxLen > 0 ? maxLen : MAX_MPD_IDENTIFIER_LEN
  if (value.length > limit) return null
  if (/[\x00\r\n]/.test(value)) return null
  return value
}

function normalizeArtistMode(mode) {
  return VALID_ARTIST_MODES.indexOf(mode) >= 0 ? mode : 'albumartist'
}

function finiteNumber(value, fallback) {
  var n = Number(value)
  return typeof value !== 'boolean' && value !== null && value !== '' && isFinite(n) ? n : fallback
}

function finiteInt(value, fallback) {
  var n = finiteNumber(value, NaN)
  return isFinite(n) ? Math.trunc(n) : fallback
}

function fallbackTitleFromUri(uri) {
  var s = String(uri || '').trim()
  if (!s) return ''
  // Strip fragment and query string first so stream credentials/tokens never display.
  var hashIdx = s.indexOf('#')
  if (hashIdx >= 0) s = s.substring(0, hashIdx)
  var queryIdx = s.indexOf('?')
  if (queryIdx >= 0) s = s.substring(0, queryIdx)
  s = s.trim()
  if (!s) return ''
  var schemeMatch = /^[A-Za-z][A-Za-z0-9+.-]*:\/\//.exec(s)
  if (schemeMatch) {
    var rest = s.substring(schemeMatch[0].length)
    var slashIdx = rest.indexOf('/')
    var authority = slashIdx >= 0 ? rest.substring(0, slashIdx) : rest
    var pathPart = slashIdx >= 0 ? rest.substring(slashIdx).replace(/\/+$/, '') : ''
    var atIdx = authority.lastIndexOf('@')
    var hostPart = atIdx >= 0 ? authority.substring(atIdx + 1) : authority
    if (hostPart.charAt(0) === '[') {
      var rbIdx = hostPart.indexOf(']')
      if (rbIdx >= 0) hostPart = hostPart.substring(0, rbIdx + 1)
    } else {
      var colonIdx = hostPart.indexOf(':')
      if (colonIdx >= 0) hostPart = hostPart.substring(0, colonIdx)
    }
    if (pathPart) {
      var pSlash = pathPart.lastIndexOf('/')
      var pBase = pSlash >= 0 ? pathPart.substring(pSlash + 1) : pathPart
      var pDot = pBase.lastIndexOf('.')
      if (pDot > 0) pBase = pBase.substring(0, pDot)
      return sanitizeString(pBase, 256)
    }
    return sanitizeString(hostPart, 256)
  }
  s = s.replace(/\/+$/, '')
  if (!s) return ''
  var slash = s.lastIndexOf('/')
  var base
  if (slash >= 0) {
    base = s.substring(slash + 1)
  } else {
    var bareAt = s.lastIndexOf('@')
    base = bareAt >= 0 ? s.substring(bareAt + 1) : s
  }
  var dot = base.lastIndexOf('.')
  if (dot > 0) base = base.substring(0, dot)
  return sanitizeString(base, 256)
}

function emptyStatus() {
  return {
    connected: false,
    available: false,
    endpointId: '',
    endpointLabel: '',
    protocolVersion: '',
    state: 'stop',
    volume: -1,
    volumeSupported: false,
    repeat: false,
    random: false,
    single: '0',
    consume: '0',
    playlistVersion: -1,
    playlistLength: 0,
    songPos: -1,
    songId: -1,
    elapsed: 0,
    duration: 0,
    updatingDb: 0,
    error: ''
  }
}

function emptySong() {
  return {
    id: -1,
    pos: -1,
    prio: 0,
    uri: '',
    title: '',
    artist: '',
    albumArtist: '',
    album: '',
    track: '',
    disc: '',
    duration: 0
  }
}

function normalizeEndpoint(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  var id = sanitizeString(raw.id, 512)
  if (!id) return null
  var kind = raw.kind === 'unix' || raw.kind === 'tcp' ? raw.kind : ''
  if (!kind) {
    if (id.indexOf('unix:') === 0) kind = 'unix'
    else if (id.indexOf('tcp:') === 0) kind = 'tcp'
    else return null
  }
  var label = sanitizeString(raw.label, 128) || (kind === 'unix' ? 'Local socket' : id.substring(4))
  return { id: id, kind: kind, label: label }
}

function normalizeCapabilities(raw) {
  var out = {}
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return out
  var keys = Object.keys(raw)
  for (var i = 0; i < keys.length && i < 128; i++) {
    var k = keys[i]
    if (/^[A-Za-z][A-Za-z0-9_]{0,63}$/.test(k)) {
      out[k] = !!raw[k]
    }
  }
  return out
}

function normalizeModeTriState(value) {
  if (value === 'oneshot') return 'oneshot'
  if (value === '1' || value === 1 || value === true) return '1'
  return '0'
}

function normalizeStatus(raw, extra) {
  var base = emptyStatus()
  var src = raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : {}
  var meta = extra && typeof extra === 'object' ? extra : {}

  var rawState = String(src.state || 'stop').toLowerCase()
  base.state = rawState === 'play' || rawState === 'pause' ? rawState : 'stop'
  var vol = finiteInt(src.volume, -1)
  base.volume = vol >= 0 && vol <= 100 ? vol : -1
  var setvolAllowed = meta.setvolSupported !== undefined ? !!meta.setvolSupported : !!src.volumeSupported
  base.volumeSupported = setvolAllowed && base.volume >= 0
  base.repeat = !!src.repeat
  base.random = !!src.random
  base.single = normalizeModeTriState(src.single)
  base.consume = normalizeModeTriState(src.consume)
  base.playlistVersion = finiteInt(src.playlistVersion, -1)
  base.playlistLength = Math.max(0, finiteInt(src.playlistLength, 0))
  base.songPos = finiteInt(src.songPos, -1)
  base.songId = finiteInt(src.songId, -1)
  base.elapsed = Math.max(0, finiteNumber(src.elapsed, 0))
  base.duration = Math.max(0, finiteNumber(src.duration, 0))
  base.updatingDb = Math.max(0, finiteInt(src.updatingDb, 0))
  base.error = sanitizeString(src.error, 240)

  base.connected = meta.connected !== undefined ? !!meta.connected : !!src.connected
  base.available = meta.available !== undefined ? !!meta.available : (base.connected || !!src.available)
  base.endpointId = sanitizeString(meta.endpointId !== undefined ? meta.endpointId : src.endpointId, 512)
  base.endpointLabel = sanitizeString(meta.endpointLabel !== undefined ? meta.endpointLabel : src.endpointLabel, 128)
  base.protocolVersion = sanitizeString(meta.protocolVersion !== undefined ? meta.protocolVersion : src.protocolVersion, 32)
  return base
}

function normalizeSong(raw) {
  var base = emptySong()
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return base
  base.id = finiteInt(raw.id, -1)
  base.pos = finiteInt(raw.pos, -1)
  base.prio = Math.max(0, Math.min(255, finiteInt(raw.prio, 0)))
  var exactUri = raw.uri !== undefined && raw.uri !== null ? validateMpdIdentifier(String(raw.uri), MAX_MPD_IDENTIFIER_LEN) : ''
  base.uri = exactUri !== null ? exactUri : ''
  base.title = sanitizeString(raw.title, 256) || fallbackTitleFromUri(base.uri)
  base.artist = sanitizeString(raw.artist, 256)
  base.albumArtist = sanitizeString(raw.albumArtist, 256)
  base.album = sanitizeString(raw.album, 256)
  base.track = sanitizeString(raw.track, 32)
  base.disc = sanitizeString(raw.disc, 32)
  base.duration = Math.max(0, finiteNumber(raw.duration, 0))
  return base
}

function normalizeQueue(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  var rawItems = Array.isArray(raw.items) ? raw.items : []
  var limit = Math.min(rawItems.length, QUEUE_PAGE_SIZE)
  var items = []
  for (var i = 0; i < limit; i++) {
    var song = normalizeSong(rawItems[i])
    if (song.uri || song.id >= 0) items.push(song)
  }
  var totalLength = Math.max(0, finiteInt(raw.totalLength, items.length))
  var start = Math.max(0, finiteInt(raw.start, 0))
  var end = Math.max(start, finiteInt(raw.end, start + items.length))
  return {
    playlistVersion: finiteInt(raw.playlistVersion, -1),
    totalLength: totalLength,
    start: start,
    end: end,
    hasMore: raw.hasMore === true || end < totalLength,
    items: items
  }
}

function normalizeLibraryItem(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  var kind = sanitizeString(raw.kind, 24)
  if (['artist', 'album', 'genre', 'folder', 'track', 'all_tracks'].indexOf(kind) < 0) return null

  function optExact(v) {
    if (v === undefined || v === null || v === '') return ''
    return validateMpdIdentifier(String(v), MAX_MPD_IDENTIFIER_LEN)
  }

  var uri = optExact(raw.uri)
  var rawVal = optExact(raw.value)
  var rawName = optExact(raw.name)
  var exactArtist = optExact(raw.artist)
  var exactAlbumArtist = optExact(raw.albumArtist)
  var exactAlbum = optExact(raw.album)
  var exactGenre = optExact(raw.genre)
  if (uri === null || rawVal === null || rawName === null || exactArtist === null || exactAlbumArtist === null || exactAlbum === null || exactGenre === null) {
    return null
  }

  var opValue = ''
  if (kind === 'artist') opValue = rawVal || exactArtist || rawName
  else if (kind === 'album') opValue = rawVal || exactAlbum || rawName
  else if (kind === 'genre') opValue = rawVal || exactGenre || rawName
  else if (kind === 'folder') opValue = uri || rawVal
  else if (kind === 'track') opValue = uri || rawVal
  else if (kind === 'all_tracks') opValue = 'all'

  if (!opValue) return null

  var displayName = sanitizeString(
    kind === 'track'
      ? (rawName || raw.title || fallbackTitleFromUri(uri) || 'Unknown track')
      : (rawName || raw.title || exactAlbum || exactArtist || exactGenre || fallbackTitleFromUri(uri) || opValue),
    256
  )
  var artistMode = normalizeArtistMode(raw.artistMode)
  return {
    kind: kind,
    // Exact operational identifiers (NEVER truncated, NEVER trimmed)
    value: opValue,
    uri: uri,
    artist: exactArtist,
    albumArtist: exactAlbumArtist,
    album: exactAlbum,
    genre: exactGenre,
    artistMode: artistMode,
    // Display-only formatted strings (sanitized/bounded for UI rendering only)
    name: displayName,
    displayName: displayName,
    title: sanitizeString(raw.title, 256),
    displayArtist: sanitizeString(exactArtist, 256),
    displayAlbumArtist: sanitizeString(exactAlbumArtist, 256),
    displayAlbum: sanitizeString(exactAlbum, 256),
    displayGenre: sanitizeString(exactGenre, 128),
    track: sanitizeString(raw.track, 32),
    disc: sanitizeString(raw.disc, 16),
    duration: Math.max(0, finiteNumber(raw.duration, 0))
  }
}

function normalizeBrowseResult(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  var tab = sanitizeString(raw.tab, 24)
  if (LIBRARY_TABS.indexOf(tab) < 0) return null
  var rawItems = Array.isArray(raw.items) ? raw.items : []
  var cap = Math.min(rawItems.length, MAX_NON_WINDOWED_ITEMS + 1)
  var items = []
  for (var i = 0; i < cap; i++) {
    var item = normalizeLibraryItem(rawItems[i])
    if (item) items.push(item)
  }
  var start = Math.max(0, finiteInt(raw.start, 0))
  var end = Math.max(start, finiteInt(raw.end, start + items.length))
  return {
    tab: tab,
    viewKind: sanitizeString(raw.viewKind, 24) || tab,
    items: items,
    start: start,
    end: end,
    hasMore: raw.hasMore === true,
    truncated: raw.truncated === true,
    overflowReason: sanitizeString(raw.overflowReason, 32),
    warning: sanitizeString(raw.warning, 240),
    windowed: raw.windowed === true
  }
}

function normalizeSearchResult(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  var rawTracks = Array.isArray(raw.tracks) ? raw.tracks : []
  var rawArtists = Array.isArray(raw.artists) ? raw.artists : []
  var rawAlbums = Array.isArray(raw.albums) ? raw.albums : []
  var tracks = []
  var artists = []
  var albums = []
  var tCap = Math.min(rawTracks.length, MAX_BATCH_URIS)
  for (var i = 0; i < tCap; i++) {
    var t = normalizeLibraryItem(rawTracks[i])
    if (t) tracks.push(t)
  }
  var aCap = Math.min(rawArtists.length, 100)
  for (var j = 0; j < aCap; j++) {
    var a = normalizeLibraryItem(rawArtists[j])
    if (a) artists.push(a)
  }
  var alCap = Math.min(rawAlbums.length, 100)
  for (var k = 0; k < alCap; k++) {
    var al = normalizeLibraryItem(rawAlbums[k])
    if (al) albums.push(al)
  }
  var start = Math.max(0, finiteInt(raw.start, 0))
  var end = Math.max(start, finiteInt(raw.end, start + tracks.length))
  return {
    query: sanitizeString(raw.query, MAX_SEARCH_QUERY_LEN),
    tracks: tracks,
    artists: artists,
    albums: albums,
    start: start,
    end: end,
    hasMore: raw.hasMore === true,
    truncated: raw.truncated === true,
    warning: sanitizeString(raw.warning, 240)
  }
}

function validateExistingPlaylistName(rawName) {
  if (typeof rawName !== 'string' || rawName.length === 0) return null
  if (rawName.length > MAX_MPD_IDENTIFIER_LEN) return null
  if (/[\x00\r\n]/.test(rawName)) return null
  if (rawName.indexOf('/') >= 0 || rawName.indexOf('\\') >= 0) return null
  if (rawName === '.' || rawName === '..') return null
  return rawName
}

function validatePlaylistFingerprint(rawFp) {
  if (typeof rawFp !== 'string') return ''
  return PLAYLIST_FINGERPRINT_RE.test(rawFp) ? rawFp : ''
}

function normalizePlaylistSummary(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  var exactName = validateExistingPlaylistName(raw.name !== undefined && raw.name !== null ? String(raw.name) : '')
  if (!exactName) return null
  var displayName = sanitizeString(raw.displayName || exactName, 256) || sanitizeString(exactName, 256)
  return {
    kind: 'playlist',
    name: exactName,
    value: exactName,
    displayName: displayName,
    lastModified: sanitizeString(raw.lastModified, 64)
  }
}

function normalizePlaylistsResult(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  var rawItems = Array.isArray(raw.items) ? raw.items : []
  var cap = Math.min(rawItems.length, MAX_NON_WINDOWED_ITEMS + 1)
  var items = []
  for (var i = 0; i < cap; i++) {
    var pl = normalizePlaylistSummary(rawItems[i])
    if (pl) items.push(pl)
  }
  var start = Math.max(0, finiteInt(raw.start, 0))
  var end = Math.max(start, finiteInt(raw.end, start + items.length))
  return {
    items: items,
    start: start,
    end: end,
    hasMore: raw.hasMore === true,
    truncated: raw.truncated === true,
    overflowReason: sanitizeString(raw.overflowReason, 32),
    warning: sanitizeString(raw.warning, 240),
    windowed: raw.windowed === true
  }
}

function normalizePlaylistTrack(raw, fallbackPos) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  var exactUri = raw.uri !== undefined && raw.uri !== null ? validateMpdIdentifier(String(raw.uri), MAX_MPD_IDENTIFIER_LEN) : null
  if (!exactUri) return null
  var pos = finiteInt(raw.pos, fallbackPos !== undefined ? fallbackPos : -1)
  var artist = sanitizeString(raw.artist, 256)
  var albumArtist = sanitizeString(raw.albumArtist, 256)
  var album = sanitizeString(raw.album, 256)
  var title = sanitizeString(raw.title, 256) || fallbackTitleFromUri(exactUri)
  return {
    kind: 'playlist_track',
    pos: pos,
    uri: exactUri,
    title: title,
    displayName: title,
    artist: artist,
    albumArtist: albumArtist,
    album: album,
    displayArtist: artist,
    displayAlbumArtist: albumArtist,
    displayAlbum: album,
    track: sanitizeString(raw.track, 32),
    disc: sanitizeString(raw.disc, 16),
    duration: Math.max(0, finiteNumber(raw.duration, 0))
  }
}

function normalizePlaylistDetailResult(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  var exactName = validateExistingPlaylistName(raw.name !== undefined && raw.name !== null ? String(raw.name) : '')
  if (!exactName) return null
  var start = Math.max(0, finiteInt(raw.start, 0))
  var rawItems = Array.isArray(raw.items) ? raw.items : []
  var cap = Math.min(rawItems.length, MAX_BATCH_URIS)
  var items = []
  for (var i = 0; i < cap; i++) {
    var tr = normalizePlaylistTrack(rawItems[i], start + i)
    if (tr) items.push(tr)
  }
  var end = Math.max(start, finiteInt(raw.end, start + items.length))
  var fp = validatePlaylistFingerprint(raw.fingerprint)
  var verifiable = raw.verifiable === true && fp !== ''
  return {
    name: exactName,
    displayName: sanitizeString(raw.displayName || exactName, 256) || sanitizeString(exactName, 256),
    items: items,
    start: start,
    end: end,
    totalLength: finiteInt(raw.totalLength, -1),
    hasMore: raw.hasMore === true,
    truncated: raw.truncated === true,
    overflowReason: sanitizeString(raw.overflowReason, 32),
    warning: sanitizeString(raw.warning, 240),
    windowed: raw.windowed === true,
    fingerprint: fp,
    verifiable: verifiable,
    editDisabledReason: sanitizeString(raw.editDisabledReason, 240)
  }
}

function normalizeOutputs(raw) {
  if (!Array.isArray(raw)) return []
  var out = []
  var limit = Math.min(raw.length, 64)
  for (var i = 0; i < limit; i++) {
    var item = raw[i]
    if (!item || typeof item !== 'object' || Array.isArray(item)) continue
    var id = finiteInt(item.id, -1)
    if (id < 0) continue
    out.push({
      id: id,
      name: sanitizeString(item.name, 128) || ('Output ' + id),
      plugin: sanitizeString(item.plugin, 64),
      enabled: !!item.enabled
    })
  }
  return out
}

function parseWatchEvent(rawLine) {
  if (typeof rawLine !== 'string' || !rawLine || rawLine.length > WATCH_MAX_LINE_BYTES) return null
  var parsed
  try { parsed = JSON.parse(rawLine) } catch (e) { return null }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null
  var type = String(parsed.type || '')
  if (type !== 'snapshot' && type !== 'changed' && type !== 'disconnected' && type !== 'error') return null
  var hasStatus = Object.prototype.hasOwnProperty.call(parsed, 'status')
  var hasCurrentSong = Object.prototype.hasOwnProperty.call(parsed, 'currentSong')
  return {
    type: type,
    endpoint: normalizeEndpoint(parsed.endpoint),
    connectionGeneration: finiteInt(parsed.connectionGeneration, -1),
    protocolVersion: sanitizeString(parsed.protocolVersion, 32),
    capabilities: parsed.capabilities ? normalizeCapabilities(parsed.capabilities) : null,
    tagtypes: Array.isArray(parsed.tagtypes) ? parsed.tagtypes.slice(0, 64).map(function(t) { return sanitizeString(t, 64) }) : null,
    subsystems: Array.isArray(parsed.subsystems) ? parsed.subsystems.slice(0, 32).map(function(s) { return sanitizeString(s, 32) }) : [],
    hasStatus: hasStatus,
    status: hasStatus && parsed.status && typeof parsed.status === 'object' && !Array.isArray(parsed.status) ? parsed.status : null,
    hasCurrentSong: hasCurrentSong,
    currentSong: hasCurrentSong && parsed.currentSong && typeof parsed.currentSong === 'object' && !Array.isArray(parsed.currentSong) ? parsed.currentSong : null,
    outputs: Array.isArray(parsed.outputs) ? normalizeOutputs(parsed.outputs) : null,
    code: sanitizeString(parsed.code, 64),
    error: sanitizeString(parsed.error, 240)
  }
}

function parseRpcResult(rawText) {
  if (typeof rawText !== 'string' || !rawText || rawText.length > 2 * 1024 * 1024) return null
  var parsed
  try { parsed = JSON.parse(rawText) } catch (e) { return null }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null
  var outcome = String(parsed.outcome || (parsed.ok ? 'ok' : 'failed'))
  if (outcome !== 'ok' && outcome !== 'failed' && outcome !== 'partial' && outcome !== 'unknown') {
    outcome = parsed.ok ? 'ok' : 'unknown'
  }
  var hasStatus = Object.prototype.hasOwnProperty.call(parsed, 'status')
  var hasCurrentSong = Object.prototype.hasOwnProperty.call(parsed, 'currentSong')
  var insertedIds = []
  if (Array.isArray(parsed.insertedIds)) {
    var idLim = Math.min(parsed.insertedIds.length, MAX_BATCH_URIS)
    for (var ii = 0; ii < idLim; ii++) {
      var sid = finiteInt(parsed.insertedIds[ii], -1)
      if (sid >= 0) insertedIds.push(sid)
    }
  }
  var assignedPriorities = []
  if (Array.isArray(parsed.assignedPriorities)) {
    var pLim = Math.min(parsed.assignedPriorities.length, MAX_BATCH_URIS)
    for (var pi = 0; pi < pLim; pi++) {
      var pr = finiteInt(parsed.assignedPriorities[pi], -1)
      if (pr >= 0 && pr <= 255) assignedPriorities.push(pr)
    }
  }
  return {
    ok: parsed.ok === true,
    outcome: outcome,
    code: sanitizeString(parsed.code, 64),
    ackCode: finiteInt(parsed.ackCode, -1),
    error: sanitizeString(parsed.error, 240),
    endpoint: normalizeEndpoint(parsed.endpoint),
    connectionGeneration: finiteInt(parsed.connectionGeneration, -1),
    protocolVersion: sanitizeString(parsed.protocolVersion, 32),
    capabilities: parsed.capabilities ? normalizeCapabilities(parsed.capabilities) : null,
    hasStatus: hasStatus,
    status: hasStatus && parsed.status && typeof parsed.status === 'object' && !Array.isArray(parsed.status) ? parsed.status : null,
    hasCurrentSong: hasCurrentSong,
    currentSong: hasCurrentSong && parsed.currentSong && typeof parsed.currentSong === 'object' && !Array.isArray(parsed.currentSong) ? parsed.currentSong : null,
    outputs: Array.isArray(parsed.outputs) ? normalizeOutputs(parsed.outputs) : null,
    queue: parsed.queue ? normalizeQueue(parsed.queue) : null,
    browse: parsed.browse ? normalizeBrowseResult(parsed.browse) : null,
    search: parsed.search ? normalizeSearchResult(parsed.search) : null,
    playlists: parsed.playlists ? normalizePlaylistsResult(parsed.playlists) : null,
    playlistDetail: parsed.playlistDetail ? normalizePlaylistDetailResult(parsed.playlistDetail) : null,
    completedCount: finiteInt(parsed.completedCount, 0),
    failedIndex: parsed.failedIndex !== undefined && parsed.failedIndex !== null ? finiteInt(parsed.failedIndex, -1) : -1,
    insertedIds: insertedIds,
    canReplace: parsed.canReplace === true,
    playlistName: (function() {
      if (parsed.playlistName === undefined || parsed.playlistName === null) return ''
      var exact = validateExistingPlaylistName(String(parsed.playlistName))
      return exact !== null ? exact : sanitizeString(parsed.playlistName, MAX_PLAYLIST_NAME_LEN)
    })(),
    oldName: (function() {
      if (parsed.oldName === undefined || parsed.oldName === null) return ''
      var exact = validateExistingPlaylistName(String(parsed.oldName))
      return exact !== null ? exact : sanitizeString(parsed.oldName, MAX_PLAYLIST_NAME_LEN)
    })(),
    replaced: parsed.replaced === true,
    created: parsed.created === true,
    method: sanitizeString(parsed.method, 32),
    tempPlaylistName: sanitizeString(parsed.tempPlaylistName, MAX_PLAYLIST_NAME_LEN),
    tempCleaned: parsed.tempCleaned === true,
    addedCount: finiteInt(parsed.addedCount, 0),
    fromPos: finiteInt(parsed.fromPos, -1),
    toPos: finiteInt(parsed.toPos, -1),
    removedPos: finiteInt(parsed.removedPos, -1),
    prioidSupported: parsed.prioidSupported !== false,
    priorityCeilingReached: parsed.priorityCeilingReached === true,
    priorityScanIncomplete: parsed.priorityScanIncomplete === true,
    strictOrderGuaranteed: parsed.strictOrderGuaranteed !== false,
    shufflePriorityStatus: sanitizeString(parsed.shufflePriorityStatus, 32),
    warning: sanitizeString(parsed.warning, 240),
    assignedPriorities: assignedPriorities,
    busName: sanitizeString(parsed.busName, 160),
    bridgeOwner: sanitizeString(parsed.bridgeOwner, 128),
    bridgeMatch: sanitizeString(parsed.bridgeMatch, 32),
    retrySafe: parsed.retrySafe === true
  }
}

function backoffDelayMs(attempt, schedule) {
  var table = Array.isArray(schedule) && schedule.length > 0 ? schedule : RECONNECT_BACKOFF_MS
  var idx = Math.max(0, finiteInt(attempt, 0))
  if (idx >= table.length) idx = table.length - 1
  return Math.max(50, finiteInt(table[idx], 1000))
}

function mpdPlaybackState(state) {
  if (state === 'play') return 1
  if (state === 'pause') return 2
  return 0
}

function mpdDisplayTitle(status, song) {
  if (song && song.id >= 0) {
    return song.title || fallbackTitleFromUri(song.uri) || 'Unknown track'
  }
  return 'Music Player Daemon'
}

function mpdDisplayArtist(status, song) {
  if (song && song.id >= 0) {
    return song.artist || song.albumArtist || 'Unknown artist'
  }
  var len = status ? Math.max(0, finiteInt(status.playlistLength, 0)) : 0
  if (len > 0) return 'Stopped · ' + len + ' in queue'
  return 'Queue is empty · Open library'
}

function mpdPlayCommand(status) {
  if (!status || !status.connected) return null
  if (status.state === 'pause') return ['pause', '0']
  if (status.state === 'stop' && status.playlistLength > 0) return ['play']
  return null
}

function formatSeekSeconds(seconds, duration) {
  var s = finiteNumber(seconds, NaN)
  if (!isFinite(s) || s < 0) return null
  var maxDur = finiteNumber(duration, 0)
  var clamped = maxDur > 0 ? Math.max(0, Math.min(maxDur, s)) : Math.max(0, s)
  return clamped.toFixed(3)
}

// ---------------------------------------------------------------------------
// Evidence-based mpd-mpris correlation & deduplication (REQ-MPD-07, Sec 7.3)
// ---------------------------------------------------------------------------

function playerKey(player) {
  return player ? String(player.dbusName || player.uniqueId || '') : ''
}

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

function parseCornerEndpointId(endpointId) {
  var s = String(endpointId || '').trim()
  if (!s) return null
  if (s.indexOf('unix:') === 0) {
    var path = s.substring(5)
    return path.charAt(0) === '/' ? { kind: 'unix', path: path } : null
  }
  if (s.indexOf('tcp:') === 0) {
    var rest = s.substring(4)
    var m6 = /^\[([0-9a-fA-F:]+)\]:(\d+)$/.exec(rest)
    if (m6) return { kind: 'tcp', host: m6[1].toLowerCase(), port: parseInt(m6[2], 10) }
    var m4 = /^([^:\s]+):(\d+)$/.exec(rest)
    if (m4) return { kind: 'tcp', host: m4[1].toLowerCase(), port: parseInt(m4[2], 10) }
  }
  return null
}

function parseMpdMprisIdentityEndpoint(identity) {
  var s = String(identity || '').trim()
  var m = /^MPD on (.+)$/i.exec(s)
  if (!m) return null
  var target = m[1].trim()
  if (!target) return null
  if (target.charAt(0) === '/') {
    return { kind: 'unix', path: target }
  }
  var m6 = /^\[([0-9a-fA-F:]+)\]:(\d+)$/.exec(target)
  if (m6) return { kind: 'tcp', host: m6[1].toLowerCase(), port: parseInt(m6[2], 10) }
  var m6bare = /^([0-9a-fA-F:]*:[0-9a-fA-F:]+):(\d+)$/.exec(target)
  if (m6bare) return { kind: 'tcp', host: m6bare[1].toLowerCase(), port: parseInt(m6bare[2], 10) }
  var m4 = /^([^:\s]+):(\d+)$/.exec(target)
  if (m4) return { kind: 'tcp', host: m4[1].toLowerCase(), port: parseInt(m4[2], 10) }
  return null
}

function compareEndpointIdentity(mprisIdentity, cornerEndpointId) {
  var epA = parseMpdMprisIdentityEndpoint(mprisIdentity)
  var epB = parseCornerEndpointId(cornerEndpointId)
  if (!epA || !epB) return 'unknown'
  if (epA.kind !== epB.kind) return 'mismatch'
  if (epA.kind === 'unix') {
    return epA.path === epB.path ? 'exact' : 'mismatch'
  }
  if (epA.port !== epB.port) return 'mismatch'
  if (epA.host === epB.host) return 'exact'
  var loopbackA = epA.host === '127.0.0.1' || epA.host === '::1'
  var loopbackB = epB.host === '127.0.0.1' || epB.host === '::1'
  // `localhost` does not conclusively identify 127.0.0.1 vs ::1; treat as
  // ambiguous rather than a confirmed match (Section 13.1).
  if ((epA.host === 'localhost' && loopbackB) || (epB.host === 'localhost' && loopbackA)) {
    return 'ambiguous_loopback'
  }
  return 'mismatch'
}

function extractMprisTrackIdSongId(player) {
  var meta = player && player.metadata
  if (!meta || typeof meta !== 'object') return -1
  var raw = meta['mpris:trackid']
  if (typeof raw !== 'string' || !raw) return -1
  if (/NoTrack$/i.test(raw)) return -1
  var m = /\/org\/mpd\/Tracks\/(\d+)$/i.exec(raw) || /\/(\d+)$/.exec(raw)
  return m ? parseInt(m[1], 10) : -1
}

function normalizeCompareText(value) {
  return String(value || '').trim().toLowerCase()
}

function trackCorroborates(player, currentSong) {
  if (!player || !currentSong || currentSong.id < 0) {
    return { matched: false, contradicted: true }
  }
  var signals = 0
  var trackSongId = extractMprisTrackIdSongId(player)
  if (trackSongId >= 0) {
    if (trackSongId !== currentSong.id) return { matched: false, contradicted: true }
    signals += 1
  }

  var meta = player.metadata && typeof player.metadata === 'object' ? player.metadata : {}
  var xesamUrl = typeof meta['xesam:url'] === 'string' ? meta['xesam:url'].trim() : ''
  if (xesamUrl && currentSong.uri) {
    var decodedUrl = xesamUrl
    try { decodedUrl = decodeURIComponent(xesamUrl) } catch (e) {}
    if (decodedUrl.endsWith(currentSong.uri) || xesamUrl.endsWith(currentSong.uri)) {
      signals += 1
    } else {
      return { matched: false, contradicted: true }
    }
  }

  var pTitle = normalizeCompareText(player.trackTitle)
  var sTitle = normalizeCompareText(currentSong.title)
  var sUri = normalizeCompareText(currentSong.uri)
  var sFallback = normalizeCompareText(fallbackTitleFromUri(currentSong.uri))
  if (pTitle) {
    if ((sTitle && pTitle === sTitle) || (sUri && pTitle === sUri) || (sFallback && pTitle === sFallback)) {
      signals += 1
    } else if (sTitle || sUri) {
      return { matched: false, contradicted: true }
    }
  }

  var pArtist = normalizeCompareText(player.trackArtist)
  var sArtist = normalizeCompareText(currentSong.artist || currentSong.albumArtist)
  if (pArtist && pArtist !== 'unknown artist' && sArtist) {
    if (pArtist === sArtist) signals += 1
    else return { matched: false, contradicted: true }
  }

  var pAlbum = normalizeCompareText(player.trackAlbum)
  var sAlbum = normalizeCompareText(currentSong.album)
  if (pAlbum && sAlbum) {
    if (pAlbum === sAlbum) signals += 1
    else return { matched: false, contradicted: true }
  }

  return { matched: signals > 0, contradicted: false }
}

function durationCorroborates(player, status) {
  if (!player || !status) return false
  var mpdDuration = finiteNumber(status.duration, 0)
  if (player.lengthSupported && isFinite(player.length) && player.length > 0 && mpdDuration > 0) {
    if (Math.abs(player.length - mpdDuration) > LENGTH_TOLERANCE_SEC) {
      return false
    }
  }
  return true
}

function timingCorroborates(player, status, posToleranceSec, effectiveElapsedSec) {
  if (!player || !status) return { matched: false, diverged: true }
  var tol = typeof posToleranceSec === 'number' && isFinite(posToleranceSec) ? posToleranceSec : POSITION_TOLERANCE_SEC
  if (!durationCorroborates(player, status)) {
    return { matched: false, diverged: true }
  }
  var mpdElapsed = (typeof effectiveElapsedSec === 'number' && isFinite(effectiveElapsedSec) && effectiveElapsedSec >= 0)
    ? effectiveElapsedSec
    : finiteNumber(status.elapsed, -1)
  if (player.positionSupported && isFinite(player.position) && player.position >= 0 && mpdElapsed >= 0) {
    if (Math.abs(player.position - mpdElapsed) > tol) {
      return { matched: false, diverged: true }
    }
  }
  return { matched: true, diverged: false }
}

function playbackStateMatches(player, mpdState) {
  if (!player) return false
  if (mpdState === 'play') return !!player.isPlaying
  if (mpdState === 'pause') return !player.isPlaying && player.playbackState === 2
  return !player.isPlaying && player.playbackState !== 2
}

function toPlayerList(mprisPlayers) {
  var out = []
  if (!mprisPlayers || typeof mprisPlayers.length !== 'number') return out
  var len = Math.max(0, Math.min(256, Math.floor(mprisPlayers.length)))
  for (var i = 0; i < len; i++) {
    if (mprisPlayers[i]) out.push(mprisPlayers[i])
  }
  return out
}

function evaluateMpdMprisCorrelation(mprisPlayers, mpdStatus, mpdSong, endpointId, generation, enabled, prevLatch, effectiveElapsedSec, verifiedBridgeMatches, bridgeInstanceTokens) {
  var list = toPlayerList(mprisPlayers)
  if (!enabled) {
    return { suppressedKey: '', latch: null, state: 'disabled', ambiguousKeys: [] }
  }
  if (!mpdStatus || !mpdStatus.connected || !endpointId || finiteInt(generation, 0) <= 0) {
    return { suppressedKey: '', latch: null, state: 'disconnected', ambiguousKeys: [] }
  }

  var mpdCandidates = []
  for (var i = 0; i < list.length; i++) {
    if (isMpdMprisCandidate(list[i])) mpdCandidates.push(list[i])
  }
  if (mpdCandidates.length === 0) {
    return { suppressedKey: '', latch: null, state: 'no_candidate', ambiguousKeys: [] }
  }

  var candidateKeys = mpdCandidates.map(playerKey)

  // Multiple MPD MPRIS bridges are always ambiguous: clear any latch and preserve all.
  if (mpdCandidates.length > 1) {
    return { suppressedKey: '', latch: null, state: 'ambiguous', ambiguousKeys: candidateKeys }
  }

  var cand = mpdCandidates[0]
  var candKey = playerKey(cand)
  var curInstanceToken = (bridgeInstanceTokens && typeof bridgeInstanceTokens === 'object' && !Array.isArray(bridgeInstanceTokens))
    ? String(bridgeInstanceTokens[candKey] || '')
    : ''
  var epMatch = compareEndpointIdentity(cand.identity, endpointId)
  var verified = ''
  var verifiedOwner = ''
  if (verifiedBridgeMatches && typeof verifiedBridgeMatches === 'object' && !Array.isArray(verifiedBridgeMatches)) {
    var rawRec = verifiedBridgeMatches[candKey]
    if (typeof rawRec === 'string') {
      verified = rawRec
    } else if (rawRec && typeof rawRec === 'object' && !Array.isArray(rawRec)) {
      var epOk = !rawRec.endpointId || rawRec.endpointId === endpointId
      var genOk = !rawRec.generation || finiteInt(rawRec.generation, -1) === generation
      var tokOk = !curInstanceToken || String(rawRec.instanceToken || '') === curInstanceToken
      if (epOk && genOk && tokOk) {
        verified = String(rawRec.match || '')
        verifiedOwner = String(rawRec.bridgeOwner || '')
      }
    }
  }

  // Kernel-verified distinct daemon/endpoint always preserves both entries.
  if (verified === 'mismatch') {
    return { suppressedKey: '', latch: null, state: 'unmatched', ambiguousKeys: [candKey] }
  }

  var sameProcessVerified = verified === 'same_process'
  if (sameProcessVerified) {
    epMatch = 'exact'
  } else if (verified === 'exact_endpoint' && (epMatch === 'unknown' || epMatch === 'ambiguous_loopback')) {
    epMatch = 'exact'
  }

  // Check active connection- and bridge-instance-scoped latch first (prevents flicker on Stop).
  var hasValidLatch = !!(
    prevLatch &&
    typeof prevLatch === 'object' &&
    prevLatch.dbusName === candKey &&
    prevLatch.endpointId === endpointId &&
    prevLatch.generation === generation &&
    (!curInstanceToken || String(prevLatch.instanceToken || '') === curInstanceToken) &&
    (!verifiedOwner || !prevLatch.bridgeOwner || prevLatch.bridgeOwner === verifiedOwner)
  )
  if (hasValidLatch) {
    var latchBroken = false
    if (epMatch !== 'exact') {
      latchBroken = true
    } else if (!playbackStateMatches(cand, mpdStatus.state)) {
      latchBroken = true
    } else if (mpdStatus.state === 'play' || mpdStatus.state === 'pause') {
      var latchedTrack = trackCorroborates(cand, mpdSong)
      if (!latchedTrack.matched || latchedTrack.contradicted) {
        latchBroken = true
      } else if (sameProcessVerified) {
        if (!durationCorroborates(cand, mpdStatus)) latchBroken = true
      } else {
        var latchedTiming = timingCorroborates(cand, mpdStatus, DIVERGENCE_TOLERANCE_SEC, effectiveElapsedSec)
        if (latchedTiming.diverged) latchBroken = true
      }
    }
    if (!latchBroken) {
      return { suppressedKey: candKey, latch: prevLatch, state: 'matched', ambiguousKeys: [] }
    }
    return { suppressedKey: '', latch: null, state: 'unmatched', ambiguousKeys: [candKey] }
  }

  // Kernel-verified same MPD daemon process can safely correlate even from cold-start Stopped
  // once playback state agrees (single bridge candidate proven connected to the exact daemon PID).
  if (sameProcessVerified && mpdStatus.state === 'stop') {
    if (!playbackStateMatches(cand, 'stop')) {
      return { suppressedKey: '', latch: null, state: 'unmatched', ambiguousKeys: [candKey] }
    }
    return {
      suppressedKey: candKey,
      latch: {
        dbusName: candKey,
        endpointId: endpointId,
        generation: generation,
        instanceToken: curInstanceToken,
        bridgeOwner: verifiedOwner
      },
      state: 'matched',
      ambiguousKeys: []
    }
  }

  // Fresh positive correlation without kernel PID proof requires active playback or pause
  // (never cold-start Stopped).
  if (mpdStatus.state !== 'play' && mpdStatus.state !== 'pause') {
    return { suppressedKey: '', latch: null, state: 'ambiguous', ambiguousKeys: [candKey] }
  }
  if (!mpdSong || mpdSong.id < 0) {
    return { suppressedKey: '', latch: null, state: 'ambiguous', ambiguousKeys: [candKey] }
  }

  // Explicit endpoint mismatch -> unmatched (preserve both).
  if (epMatch === 'mismatch') {
    return { suppressedKey: '', latch: null, state: 'unmatched', ambiguousKeys: [candKey] }
  }
  // Missing or unresolved loopback-alias endpoint identity (`localhost` vs
  // 127.0.0.1/::1): track/URI/metadata/timing alone are not conclusive across
  // independent MPD instances playing identical tracks (Section 13.1).
  if (epMatch !== 'exact') {
    return { suppressedKey: '', latch: null, state: 'ambiguous', ambiguousKeys: [candKey] }
  }

  if (!playbackStateMatches(cand, mpdStatus.state)) {
    return { suppressedKey: '', latch: null, state: 'unmatched', ambiguousKeys: [candKey] }
  }

  var track = trackCorroborates(cand, mpdSong)
  if (!track.matched || track.contradicted) {
    return { suppressedKey: '', latch: null, state: 'unmatched', ambiguousKeys: [candKey] }
  }

  if (sameProcessVerified) {
    if (!durationCorroborates(cand, mpdStatus)) {
      return { suppressedKey: '', latch: null, state: 'unmatched', ambiguousKeys: [candKey] }
    }
  } else {
    var timing = timingCorroborates(cand, mpdStatus, POSITION_TOLERANCE_SEC, effectiveElapsedSec)
    if (!timing.matched || timing.diverged) {
      return { suppressedKey: '', latch: null, state: 'unmatched', ambiguousKeys: [candKey] }
    }
  }

  var nextLatch = {
    dbusName: candKey,
    endpointId: endpointId,
    generation: generation,
    instanceToken: curInstanceToken,
    bridgeOwner: verifiedOwner
  }
  return { suppressedKey: candKey, latch: nextLatch, state: 'matched', ambiguousKeys: [] }
}

// ---------------------------------------------------------------------------
// External MPD frontend validation & argument-safe launch helpers (DEC-04)
// ---------------------------------------------------------------------------

var KNOWN_TUI_CLIENTS = ['rmpc', 'ncmpcpp', 'ncmpc', 'vimpc']

function classifyExternalFrontend(value) {
  if (typeof value !== 'string') return { valid: false, kind: 'invalid', value: '', isTui: false }
  if (value === '') return { valid: true, kind: 'none', value: '', isTui: false }
  if (value.length > 128) return { valid: false, kind: 'invalid', value: '', isTui: false }
  if (/[\x00-\x1f\x7f\s;|&$`'"\\<>()\[\]{}*?~!#]/.test(value)) {
    return { valid: false, kind: 'invalid', value: '', isTui: false }
  }
  if (value.indexOf('..') >= 0 || value.indexOf('//') >= 0) {
    return { valid: false, kind: 'invalid', value: '', isTui: false }
  }
  if (/^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.desktop$/.test(value)) {
    return { valid: true, kind: 'desktop', value: value, isTui: false }
  }
  if (/^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$/.test(value)) {
    return {
      valid: true,
      kind: 'executable',
      value: value,
      isTui: KNOWN_TUI_CLIENTS.indexOf(value.toLowerCase()) >= 0
    }
  }
  if (/^\/[A-Za-z0-9._+\/-]{1,127}$/.test(value) && value.charAt(value.length - 1) !== '/') {
    var slash = value.lastIndexOf('/')
    var base = slash >= 0 ? value.substring(slash + 1).toLowerCase() : value.toLowerCase()
    return {
      valid: true,
      kind: 'path',
      value: value,
      isTui: KNOWN_TUI_CLIENTS.indexOf(base) >= 0
    }
  }
  return { valid: false, kind: 'invalid', value: '', isTui: false }
}

function buildExternalFrontendLaunchArgv(resolved) {
  if (!resolved || typeof resolved !== 'object' || resolved.available !== true) return null
  var spec = classifyExternalFrontend(resolved.value)
  if (!spec.valid || spec.kind === 'none') return null
  if (spec.kind === 'desktop') {
    var launcher = sanitizeString(resolved.desktopLauncher, 256)
    if (launcher === 'gtk-launch' || launcher.endsWith('/gtk-launch')) {
      return [launcher, spec.value]
    }
    var desktopFile = sanitizeString(resolved.resolvedPath, 512)
    if ((launcher === 'gio' || launcher.endsWith('/gio')) && desktopFile.charAt(0) === '/') {
      return [launcher, 'launch', desktopFile]
    }
    return null
  }
  var binPath = sanitizeString(resolved.resolvedPath, 512)
  if (!binPath || binPath.charAt(0) !== '/' || /[\x00-\x1f\x7f\s]/.test(binPath)) return null
  if (spec.isTui) {
    var term = sanitizeString(resolved.terminalLauncher, 512)
    if (!term || /[\x00-\x1f\x7f\s]/.test(term)) return null
    return [term, '-e', binPath]
  }
  return [binPath]
}

function parseFrontendProbeResult(rawText) {
  if (typeof rawText !== 'string' || !rawText || rawText.length > 32768) return null
  var parsed
  try { parsed = JSON.parse(rawText) } catch (e) { return null }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null
  var presets = []
  if (Array.isArray(parsed.presets)) {
    var limit = Math.min(parsed.presets.length, 32)
    for (var i = 0; i < limit; i++) {
      var p = parsed.presets[i]
      if (!p || typeof p !== 'object') continue
      var val = sanitizeString(p.value, 128)
      if (!classifyExternalFrontend(val).valid || val === '') continue
      presets.push({
        value: val,
        label: sanitizeString(p.label, 64) || val,
        kind: sanitizeString(p.kind, 32)
      })
    }
  }
  var resolved = null
  if (parsed.resolved && typeof parsed.resolved === 'object' && !Array.isArray(parsed.resolved)) {
    var r = parsed.resolved
    resolved = {
      value: sanitizeString(r.value, 128),
      available: r.available === true,
      kind: sanitizeString(r.kind, 32),
      resolvedPath: sanitizeString(r.resolvedPath, 512),
      desktopLauncher: sanitizeString(r.desktopLauncher, 256),
      terminalLauncher: sanitizeString(r.terminalLauncher, 512),
      error: sanitizeString(r.error, 200)
    }
  }
  return { ok: parsed.ok === true, presets: presets, resolved: resolved }
}

function buildFrontendPresetOptions(detectedPresets, currentValue) {
  var values = ['']
  var labels = ['None']
  var list = Array.isArray(detectedPresets) ? detectedPresets : []
  for (var i = 0; i < list.length; i++) {
    var item = list[i]
    if (!item || !item.value || values.indexOf(item.value) >= 0) continue
    values.push(item.value)
    labels.push(item.label || item.value)
  }
  var cur = typeof currentValue === 'string' ? currentValue : ''
  if (cur !== '' && values.indexOf(cur) < 0) {
    values.push(cur)
    labels.push('Custom (' + cur + ')')
  }
  return { values: values, labels: labels }
}

function libraryUpdateStatusText(status, updateRequestPending) {
  var jobId = status ? finiteInt(status.updatingDb, 0) : 0
  if (jobId > 0) return 'Updating library… (Job #' + jobId + ')'
  if (updateRequestPending === true) return 'Starting library update…'
  return 'Idle'
}

// ---------------------------------------------------------------------------
// Queue, Playlist Validation, Shuffle Priority & Panel Helpers (M4)
// ---------------------------------------------------------------------------

function validatePlaylistName(rawName) {
  if (typeof rawName !== 'string') {
    return { valid: false, name: '', error: 'Playlist name must be text' }
  }
  if (/[\x00-\x1f\x7f]/.test(rawName)) {
    return { valid: false, name: '', error: 'Playlist name cannot contain control characters' }
  }
  if (rawName.indexOf('/') >= 0 || rawName.indexOf('\\') >= 0) {
    return { valid: false, name: '', error: 'Playlist name cannot contain / or \\' }
  }
  var trimmed = rawName.trim()
  if (trimmed.length === 0) {
    return { valid: false, name: '', error: 'Enter a playlist name' }
  }
  if (trimmed.length > MAX_PLAYLIST_NAME_LEN) {
    return { valid: false, name: '', error: 'Playlist name cannot exceed ' + MAX_PLAYLIST_NAME_LEN + ' characters' }
  }
  if (trimmed === '.' || trimmed === '..') {
    return { valid: false, name: '', error: 'Playlist name cannot be "." or ".."' }
  }
  return { valid: true, name: trimmed, error: '' }
}

function validateUriBatch(uris) {
  if (!Array.isArray(uris) || uris.length === 0) {
    return { valid: false, uris: [], code: 'empty_selection', error: 'No tracks selected' }
  }
  if (uris.length > MAX_BATCH_URIS) {
    return {
      valid: false,
      uris: [],
      code: 'batch_limit_exceeded',
      error: 'Selection has ' + uris.length + ' tracks, exceeding the ' + MAX_BATCH_URIS + '-track batch limit. No tracks were added.'
    }
  }
  var cleaned = []
  for (var i = 0; i < uris.length; i++) {
    var u = uris[i]
    if (typeof u !== 'string' || u.length === 0) {
      return { valid: false, uris: [], code: 'invalid_argument', error: 'Track URI cannot be empty' }
    }
    if (u.length > MAX_MPD_IDENTIFIER_LEN) {
      return { valid: false, uris: [], code: 'invalid_argument', error: 'Track URI exceeds maximum allowed length' }
    }
    if (/[\x00\r\n]/.test(u)) {
      return { valid: false, uris: [], code: 'invalid_argument', error: 'Track URI contains invalid control characters' }
    }
    cleaned.push(u)
  }
  return { valid: true, uris: cleaned, code: '', error: '' }
}

function computeShufflePriorities(maxExistingPrio, count) {
  var n = finiteInt(count, 0)
  if (n <= 0) return { priorities: [], ceilingReached: false }
  var base = Math.max(0, Math.min(255, finiteInt(maxExistingPrio, 0)))
  if (n === 1) {
    var target = Math.min(255, base + 1)
    return { priorities: [target], ceilingReached: base >= 255 }
  }
  if (base + n <= 255) {
    var desc = []
    for (var i = 0; i < n; i++) desc.push(base + n - i)
    return { priorities: desc, ceilingReached: false }
  }
  var capped = []
  for (var j = 0; j < n; j++) capped.push(255)
  return { priorities: capped, ceilingReached: true }
}

function maxQueuePriority(queueItems) {
  if (!Array.isArray(queueItems)) return 0
  var best = 0
  for (var i = 0; i < queueItems.length; i++) {
    var item = queueItems[i]
    if (!item || typeof item !== 'object') continue
    var p = Math.max(0, Math.min(255, finiteInt(item.prio, 0)))
    if (p > best) best = p
  }
  return best
}

function planPlayNow(status, uris, capabilities) {
  var check = validateUriBatch(uris)
  if (!check.valid) return { ok: false, code: check.code, error: check.error, commands: [], preservesModes: true }
  var st = status && typeof status === 'object' ? status : emptyStatus()
  var caps = capabilities && typeof capabilities === 'object' ? capabilities : {}
  var useRelative = caps.relativeAddId === true
  var isActive = (st.state === 'play' || st.state === 'pause') && finiteInt(st.songPos, -1) >= 0
  var cmds = []
  if (check.uris.length === 1) {
    if (isActive) {
      cmds.push(['addid', check.uris[0], useRelative ? '+0' : String(finiteInt(st.songPos, 0) + 1)])
    } else if (finiteInt(st.playlistLength, 0) > 0) {
      cmds.push(['addid', check.uris[0], '0'])
    } else {
      cmds.push(['addid', check.uris[0]])
    }
  } else if (isActive) {
    var basePos = finiteInt(st.songPos, 0) + 1
    for (var i = 0; i < check.uris.length; i++) {
      cmds.push(['addid', check.uris[i], String(basePos + i)])
    }
  } else if (finiteInt(st.playlistLength, 0) > 0) {
    for (var j = 0; j < check.uris.length; j++) {
      cmds.push(['addid', check.uris[j], String(j)])
    }
  } else {
    for (var k = 0; k < check.uris.length; k++) {
      cmds.push(['addid', check.uris[k]])
    }
  }
  return {
    ok: true,
    code: '',
    error: '',
    commands: cmds,
    playFirstInserted: true,
    preservesModes: true
  }
}

function planPlayNext(status, uris, queueItems, capabilities) {
  var check = validateUriBatch(uris)
  if (!check.valid) return { ok: false, code: check.code, error: check.error, commands: [], priorities: [], ceilingReached: false }
  var st = status && typeof status === 'object' ? status : emptyStatus()
  var caps = capabilities && typeof capabilities === 'object' ? capabilities : {}
  var useRelative = caps.relativeAddId === true
  var isActive = (st.state === 'play' || st.state === 'pause') && finiteInt(st.songPos, -1) >= 0
  var cmds = []
  if (isActive) {
    if (check.uris.length === 1 && useRelative) {
      cmds.push(['addid', check.uris[0], '+0'])
    } else {
      var basePos = finiteInt(st.songPos, 0) + 1
      for (var i = 0; i < check.uris.length; i++) {
        cmds.push(['addid', check.uris[i], String(basePos + i)])
      }
    }
  } else if (finiteInt(st.playlistLength, 0) > 0) {
    for (var j = 0; j < check.uris.length; j++) {
      cmds.push(['addid', check.uris[j], String(j)])
    }
  } else {
    for (var k = 0; k < check.uris.length; k++) {
      cmds.push(['addid', check.uris[k]])
    }
  }
  var prioPlan = { priorities: [], ceilingReached: false }
  if (st.random === true && caps.prioid !== false) {
    prioPlan = computeShufflePriorities(maxQueuePriority(queueItems), check.uris.length)
  }
  return {
    ok: true,
    code: '',
    error: '',
    commands: cmds,
    priorities: prioPlan.priorities,
    ceilingReached: prioPlan.ceilingReached,
    preservesModes: true
  }
}

function planAppend(uris) {
  var check = validateUriBatch(uris)
  if (!check.valid) return { ok: false, code: check.code, error: check.error, commands: [] }
  var cmds = []
  for (var i = 0; i < check.uris.length; i++) cmds.push(['addid', check.uris[i]])
  return { ok: true, code: '', error: '', commands: cmds }
}

function formatDuration(value) {
  if (typeof value !== 'number' || !isFinite(value) || value < 0) return '--:--'
  var seconds = Math.floor(value)
  var hours = Math.floor(seconds / 3600)
  var minutes = Math.floor(seconds / 60) % 60
  var rest = seconds % 60
  return (hours ? hours + ':' + String(minutes).padStart(2, '0') : String(minutes)) + ':' + String(rest).padStart(2, '0')
}

function formatQueueSummary(totalLength, items, start, end) {
  var total = Math.max(0, finiteInt(totalLength, 0))
  if (total === 0) return 'Queue empty'
  var label = total === 1 ? '1 track' : total + ' tracks'
  var list = Array.isArray(items) ? items : []
  var s = Math.max(0, finiteInt(start, 0))
  var e = Math.max(s, finiteInt(end, s + list.length))
  if (s === 0 && e >= total && list.length === total) {
    var sumSec = 0
    for (var i = 0; i < list.length; i++) {
      var d = finiteNumber(list[i] && list[i].duration, 0)
      if (d > 0) sumSec += d
    }
    if (sumSec > 0) return label + ' · ' + formatDuration(sumSec)
    return label
  }
  if (list.length > 0) {
    return label + ' · showing ' + (s + 1) + '–' + (s + list.length)
  }
  return label
}

function passiveModeBadges(status) {
  var out = []
  if (!status || typeof status !== 'object') return out
  if (status.single === '1') out.push({ id: 'single', label: 'Single' })
  else if (status.single === 'oneshot') out.push({ id: 'single', label: 'Single (1)' })
  if (status.consume === '1') out.push({ id: 'consume', label: 'Consume' })
  else if (status.consume === 'oneshot') out.push({ id: 'consume', label: 'Consume (1)' })
  return out
}

function sanitizeSessionState(rawState, defaultAlbumView) {
  var defAlbum = defaultAlbumView === 'grid' ? 'grid' : 'list'
  var src = rawState && typeof rawState === 'object' && !Array.isArray(rawState) ? rawState : {}
  var tab = MUSIC_TABS.indexOf(src.activeTab) >= 0 ? src.activeTab : 'queue'
  var stack = []
  if (Array.isArray(src.breadcrumbStack)) {
    var maxB = Math.min(src.breadcrumbStack.length, MAX_BREADCRUMB_DEPTH)
    for (var i = 0; i < maxB; i++) {
      var entry = src.breadcrumbStack[i]
      if (typeof entry === 'string') {
        var cleanStr = sanitizeString(entry, 128)
        if (cleanStr) stack.push(cleanStr)
      } else if (entry && typeof entry === 'object' && !Array.isArray(entry)) {
        var exactVal = validateMpdIdentifier(String(entry.value !== undefined && entry.value !== null ? entry.value : ''), MAX_MPD_IDENTIFIER_LEN)
        if (exactVal === null || exactVal.length === 0) continue
        var lbl = sanitizeString(entry.label || exactVal, 128) || sanitizeString(exactVal, 128)
        var cleanEntry = {
          kind: sanitizeString(entry.kind, 32),
          value: exactVal,
          label: lbl
        }
        if (entry.artist !== undefined && entry.artist !== null && String(entry.artist) !== '') {
          var exactAr = validateMpdIdentifier(String(entry.artist), MAX_MPD_IDENTIFIER_LEN)
          if (exactAr === null) continue
          cleanEntry.artist = exactAr
        }
        if (VALID_ARTIST_MODES.indexOf(entry.artistMode) >= 0) {
          cleanEntry.artistMode = entry.artistMode
        }
        if (entry.genre !== undefined && entry.genre !== null && String(entry.genre) !== '') {
          var exactGn = validateMpdIdentifier(String(entry.genre), MAX_MPD_IDENTIFIER_LEN)
          if (exactGn === null) continue
          cleanEntry.genre = exactGn
        }
        stack.push(cleanEntry)
      }
    }
  }
  var albumLayout = src.albumLayoutMode === 'grid' || src.albumLayoutMode === 'list' ? src.albumLayoutMode : defAlbum
  var offsets = {}
  if (src.scrollOffsets && typeof src.scrollOffsets === 'object' && !Array.isArray(src.scrollOffsets)) {
    var keys = Object.keys(src.scrollOffsets)
    var count = 0
    for (var k = 0; k < keys.length && count < MAX_SCROLL_TABS; k++) {
      var key = keys[k]
      if (SESSION_VIEW_KEYS.indexOf(key) < 0) continue
      var y = finiteNumber(src.scrollOffsets[key], 0)
      offsets[key] = Math.max(0, y)
      count++
    }
  }
  var pageStarts = {}
  if (src.pageStarts && typeof src.pageStarts === 'object' && !Array.isArray(src.pageStarts)) {
    var pKeys = Object.keys(src.pageStarts)
    var pCount = 0
    for (var pk = 0; pk < pKeys.length && pCount < MAX_SCROLL_TABS; pk++) {
      var pKey = pKeys[pk]
      if (SESSION_VIEW_KEYS.indexOf(pKey) < 0) continue
      var st = finiteInt(src.pageStarts[pKey], 0)
      pageStarts[pKey] = Math.max(0, st)
      pCount++
    }
  }
  var query = typeof src.searchQuery === 'string'
    ? src.searchQuery.replace(/[\x00-\x1f\x7f]/g, ' ').substring(0, MAX_SEARCH_QUERY_LEN)
    : ''
  return {
    activeTab: tab,
    breadcrumbStack: stack,
    albumLayoutMode: albumLayout,
    scrollOffsets: offsets,
    pageStarts: pageStarts,
    searchQuery: query
  }
}

function libraryContextKey(tab, breadcrumbStack, start, endpointId, generation) {
  var ep = String(endpointId || '')
  var gen = finiteInt(generation, 0)
  var t = String(tab || '')
  var st = Math.max(0, finiteInt(start, 0))
  var stack = Array.isArray(breadcrumbStack) ? breadcrumbStack : []
  var parts = []
  for (var i = 0; i < stack.length; i++) {
    var e = stack[i]
    if (!e || typeof e !== 'object') continue
    parts.push([
      String(e.kind || ''),
      String(e.value || ''),
      String(e.artist || ''),
      String(e.artistMode || ''),
      String(e.genre || '')
    ])
  }
  return JSON.stringify(['lib', ep, gen, t, st, parts])
}

function searchContextKey(query, start, endpointId, generation) {
  var ep = String(endpointId || '')
  var gen = finiteInt(generation, 0)
  var q = String(query || '').trim()
  var st = Math.max(0, finiteInt(start, 0))
  return JSON.stringify(['search', ep, gen, q, st])
}

function playlistsContextKey(breadcrumbStack, start, endpointId, generation) {
  var ep = String(endpointId || '')
  var gen = finiteInt(generation, 0)
  var st = Math.max(0, finiteInt(start, 0))
  var stack = Array.isArray(breadcrumbStack) ? breadcrumbStack : []
  var activePl = ''
  if (stack.length > 0 && stack[0] && typeof stack[0] === 'object' && stack[0].kind === 'playlist') {
    activePl = String(stack[0].value || '')
  }
  return JSON.stringify(['playlists', ep, gen, st, activePl])
}

function buildBrowseArgs(tab, breadcrumbStack, start, limit) {
  if (LIBRARY_TABS.indexOf(tab) < 0) return null
  var safeStart = Math.max(0, finiteInt(start, 0))
  var safeLimit = Math.max(1, Math.min(MAX_BATCH_URIS, finiteInt(limit, LIBRARY_PAGE_SIZE)))
  var stack = Array.isArray(breadcrumbStack) ? breadcrumbStack : []
  var args = ['--tab', tab, '--start', String(safeStart), '--limit', String(safeLimit)]

  if (tab === 'folders') {
    var folderPath = ''
    for (var fi = stack.length - 1; fi >= 0; fi--) {
      if (stack[fi] && stack[fi].kind === 'folder' && typeof stack[fi].value === 'string' && stack[fi].value.length > 0) {
        var validDir = validateMpdIdentifier(stack[fi].value, MAX_MPD_IDENTIFIER_LEN)
        if (validDir === null) return null
        folderPath = validDir
        break
      }
    }
    args.push('--folder', folderPath)
    return args
  }

  var artist = ''
  var artistMode = 'albumartist'
  var album = ''
  var albumArtist = ''
  var genre = ''
  var allTracks = false
  for (var i = 0; i < stack.length; i++) {
    var e = stack[i]
    if (!e || typeof e !== 'object') continue
    if (e.kind === 'artist') {
      var aVal = validateMpdIdentifier(String(e.value || ''), MAX_MPD_IDENTIFIER_LEN)
      if (aVal === null) return null
      artist = aVal
      if (e.artistMode) artistMode = normalizeArtistMode(e.artistMode)
    } else if (e.kind === 'genre') {
      var gVal = validateMpdIdentifier(String(e.value || ''), MAX_MPD_IDENTIFIER_LEN)
      if (gVal === null) return null
      genre = gVal
    } else if (e.kind === 'album') {
      var alVal = validateMpdIdentifier(String(e.value || ''), MAX_MPD_IDENTIFIER_LEN)
      if (alVal === null) return null
      album = alVal
      if (e.artist) {
        var aaVal = validateMpdIdentifier(String(e.artist), MAX_MPD_IDENTIFIER_LEN)
        if (aaVal === null) return null
        albumArtist = aaVal
      }
      if (e.artistMode) artistMode = normalizeArtistMode(e.artistMode)
    } else if (e.kind === 'all_tracks') {
      allTracks = true
    }
  }
  if (artist) {
    args.push('--artist', artist, '--artist-mode', artistMode)
  }
  if (genre) {
    args.push('--genre', genre)
  }
  if (album) {
    args.push('--album', album)
    if (artistMode === 'untagged') args.push('--artist-mode', 'untagged')
    else if (albumArtist) args.push('--album-artist', albumArtist, '--artist-mode', artistMode)
  }
  if (allTracks) {
    args.push('--all-tracks')
  }
  return args
}

function buildContainerActionArgs(spec) {
  if (!spec || typeof spec !== 'object') return null
  var kind = sanitizeString(spec.kind, 24)
  if (['artist', 'album', 'genre', 'folder', 'playlist'].indexOf(kind) < 0) return null
  var args = ['--container-kind', kind]
  var artistMode = normalizeArtistMode(spec.artistMode)
  if (kind === 'playlist') {
    var rawPl = spec.playlistName !== undefined && spec.playlistName !== ''
      ? spec.playlistName
      : (spec.name !== undefined && spec.name !== '' ? spec.name : (spec.value !== undefined ? spec.value : ''))
    var pl = validateExistingPlaylistName(String(rawPl))
    if (!pl) return null
    args.push('--playlist-name', pl)
    return args
  }
  if (kind === 'artist') {
    var ar = validateMpdIdentifier(String(spec.artist !== undefined && spec.artist !== '' ? spec.artist : (spec.value !== undefined ? spec.value : '')), MAX_MPD_IDENTIFIER_LEN)
    if (!ar) return null
    args.push('--artist', ar, '--artist-mode', artistMode)
  } else if (kind === 'album') {
    var alb = validateMpdIdentifier(String(spec.album !== undefined && spec.album !== '' ? spec.album : (spec.value !== undefined ? spec.value : '')), MAX_MPD_IDENTIFIER_LEN)
    if (!alb) return null
    args.push('--album', alb)
    if (artistMode === 'untagged') {
      args.push('--artist-mode', 'untagged')
    } else {
      var rawAa = spec.albumArtist !== undefined && spec.albumArtist !== '' ? spec.albumArtist : (spec.artist !== undefined ? spec.artist : '')
      if (rawAa !== '') {
        var aa = validateMpdIdentifier(String(rawAa), MAX_MPD_IDENTIFIER_LEN)
        if (aa === null) return null
        args.push('--album-artist', aa, '--artist-mode', artistMode)
      }
    }
    var rawGn = spec.genre !== undefined ? spec.genre : ''
    if (rawGn !== '') {
      var gn = validateMpdIdentifier(String(rawGn), MAX_MPD_IDENTIFIER_LEN)
      if (gn === null) return null
      args.push('--genre', gn)
    }
  } else if (kind === 'genre') {
    var g = validateMpdIdentifier(String(spec.genre !== undefined && spec.genre !== '' ? spec.genre : (spec.value !== undefined ? spec.value : '')), MAX_MPD_IDENTIFIER_LEN)
    if (!g) return null
    args.push('--genre', g)
  } else if (kind === 'folder') {
    var rawDir = spec.folder !== undefined && spec.folder !== '' ? spec.folder : (spec.uri !== undefined && spec.uri !== '' ? spec.uri : (spec.value !== undefined ? spec.value : ''))
    var dir = validateMpdIdentifier(String(rawDir), MAX_MPD_IDENTIFIER_LEN)
    if (!dir) return null
    args.push('--folder', dir)
  }
  return args
}

function containerSpecForBreadcrumb(tab, breadcrumbStack) {
  var stack = Array.isArray(breadcrumbStack) ? breadcrumbStack : []
  if (stack.length === 0) return null
  var last = stack[stack.length - 1]
  if (!last || typeof last !== 'object') return null
  if (tab === 'folders' && last.kind === 'folder' && last.value) {
    return { kind: 'folder', folder: String(last.value), label: sanitizeString(last.label || last.value, 128) }
  }
  if (last.kind === 'album' && last.value) {
    var parentArtist = ''
    var parentMode = normalizeArtistMode(last.artistMode)
    var parentGenre = ''
    for (var i = 0; i < stack.length - 1; i++) {
      if (stack[i] && stack[i].kind === 'artist') {
        parentArtist = String(stack[i].value || '')
        if (!last.artistMode && stack[i].artistMode) parentMode = normalizeArtistMode(stack[i].artistMode)
      } else if (stack[i] && stack[i].kind === 'genre') {
        parentGenre = String(stack[i].value || '')
      }
    }
    return {
      kind: 'album',
      album: String(last.value),
      albumArtist: parentMode === 'untagged' ? '' : String(last.artist || parentArtist || ''),
      artistMode: parentMode,
      genre: parentGenre,
      label: sanitizeString(last.label || last.value, 128)
    }
  }
  if (last.kind === 'all_tracks' && stack.length >= 2) {
    var prev = stack[stack.length - 2]
    if (prev && prev.kind === 'artist' && prev.value) {
      return { kind: 'artist', artist: String(prev.value), artistMode: normalizeArtistMode(prev.artistMode), label: sanitizeString(prev.label || prev.value, 128) }
    }
    if (prev && prev.kind === 'genre' && prev.value) {
      return { kind: 'genre', genre: String(prev.value), label: sanitizeString(prev.label || prev.value, 128) }
    }
  }
  if (last.kind === 'artist' && last.value) {
    return { kind: 'artist', artist: String(last.value), artistMode: normalizeArtistMode(last.artistMode), label: sanitizeString(last.label || last.value, 128) }
  }
  if (last.kind === 'genre' && last.value) {
    return { kind: 'genre', genre: String(last.value), label: sanitizeString(last.label || last.value, 128) }
  }
  return null
}

function buildFolderBreadcrumbs(folderUri) {
  var valid = validateMpdIdentifier(String(folderUri || ''), MAX_MPD_IDENTIFIER_LEN)
  if (!valid) return []
  var clean = valid.replace(/^\/+|\/+$/g, '')
  if (!clean) return []
  var parts = clean.split('/').filter(function(p) { return p !== '' && p !== '.' && p !== '..' })
  var out = []
  var acc = ''
  var lim = Math.min(parts.length, MAX_BREADCRUMB_DEPTH)
  for (var i = 0; i < lim; i++) {
    acc = acc ? (acc + '/' + parts[i]) : parts[i]
    out.push({ kind: 'folder', value: acc, label: sanitizeString(parts[i], 128) })
  }
  return out
}

function filterSearchEntries(artists, albums, tracks, filterMode) {
  var aList = Array.isArray(artists) ? artists : []
  var alList = Array.isArray(albums) ? albums : []
  var tList = Array.isArray(tracks) ? tracks : []
  var mode = (filterMode === 'tracks' || filterMode === 'albums' || filterMode === 'artists') ? filterMode : 'all'
  if (mode === 'tracks') return tList.slice()
  if (mode === 'albums') return alList.slice()
  if (mode === 'artists') return aList.slice()
  var out = []
  if (aList.length > 0) {
    out.push({ kind: 'section', name: 'Artists (' + aList.length + ')' })
    var aLim = Math.min(aList.length, 6)
    for (var i = 0; i < aLim; i++) out.push(aList[i])
  }
  if (alList.length > 0) {
    out.push({ kind: 'section', name: 'Albums (' + alList.length + ')' })
    var alLim = Math.min(alList.length, 6)
    for (var j = 0; j < alLim; j++) out.push(alList[j])
  }
  if (tList.length > 0) {
    out.push({ kind: 'section', name: 'Tracks (' + tList.length + ')' })
    for (var k = 0; k < tList.length; k++) out.push(tList[k])
  }
  return out
}

function formatLibrarySummary(viewKind, items, start, end, hasMore, truncated) {
  var list = Array.isArray(items) ? items : []
  var count = list.length
  if (count === 0) return 'No items'
  var noun = 'items'
  if (viewKind === 'artists') noun = count === 1 ? 'artist' : 'artists'
  else if (viewKind === 'albums') {
    var realAlbums = list.filter(function(x) { return x && x.kind === 'album' }).length
    if (realAlbums !== count) count = realAlbums
    noun = count === 1 ? 'album' : 'albums'
  } else if (viewKind === 'genres') noun = count === 1 ? 'genre' : 'genres'
  else if (viewKind === 'tracks') noun = count === 1 ? 'track' : 'tracks'
  else if (viewKind === 'folders') {
    var dirs = 0, files = 0
    for (var i = 0; i < list.length; i++) {
      if (list[i] && list[i].kind === 'folder') dirs++
      else if (list[i] && list[i].kind === 'track') files++
    }
    var parts = []
    if (dirs > 0) parts.push(dirs === 1 ? '1 folder' : dirs + ' folders')
    if (files > 0) parts.push(files === 1 ? '1 track' : files + ' tracks')
    var baseF = parts.join(' · ') || (count + ' items')
    return truncated ? baseF + ' (truncated)' : baseF
  }
  var s = Math.max(0, finiteInt(start, 0))
  var e = Math.max(s, finiteInt(end, s + count))
  if (s > 0 || hasMore) {
    var pluralNoun = noun === 'artist' ? 'artists'
      : noun === 'album' ? 'albums'
      : noun === 'genre' ? 'genres'
      : noun === 'track' ? 'tracks'
      : noun
    return 'Showing ' + (s + 1) + '–' + e + (hasMore ? '+' : '') + ' ' + pluralNoun
  }
  return count + ' ' + noun + (truncated ? ' (capped)' : '')
}

function formatSearchSummary(tracks, artists, albums, start, end, hasMore) {
  var tLen = Array.isArray(tracks) ? tracks.length : 0
  var aLen = Array.isArray(artists) ? artists.length : 0
  var alLen = Array.isArray(albums) ? albums.length : 0
  if (tLen === 0 && aLen === 0 && alLen === 0) return 'No matches'
  var s = Math.max(0, finiteInt(start, 0))
  var e = Math.max(s, finiteInt(end, s + tLen))
  var trackPart = (s > 0 || hasMore)
    ? ('Tracks ' + (s + 1) + '–' + e + (hasMore ? '+' : ''))
    : (tLen === 1 ? '1 track' : tLen + ' tracks')
  var extras = []
  if (aLen > 0) extras.push(aLen === 1 ? '1 artist' : aLen + ' artists')
  if (alLen > 0) extras.push(alLen === 1 ? '1 album' : alLen + ' albums')
  return extras.length > 0 ? (trackPart + ' · ' + extras.join(' · ')) : trackPart
}

function formatPlaylistsSummary(items, truncated) {
  var list = Array.isArray(items) ? items : []
  var count = list.length
  if (count === 0) return 'No stored playlists'
  var label = count === 1 ? '1 playlist' : count + ' playlists'
  return truncated ? (label + ' (capped)') : label
}

function formatPlaylistDetailSummary(items, start, end, totalLength, hasMore, truncated) {
  var list = Array.isArray(items) ? items : []
  var total = finiteInt(totalLength, -1)
  if (total === 0 || (total < 0 && list.length === 0 && !hasMore)) return 'Playlist empty'
  var s = Math.max(0, finiteInt(start, 0))
  var e = Math.max(s, finiteInt(end, s + list.length))
  if (total > 0) {
    var label = total === 1 ? '1 track' : total + ' tracks'
    if (s === 0 && e >= total && list.length === total) {
      var sumSec = 0
      for (var i = 0; i < list.length; i++) {
        var d = finiteNumber(list[i] && list[i].duration, 0)
        if (d > 0) sumSec += d
      }
      if (sumSec > 0) return label + ' · ' + formatDuration(sumSec)
      return label
    }
    return label + ' · showing ' + (s + 1) + '–' + e
  }
  var base = (s > 0 || hasMore)
    ? ('Showing ' + (s + 1) + '–' + e + (hasMore ? '+' : '') + ' tracks')
    : (list.length === 1 ? '1 track' : list.length + ' tracks')
  return truncated ? (base + ' (capped)') : base
}

// Expanded-panel playback handoff respecting M2 ambiguous-bridge safeguards:
// pauses active non-MPD-bridge MPRIS players via idempotent pause() before
// starting MPD playback (including Play Now on an empty queue or Queue click).
function beginMpdPlaybackHandoff(mprisPlayers) {
  var list = toPlayerList(mprisPlayers)
  var waiting = []
  for (var i = 0; i < list.length; i++) {
    var other = list[i]
    if (!other || other.isNativeMpd === true) continue
    if (isMpdMprisCandidate(other)) continue
    if (!other.isPlaying || !other.canControl || !other.canPause) continue
    var id = playerKey(other)
    if (!id) continue
    try {
      other.pause()
      waiting.push(id)
    } catch (e) {
      waiting.push(id)
    }
  }
  return { waiting: waiting }
}

function mpdPlaybackHandoffStatus(mprisPlayers, handoff, expired) {
  if (!handoff || !Array.isArray(handoff.waiting)) return 'cancelled'
  var list = toPlayerList(mprisPlayers)
  for (var i = 0; i < handoff.waiting.length; i++) {
    var targetId = handoff.waiting[i]
    for (var j = 0; j < list.length; j++) {
      var p = list[j]
      if (p && playerKey(p) === targetId && p.isPlaying) {
        return expired ? 'timeout' : 'waiting'
      }
    }
  }
  return 'ready'
}

// ---------------------------------------------------------------------------
// MPD Binary Artwork Scheduling & Metadata Helpers (M7; DEC-07, REQ-SEC-08)
// ---------------------------------------------------------------------------

function trackArtworkKey(uri) {
  var valid = validateMpdIdentifier(uri)
  if (!valid) return ''
  return 'track:' + valid
}

function albumArtworkSpec(item) {
  if (!item || typeof item !== 'object' || item.kind !== 'album') return null
  var exactAlbum = validateMpdIdentifier(String(item.value || item.album || ''))
  if (!exactAlbum) return null
  var effMode = item.artistMode ? normalizeArtistMode(item.artistMode) : normalizeArtistMode(item._parentArtistMode)
  var rawArtist = effMode === 'untagged' ? '' : String(item.albumArtist || item.artist || item._parentArtist || '')
  var exactArtist = validateMpdIdentifier(rawArtist)
  if (exactArtist === null) return null
  var exactGenre = validateMpdIdentifier(String(item.genre || item._parentGenre || ''))
  if (exactGenre === null) return null
  var key = 'album:' + JSON.stringify([exactAlbum, exactArtist, effMode, exactGenre])
  return {
    kind: 'album',
    key: key,
    album: exactAlbum,
    albumArtist: exactArtist,
    artistMode: effMode,
    genre: exactGenre
  }
}

function albumArtworkKey(item) {
  var spec = albumArtworkSpec(item)
  return spec ? spec.key : ''
}

function isPermanentArtworkFailure(code) {
  return PERMANENT_ARTWORK_FAILURE_CODES.indexOf(String(code || '')) >= 0
}

function parseMpdArtworkMetadata(raw) {
  if (typeof raw !== 'string' || !raw || raw.length > ARTWORK_MAX_REPLY_BYTES) return null
  var parsed
  try { parsed = JSON.parse(raw) } catch (e) { return null }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null
  var rawUri = typeof parsed.uri === 'string' ? validateMpdIdentifier(parsed.uri) : ''
  var rawGen = parsed.connectionGeneration
  var validGen = typeof rawGen === 'number'
    && isFinite(rawGen)
    && Math.floor(rawGen) === rawGen
    && rawGen > 0
  var rawEp = parsed.endpoint
  var validEp = !!(
    rawEp
    && typeof rawEp === 'object'
    && !Array.isArray(rawEp)
    && typeof rawEp.id === 'string'
    && rawEp.id.length > 0
    && validateMpdIdentifier(rawEp.id) === rawEp.id
    && (rawEp.id.indexOf('unix:/') === 0 || rawEp.id.indexOf('tcp:') === 0)
  )
  return {
    ok: parsed.ok === true,
    code: sanitizeString(parsed.code || parsed.reason || '', 64),
    error: sanitizeString(parsed.error || '', 240),
    cached: parsed.cached === true,
    source: sanitizeString(parsed.source || '', 32),
    uri: rawUri || '',
    endpoint: validEp ? normalizeEndpoint(rawEp) : null,
    hasValidEndpoint: validEp,
    connectionGeneration: validGen ? rawGen : 0,
    hasValidGeneration: validGen
  }
}

function hasValidArtworkBinding(parsedMeta, expectedEndpointId, expectedGeneration) {
  if (!parsedMeta || typeof parsedMeta !== 'object') return false
  if (typeof expectedEndpointId !== 'string' || expectedEndpointId === '') return false
  if (
    typeof expectedGeneration !== 'number'
    || !isFinite(expectedGeneration)
    || Math.floor(expectedGeneration) !== expectedGeneration
    || expectedGeneration <= 0
  ) {
    return false
  }
  if (parsedMeta.hasValidGeneration !== true || parsedMeta.connectionGeneration !== expectedGeneration) return false
  if (parsedMeta.hasValidEndpoint !== true || !parsedMeta.endpoint || parsedMeta.endpoint.id !== expectedEndpointId) return false
  return true
}

function buildMpdArtworkArgs(spec, endpointId, generation, cacheDir, decoder, transferTimeoutSec) {
  if (!spec || typeof spec !== 'object') return null
  var ep = validateMpdIdentifier(String(endpointId || ''))
  if (!ep) return null
  var cdir = validateMpdIdentifier(String(cacheDir || ''))
  if (!cdir) return null
  var gen = finiteInt(generation, 0)
  if (gen <= 0) return null
  var timeout = finiteNumber(transferTimeoutSec, ARTWORK_TRANSFER_TIMEOUT_SEC)
  if (!isFinite(timeout) || timeout <= 0) timeout = ARTWORK_TRANSFER_TIMEOUT_SEC
  var args = [
    'art',
    '--endpoint', ep,
    '--generation', String(gen),
    '--timeout', String(timeout),
    '--cache-dir', cdir
  ]
  if (decoder && decoder !== 'auto' && ['magick', 'ffmpeg', 'none'].indexOf(decoder) >= 0) {
    args.push('--decoder', decoder)
  }
  if (spec.kind === 'current' || spec.kind === 'track') {
    var uri = validateMpdIdentifier(String(spec.uri || ''))
    if (!uri) return null
    args.push('--uri-stdin')
    return args
  }
  if (spec.kind === 'album') {
    var album = validateMpdIdentifier(String(spec.album || ''))
    if (!album) return null
    args.push('--album', album)
    args.push('--artist-mode', normalizeArtistMode(spec.artistMode))
    if (spec.albumArtist) {
      var aa = validateMpdIdentifier(String(spec.albumArtist))
      if (aa === null) return null
      args.push('--album-artist', aa)
    }
    if (spec.genre) {
      var g = validateMpdIdentifier(String(spec.genre))
      if (g === null) return null
      args.push('--genre', g)
    }
    return args
  }
  return null
}

function buildMpdArtworkStdin(spec) {
  if (!spec || typeof spec !== 'object') return null
  if (spec.kind === 'current' || spec.kind === 'track') {
    var uri = validateMpdIdentifier(String(spec.uri || ''))
    if (!uri) return null
    return JSON.stringify({ uri: uri }) + '\n'
  }
  if (spec.kind === 'album') return ''
  return null
}

function computeVisibleGridRange(contentY, viewportHeight, gridWidth, cellWidth, cellHeight, totalCount) {
  var count = finiteInt(totalCount, 0)
  var vh = finiteNumber(viewportHeight, 0)
  var gw = finiteNumber(gridWidth, 0)
  var cw = finiteNumber(cellWidth, 0)
  var ch = finiteNumber(cellHeight, 0)
  if (count <= 0 || vh <= 0 || gw <= 0 || cw <= 0 || ch <= 0) {
    return { firstIndex: 0, lastIndex: -1 }
  }
  var cols = Math.max(1, Math.floor(gw / cw))
  var topY = Math.max(0, finiteNumber(contentY, 0))
  var botY = topY + vh
  var firstRow = Math.floor(topY / ch)
  var lastRow = Math.floor(Math.max(0, botY - 1) / ch)
  var firstIdx = Math.max(0, firstRow * cols)
  var lastIdx = Math.min(count - 1, (lastRow + 1) * cols - 1)
  if (firstIdx > lastIdx) return { firstIndex: 0, lastIndex: -1 }
  return { firstIndex: firstIdx, lastIndex: lastIdx }
}

function selectVisibleListDelegates(delegates, contentY, viewportHeight, totalCount, expectedContextKey) {
  var list = Array.isArray(delegates) ? delegates : []
  var count = finiteInt(totalCount, 0)
  var vh = finiteNumber(viewportHeight, 0)
  var topY = finiteNumber(contentY, NaN)
  if (count <= 0 || vh <= 0 || !isFinite(topY)) return []
  var botY = topY + vh
  var ctxKey = typeof expectedContextKey === 'string' ? expectedContextKey : ''
  var matched = []
  var seenIndex = {}
  for (var i = 0; i < list.length; i++) {
    var d = list[i]
    if (!d || typeof d !== 'object') continue
    if (d.visible === false) continue
    var idx = finiteInt(d.index, -1)
    if (idx < 0 || idx >= count || seenIndex[idx]) continue
    var dy = finiteNumber(d.y, NaN)
    var dh = finiteNumber(d.height, 0)
    if (!isFinite(dy) || dh <= 0) continue
    if (dy + dh <= topY || dy >= botY) continue
    var item = d.item
    if (!item || typeof item !== 'object' || item.kind !== 'album') continue
    if (ctxKey !== '' && item._contextKey && item._contextKey !== ctxKey) continue
    seenIndex[idx] = true
    matched.push({ index: idx, item: item })
  }
  matched.sort(function(a, b) { return a.index - b.index })
  var out = []
  for (var j = 0; j < matched.length; j++) out.push(matched[j].item)
  return out
}

if (typeof module !== 'undefined') {
  module.exports = {
    NATIVE_MPD_KEY: NATIVE_MPD_KEY,
    NATIVE_MPD_UNIQUE_ID: NATIVE_MPD_UNIQUE_ID,
    RECONNECT_BACKOFF_MS: RECONNECT_BACKOFF_MS,
    TEARDOWN_GRACE_MS: TEARDOWN_GRACE_MS,
    WATCH_MAX_LINE_BYTES: WATCH_MAX_LINE_BYTES,
    LENGTH_TOLERANCE_SEC: LENGTH_TOLERANCE_SEC,
    POSITION_TOLERANCE_SEC: POSITION_TOLERANCE_SEC,
    DIVERGENCE_TOLERANCE_SEC: DIVERGENCE_TOLERANCE_SEC,
    MAX_BATCH_URIS: MAX_BATCH_URIS,
    QUEUE_PAGE_SIZE: QUEUE_PAGE_SIZE,
    LIBRARY_PAGE_SIZE: LIBRARY_PAGE_SIZE,
    PLAYLIST_PAGE_SIZE: PLAYLIST_PAGE_SIZE,
    MAX_NON_WINDOWED_ITEMS: MAX_NON_WINDOWED_ITEMS,
    SEARCH_DEBOUNCE_MS: SEARCH_DEBOUNCE_MS,
    MAX_BREADCRUMB_DEPTH: MAX_BREADCRUMB_DEPTH,
    MAX_SCROLL_TABS: MAX_SCROLL_TABS,
    MAX_SEARCH_QUERY_LEN: MAX_SEARCH_QUERY_LEN,
    MAX_PLAYLIST_NAME_LEN: MAX_PLAYLIST_NAME_LEN,
    MAX_MPD_IDENTIFIER_LEN: MAX_MPD_IDENTIFIER_LEN,
    PLAYLIST_FINGERPRINT_RE: PLAYLIST_FINGERPRINT_RE,
    MUSIC_TABS: MUSIC_TABS,
    LIBRARY_TABS: LIBRARY_TABS,
    SESSION_VIEW_KEYS: SESSION_VIEW_KEYS,
    VALID_ARTIST_MODES: VALID_ARTIST_MODES,
    sanitizeString: sanitizeString,
    validateMpdIdentifier: validateMpdIdentifier,
    validateExistingPlaylistName: validateExistingPlaylistName,
    validatePlaylistFingerprint: validatePlaylistFingerprint,
    normalizeArtistMode: normalizeArtistMode,
    finiteNumber: finiteNumber,
    finiteInt: finiteInt,
    fallbackTitleFromUri: fallbackTitleFromUri,
    emptyStatus: emptyStatus,
    emptySong: emptySong,
    normalizeEndpoint: normalizeEndpoint,
    normalizeCapabilities: normalizeCapabilities,
    normalizeStatus: normalizeStatus,
    normalizeSong: normalizeSong,
    normalizeQueue: normalizeQueue,
    normalizeLibraryItem: normalizeLibraryItem,
    normalizeBrowseResult: normalizeBrowseResult,
    normalizeSearchResult: normalizeSearchResult,
    normalizePlaylistSummary: normalizePlaylistSummary,
    normalizePlaylistsResult: normalizePlaylistsResult,
    normalizePlaylistTrack: normalizePlaylistTrack,
    normalizePlaylistDetailResult: normalizePlaylistDetailResult,
    normalizeOutputs: normalizeOutputs,
    parseWatchEvent: parseWatchEvent,
    parseRpcResult: parseRpcResult,
    backoffDelayMs: backoffDelayMs,
    mpdPlaybackState: mpdPlaybackState,
    mpdDisplayTitle: mpdDisplayTitle,
    mpdDisplayArtist: mpdDisplayArtist,
    mpdPlayCommand: mpdPlayCommand,
    formatSeekSeconds: formatSeekSeconds,
    playerKey: playerKey,
    isMpdMprisCandidate: isMpdMprisCandidate,
    parseCornerEndpointId: parseCornerEndpointId,
    parseMpdMprisIdentityEndpoint: parseMpdMprisIdentityEndpoint,
    compareEndpointIdentity: compareEndpointIdentity,
    extractMprisTrackIdSongId: extractMprisTrackIdSongId,
    trackCorroborates: trackCorroborates,
    timingCorroborates: timingCorroborates,
    playbackStateMatches: playbackStateMatches,
    evaluateMpdMprisCorrelation: evaluateMpdMprisCorrelation,
    KNOWN_TUI_CLIENTS: KNOWN_TUI_CLIENTS,
    classifyExternalFrontend: classifyExternalFrontend,
    buildExternalFrontendLaunchArgv: buildExternalFrontendLaunchArgv,
    parseFrontendProbeResult: parseFrontendProbeResult,
    buildFrontendPresetOptions: buildFrontendPresetOptions,
    libraryUpdateStatusText: libraryUpdateStatusText,
    validatePlaylistName: validatePlaylistName,
    validateUriBatch: validateUriBatch,
    computeShufflePriorities: computeShufflePriorities,
    maxQueuePriority: maxQueuePriority,
    planPlayNow: planPlayNow,
    planPlayNext: planPlayNext,
    planAppend: planAppend,
    formatDuration: formatDuration,
    formatQueueSummary: formatQueueSummary,
    passiveModeBadges: passiveModeBadges,
    sanitizeSessionState: sanitizeSessionState,
    libraryContextKey: libraryContextKey,
    searchContextKey: searchContextKey,
    playlistsContextKey: playlistsContextKey,
    buildBrowseArgs: buildBrowseArgs,
    buildContainerActionArgs: buildContainerActionArgs,
    containerSpecForBreadcrumb: containerSpecForBreadcrumb,
    buildFolderBreadcrumbs: buildFolderBreadcrumbs,
    filterSearchEntries: filterSearchEntries,
    formatLibrarySummary: formatLibrarySummary,
    formatSearchSummary: formatSearchSummary,
    formatPlaylistsSummary: formatPlaylistsSummary,
    formatPlaylistDetailSummary: formatPlaylistDetailSummary,
    beginMpdPlaybackHandoff: beginMpdPlaybackHandoff,
    mpdPlaybackHandoffStatus: mpdPlaybackHandoffStatus,
    ARTWORK_MAX_CONCURRENT: ARTWORK_MAX_CONCURRENT,
    ARTWORK_MAX_CACHE_ENTRIES: ARTWORK_MAX_CACHE_ENTRIES,
    ARTWORK_MAX_NEGATIVE_ENTRIES: ARTWORK_MAX_NEGATIVE_ENTRIES,
    ARTWORK_MAX_PENDING_REQUESTS: ARTWORK_MAX_PENDING_REQUESTS,
    ARTWORK_MAX_RETRY_ENTRIES: ARTWORK_MAX_RETRY_ENTRIES,
    ARTWORK_MAX_REPLY_BYTES: ARTWORK_MAX_REPLY_BYTES,
    ARTWORK_TRANSFER_TIMEOUT_SEC: ARTWORK_TRANSFER_TIMEOUT_SEC,
    ARTWORK_PROCESS_TIMEOUT_MS: ARTWORK_PROCESS_TIMEOUT_MS,
    PERMANENT_ARTWORK_FAILURE_CODES: PERMANENT_ARTWORK_FAILURE_CODES,
    trackArtworkKey: trackArtworkKey,
    albumArtworkSpec: albumArtworkSpec,
    albumArtworkKey: albumArtworkKey,
    isPermanentArtworkFailure: isPermanentArtworkFailure,
    parseMpdArtworkMetadata: parseMpdArtworkMetadata,
    hasValidArtworkBinding: hasValidArtworkBinding,
    buildMpdArtworkArgs: buildMpdArtworkArgs,
    buildMpdArtworkStdin: buildMpdArtworkStdin,
    computeVisibleGridRange: computeVisibleGridRange,
    selectVisibleListDelegates: selectVisibleListDelegates
  }
}
