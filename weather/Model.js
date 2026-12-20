// Hard byte limits for external weather and location responses, enforced in
// curl via --max-filesize (curl >= 8.4.0 for unknown-length/chunked transfers)
// before response data can accumulate in Quickshell's StdioCollector buffer.
//
// Sizing rationale (legitimate payload sizes with comfortable headroom):
// - wttr.in (?format=j1):      ~35-70 KiB pretty-printed 3-day hourly JSON -> 256 KiB
// - Open-Meteo forecast:       ~0.6-2 KiB compact 4-day daily/current JSON -> 64 KiB
// - Open-Meteo geocoding (5):  ~1-15 KiB compact search results JSON       -> 64 KiB
// - geo.omarchy.org:           ~0.1-0.5 KiB single location JSON object    -> 16 KiB
var RESPONSE_LIMITS = {
  wttrForecast: 262144,
  openMeteoForecast: 65536,
  openMeteoGeocode: 65536,
  ipLocation: 16384
}

// Upper bounds for iterating externally supplied JSON arrays so malformed
// or adversarial payloads cannot freeze the shared QML thread.
var COLLECTION_LIMITS = {
  geocodeResults: 20,
  forecastDays: 16,
  wttrHourlyEntries: 48,
  wttrMetadataEntries: 8
}

var MIN_CURL_VERSION = { major: 8, minor: 4, patch: 0 }
var CURL_VERSION_MAX_BYTES = 4096
var WEATHER_CACHE_MAX_BYTES = 524288
var CURL_NORMAL_EXIT = 0
var HTTP_STATUS_TRAILER_BYTES = 4 // "\n" + 3-digit status from --write-out
var OPEN_METEO_USER_AGENT = "corner (+https://github.com/Scottua25/corner)"

function isPlainObject(value) {
  return !!value && typeof value === "object" && !Array.isArray(value)
}

function parseFiniteNumber(value) {
  if (typeof value === "number") return isFinite(value) ? value : null
  if (typeof value === "string") {
    var trimmed = value.replace(/^\s+|\s+$/g, "")
    if (trimmed === "") return null
    var n = Number(trimmed)
    return isFinite(n) ? n : null
  }
  return null
}

function parseCoordinate(value, min, max) {
  var n = parseFiniteNumber(value)
  if (n === null || n < min || n > max) return null
  return n
}

function isOptionalFiniteNumber(value) {
  return value === undefined || value === null || value === "" || parseFiniteNumber(value) !== null
}

function isIsoDateString(value) {
  return typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value)
}

function parseCurlVersion(raw) {
  var match = /^\s*curl\s+(\d+)\.(\d+)(?:\.(\d+))?/i.exec(String(raw || ""))
  if (!match) return null
  var major = parseInt(match[1], 10)
  var minor = parseInt(match[2], 10)
  var patch = match[3] !== undefined ? parseInt(match[3], 10) : 0
  if (!isFinite(major) || !isFinite(minor) || !isFinite(patch)) return null
  return { major: major, minor: minor, patch: patch }
}

function isCurlVersionSupported(raw) {
  var v = typeof raw === "string" ? parseCurlVersion(raw) : raw
  if (!v || !isFinite(v.major) || !isFinite(v.minor) || !isFinite(v.patch)) return false
  if (v.major !== MIN_CURL_VERSION.major) return v.major > MIN_CURL_VERSION.major
  if (v.minor !== MIN_CURL_VERSION.minor) return v.minor > MIN_CURL_VERSION.minor
  return v.patch >= MIN_CURL_VERSION.patch
}

function buildCurlVersionCommand(curlBinary) {
  var bin = (typeof curlBinary === "string" && curlBinary !== "") ? curlBinary : "curl"
  return [bin, "-q", "--stderr", "/dev/null", "--version"]
}

