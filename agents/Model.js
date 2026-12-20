.pragma library

var MAX_LIMITS = 32
var MAX_ACCOUNTS = 32
var MAX_ACCOUNT_LIMITS = 16
var MAX_RECENT_DAYS = 31
var MAX_ACTIVE_DATES = 3660
var MAX_MODELS = 128
var MAX_PROVIDERS = 64
var MAX_SNAPSHOTS = 64
var MAX_AUTH_PASTE_CHARS = 2048

var AGENT_ID_RE = /^[a-z0-9][a-z0-9_-]{0,63}$/
var ACCOUNT_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/
var FORBIDDEN_KEYS = { "__proto__": true, "constructor": true, "prototype": true }

function isPlainObject(value) {
  return !!value && typeof value === "object" && !Array.isArray(value)
}

function qmlList(value, maxLen) {
  if (Array.isArray(value)) return value
  if (!value || typeof value !== "object") return []
  var len = Number(value.length)
  if (!isFinite(len) || len <= 0 || Math.floor(len) !== len) return []
  // Qt6 QML Repeater/property bindings can convert JS arrays into QVariantList
  // sequence objects where Array.isArray() is false. Reject plain JS objects
  // that define an enumerable own "length" property (such as JSON DoS payloads).
  if (Object.prototype.toString.call(value) === "[object Object]"
      && Object.prototype.propertyIsEnumerable.call(value, "length")) return []
  var cap = Math.min(len, maxLen || MAX_PROVIDERS)
  var out = []
  for (var i = 0; i < cap; i++) out.push(value[i])
  return out
}

function safeKey(key) {
  return typeof key === "string" && key.length > 0 && key.length <= 160 && !FORBIDDEN_KEYS[key]
}

function boundedString(value, limit) {
  if (typeof value !== "string") return ""
  return value.length > limit ? value.substring(0, limit) : value
}

function finiteNumber(value, fallback) {
  var n = Number(value)
  return isFinite(n) ? n : fallback
}

function numberValue(value) {
  var n = Number(value || 0)
  return isFinite(n) ? Math.round(n) : 0
}

function safeAgentId(raw) {
  var value = typeof raw === "string" ? raw.trim() : ""
  return AGENT_ID_RE.test(value) ? value : ""
}

function safeAccountId(raw, allowPrimarySentinel) {
  if (typeof raw !== "string") return ""
  var value = raw.trim()
  if (value === "") return ""
  if (allowPrimarySentinel && value === ":primary") return value
  if (value.indexOf("..") >= 0) return ""
  return ACCOUNT_ID_RE.test(value) ? value : ""
}

function safeAccountLabel(raw) {
  if (typeof raw !== "string") return ""
  var value = raw.trim()
  if (value === "" || value.length > 80 || value.charAt(0) === "-") return ""
  if (/[\x00-\x1f\x7f]/.test(value)) return ""
  return value
}

function safeAuthPaste(raw) {
  if (typeof raw !== "string") return ""
  if (/[\x00-\x1f\x7f\u2028\u2029]/.test(raw)) return ""
  var value = raw.replace(/^ +| +$/g, "")
  if (value === "" || value.length > MAX_AUTH_PASTE_CHARS) return ""
  return value
}

function safeSwitchThreshold(raw) {
  var text = ""
  if (typeof raw === "number") {
    if (!isFinite(raw) || Math.floor(raw) !== raw) return -1
    text = String(raw)
  } else if (typeof raw === "string") {
    text = raw.trim().replace(/%$/, "").trim()
  } else {
    return -1
  }
  if (!/^[0-9]{2,3}$/.test(text)) return -1
  var value = Number(text)
  return value >= 50 && value <= 100 ? value : -1
}

function translate(i18n, keys, fallback) {
  var list = Array.isArray(keys) ? keys : [keys]
  if (i18n && typeof i18n.t === "function") {
    for (var i = 0; i < list.length; i++) {
      var key = String(list[i] || "")
      if (key === "") continue
      var value = i18n.t(key)
      if (typeof value === "string" && value !== "" && value !== key) return value
    }
  }
  if (fallback !== undefined && fallback !== null) return String(fallback)
  return list.length > 0 ? String(list[0] || "") : ""
}

function starterCommand(starter, agentMakeAvailable) {
  if (!isPlainObject(starter)) return []
  var kind = String(starter.kind || "").trim()
  if (agentMakeAvailable === true && (kind === "theme" || kind === "plugin" || kind === "app")) {
    return ["omarchy-agent-make", kind]
  }
  var prompt = String(starter.prompt || "").trim()
  if (prompt !== "") return ["omarchy-agent-prompt", prompt]
  return []
}

function safeHttpsUrl(raw) {
  if (typeof raw !== "string") return ""
  var value = raw.trim()
  if (value.indexOf("https://") !== 0 || value.length > 2048) return ""
  if (/[\x00-\x1f\x7f\s]/.test(value)) return ""
  var rest = value.substring(8)
  var slash = rest.indexOf("/")
  var authority = slash >= 0 ? rest.substring(0, slash) : rest
  if (authority === "" || authority.indexOf("@") >= 0) return ""
  return value
}

function parseSyncEnabled(value) {
  if (value === true) return true
  var text = String(value || "").trim().toLowerCase()
  return text === "on" || text === "enabled" || text === "true" || text === "yes" || text === "1"
}

function expandPath(path, home) {
  var value = String(path || "").trim()
  if (value === "") return ""
  if (value === "~") return home || ""
  if (value.indexOf("~/") === 0) return (home || "") + value.substring(1)
  if (value.indexOf("$HOME/") === 0) return (home || "") + value.substring(5)
  if (value.charAt(0) !== "/") return (home || "") + "/" + value
  return value
}

function safeDeviceId(raw, fallbackHost) {
  var value = String(raw || "").trim()
  if (value === "") value = String(fallbackHost || "").trim() || "device"
  value = value.replace(/[^A-Za-z0-9_.-]+/g, "-").replace(/^[._-]+|[._-]+$/g, "")
  if (value === "") value = "device"
  return value.length > 80 ? value.substring(0, 80) : value
}

function safeSnapshotFileName(rawFileName, rawDeviceId, fallbackHost) {
  var value = String(rawFileName || "").trim()
  if (value === "") value = safeDeviceId(rawDeviceId, fallbackHost) + ".json"
  value = value.split("/").pop().replace(/[^A-Za-z0-9_.-]+/g, "-").replace(/^[._-]+|[._-]+$/g, "")
  if (value === "") value = safeDeviceId(rawDeviceId, fallbackHost) + ".json"
  if (!/\.json$/i.test(value)) value += ".json"
  return value.length > 100 ? value.substring(0, 95) + ".json" : value
}

