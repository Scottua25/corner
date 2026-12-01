// Session selection follows Omarchy's preference for a real playing source.
function key(player) { return player ? String(player.dbusName || player.uniqueId || '') : '' }
function isProxy(player) { return String(player && player.dbusName || '').toLowerCase().indexOf('playerctld') !== -1 }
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
function artUrl(url) {
  var s = String(url || '')
  return /^(file:\/\/|https:\/\/)/i.test(s) ? s : ''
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
    if (!id || id === selectedId || !other.isPlaying || !other.canControl || !other.canPause) continue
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
  player.position = Math.max(0, Math.min(1, fraction)) * player.length
  return true
}
if (typeof module !== 'undefined') module.exports = { key: key, candidates: candidates, choose: choose, state: state, playerName: playerName, rows: rows, contains: contains, time: time, artUrl: artUrl, playerWindow: playerWindow, openMethod: openMethod, openPlayer: openPlayer, canAct: canAct, perform: perform, find: find, beginHandoff: beginHandoff, handoffStatus: handoffStatus, playSelected: playSelected, seek: seek }