function utf8ByteLength(value) {
  var text = String(value || "")
  var bytes = 0
  for (var i = 0; i < text.length; ++i) {
    var code = text.charCodeAt(i)
    if (code <= 0x7f) {
      bytes += 1
    } else if (code <= 0x7ff) {
      bytes += 2
    } else if (code >= 0xd800 && code <= 0xdbff && i + 1 < text.length) {
      var next = text.charCodeAt(i + 1)
      if (next >= 0xdc00 && next <= 0xdfff) {
        bytes += 4
        i += 1
      } else {
        bytes += 3
      }
    } else {
      bytes += 3
    }
  }
  return bytes
}

function buildCurlCommand(url, timeoutSeconds, maxBytes, curlBinary, userAgent) {
  var bin = (typeof curlBinary === "string" && curlBinary !== "") ? curlBinary : "curl"
  var target = String(url || "")
  var parsedTimeout = parseInt(timeoutSeconds, 10)
  var timeout = (isFinite(parsedTimeout) && parsedTimeout > 0) ? parsedTimeout : 5
  var parsedLimit = parseInt(maxBytes, 10)
  var limit = (isFinite(parsedLimit) && parsedLimit > 0) ? parsedLimit : RESPONSE_LIMITS.ipLocation
  var proto = /^http:\/\/(127\.0\.0\.1|localhost|\[::1\])(?::\d+)?(\/|$)/i.test(target) ? "=http" : "=https"
  // -q must stay first so user .curlrc files cannot override --max-filesize,
  // enable redirects/compression, or redirect output/stderr.
  // -f fails on HTTP >= 400 without emitting response bodies; -s (without -S)
  // and --stderr /dev/null prevent unbounded stderr buffering in QProcess.
  // --write-out appends "\n<3-digit HTTP status>" after the response body so
  // non-200 responses that -f ignores (e.g. 3xx, 204, 206) are rejected.
  var cmd = [
    bin,
    "-q",
    "-fs",
    "--stderr", "/dev/null",
    "--proto", proto,
    "--max-time", String(timeout),
    "--max-filesize", String(limit)
  ]
  if (typeof userAgent === "string") {
    var ua = userAgent.replace(/^\s+|\s+$/g, "")
    if (ua !== "" && !/[\r\n]/.test(ua)) {
      cmd.push("-A", ua)
    }
  }
  cmd.push("--write-out", "\n%{http_code}", "--", target)
  return cmd
}

function isTransferAccepted(exitCode, exitStatus, byteLength, maxBytes) {
  var limit = parseInt(maxBytes, 10)
  if (!isFinite(limit) || limit <= 0) return false
  if (exitStatus !== CURL_NORMAL_EXIT) return false
  if (exitCode !== 0) return false
  var size = Number(byteLength)
  if (!isFinite(size) || size < 0 || size > limit) return false
  return true
}

function extractHttpResponse(rawText, totalByteLength, maxBytes) {
  var limit = parseInt(maxBytes, 10)
  if (!isFinite(limit) || limit <= 0) return { ok: false, statusCode: 0, body: "", bodyBytes: 0 }
  var text = String(rawText || "")
  var match = /\n(\d{3})$/.exec(text)
  if (!match) return { ok: false, statusCode: 0, body: "", bodyBytes: 0 }
  var statusCode = parseInt(match[1], 10)
  var bodyBytes = Number(totalByteLength) - HTTP_STATUS_TRAILER_BYTES
  if (!isFinite(bodyBytes) || bodyBytes < 0 || bodyBytes > limit) {
    return { ok: false, statusCode: statusCode, body: "", bodyBytes: bodyBytes }
  }
  if (statusCode !== 200) {
    return { ok: false, statusCode: statusCode, body: "", bodyBytes: bodyBytes }
  }
  return {
    ok: true,
    statusCode: statusCode,
    body: text.slice(0, text.length - HTTP_STATUS_TRAILER_BYTES),
    bodyBytes: bodyBytes
  }
}

function isValidWttrValueList(list) {
  if (list === undefined || list === null) return true
  if (!Array.isArray(list) || list.length > COLLECTION_LIMITS.wttrMetadataEntries) return false
  for (var i = 0; i < list.length; ++i) {
    var item = list[i]
    if (!isPlainObject(item)) return false
    if (item.value !== undefined && item.value !== null && typeof item.value !== "string") return false
  }
  return true
}