function extractBarConfigSettings(barConfig, registryDefaults) {
  var out = {}
  var defaults = isPlainObject(registryDefaults) ? registryDefaults : {}
  for (var dk in defaults) {
    if (Object.prototype.hasOwnProperty.call(defaults, dk) && safeKey(dk) && dk !== "id")
      out[dk] = defaults[dk]
  }
  var layout = isPlainObject(barConfig) && isPlainObject(barConfig.layout) ? barConfig.layout : null
  if (layout) {
    var sections = ["left", "centerBegin", "center", "centerEnd", "right"]
    for (var s = 0; s < sections.length; s++) {
      var list = layout[sections[s]]
      if (!Array.isArray(list)) continue
      for (var i = 0; i < list.length && i < 64; i++) {
        var entry = list[i]
        if (!isPlainObject(entry)) continue
        var id = String(entry.id || "")
        if (id === "omarchy.agents" || id === "agents" || id === "model-usage") {
          for (var ek in entry) {
            if (!Object.prototype.hasOwnProperty.call(entry, ek) || !safeKey(ek) || ek === "id") continue
            if (ek === "providers" && isPlainObject(entry.providers)) {
              var mergedProviders = {}
              if (isPlainObject(out.providers)) {
                for (var pk in out.providers) {
                  if (Object.prototype.hasOwnProperty.call(out.providers, pk) && safeKey(pk))
                    mergedProviders[pk] = out.providers[pk]
                }
              }
              for (var upk in entry.providers) {
                if (Object.prototype.hasOwnProperty.call(entry.providers, upk) && safeKey(upk) && isPlainObject(entry.providers[upk]))
                  mergedProviders[upk] = { enabled: entry.providers[upk].enabled !== false }
              }
              out.providers = mergedProviders
            } else {
              out[ek] = entry[ek]
            }
          }
          return out
        }
      }
    }
  }
  return out
}

function sanitizeLimitEntry(entry) {
  if (!isPlainObject(entry)) return null
  var percent = Number(entry.percent)
  if (!isFinite(percent)) return null
  return {
    label: boundedString(entry.label, 120),
    title: boundedString(entry.title, 120),
    percent: Math.max(-1, Math.min(10, percent)),
    resetsAt: boundedString(entry.resetsAt, 64)
  }
}

function sanitizeLimits(raw, maxLen) {
  if (!Array.isArray(raw)) return []
  var out = []
  var cap = Math.min(raw.length, maxLen)
  for (var i = 0; i < cap; i++) {
    var entry = sanitizeLimitEntry(raw[i])
    if (entry) out.push(entry)
  }
  return out
}

function sanitizeResetCredits(raw) {
  if (!isPlainObject(raw)) return null
  var available = numberValue(raw.available)
  if (available <= 0) return null
  return {
    available: available,
    nextExpiresAt: boundedString(raw.nextExpiresAt, 64)
  }
}

function balanceValue(raw) {
  if (!isPlainObject(raw)) return null
  var remaining = Number(raw.remaining)
  var funded = Number(raw.funded)
  if (!isFinite(remaining) || remaining < 0) return null
  return {
    remaining: remaining,
    funded: isFinite(funded) && funded > 0 ? funded : 0,
    spent: Math.max(0, finiteNumber(raw.spent, 0)),
    currency: boundedString(raw.currency, 12) || "USD",
    estimated: raw.estimated === true
  }
}

function sanitizeAccount(raw) {
  if (!isPlainObject(raw)) return null
  var id = boundedString(String(raw.id !== undefined && raw.id !== null ? raw.id : ""), 128)
  if (id === "") return null
  return {
    id: id,
    label: boundedString(raw.label, 120),
    email: boundedString(raw.email, 256),
    plan: boundedString(raw.plan, 120),
    active: raw.active === true,
    primary: raw.primary === true,
    limits: sanitizeLimits(raw.limits, MAX_ACCOUNT_LIMITS),
    stale: raw.stale === true,
    fetchedAt: Math.max(0, numberValue(raw.fetchedAt)),
    retryAdvised: raw.retryAdvised === true,
    usageStatusText: boundedString(raw.usageStatusText, 160),
    authHelpText: boundedString(raw.authHelpText, 400),
    resetCredits: sanitizeResetCredits(raw.resetCredits)
  }
}

function sanitizeRecentDays(raw) {
  if (!Array.isArray(raw)) return []
  var out = []
  var cap = Math.min(raw.length, MAX_RECENT_DAYS)
  for (var i = 0; i < cap; i++) {
    var day = raw[i]
    if (!isPlainObject(day)) continue
    var date = boundedString(day.date, 20)
    if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) continue
    out.push({ date: date, messageCount: Math.max(0, numberValue(day.messageCount)) })
  }
  return out
}

function sanitizeActiveDates(raw) {
  if (!Array.isArray(raw)) return []
  var out = []
  var cap = Math.min(raw.length, MAX_ACTIVE_DATES)
  for (var i = 0; i < cap; i++) {
    if (typeof raw[i] === "string" && /^\d{4}-\d{2}-\d{2}$/.test(raw[i])) out.push(raw[i])
  }
  return out
}

function sanitizeNumberMap(raw) {
  if (!isPlainObject(raw)) return {}
  var out = {}
  var count = 0
  for (var k in raw) {
    if (!Object.prototype.hasOwnProperty.call(raw, k) || !safeKey(k)) continue
    if (count >= MAX_MODELS) break
    out[k] = Math.max(0, numberValue(raw[k]))
    count++
  }
  return out
}

function emptyTokenBucket() {
  return { inputTokens: 0, outputTokens: 0, cacheReadInputTokens: 0, cacheCreationInputTokens: 0 }
}

function sanitizeModelUsage(raw) {
  if (!isPlainObject(raw)) return {}
  var out = {}
  var count = 0
  for (var k in raw) {
    if (!Object.prototype.hasOwnProperty.call(raw, k) || !safeKey(k)) continue
    if (count >= MAX_MODELS) break
    var bucket = raw[k]
    if (!isPlainObject(bucket)) continue
    out[k] = {
      inputTokens: Math.max(0, numberValue(bucket.inputTokens)),
      outputTokens: Math.max(0, numberValue(bucket.outputTokens)),
      cacheReadInputTokens: Math.max(0, numberValue(bucket.cacheReadInputTokens)),
      cacheCreationInputTokens: Math.max(0, numberValue(bucket.cacheCreationInputTokens))
    }
    count++
  }
  return out
}