function validateWttrReport(parsed) {
  if (!isPlainObject(parsed)) return null
  if (!Array.isArray(parsed.current_condition) || parsed.current_condition.length === 0) return null
  if (parsed.current_condition.length > COLLECTION_LIMITS.wttrMetadataEntries) return null

  var cc = parsed.current_condition[0]
  if (!isPlainObject(cc)) return null
  if (parseFiniteNumber(cc.temp_C) === null && parseFiniteNumber(cc.temp_F) === null) return null
  if (!isOptionalFiniteNumber(cc.temp_C) || !isOptionalFiniteNumber(cc.temp_F)) return null
  if (!isOptionalFiniteNumber(cc.FeelsLikeC) || !isOptionalFiniteNumber(cc.FeelsLikeF)) return null
  if (!isOptionalFiniteNumber(cc.windspeedKmph) || !isOptionalFiniteNumber(cc.windspeedMiles)) return null
  if (!isOptionalFiniteNumber(cc.humidity) || !isOptionalFiniteNumber(cc.weatherCode)) return null
  if (!isValidWttrValueList(cc.weatherDesc)) return null

  if (parsed.nearest_area !== undefined && parsed.nearest_area !== null) {
    if (!Array.isArray(parsed.nearest_area) || parsed.nearest_area.length > COLLECTION_LIMITS.wttrMetadataEntries) return null
    if (parsed.nearest_area.length > 0) {
      var area = parsed.nearest_area[0]
      if (!isPlainObject(area)) return null
      if (!isValidWttrValueList(area.areaName) || !isValidWttrValueList(area.country)) return null
      var hasLat = area.latitude !== undefined && area.latitude !== null && String(area.latitude).replace(/^\s+|\s+$/g, "") !== ""
      var hasLon = area.longitude !== undefined && area.longitude !== null && String(area.longitude).replace(/^\s+|\s+$/g, "") !== ""
      if (hasLat || hasLon) {
        if (parseCoordinate(area.latitude, -90, 90) === null || parseCoordinate(area.longitude, -180, 180) === null) return null
      }
    }
  }

  if (parsed.weather !== undefined && parsed.weather !== null) {
    if (!Array.isArray(parsed.weather) || parsed.weather.length > COLLECTION_LIMITS.forecastDays) return null
    for (var d = 0; d < parsed.weather.length; ++d) {
      var day = parsed.weather[d]
      if (!isPlainObject(day)) return null
      if (!isIsoDateString(day.date)) return null
      if (!isOptionalFiniteNumber(day.maxtempC) || !isOptionalFiniteNumber(day.mintempC)) return null
      if (!isOptionalFiniteNumber(day.maxtempF) || !isOptionalFiniteNumber(day.mintempF)) return null
      if (day.hourly !== undefined && day.hourly !== null) {
        if (!Array.isArray(day.hourly) || day.hourly.length > COLLECTION_LIMITS.wttrHourlyEntries) return null
        for (var h = 0; h < day.hourly.length; ++h) {
          var entry = day.hourly[h]
          if (!isPlainObject(entry)) return null
          if (!isOptionalFiniteNumber(entry.time) || !isOptionalFiniteNumber(entry.weatherCode)) return null
        }
      }
    }
  }

  return parsed
}

function parseWttrReport(raw) {
  try {
    return validateWttrReport(JSON.parse(String(raw || "")))
  } catch (e) {
    return null
  }
}

function isValidOptionalNumberSeries(series, expectedLength) {
  if (series === undefined || series === null) return true
  if (!Array.isArray(series) || series.length > COLLECTION_LIMITS.forecastDays) return false
  if (expectedLength !== undefined && series.length !== expectedLength) return false
  for (var i = 0; i < series.length; ++i) {
    if (!isOptionalFiniteNumber(series[i])) return false
  }
  return true
}

function hasUsableNumber(series) {
  if (!Array.isArray(series)) return false
  for (var i = 0; i < series.length; ++i) {
    if (parseFiniteNumber(series[i]) !== null) return true
  }
  return false
}

function validateOpenMeteoForecast(parsed) {
  if (!isPlainObject(parsed) || parsed.error === true) return null

  var hasCurrent = false
  if (parsed.current !== undefined && parsed.current !== null) {
    if (!isPlainObject(parsed.current)) return null
    var c = parsed.current
    if (!isOptionalFiniteNumber(c.temperature_2m)) return null
    if (!isOptionalFiniteNumber(c.apparent_temperature)) return null
    if (!isOptionalFiniteNumber(c.relative_humidity_2m)) return null
    if (!isOptionalFiniteNumber(c.wind_speed_10m)) return null
    if (!isOptionalFiniteNumber(c.weather_code)) return null
    if (!isOptionalFiniteNumber(c.is_day)) return null
    hasCurrent = parseFiniteNumber(c.temperature_2m) !== null
  }

  var hasDaily = false
  if (parsed.daily !== undefined && parsed.daily !== null) {
    if (!isPlainObject(parsed.daily)) return null
    var daily = parsed.daily
    if (!Array.isArray(daily.time) || daily.time.length > COLLECTION_LIMITS.forecastDays) return null
    for (var i = 0; i < daily.time.length; ++i) {
      if (!isIsoDateString(daily.time[i])) return null
    }
    if (!isValidOptionalNumberSeries(daily.temperature_2m_max, daily.time.length)) return null
    if (!isValidOptionalNumberSeries(daily.temperature_2m_min, daily.time.length)) return null
    if (!isValidOptionalNumberSeries(daily.weather_code, daily.time.length)) return null
    hasDaily = daily.time.length > 0 && (
      hasUsableNumber(daily.temperature_2m_max) ||
      hasUsableNumber(daily.temperature_2m_min) ||
      hasUsableNumber(daily.weather_code)
    )
  }

  if (!hasCurrent && !hasDaily) return null
  return parsed
}

function parseOpenMeteoForecast(raw) {
  try {
    return validateOpenMeteoForecast(JSON.parse(String(raw || "")))
  } catch (e) {
    return null
  }
}

function parseWeatherCache(raw, expectedProvider, expectedLocation, nowMs) {
  try {
    if (typeof raw !== "string" || raw === "") return null
    if (utf8ByteLength(raw) > WEATHER_CACHE_MAX_BYTES) return null
    var c = JSON.parse(raw)
    if (!isPlainObject(c)) return null
    var now = isFinite(Number(nowMs)) ? Number(nowMs) : Date.now()
    if (c.version !== 1 || c.provider !== expectedProvider || c.location !== expectedLocation) return null
    if (typeof c.updatedAt !== "number" || !isFinite(c.updatedAt) || c.updatedAt <= 0 || c.updatedAt > now + 300000) return null
    var report = null
    if (c.report !== undefined && c.report !== null) {
      report = validateWttrReport(c.report)
      if (!report) return null
    }
    var daily = null
    if (c.daily !== undefined && c.daily !== null) {
      daily = validateOpenMeteoForecast(c.daily)
      if (!daily) return null
    }
    if (!report && !daily) return null
    return {
      updatedAt: c.updatedAt,
      report: report,
      daily: daily
    }
  } catch (e) {
    return null
  }
}