function sanitizeRecord(raw, fallbackId) {
  if (!isPlainObject(raw)) return null
  var id = safeAgentId(raw.id || fallbackId || "")
  if (id === "") return null

  var accounts = []
  if (Array.isArray(raw.accounts)) {
    var accCap = Math.min(raw.accounts.length, MAX_ACCOUNTS)
    for (var i = 0; i < accCap; i++) {
      var acc = sanitizeAccount(raw.accounts[i])
      if (acc) accounts.push(acc)
    }
  }

  var switchCfg = isPlainObject(raw.accountSwitch) ? raw.accountSwitch : {}
  var threshold = finiteNumber(switchCfg.threshold, 95)
  threshold = Math.max(1, Math.min(100, Math.round(threshold)))

  return {
    id: id,
    name: boundedString(raw.name, 120) || id,
    ready: raw.ready === true,
    scope: boundedString(raw.scope, 32) || "device",
    retryAdvised: raw.retryAdvised === true,
    usageStatusText: boundedString(raw.usageStatusText, 160),
    authHelpText: boundedString(raw.authHelpText, 400),
    limits: sanitizeLimits(raw.limits, MAX_LIMITS),
    limitsStale: raw.limitsStale === true,
    limitsFetchedAt: Math.max(0, numberValue(raw.limitsFetchedAt)),
    tierLabel: boundedString(raw.tierLabel, 80),
    accounts: accounts,
    accountSwitch: {
      mode: switchCfg.mode === "auto" ? "auto" : "manual",
      threshold: threshold
    },
    resetCredits: sanitizeResetCredits(raw.resetCredits),
    balance: balanceValue(raw.balance),
    todayPrompts: Math.max(0, numberValue(raw.todayPrompts)),
    todaySessions: Math.max(0, numberValue(raw.todaySessions)),
    todayTotalTokens: Math.max(0, numberValue(raw.todayTotalTokens)),
    todayTokensByModel: sanitizeNumberMap(raw.todayTokensByModel),
    recentDays: sanitizeRecentDays(raw.recentDays),
    totalPrompts: Math.max(0, numberValue(raw.totalPrompts)),
    totalSessions: Math.max(0, numberValue(raw.totalSessions)),
    activeDays: Math.max(0, numberValue(raw.activeDays)),
    activeDates: sanitizeActiveDates(raw.activeDates),
    modelUsage: sanitizeModelUsage(raw.modelUsage),
    hasLocalStats: raw.hasLocalStats !== false,
    hasPromptStats: raw.hasPromptStats !== false
  }
}

function providerEnabled(id, settings) {
  if (!isPlainObject(settings) || !isPlainObject(settings.providers)) return true
  if (!Object.prototype.hasOwnProperty.call(settings.providers, id)) return true
  var entry = settings.providers[id]
  return !isPlainObject(entry) || entry.enabled !== false
}

function providerHasData(p) {
  if (!isPlainObject(p)) return false
  return numberValue(p.totalPrompts) > 0 || numberValue(p.totalSessions) > 0
    || numberValue(p.activeDays) > 0 || numberValue(p.todayPrompts) > 0
    || numberValue(p.todaySessions) > 0 || qmlList(p.limits, MAX_LIMITS).length > 0
    || qmlList(p.accounts, MAX_ACCOUNTS).length > 0 || !!p.balance
    || (p.ready === true && String(p.tierLabel || "") !== "")
}

function providerHasSubscription(p) {
  if (!isPlainObject(p)) return false
  return qmlList(p.limits, MAX_LIMITS).length > 0
    || qmlList(p.accounts, MAX_ACCOUNTS).length > 0
    || !!p.balance
    || String(p.tierLabel || "") !== ""
}

function orderedProviders(list, providerOrder) {
  var order = Array.isArray(providerOrder) ? providerOrder : []
  var rank = function(p) {
    var i = order.indexOf(p.providerId)
    return i < 0 ? order.length : i
  }
  return list.slice().sort(function(a, b) { return rank(a) - rank(b) })
}

function moveOrder(subscribedIds, currentOrder, id, to) {
  var ids = Array.isArray(subscribedIds) ? subscribedIds.slice() : []
  var from = ids.indexOf(id)
  if (from < 0) return null
  var clamped = Math.max(0, Math.min(ids.length - 1, to))
  if (from === clamped) return null
  ids.splice(clamped, 0, ids.splice(from, 1)[0])
  var prev = Array.isArray(currentOrder) ? currentOrder : []
  for (var i = 0; i < prev.length; i++) {
    if (ids.indexOf(prev[i]) < 0 && safeAgentId(prev[i]) !== "") ids.push(prev[i])
  }
  return ids.slice(0, MAX_PROVIDERS)
}

function displayProvider(record, syncedStats, aggregateData) {
  var stats = isPlainObject(syncedStats) ? syncedStats : null
  var synced = !!stats
  var deviceCount = synced ? numberValue(stats.deviceCount || (isPlainObject(aggregateData) ? aggregateData.deviceCount : 0)) : 0
  return {
    providerId: String(record.id),
    providerName: String(record.name || record.id),
    ready: record.ready === true || synced,
    usageStatusText: String(record.usageStatusText || ""),
    authHelpText: String(record.authHelpText || ""),
    limits: Array.isArray(record.limits) ? record.limits : [],
    limitsStale: record.limitsStale === true,
    limitsFetchedAt: numberValue(record.limitsFetchedAt),
    tierLabel: String(record.tierLabel || ""),
    accounts: Array.isArray(record.accounts) ? record.accounts : [],
    accountSwitch: isPlainObject(record.accountSwitch) ? record.accountSwitch : { mode: "manual", threshold: 95 },
    resetCredits: record.resetCredits || null,
    balance: balanceValue(record.balance),
    todayPrompts: synced ? numberValue(stats.todayPrompts) : numberValue(record.todayPrompts),
    todaySessions: synced ? numberValue(stats.todaySessions) : numberValue(record.todaySessions),
    todayTotalTokens: synced ? numberValue(stats.todayTotalTokens) : numberValue(record.todayTotalTokens),
    todayTokensByModel: synced ? (stats.todayTokensByModel || {}) : (record.todayTokensByModel || {}),
    recentDays: synced ? (stats.recentDays || []) : (record.recentDays || []),
    totalPrompts: synced ? numberValue(stats.totalPrompts) : numberValue(record.totalPrompts),
    totalSessions: synced ? numberValue(stats.totalSessions) : numberValue(record.totalSessions),
    activeDays: synced ? numberValue(stats.activeDays) : numberValue(record.activeDays),
    modelUsage: synced ? (stats.modelUsage || {}) : (record.modelUsage || {}),
    hasLocalStats: synced ? (stats.hasLocalStats !== false) : (record.hasLocalStats !== false),
    hasPromptStats: synced ? (stats.hasPromptStats !== false) : (record.hasPromptStats !== false),
    syncEnabled: synced,
    syncDeviceCount: deviceCount,
    syncUpdatedAt: isPlainObject(aggregateData) && aggregateData.updatedAt ? String(aggregateData.updatedAt) : ""
  }
}