// weather.json holds {"name": ..., "latitude": ..., "longitude": ...} (see
// omarchy-weather-location, which owns the format). Missing, blank, or
// unparseable means the location is auto-detected (see isAutoLocation).
function parseLocationFile(raw) {
  var unset = { name: "", latitude: null, longitude: null }
  try {
    var data = JSON.parse(String(raw || ""))
    if (!isPlainObject(data)) return unset

    if (data.name !== undefined && data.name !== null && typeof data.name !== "string") return unset
    var name = typeof data.name === "string" ? data.name.replace(/^\s+|\s+$/g, "") : ""

    var hasLat = data.latitude !== undefined && data.latitude !== null && String(data.latitude).replace(/^\s+|\s+$/g, "") !== ""
    var hasLon = data.longitude !== undefined && data.longitude !== null && String(data.longitude).replace(/^\s+|\s+$/g, "") !== ""
    if (!hasLat && !hasLon) {
      return { name: name, latitude: null, longitude: null }
    }

    var latitude = parseCoordinate(data.latitude, -90, 90)
    var longitude = parseCoordinate(data.longitude, -180, 180)
    if (latitude === null || longitude === null) return unset

    return {
      name: name,
      latitude: latitude,
      longitude: longitude
    }
  } catch (e) {
    return unset
  }
}

// True when weather.json names no place: the panel then reports for wherever
// geo.omarchy.org places this network.
function isAutoLocation(state) {
  var s = state || {}
  return String(s.name || "") === "" && (s.latitude === null || s.latitude === undefined)
}

// The location to report for: the stored one, or with none stored, the one
// geo.omarchy.org detected. geo.omarchy.org answers in weather.json's shape, so
// both come from parseLocationFile.
function effectiveLocation(configured, detected) {
  return isAutoLocation(configured) && detected ? detected : configured
}

// wttr.in path segment for a configured location: exact coordinates when
// both are present, the URL-encoded name as a fallback (hand-edited
// weather.loc files may only carry a name), empty for IP auto-detect.
function wttrLocationQuery(location, latitude, longitude) {
  var lat = parseCoordinate(latitude, -90, 90)
  var lon = parseCoordinate(longitude, -180, 180)
  if (lat !== null && lon !== null) return lat + "," + lon

  var name = String(location || "").replace(/^\s+|\s+$/g, "")
  return name === "" ? "" : encodeURIComponent(name)
}

// Open-Meteo geocoding response → suggestion rows for the location picker.
function parseGeocodingResults(raw) {
  try {
    var data = JSON.parse(String(raw || "{}"))
    if (!isPlainObject(data)) return []
    var results = data.results
    if (!Array.isArray(results) || results.length === 0) return []

    var limit = Math.min(results.length, COLLECTION_LIMITS.geocodeResults)
    var out = []
    for (var i = 0; i < limit; i++) {
      var r = results[i]
      if (!isPlainObject(r) || typeof r.name !== "string") continue
      var name = r.name.replace(/^\s+|\s+$/g, "")
      if (!name) continue
      var lat = parseCoordinate(r.latitude, -90, 90)
      var lon = parseCoordinate(r.longitude, -180, 180)
      if (lat === null || lon === null) continue
      var parts = []
      if (typeof r.admin1 === "string" && r.admin1.replace(/^\s+|\s+$/g, "") !== "") parts.push(r.admin1.replace(/^\s+|\s+$/g, ""))
      if (typeof r.country === "string" && r.country.replace(/^\s+|\s+$/g, "") !== "") parts.push(r.country.replace(/^\s+|\s+$/g, ""))
      out.push({
        name: name,
        description: parts.join(", "),
        latitude: lat,
        longitude: lon
      })
    }
    return out
  } catch (e) {
    return []
  }
}

function locationCommit(text, suggestions, selectedIndex) {
  var name = String(text || "").replace(/^\s+|\s+$/g, "")
  if (name === "") return { name: "", latitude: null, longitude: null }

  var choices = Array.isArray(suggestions) ? suggestions : []
  if (choices.length > 0) {
    var index = Math.max(0, Math.min(parseInt(selectedIndex, 10) || 0, choices.length - 1))
    var suggestion = choices[index]
    if (suggestion) return suggestion
  }

  return { name: name, latitude: null, longitude: null }
}

function isFutureForecastDate(dateString, todayString) {
  if (!dateString) return false
  return String(dateString).slice(0, 10) > String(todayString || "")
}

function roundedTemp(value) {
  var n = parseFiniteNumber(value)
  return n === null ? "" : String(Math.round(n))
}