function buildEnabledProviders(recordsById, aggregateData, syncConfigured, settings, providerOrder) {
  var result = []
  var localIds = {}
  var syncedProviders = syncConfigured && isPlainObject(aggregateData) && isPlainObject(aggregateData.providers)
    ? aggregateData.providers : {}

  var ids = isPlainObject(recordsById) ? Object.keys(recordsById).sort() : []
  for (var i = 0; i < ids.length && i < MAX_PROVIDERS; i++) {
    var id = ids[i]
    if (!Object.prototype.hasOwnProperty.call(recordsById, id)) continue
    var record = recordsById[id]
    if (!isPlainObject(record) || !record.id) continue
    localIds[id] = true
    if (!providerEnabled(id, settings)) continue
    var syncedStats = Object.prototype.hasOwnProperty.call(syncedProviders, id) ? syncedProviders[id] : null
    var display = displayProvider(record, syncedStats, aggregateData)
    if (providerHasData(display)) result.push(display)
  }

  var syncedIds = Object.keys(syncedProviders).sort()
  for (var j = 0; j < syncedIds.length && result.length < MAX_PROVIDERS; j++) {
    var syncedId = syncedIds[j]
    if (!Object.prototype.hasOwnProperty.call(syncedProviders, syncedId)) continue
    if (localIds[syncedId] || !providerEnabled(syncedId, settings)) continue
    var stats = syncedProviders[syncedId]
    if (!isPlainObject(stats)) continue
    var syncedDisplay = displayProvider({ id: syncedId, name: stats.providerName || syncedId }, stats, aggregateData)
    if (providerHasData(syncedDisplay)) result.push(syncedDisplay)
  }
  return orderedProviders(result, providerOrder)
}

function isNearLimit(recordsById, settings) {
  if (!isPlainObject(recordsById)) return false
  for (var id in recordsById) {
    if (!Object.prototype.hasOwnProperty.call(recordsById, id)) continue
    if (!providerEnabled(id, settings)) continue
    var record = recordsById[id]
    if (!isPlainObject(record) || !Array.isArray(record.accounts) || record.accounts.length < 2) continue
    var limits = Array.isArray(record.limits) ? record.limits : []
    var threshold = finiteNumber(record.accountSwitch && record.accountSwitch.threshold, 95)
    var from = Math.min(0.8, (threshold - 15) / 100)
    for (var j = 0; j < limits.length; j++) {
      if (Number(limits[j] && limits[j].percent) >= from) return true
    }
  }
  return false
}

function advisingRetryIds(recordsById, settings) {
  var advising = []
  if (!isPlainObject(recordsById)) return advising
  var ids = Object.keys(recordsById).sort()
  for (var i = 0; i < ids.length; i++) {
    var id = ids[i]
    var record = recordsById[id]
    if (isPlainObject(record) && record.retryAdvised === true && providerEnabled(id, settings))
      advising.push(id)
  }
  return advising
}

function dateString(date) {
  var y = date.getFullYear()
  var m = String(date.getMonth() + 1).padStart(2, "0")
  var d = String(date.getDate()).padStart(2, "0")
  return y + "-" + m + "-" + d
}

function recentDateStrings(nowDate) {
  var base = nowDate instanceof Date ? nowDate : new Date()
  var result = []
  for (var offset = 6; offset >= 0; offset--) {
    var date = new Date(base.getTime())
    date.setDate(date.getDate() - offset)
    result.push(dateString(date))
  }
  return result
}

function combineNumber(additive, current, value) {
  return additive ? numberValue(current) + numberValue(value) : Math.max(numberValue(current), numberValue(value))
}

function combineObjectNumbers(additive, target, source, maxKeys) {
  if (!isPlainObject(source)) return
  var count = Object.keys(target).length
  for (var key in source) {
    if (!Object.prototype.hasOwnProperty.call(source, key) || !safeKey(key)) continue
    if (!Object.prototype.hasOwnProperty.call(target, key)) {
      if (count >= maxKeys) continue
      count++
    }
    target[key] = combineNumber(additive, target[key], source[key])
  }
}

function aggregateSnapshots(snapshots, nowDate) {
  var now = nowDate instanceof Date ? nowDate : new Date()
  var dates = recentDateStrings(now)
  var devices = {}
  var providers = {}
  var list = Array.isArray(snapshots) ? snapshots : []
  var cap = Math.min(list.length, MAX_SNAPSHOTS)

  function providerAcc(id) {
    if (Object.prototype.hasOwnProperty.call(providers, id)) return providers[id]
    if (Object.keys(providers).length >= MAX_PROVIDERS) return null
    var recentByDay = {}
    for (var d = 0; d < dates.length; d++) recentByDay[dates[d]] = 0
    providers[id] = {
      providerId: id,
      providerName: "",
      ready: false,
      hasLocalStats: false,
      hasPromptStats: false,
      todayPrompts: 0,
      todaySessions: 0,
      todayTotalTokens: 0,
      todayTokensByModel: {},
      recentByDay: recentByDay,
      totalPrompts: 0,
      totalSessions: 0,
      activeDays: 0,
      activeDates: {},
      modelUsage: {},
      devices: {}
    }
    return providers[id]
  }

  for (var i = 0; i < cap; i++) {
    var snapshot = list[i]
    if (!isPlainObject(snapshot) || !isPlainObject(snapshot.providers)) continue
    var device = safeDeviceId(snapshot.deviceId || "device", "device")
    devices[device] = true
    var snapshotProviders = snapshot.providers
    for (var providerId in snapshotProviders) {
      if (!Object.prototype.hasOwnProperty.call(snapshotProviders, providerId)) continue
      var safeId = safeAgentId(providerId)
      if (safeId === "") continue
      var stats = snapshotProviders[providerId]
      if (!isPlainObject(stats)) continue
      var acc = providerAcc(safeId)
      if (!acc) continue
      acc.devices[device] = true
      if (stats.providerName && acc.providerName === "") acc.providerName = boundedString(String(stats.providerName), 120)
      acc.ready = acc.ready || stats.ready === true
      acc.hasLocalStats = acc.hasLocalStats || stats.hasLocalStats !== false
      acc.hasPromptStats = acc.hasPromptStats || stats.hasPromptStats !== false
      var additive = String(stats.scope || "device") !== "account"
      acc.todayPrompts = combineNumber(additive, acc.todayPrompts, stats.todayPrompts)
      acc.todaySessions = combineNumber(additive, acc.todaySessions, stats.todaySessions)
      acc.todayTotalTokens = combineNumber(additive, acc.todayTotalTokens, stats.todayTotalTokens)
      acc.totalPrompts = combineNumber(additive, acc.totalPrompts, stats.totalPrompts)
      acc.totalSessions = combineNumber(additive, acc.totalSessions, stats.totalSessions)
      var activeDates = Array.isArray(stats.activeDates) ? stats.activeDates : []
      var adCap = Math.min(activeDates.length, MAX_ACTIVE_DATES)
      for (var ad = 0; ad < adCap; ad++) {
        var dateKey = String(activeDates[ad] || "")
        if (/^\d{4}-\d{2}-\d{2}$/.test(dateKey)) acc.activeDates[dateKey] = true
      }
      acc.activeDays = Math.max(acc.activeDays, numberValue(stats.activeDays))
      combineObjectNumbers(additive, acc.todayTokensByModel, stats.todayTokensByModel, MAX_MODELS)

      var recent = Array.isArray(stats.recentDays) ? stats.recentDays : []
      var rCap = Math.min(recent.length, MAX_RECENT_DAYS)
      for (var r = 0; r < rCap; r++) {
        var day = recent[r]
        if (!isPlainObject(day)) continue
        var date = String(day.date || "")
        if (Object.prototype.hasOwnProperty.call(acc.recentByDay, date))
          acc.recentByDay[date] = combineNumber(additive, acc.recentByDay[date], day.messageCount)
      }

      var usage = isPlainObject(stats.modelUsage) ? stats.modelUsage : {}
      var modelCount = Object.keys(acc.modelUsage).length
      for (var modelId in usage) {
        if (!Object.prototype.hasOwnProperty.call(usage, modelId) || !safeKey(modelId)) continue
        if (!Object.prototype.hasOwnProperty.call(acc.modelUsage, modelId)) {
          if (modelCount >= MAX_MODELS) continue
          acc.modelUsage[modelId] = emptyTokenBucket()
          modelCount++
        }
        combineObjectNumbers(additive, acc.modelUsage[modelId], usage[modelId], 8)
      }
    }
  }

  var outProviders = {}
  for (var id in providers) {
    if (!Object.prototype.hasOwnProperty.call(providers, id)) continue
    var p = providers[id]
    var recentDays = []
    for (var di = 0; di < dates.length; di++)
      recentDays.push({ date: dates[di], messageCount: p.recentByDay[dates[di]] || 0 })
    var providerDevices = Object.keys(p.devices).sort()
    outProviders[id] = {
      providerId: p.providerId,
      providerName: p.providerName,
      ready: p.ready || providerDevices.length > 0,
      hasLocalStats: p.hasLocalStats,
      hasPromptStats: p.hasPromptStats,
      todayPrompts: p.todayPrompts,
      todaySessions: p.todaySessions,
      todayTotalTokens: p.todayTotalTokens,
      todayTokensByModel: p.todayTokensByModel,
      recentDays: recentDays,
      totalPrompts: p.totalPrompts,
      totalSessions: p.totalSessions,
      activeDays: Math.max(p.activeDays, Object.keys(p.activeDates).length),
      modelUsage: p.modelUsage,
      deviceCount: providerDevices.length,
      devices: providerDevices
    }
  }

  return {
    schemaVersion: 1,
    updatedAt: now.toISOString(),
    updatedAtMs: now.getTime(),
    deviceCount: Object.keys(devices).length,
    devices: Object.keys(devices).sort(),
    providers: outProviders
  }
}

function localSnapshot(recordsById, settings, deviceId, nowIso) {
  var providerMap = {}
  var ids = isPlainObject(recordsById) ? Object.keys(recordsById).sort() : []
  for (var i = 0; i < ids.length && i < MAX_PROVIDERS; i++) {
    var id = ids[i]
    if (!Object.prototype.hasOwnProperty.call(recordsById, id)) continue
    var record = recordsById[id]
    if (!isPlainObject(record) || !record.id || !providerEnabled(id, settings)) continue
    providerMap[id] = {
      providerId: String(record.id),
      providerName: String(record.name || record.id),
      ready: record.ready === true,
      hasLocalStats: record.hasLocalStats !== false,
      hasPromptStats: record.hasPromptStats !== false,
      scope: String(record.scope || "device"),
      todayPrompts: numberValue(record.todayPrompts),
      todaySessions: numberValue(record.todaySessions),
      todayTotalTokens: numberValue(record.todayTotalTokens),
      todayTokensByModel: record.todayTokensByModel || {},
      recentDays: Array.isArray(record.recentDays) ? record.recentDays : [],
      totalPrompts: numberValue(record.totalPrompts),
      totalSessions: numberValue(record.totalSessions),
      activeDays: numberValue(record.activeDays),
      activeDates: Array.isArray(record.activeDates) ? record.activeDates : [],
      modelUsage: record.modelUsage || {}
    }
  }
  return {
    schemaVersion: 1,
    deviceId: deviceId,
    updatedAt: nowIso || new Date().toISOString(),
    providers: providerMap
  }
}

// ------------------------------------------------------------------ limits

function windowIsLong(text) {
  return text.indexOf("week") >= 0 || text.indexOf("7-day") >= 0 || text.indexOf("seven") >= 0
    || text.indexOf("month") >= 0 || text.indexOf("30-day") >= 0
}

function windowSpanMs(label) {
  var text = String(label || "").toLowerCase()
  if (text.indexOf("month") >= 0 || text.indexOf("30-day") >= 0) return 30 * 24 * 3600 * 1000
  if (windowIsLong(text)) return 7 * 24 * 3600 * 1000
  var hours = text.match(/(\d+)\s*-?\s*h(?:our)?\b/)
  if (hours) return Number(hours[1]) * 3600 * 1000
  var minutes = text.match(/(\d+)\s*-?\s*m(?:in(?:ute)?s?)?\b/)
  if (minutes) return Number(minutes[1]) * 60 * 1000
  return 0
}

function windowTitle(label) {
  var text = String(label || "").toLowerCase()
  if (text.indexOf("month") >= 0) return "Monthly"
  if (windowIsLong(text)) return "Weekly"
  if (text.indexOf("session") >= 0 || windowSpanMs(label) > 0) return "Session"
  var plain = String(label || "").replace(/\s*\(.*\)\s*/, "").trim()
  return plain === "" ? "Limit" : plain
}