function celsiusToFahrenheit(value) {
  var n = parseFiniteNumber(value)
  return n === null ? "" : (n * 9 / 5) + 32
}

// fmt writes the number for display (QML passes I18n.formatNumber, so a
// Persian reading gets Persian digits); left out, it is written as it is.
function displayNumber(fmt) {
  return typeof fmt === "function" ? fmt : function(v, d) { return d === undefined ? String(v) : Number(v).toFixed(d) }
}

function formatTemp(value, useImperial, fmt) {
  if (value === undefined || value === null || value === "") return ""
  return displayNumber(fmt)(value) + "°" + (useImperial ? "F" : "C")
}

function normalizedUnit(value) {
  return String(value || "").replace(/^\s+|\s+$/g, "").toLowerCase()
}

function localeUsesImperial(localeName) {
  var name = String(localeName || "").replace(".", "_")
  return /^en[_-]US($|[_.-])/.test(name) || /^en[_-]LR($|[_.-])/.test(name) || /^my($|[_.-])/.test(name)
}

function countryUsesImperial(countryName) {
  var country = String(countryName || "")
    .replace(/^\s+|\s+$/g, "")
    .replace(/[._-]+/g, " ")
    .toLowerCase()
  if (!country) return null
  if (country === "us" || country === "usa" || country === "united states" || country === "united states of america") return true
  if (country === "liberia" || country === "myanmar" || country === "burma") return true
  return false
}

function shouldUseImperial(unitOverride, localeName, countryName) {
  var unit = normalizedUnit(unitOverride)
  if (unit === "imperial") return true
  if (unit === "metric") return false

  var countryPreference = countryUsesImperial(countryName)
  if (countryPreference !== null) return countryPreference

  return localeUsesImperial(localeName)
}

function dayName(dateString, formatter) {
  if (!dateString) return ""
  var d = new Date(dateString + "T12:00:00")
  if (isNaN(d.getTime())) return ""
  if (formatter) return formatter(d)
  return ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"][d.getDay()]
}

function openMeteoForecastDays(dailyForecastReport, todayString) {
  var daily = isPlainObject(dailyForecastReport) && isPlainObject(dailyForecastReport.daily) ? dailyForecastReport.daily : null
  if (!daily || !Array.isArray(daily.time)) return []

  var maxArr = Array.isArray(daily.temperature_2m_max) ? daily.temperature_2m_max : null
  var minArr = Array.isArray(daily.temperature_2m_min) ? daily.temperature_2m_min : null
  var codeArr = Array.isArray(daily.weather_code) ? daily.weather_code : null
  var limit = Math.min(daily.time.length, COLLECTION_LIMITS.forecastDays)
  var result = []
  for (var i = 0; i < limit && result.length < 3; ++i) {
    var date = daily.time[i]
    if (!isFutureForecastDate(date, todayString)) continue

    var maxC = maxArr ? maxArr[i] : ""
    var minC = minArr ? minArr[i] : ""
    result.push({
      date: date,
      maxtempC: roundedTemp(maxC),
      mintempC: roundedTemp(minC),
      maxtempF: roundedTemp(celsiusToFahrenheit(maxC)),
      mintempF: roundedTemp(celsiusToFahrenheit(minC)),
      openMeteoWeatherCode: codeArr ? codeArr[i] : null
    })
  }
  return result
}

// Open-Meteo bundles current conditions with the daily forecast request and
// answers far faster than wttr.in. Normalize them to wttr's
// current_condition shape so the panel can use either source
// interchangeably. Open-Meteo reports metric (°C, km/h).
function openMeteoCurrentCondition(dailyForecastReport) {
  var current = isPlainObject(dailyForecastReport) && isPlainObject(dailyForecastReport.current) ? dailyForecastReport.current : null
  var tempC = current ? parseFiniteNumber(current.temperature_2m) : null
  if (tempC === null) return null
  var windKmph = parseFiniteNumber(current.wind_speed_10m)
  return {
    temp_C: roundedTemp(tempC),
    temp_F: roundedTemp(celsiusToFahrenheit(tempC)),
    FeelsLikeC: roundedTemp(current.apparent_temperature),
    FeelsLikeF: roundedTemp(celsiusToFahrenheit(current.apparent_temperature)),
    windspeedKmph: windKmph === null ? "" : roundedTemp(windKmph),
    windspeedMiles: windKmph === null ? "" : roundedTemp(windKmph * 0.621371),
    humidity: roundedTemp(current.relative_humidity_2m),
    openMeteoWeatherCode: current.weather_code,
    isDay: current.is_day
  }
}