function limitWindow(label, percent, resetAt, title, nowMs) {
  var reset = new Date(String(resetAt || "")).getTime()
  var expired = isFinite(reset) && reset <= nowMs
  var used = expired ? 0 : Math.max(0, Math.min(1, Number(percent)))
  return {
    title: String(title || "") !== "" ? String(title) : windowTitle(label),
    label: String(label || ""),
    percent: used,
    remainingPercent: Math.round((1 - used) * 100),
    resetAt: expired ? "" : String(resetAt || "")
  }
}

function remainingPercent(consumedFraction) {
  var n = Number(consumedFraction)
  if (!isFinite(n)) return 0
  return Math.round((1 - Math.max(0, Math.min(1, n))) * 100)
}

function windowKey(win) {
  if (!win) return ""
  var title = String(win.title || "").trim()
  if (title === "Session") return "session"
  if (title === "Weekly") return "weekly"
  if (title === "Monthly") return "monthly"
  if (title === "Spend limit") return "spend"
  if (title === "Limit") return "limit"
  var slug = title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "")
  return slug.length > 64 ? slug.substring(0, 64) : slug
}

function windowShortLabel(win) {
  if (!win) return ""
  var title = String(win.title || "").trim()
  var label = String(win.label || "").toLowerCase()
  if (title === "Session") {
    var hours = label.match(/(\d+)\s*-?\s*h(?:our)?\b/)
    if (hours) return hours[1] + "hr"
    var mins = label.match(/(\d+)\s*-?\s*m(?:in(?:ute)?s?)?\b/)
    if (mins) return mins[1] + "m"
    return "5hr"
  }
  if (title === "Weekly") return "Weekly"
  if (title === "Monthly") return "Monthly"
  if (title === "Spend limit") return "Spend"
  return title || "Limit"
}

function pillWindowTag(win) {
  if (!win) return ""
  var title = String(win.title || "").trim()
  var label = String(win.label || "").toLowerCase()
  if (title === "Session") {
    var hours = label.match(/(\d+)\s*-?\s*h(?:our)?\b/)
    if (hours) return hours[1] + "h"
    var mins = label.match(/(\d+)\s*-?\s*m(?:in(?:ute)?s?)?\b/)
    if (mins) return mins[1] + "m"
    return "5h"
  }
  if (title === "Weekly") return "W"
  if (title === "Monthly") return "M"
  if (title === "Spend limit") return "Spend"
  return title || "Limit"
}

function windowSettingLabel(key, win) {
  if (key === "auto") return "Most depleted"
  if (key === "session") return "5-hour / Session"
  if (key === "weekly") return "Weekly"
  if (key === "both") return "Both (5h & Weekly)"
  if (key === "monthly") return "Monthly"
  if (key === "spend") return "Spend limit"
  if (key === "balance") return "Prepaid balance"
  if (win && win.title) return String(win.title)
  return key.charAt(0).toUpperCase() + key.slice(1)
}

function inlineQuotaItems(p, nowMs) {
  var windows = displayWindows(p, nowMs)
  var items = []
  for (var i = 0; i < windows.length; i++) {
    var w = windows[i]
    items.push({
      key: windowKey(w),
      title: w.title,
      shortLabel: windowShortLabel(w),
      usedPercent: Math.round(w.percent * 100),
      remainingPercent: w.remainingPercent,
      alarming: w.percent >= 0.9,
      resetAt: w.resetAt,
      scoped: Array.isArray(w.scoped) ? w.scoped : [],
      window: w
    })
  }
  return items
}

function availableProviderOptions(subscribedProviders, currentSelection) {
  var values = ["auto"]
  var labels = ["Automatic (most depleted)"]
  var subs = qmlList(subscribedProviders, MAX_PROVIDERS)
  for (var i = 0; i < subs.length; i++) {
    var p = subs[i]
    var id = safeAgentId(p && p.providerId)
    if (id === "" || values.indexOf(id) >= 0) continue
    values.push(id)
    labels.push(String(p.providerName || id))
  }
  var sel = String(currentSelection || "auto")
  if (sel !== "auto" && safeAgentId(sel) !== "" && values.indexOf(sel) < 0) {
    values.push(sel)
    labels.push(sel + " (unavailable)")
  }
  return { values: values, labels: labels }
}

function availableWindowOptions(subscribedProviders, selectedProvider, currentWindow, nowMs) {
  var values = ["auto"]
  var labels = ["Most depleted"]
  var subs = qmlList(subscribedProviders, MAX_PROVIDERS)
  var selProv = String(selectedProvider || "auto")
  var targets = []
  if (selProv === "auto") {
    targets = subs
  } else {
    for (var i = 0; i < subs.length; i++) {
      if (subs[i] && subs[i].providerId === selProv) {
        targets = [subs[i]]
        break
      }
    }
  }
  for (var t = 0; t < targets.length; t++) {
    var p = targets[t]
    var wins = displayWindows(p, nowMs)
    for (var w = 0; w < wins.length; w++) {
      var k = windowKey(wins[w])
      if (k !== "" && values.indexOf(k) < 0) {
        values.push(k)
        labels.push(windowSettingLabel(k, wins[w]))
      }
    }
    if (p && p.balance && values.indexOf("balance") < 0) {
      values.push("balance")
      labels.push("Prepaid balance")
    }
  }
  if (values.indexOf("session") >= 0 && values.indexOf("weekly") >= 0 && values.indexOf("both") < 0) {
    var insertAt = Math.max(values.indexOf("session"), values.indexOf("weekly")) + 1
    values.splice(insertAt, 0, "both")
    labels.splice(insertAt, 0, windowSettingLabel("both", null))
  }
  var curWin = String(currentWindow || "auto")
  if (curWin !== "auto" && safeAgentId(curWin) !== "" && values.indexOf(curWin) < 0) {
    values.push(curWin)
    labels.push(windowSettingLabel(curWin, null) + " (unavailable)")
  }
  return { values: values, labels: labels }
}

function limitWindows(p, nowMs) {
  if (!p) return []
  var out = []
  var list = qmlList(p.limits, MAX_LIMITS)
  for (var i = 0; i < list.length && i < MAX_LIMITS; i++) {
    var entry = list[i] || {}
    var percent = Number(entry.percent)
    if (isFinite(percent) && percent >= 0) out.push(limitWindow(entry.label, percent, entry.resetsAt, entry.title, nowMs))
  }
  return out
}

function scopedPart(title) {
  var match = String(title || "").match(/^(.+) (Session|Weekly|Monthly)$/)
  return match ? { model: match[1], window: match[2] } : null
}

function displayWindows(p, nowMs) {
  var windows = limitWindows(p, nowMs)
  var out = []
  var byTitle = {}
  for (var i = 0; i < windows.length; i++) {
    if (scopedPart(windows[i].title)) continue
    windows[i].scoped = []
    out.push(windows[i])
    byTitle[windows[i].title] = windows[i]
  }
  for (var j = 0; j < windows.length; j++) {
    var part = scopedPart(windows[j].title)
    if (!part) continue
    var base = Object.prototype.hasOwnProperty.call(byTitle, part.window) ? byTitle[part.window] : null
    if (base) {
      base.scoped.push({ title: part.model, percent: windows[j].percent, resetAt: windows[j].resetAt })
    } else {
      windows[j].scoped = []
      out.push(windows[j])
    }
  }
  return out
}

function bindingWindow(p, nowMs) {
  var windows = limitWindows(p, nowMs)
  var best = null
  for (var i = 0; i < windows.length; i++) {
    if (!best || windows[i].percent > best.percent) best = windows[i]
  }
  return best
}

function balanceAlarming(b) {
  return !!b && b.funded > 0 && b.remaining / b.funded <= 0.1
}

function isProviderAlarming(p, nowMs) {
  if (!p) return false
  var w = bindingWindow(p, nowMs)
  if (w && w.percent >= 0.9) return true
  return balanceAlarming(p.balance)
}

function anyAlarming(providers, nowMs) {
  var list = qmlList(providers, MAX_PROVIDERS)
  for (var i = 0; i < list.length; i++) {
    if (isProviderAlarming(list[i], nowMs)) return true
  }
  return false
}

// ------------------------------------------------------------------ format

function currencyPrefix(currency) {
  var code = String(currency || "USD").toUpperCase()
  if (code === "USD") return "$"
  if (code === "EUR") return "€"
  if (code === "GBP") return "£"
  return code + " "
}

function modelWordCase(word) {
  if (word === "gpt") return "GPT"
  if (word === "deepseek") return "DeepSeek"
  return word.charAt(0).toUpperCase() + word.slice(1)
}

function friendlyModelName(id, unknownFallback) {
  if (!id) return unknownFallback || "Unknown"
  var name = String(id).replace(/^claude-/, "").replace(/-\d{8}$/, "")
  var parts = name.split("-")
  var words = []
  var version = []
  for (var i = 0; i < parts.length; i++) {
    var part = parts[i]
    if (part === "") continue
    if (/^\d/.test(part)) {
      version.push(part)
      continue
    }
    if (version.length > 0) {
      words.push(version.join("."))
      version = []
    }
    words.push(modelWordCase(part))
  }
  if (version.length > 0) words.push(version.join("."))
  return words.length > 0 ? words.join(" ") : (unknownFallback || "Unknown")
}

function formatTokenCount(n, formatNumber) {
  var fmt = typeof formatNumber === "function" ? formatNumber : function(v, d) {
    return d === undefined ? String(Math.round(v)) : Number(v).toFixed(d)
  }
  if (n === undefined || n === null || !isFinite(Number(n))) return fmt(0)
  var v = Number(n)
  if (v >= 1e9) return fmt(v / 1e9, 1) + "B"
  if (v >= 1e6) return fmt(v / 1e6, 1) + "M"
  if (v >= 1e3) return fmt(v / 1e3, 1) + "K"
  return fmt(v)
}

function summaryStats(enabledProviders, unknownModelLabel) {
  var week = 0
  var today = 0
  var prompts = 0
  var sessions = 0
  var byDay = {}
  var byModel = {}
  var list = qmlList(enabledProviders, MAX_PROVIDERS)
  for (var i = 0; i < list.length; i++) {
    var p = list[i]
    var days = qmlList(p.recentDays, MAX_RECENT_DAYS)
    for (var d = 0; d < days.length; d++) {
      var tokens = Math.max(0, numberValue(days[d] && days[d].messageCount))
      week += tokens
      var date = String(days[d] && days[d].date || "")
      if (date !== "") byDay[date] = (byDay[date] || 0) + tokens
    }
    today += Math.max(0, numberValue(p.todayTotalTokens))
    if (p.hasPromptStats !== false) {
      prompts += Math.max(0, numberValue(p.todayPrompts))
      sessions += Math.max(0, numberValue(p.todaySessions))
    }
    var models = isPlainObject(p.modelUsage) ? p.modelUsage : {}
    for (var id in models) {
      if (!Object.prototype.hasOwnProperty.call(models, id) || !safeKey(id)) continue
      var bucket = models[id] || {}
      var total = numberValue(bucket.inputTokens) + numberValue(bucket.outputTokens)
        + numberValue(bucket.cacheReadInputTokens) + numberValue(bucket.cacheCreationInputTokens)
      var name = friendlyModelName(id, unknownModelLabel)
      byModel[name] = (byModel[name] || 0) + total
    }
  }
  var topModel = ""
  for (var model in byModel) {
    if (Object.prototype.hasOwnProperty.call(byModel, model) && (topModel === "" || byModel[model] > byModel[topModel]))
      topModel = model
  }
  var busiestDay = ""
  for (var dayKey in byDay) {
    if (Object.prototype.hasOwnProperty.call(byDay, dayKey) && (busiestDay === "" || byDay[dayKey] > byDay[busiestDay]))
      busiestDay = dayKey
  }
  return {
    weekTokens: week,
    todayTokens: today,
    topModel: topModel !== "" && byModel[topModel] > 0 ? topModel : "",
    busiestDay: busiestDay !== "" && byDay[busiestDay] > 0 ? busiestDay : "",
    prompts: prompts,
    sessions: sessions
  }
}

function formatCompactWindow(win) {
  return pillWindowTag(win) + "/" + win.remainingPercent + "%"
}

function makePill(providerName, usageText) {
  var left = String(providerName || "")
  var right = String(usageText || "")
  return {
    provider: left,
    usage: right,
    text: right !== "" ? (left !== "" ? left + " · " + right : right) : left
  }
}

function formatBothUsage(provider, nowMs) {
  var s = findWindowByKey(provider, "session", nowMs)
  var w = findWindowByKey(provider, "weekly", nowMs)
  if (s && w) return formatCompactWindow(s) + " - " + formatCompactWindow(w)
  return ""
}

function findWindowByKey(provider, targetKey, nowMs) {
  var windows = displayWindows(provider, nowMs)
  for (var i = 0; i < windows.length; i++) {
    if (windowKey(windows[i]) === targetKey) return windows[i]
  }
  return null
}