function currentIcon(current, fallback) {
  if (!current) return fallback || ""
  if (current.openMeteoWeatherCode !== undefined && current.openMeteoWeatherCode !== null)
    return iconForOpenMeteoCode(current.openMeteoWeatherCode, Number(current.isDay) === 0)
  if (current.weatherCode !== undefined && current.weatherCode !== null)
    return iconForCode(current.weatherCode, false)
  return fallback || ""
}

// wttr.in has no day/night flag. Use its icon only to fill an empty initial
// state, never to replace a day/night-aware icon resolved by Open-Meteo.
function provisionalCurrentIcon(current, resolvedIcon) {
  return resolvedIcon || currentIcon(current, "")
}

function weatherResponseCompletesSave(hasConfiguredCoordinates, source) {
  return hasConfiguredCoordinates ? source === "open-meteo" : source === "wttr"
}

function wttrNextForecastDays(report, todayString) {
  var days = isPlainObject(report) && Array.isArray(report.weather) ? report.weather : []
  var limit = Math.min(days.length, COLLECTION_LIMITS.forecastDays)
  var result = []
  for (var i = 0; i < limit && result.length < 3; ++i) {
    var day = days[i]
    if (!isPlainObject(day)) continue
    if (isFutureForecastDate(day.date, todayString)) result.push(day)
  }
  return result
}

function buildForecastDays(report, dailyForecastReport, todayString) {
  var days = openMeteoForecastDays(dailyForecastReport, todayString)
  return days.length > 0 ? days : wttrNextForecastDays(report, todayString)
}

function bareTempForDay(day, kind, useImperial, fmt) {
  if (!day) return ""
  var v = useImperial
    ? (kind === "max" ? day.maxtempF : day.mintempF)
    : (kind === "max" ? day.maxtempC : day.mintempC)
  if (v === undefined || v === null || v === "") return ""
  return displayNumber(fmt)(v) + "°"
}

function dayIcon(day) {
  if (!isPlainObject(day)) return ""
  if (day.openMeteoWeatherCode !== undefined && day.openMeteoWeatherCode !== null)
    return iconForOpenMeteoCode(day.openMeteoWeatherCode)
  if (!Array.isArray(day.hourly) || day.hourly.length === 0) return ""

  var limit = Math.min(day.hourly.length, COLLECTION_LIMITS.wttrHourlyEntries)
  var best = null
  var bestDist = Infinity
  for (var i = 0; i < limit; ++i) {
    var entry = day.hourly[i]
    if (!isPlainObject(entry)) continue
    var t = parseInt(String(entry.time || "0"), 10)
    if (!isFinite(t)) t = 0
    var dist = Math.abs(t - 1200)
    if (dist < bestDist) {
      bestDist = dist
      best = entry
    }
  }
  return best ? iconForCode(best.weatherCode, false) : ""
}

function iconForOpenMeteoCode(code, night) {
  var c = parseInt(String(code || "0"), 10)
  if (c === 0) return iconForCode(113, night)
  if (c === 1 || c === 2) return iconForCode(116, night)
  if (c === 3) return iconForCode(119, night)
  if (c === 45 || c === 48) return iconForCode(143, night)
  if (c === 51 || c === 53 || c === 55 || c === 56 || c === 57 || c === 61) return iconForCode(266, night)
  if (c === 63 || c === 65 || c === 66 || c === 67 || c === 80 || c === 81 || c === 82) return iconForCode(308, night)
  if (c === 71 || c === 73 || c === 75 || c === 77 || c === 85 || c === 86) return iconForCode(338, night)
  if (c === 95 || c === 96 || c === 99) return iconForCode(389, night)
  return iconForCode(119, night)
}

function iconForCode(code, night) {
  var c = parseInt(String(code || "0"), 10)
  switch (c) {
    case 113: return night ? "" : ""
    case 116: return night ? "" : ""
    case 119: case 122: return ""
    case 143: case 248: case 260: return night ? "\ue346" : "\ue313"
    case 176: case 263: case 353: return night ? "" : ""
    case 179: case 227: case 230: case 323: case 326: case 368: return night ? "" : ""
    case 182: case 185: case 281: case 284: case 311: case 314:
    case 317: case 320: case 350: case 362: case 365: case 374: case 377: return ""
    case 200: case 386: case 389: case 392: case 395: return ""
    case 266: case 293: case 296: case 299: case 302: case 305: case 308: case 356: case 359: return ""
    case 329: case 332: case 335: case 338: case 371: return ""
    default: return ""
  }
}

if (typeof module !== "undefined") {
  module.exports = {
    RESPONSE_LIMITS: RESPONSE_LIMITS,
    COLLECTION_LIMITS: COLLECTION_LIMITS,
    MIN_CURL_VERSION: MIN_CURL_VERSION,
    CURL_VERSION_MAX_BYTES: CURL_VERSION_MAX_BYTES,
    WEATHER_CACHE_MAX_BYTES: WEATHER_CACHE_MAX_BYTES,
    CURL_NORMAL_EXIT: CURL_NORMAL_EXIT,
    HTTP_STATUS_TRAILER_BYTES: HTTP_STATUS_TRAILER_BYTES,
    OPEN_METEO_USER_AGENT: OPEN_METEO_USER_AGENT,
    isPlainObject: isPlainObject,
    parseFiniteNumber: parseFiniteNumber,
    parseCoordinate: parseCoordinate,
    isOptionalFiniteNumber: isOptionalFiniteNumber,
    isIsoDateString: isIsoDateString,
    parseCurlVersion: parseCurlVersion,
    isCurlVersionSupported: isCurlVersionSupported,
    buildCurlVersionCommand: buildCurlVersionCommand,
    utf8ByteLength: utf8ByteLength,
    buildCurlCommand: buildCurlCommand,
    isTransferAccepted: isTransferAccepted,
    extractHttpResponse: extractHttpResponse,
    validateWttrReport: validateWttrReport,
    parseWttrReport: parseWttrReport,
    validateOpenMeteoForecast: validateOpenMeteoForecast,
    parseOpenMeteoForecast: parseOpenMeteoForecast,
    parseWeatherCache: parseWeatherCache,
    parseLocationFile: parseLocationFile,
    isAutoLocation: isAutoLocation,
    effectiveLocation: effectiveLocation,
    wttrLocationQuery: wttrLocationQuery,
    parseGeocodingResults: parseGeocodingResults,
    locationCommit: locationCommit,
    isFutureForecastDate: isFutureForecastDate,
    roundedTemp: roundedTemp,
    celsiusToFahrenheit: celsiusToFahrenheit,
    formatTemp: formatTemp,
    normalizedUnit: normalizedUnit,
    localeUsesImperial: localeUsesImperial,
    countryUsesImperial: countryUsesImperial,
    shouldUseImperial: shouldUseImperial,
    dayName: dayName,
    openMeteoForecastDays: openMeteoForecastDays,
    openMeteoCurrentCondition: openMeteoCurrentCondition,
    currentIcon: currentIcon,
    provisionalCurrentIcon: provisionalCurrentIcon,
    weatherResponseCompletesSave: weatherResponseCompletesSave,
    wttrNextForecastDays: wttrNextForecastDays,
    buildForecastDays: buildForecastDays,
    bareTempForDay: bareTempForDay,
    dayIcon: dayIcon,
    iconForOpenMeteoCode: iconForOpenMeteoCode,
    iconForCode: iconForCode
  }
}