function pillDisplay(subscribedProviders, enabledProviders, nowMs, selectedProvider, selectedWindow) {
  var subs = qmlList(subscribedProviders, MAX_PROVIDERS)
  var enabled = qmlList(enabledProviders, MAX_PROVIDERS)
  var provChoice = String(selectedProvider || "auto")
  var winChoice = String(selectedWindow || "auto")

  // Specific provider selected: never silently switch providers or fabricate windows.
  if (provChoice !== "auto") {
    var chosen = null
    for (var i = 0; i < subs.length; i++) {
      if (subs[i] && subs[i].providerId === provChoice) { chosen = subs[i]; break }
    }
    if (!chosen) {
      for (var ei = 0; ei < enabled.length; ei++) {
        if (enabled[ei] && enabled[ei].providerId === provChoice) { chosen = enabled[ei]; break }
      }
    }
    if (!chosen) return makePill(provChoice + " · Unavailable", "")
    var chosenName = chosen.providerName || chosen.providerId
    if (winChoice === "balance") {
      return chosen.balance
        ? makePill(chosenName, currencyPrefix(chosen.balance.currency) + chosen.balance.remaining.toFixed(2))
        : makePill(chosenName + " · Quota unavailable", "")
    }
    if (winChoice === "both") {
      var bothText = formatBothUsage(chosen, nowMs)
      if (bothText !== "") return makePill(chosenName, bothText)
      return makePill(chosenName + " · 5h & Weekly unavailable", "")
    }
    if (winChoice !== "auto") {
      var matched = findWindowByKey(chosen, winChoice, nowMs)
      if (matched) return makePill(chosenName, formatCompactWindow(matched))
      var shortTitle = winChoice === "session" ? "5h" : windowSettingLabel(winChoice, null)
      return makePill(chosenName + " · " + shortTitle + " unavailable", "")
    }
    var bestWin = bindingWindow(chosen, nowMs)
    if (bestWin) return makePill(chosenName, formatCompactWindow(bestWin))
    if (chosen.balance) return makePill(chosenName, currencyPrefix(chosen.balance.currency) + chosen.balance.remaining.toFixed(2))
    return makePill(chosenName + " · Quota unavailable", "")
  }

  // Automatic provider with specific window requested: choose most depleted
  // provider that actually exposes that window; never fabricate or substitute.
  if (winChoice !== "auto") {
    if (winChoice === "balance") {
      var bestBalProv = null
      var bestBalRatio = 2
      for (var bi = 0; bi < subs.length; bi++) {
        var bp = subs[bi]
        if (!bp || !bp.balance) continue
        var ratio = bp.balance.funded > 0 ? bp.balance.remaining / bp.balance.funded : 1
        if (!bestBalProv || ratio < bestBalRatio) {
          bestBalRatio = ratio
          bestBalProv = bp
        }
      }
      return bestBalProv
        ? makePill(bestBalProv.providerName || bestBalProv.providerId, currencyPrefix(bestBalProv.balance.currency) + bestBalProv.balance.remaining.toFixed(2))
        : makePill("Balance unavailable", "")
    }
    if (winChoice === "both") {
      var bestBothProv = null
      var bestBothPct = -1
      for (var bwi = 0; bwi < subs.length; bwi++) {
        var bwp = subs[bwi]
        var bs = findWindowByKey(bwp, "session", nowMs)
        var bw = findWindowByKey(bwp, "weekly", nowMs)
        if (bs && bw) {
          var peak = Math.max(bs.percent, bw.percent)
          if (!bestBothProv || peak > bestBothPct) {
            bestBothPct = peak
            bestBothProv = bwp
          }
        }
      }
      if (bestBothProv) {
        var pickedText = formatBothUsage(bestBothProv, nowMs)
        if (pickedText !== "") return makePill(bestBothProv.providerName || bestBothProv.providerId, pickedText)
      }
      return makePill("5h & Weekly unavailable", "")
    }
    var bestMatchProv = null
    var bestMatchWin = null
    for (var wi = 0; wi < subs.length; wi++) {
      var wp = subs[wi]
      var mw = findWindowByKey(wp, winChoice, nowMs)
      if (mw && (!bestMatchWin || mw.percent > bestMatchWin.percent)) {
        bestMatchWin = mw
        bestMatchProv = wp
      }
    }
    if (bestMatchProv && bestMatchWin)
      return makePill(bestMatchProv.providerName || bestMatchProv.providerId, formatCompactWindow(bestMatchWin))
    var shortLabel = winChoice === "session" ? "5h" : windowSettingLabel(winChoice, null)
    return makePill(shortLabel + " unavailable", "")
  }

  // Automatic provider + automatic (most depleted) window across all providers.
  var best = null
  var bestWinAuto = null
  var lowBalance = null
  var lowBalanceRatio = 2
  for (var k = 0; k < subs.length; k++) {
    var p = subs[k]
    var w = bindingWindow(p, nowMs)
    if (w && (!bestWinAuto || w.percent > bestWinAuto.percent)) {
      bestWinAuto = w
      best = p
    }
    if (p.balance && p.balance.funded > 0) {
      var bRatio = p.balance.remaining / p.balance.funded
      if (bRatio < lowBalanceRatio) {
        lowBalanceRatio = bRatio
        lowBalance = p
      }
    }
  }
  if (lowBalance && lowBalanceRatio <= 0.1 && (!bestWinAuto || bestWinAuto.percent < 0.9)) {
    return makePill(lowBalance.providerName || lowBalance.providerId, currencyPrefix(lowBalance.balance.currency) + lowBalance.balance.remaining.toFixed(2))
  }
  if (best && bestWinAuto) {
    return makePill(best.providerName || best.providerId, formatCompactWindow(bestWinAuto))
  }
  for (var j = 0; j < subs.length; j++) {
    if (subs[j].balance) {
      return makePill(subs[j].providerName || subs[j].providerId, currencyPrefix(subs[j].balance.currency) + subs[j].balance.remaining.toFixed(2))
    }
  }
  if (subs.length === 1) return makePill((subs[0].providerName || subs[0].providerId) + " · Quota unavailable", "")
  if (subs.length > 1) return makePill("Quota unavailable", "")
  if (enabled.length > 0) return makePill(enabled.length === 1 ? (enabled[0].providerName || enabled[0].providerId) : enabled.length + " agents", "")
  return makePill("Usage", "")
}

function pillSubtitle(subscribedProviders, enabledProviders, nowMs, selectedProvider, selectedWindow) {
  return pillDisplay(subscribedProviders, enabledProviders, nowMs, selectedProvider, selectedWindow).text
}

function iconAssetCandidates(providerId, pluginDir, isLightSurface) {
  var safeId = safeAgentId(providerId)
  var dir = String(pluginDir || "").replace(/\/+$/, "")
  if (safeId === "" || dir === "" || dir.charAt(0) !== "/") return []
  var base = "file://" + dir + "/assets/"
  var out = []
  if (isLightSurface) out.push(base + safeId + "-light.svg")
  out.push(base + safeId + ".svg")
  return out
}
