const assert = require('assert')
const Model = require('../weather/Model.js')

// 1. Verify documented response size limits and collection caps.
assert.strictEqual(Model.RESPONSE_LIMITS.wttrForecast, 262144)
assert.strictEqual(Model.RESPONSE_LIMITS.openMeteoForecast, 65536)
assert.strictEqual(Model.RESPONSE_LIMITS.openMeteoGeocode, 65536)
assert.strictEqual(Model.RESPONSE_LIMITS.ipLocation, 16384)
assert.strictEqual(Model.COLLECTION_LIMITS.geocodeResults, 20)
assert.strictEqual(Model.COLLECTION_LIMITS.forecastDays, 16)
assert.strictEqual(Model.COLLECTION_LIMITS.wttrHourlyEntries, 48)

// 2. Verify curl version parsing and >= 8.4.0 gating.
assert.deepStrictEqual(Model.parseCurlVersion('curl 8.23.0 (x86_64-pc-linux-gnu) libcurl/8.23.0'), { major: 8, minor: 23, patch: 0 })
assert.deepStrictEqual(Model.parseCurlVersion('curl 8.4.0-DEV'), { major: 8, minor: 4, patch: 0 })
assert.deepStrictEqual(Model.parseCurlVersion('curl 9.1'), { major: 9, minor: 1, patch: 0 })
assert.strictEqual(Model.parseCurlVersion(''), null)
assert.strictEqual(Model.parseCurlVersion('wget 1.24.5'), null)

assert.strictEqual(Model.isCurlVersionSupported('curl 8.4.0 (linux)'), true)
assert.strictEqual(Model.isCurlVersionSupported('curl 8.4.1 (linux)'), true)
assert.strictEqual(Model.isCurlVersionSupported('curl 8.23.0 (linux)'), true)
assert.strictEqual(Model.isCurlVersionSupported('curl 9.0.0 (linux)'), true)
assert.strictEqual(Model.isCurlVersionSupported('curl 8.3.99 (linux)'), false)
assert.strictEqual(Model.isCurlVersionSupported('curl 7.88.1 (linux)'), false)
assert.strictEqual(Model.isCurlVersionSupported(''), false)
assert.strictEqual(Model.isCurlVersionSupported(null), false)

assert.deepStrictEqual(Model.buildCurlVersionCommand(), ['curl', '-q', '--stderr', '/dev/null', '--version'])
assert.deepStrictEqual(Model.buildCurlVersionCommand('/tmp/mock-curl'), ['/tmp/mock-curl', '-q', '--stderr', '/dev/null', '--version'])

// 3. Verify buildCurlCommand enforces -q first, silent stderr, proto restriction,
//    timeout, max-filesize, HTTP status trailer, and end-of-options separator.
const prodCmd = Model.buildCurlCommand('https://wttr.in/Paris?format=j1', 10, Model.RESPONSE_LIMITS.wttrForecast)
assert.deepStrictEqual(prodCmd, [
  'curl',
  '-q',
  '-fs',
  '--stderr', '/dev/null',
  '--proto', '=https',
  '--max-time', '10',
  '--max-filesize', '262144',
  '--write-out', '\n%{http_code}',
  '--',
  'https://wttr.in/Paris?format=j1'
])
assert.strictEqual(prodCmd[1], '-q', '-q must be the first argument to disable .curlrc')
assert(!prodCmd.includes('-fsS') && !prodCmd.includes('-S') && !prodCmd.includes('--show-error'))
assert(!prodCmd.includes('-L') && !prodCmd.includes('--location') && !prodCmd.includes('--compressed'))
assert(!prodCmd.includes('-A') && !prodCmd.includes('--user-agent'))

// Explicit Corner User-Agent for Open-Meteo endpoints; invalid/newline UAs are ignored.
assert.strictEqual(Model.OPEN_METEO_USER_AGENT, 'corner (+https://github.com/Scottua25/corner)')
const omCmd = Model.buildCurlCommand(
  'https://api.open-meteo.com/v1/forecast?latitude=51.5&longitude=-0.1',
  5,
  Model.RESPONSE_LIMITS.openMeteoForecast,
  'curl',
  Model.OPEN_METEO_USER_AGENT
)
assert.strictEqual(omCmd[1], '-q')
assert.strictEqual(omCmd[omCmd.indexOf('-A') + 1], 'corner (+https://github.com/Scottua25/corner)')
assert(omCmd.indexOf('-A') < omCmd.indexOf('--'))
assert(!Model.buildCurlCommand('https://api.open-meteo.com/v1/forecast', 5, 65536, 'curl', '   ').includes('-A'))
assert(!Model.buildCurlCommand('https://api.open-meteo.com/v1/forecast', 5, 65536, 'curl', 'bad\r\nheader').includes('-A'))

const loopbackCmd = Model.buildCurlCommand('http://127.0.0.1:8080/geo', 4, 16384)
assert.strictEqual(loopbackCmd[loopbackCmd.indexOf('--proto') + 1], '=http')

const remoteHttpCmd = Model.buildCurlCommand('http://example.com/weather', 5, 65536)
assert.strictEqual(remoteHttpCmd[remoteHttpCmd.indexOf('--proto') + 1], '=https')

const fileCmd = Model.buildCurlCommand('file:///etc/passwd', 5, 16384)
assert.strictEqual(fileCmd[fileCmd.indexOf('--proto') + 1], '=https')

const clampedCmd = Model.buildCurlCommand('https://geo.omarchy.org/', 0, -5)
assert.strictEqual(clampedCmd[clampedCmd.indexOf('--max-time') + 1], '5')
assert.strictEqual(clampedCmd[clampedCmd.indexOf('--max-filesize') + 1], String(Model.RESPONSE_LIMITS.ipLocation))

// 4. UTF-8 byte length calculation.
assert.strictEqual(Model.utf8ByteLength(''), 0)
assert.strictEqual(Model.utf8ByteLength('hello'), 5)
assert.strictEqual(Model.utf8ByteLength('café'), 5)
assert.strictEqual(Model.utf8ByteLength('€€€'), 9)
assert.strictEqual(Model.utf8ByteLength('☀️'), 6)
assert.strictEqual(Model.utf8ByteLength('😀'), 4)

// 5. Transfer acceptance and HTTP 200 status extraction.
assert.strictEqual(Model.isTransferAccepted(0, 0, 0, 100), true)
assert.strictEqual(Model.isTransferAccepted(0, 0, 100, 100), true)
assert.strictEqual(Model.isTransferAccepted(0, 0, 101, 100), false)
assert.strictEqual(Model.isTransferAccepted(63, 0, 100, 100), false)
assert.strictEqual(Model.isTransferAccepted(18, 0, 10, 100), false)
assert.strictEqual(Model.isTransferAccepted(22, 0, 0, 100), false)
assert.strictEqual(Model.isTransferAccepted(28, 0, 10, 100), false)
assert.strictEqual(Model.isTransferAccepted(0, 1, 10, 100), false)
assert.strictEqual(Model.isTransferAccepted(0, 0, -1, 100), false)
assert.strictEqual(Model.isTransferAccepted(0, 0, NaN, 100), false)
assert.strictEqual(Model.isTransferAccepted(0, 0, 10, 0), false)

const okHttp = Model.extractHttpResponse('{"ok":true}\n200', 15, 11)
assert.strictEqual(okHttp.ok, true)
assert.strictEqual(okHttp.statusCode, 200)
assert.strictEqual(okHttp.body, '{"ok":true}')
assert.strictEqual(okHttp.bodyBytes, 11)

// Rejects non-200 responses that curl -f exits 0 on, including spoofed trailing "\n200" in body.
for (const code of ['201', '204', '206', '301', '302', '304', '307', '308', '404', '500']) {
  const raw = `{"ok":true}\n200\n${code}`
  const res = Model.extractHttpResponse(raw, Buffer.byteLength(raw), 100)
  assert.strictEqual(res.ok, false, `HTTP ${code} must be rejected`)
  assert.strictEqual(res.statusCode, Number(code))
}
assert.strictEqual(Model.extractHttpResponse('{"ok":true}', 11, 100).ok, false)
assert.strictEqual(Model.extractHttpResponse('{"ok":true}\n200', 15, 10).ok, false)

// 6. Unbounded iteration / array-like DoS protection (must return immediately without spinning).
assert.deepStrictEqual(Model.parseGeocodingResults('{"results":{"length":1000000000}}'), [])
assert.deepStrictEqual(Model.openMeteoForecastDays({ daily: { time: { length: 1000000000 } } }, '2026-12-06'), [])
assert.deepStrictEqual(Model.wttrNextForecastDays({ weather: { length: 1000000000 } }, '2026-12-06'), [])
assert.strictEqual(Model.dayIcon({ hourly: { length: 1000000000 } }), '')
assert.deepStrictEqual(Model.locationCommit('Paris', { length: 1000000000 }, 0), { name: 'Paris', latitude: null, longitude: null })

// Element-count capping on large valid arrays.
const manyGeo = {
  results: Array.from({ length: 100 }, (_, i) => ({
    name: `City${i}`, admin1: 'Region', country: 'FR', latitude: 48.85, longitude: 2.35
  }))
}
assert.strictEqual(Model.parseGeocodingResults(JSON.stringify(manyGeo)).length, Model.COLLECTION_LIMITS.geocodeResults)

// Malformed array elements are skipped safely in helper functions.
assert.strictEqual(Model.wttrNextForecastDays({ weather: [null, 42, { date: '2026-12-07' }] }, '2026-12-06').length, 1)
assert.notStrictEqual(Model.dayIcon({ hourly: [null, 'bad', { time: '1200', weatherCode: '113' }] }), '')

// 7. Strict wttr.in report validation (accepts optional/missing fields; rejects corrupt structures).
const validWttr = {
  current_condition: [{
    temp_C: '20', temp_F: '68', FeelsLikeC: '', windspeedKmph: null,
    humidity: '55', weatherCode: '113', weatherDesc: [{ value: 'Sunny' }]
  }],
  nearest_area: [{ areaName: [{ value: 'Paris' }], country: [{ value: 'France' }], latitude: '48.85', longitude: '2.35' }],
  weather: [{ date: '2026-12-07', maxtempC: '22', mintempC: '12', hourly: [{ time: '1200', weatherCode: '113' }] }]
}
assert.strictEqual(Model.parseWttrReport(JSON.stringify(validWttr)).current_condition[0].temp_C, '20')
// Minimal valid wttr with omitted optional sections.
assert.notStrictEqual(Model.parseWttrReport(JSON.stringify({ current_condition: [{ temp_C: '-3' }] })), null)

const badWttrCases = [
  '', '{bad json', 'null', '[]', '{}',
  JSON.stringify({ current_condition: [] }),
  JSON.stringify({ current_condition: [null] }),
  JSON.stringify({ current_condition: { length: 1000000000 } }),
  JSON.stringify({ current_condition: [{ temp_C: 'NaN' }] }),
  JSON.stringify({ current_condition: [{ temp_C: true }] }),
  JSON.stringify({ current_condition: [{ temp_C: '20', humidity: 'humid' }] }),
  JSON.stringify({ current_condition: [{ temp_C: '20', weatherDesc: 'Sunny' }] }),
  JSON.stringify({ current_condition: [{ temp_C: '20' }], nearest_area: 'Paris' }),
  JSON.stringify({ current_condition: [{ temp_C: '20' }], nearest_area: [{ latitude: '95', longitude: '2.35' }] }),
  JSON.stringify({ current_condition: [{ temp_C: '20' }], nearest_area: [{ latitude: '48.85' }] }),
  JSON.stringify({ current_condition: [{ temp_C: '20' }], weather: { length: 1000000000 } }),
  JSON.stringify({ current_condition: [{ temp_C: '20' }], weather: [{ date: 'not-a-date' }] }),
  JSON.stringify({ current_condition: [{ temp_C: '20' }], weather: [{ date: '2026-12-07', hourly: { length: 1000000000 } }] }),
  JSON.stringify({ current_condition: [{ temp_C: '20' }], weather: [{ date: '2026-12-07', hourly: [{ time: 'noon' }] }] }),
  JSON.stringify({ current_condition: [{ temp_C: '20' }], weather: Array.from({ length: 20 }, () => ({ date: '2026-12-07' })) })
]
for (const bad of badWttrCases) {
  assert.strictEqual(Model.parseWttrReport(bad), null, `Expected wttr rejection for: ${bad.slice(0, 80)}`)
}

// 8. Strict Open-Meteo forecast validation.
const validOpenMeteo = {
  current: { temperature_2m: 21.4, apparent_temperature: null, relative_humidity_2m: 50, wind_speed_10m: null, weather_code: 0, is_day: 1 },
  daily: { time: ['2026-12-07', '2026-12-08'], temperature_2m_max: [24, null], temperature_2m_min: [14, 12], weather_code: [0, 2] }
}
const parsedOM = Model.parseOpenMeteoForecast(JSON.stringify(validOpenMeteo))
assert.strictEqual(parsedOM.current.temperature_2m, 21.4)
// Null wind_speed_10m must not coerce to 0 mph.
assert.strictEqual(Model.openMeteoCurrentCondition(parsedOM).windspeedKmph, '')
assert.strictEqual(Model.openMeteoCurrentCondition(parsedOM).windspeedMiles, '')
// Legitimate partial daily-only and current-only reports remain valid when they carry usable weather data.
assert.notStrictEqual(Model.parseOpenMeteoForecast(JSON.stringify({ daily: { time: ['2026-12-07'], temperature_2m_max: [19] } })), null)
assert.notStrictEqual(Model.parseOpenMeteoForecast(JSON.stringify({ daily: { time: ['2026-12-07', '2026-12-08'], temperature_2m_min: [null, 11] } })), null)
assert.notStrictEqual(Model.parseOpenMeteoForecast(JSON.stringify({ daily: { time: ['2026-12-07'], weather_code: [3] } })), null)
assert.notStrictEqual(Model.parseOpenMeteoForecast(JSON.stringify({ current: { temperature_2m: 10 } })), null)

const badOpenMeteoCases = [
  '', '{truncated', 'null', '{}', '[]',
  JSON.stringify({ error: true, reason: 'rate limit' }),
  JSON.stringify({ error: true, current: { temperature_2m: 20 } }),
  JSON.stringify({ current: 'bad' }),
  JSON.stringify({ current: { temperature_2m: 'warm' } }),
  JSON.stringify({ current: { temperature_2m: true } }),
  JSON.stringify({ current: { temperature_2m: 20, wind_speed_10m: 'fast' } }),
  JSON.stringify({ current: { temperature_2m: 20 }, daily: { time: { length: 1000000000 } } }),
  JSON.stringify({ daily: { time: ['2026-12-07'] } }),
  JSON.stringify({ daily: { time: ['2026-12-07', '2026-12-08'], temperature_2m_max: [null, null], temperature_2m_min: [null, null], weather_code: [null, null] } }),
  JSON.stringify({ current: { temperature_2m: null }, daily: { time: ['2026-12-07'], temperature_2m_max: [null] } }),
  JSON.stringify({ daily: { time: ['invalid-date'], temperature_2m_max: [20] } }),
  JSON.stringify({ daily: { time: ['2026-12-07'], temperature_2m_max: [20, 21] } }),
  JSON.stringify({ daily: { time: ['2026-12-07'], temperature_2m_max: ['hot'] } }),
  JSON.stringify({ daily: { time: Array.from({ length: 20 }, () => '2026-12-07'), temperature_2m_max: Array.from({ length: 20 }, () => 20) } })
]
for (const bad of badOpenMeteoCases) {
  assert.strictEqual(Model.parseOpenMeteoForecast(bad), null, `Expected Open-Meteo rejection for: ${bad.slice(0, 80)}`)
}

// 9. Strict IP location and geocoding coordinate/type validation.
assert.deepStrictEqual(Model.parseLocationFile('{"name":"Paris","latitude":48.85,"longitude":2.35}'), { name: 'Paris', latitude: 48.85, longitude: 2.35 })
assert.deepStrictEqual(Model.parseLocationFile('{"name":"London"}'), { name: 'London', latitude: null, longitude: null })
assert.deepStrictEqual(Model.parseLocationFile('{"name":"Pole","latitude":-90,"longitude":180}'), { name: 'Pole', latitude: -90, longitude: 180 })
for (const badLoc of [
  '[]',
  '{"name":123,"latitude":48,"longitude":2}',
  '{"name":"BadLat","latitude":91,"longitude":2}',
  '{"name":"BadLon","latitude":48,"longitude":-181}',
  '{"name":"Half","latitude":48.85}',
  '{"name":"Bool","latitude":true,"longitude":false}'
]) {
  assert.deepStrictEqual(Model.parseLocationFile(badLoc), { name: '', latitude: null, longitude: null }, `Expected unset for: ${badLoc}`)
}
assert.strictEqual(Model.wttrLocationQuery('Paris', 95, 2.35), 'Paris')

const mixedGeo = {
  results: [
    null,
    { name: 123, latitude: 48.85, longitude: 2.35 },
    { name: 'OutOfRange', latitude: 95, longitude: 2.35 },
    { name: 'BoolCoord', latitude: true, longitude: 2.35 },
    { name: 'Paris', admin1: 'Ile-de-France', country: 'France', latitude: 48.85, longitude: 2.35 }
  ]
}
assert.deepStrictEqual(Model.parseGeocodingResults(JSON.stringify(mixedGeo)), [
  { name: 'Paris', description: 'Ile-de-France, France', latitude: 48.85, longitude: 2.35 }
])

// Weather cache schema validation (Finding #5)
const cacheWttr = { current_condition: [{ temp_C: '20', temp_F: '68', weatherCode: '113' }] }
const cacheDaily = { current: { temperature_2m: 20, weather_code: 0, is_day: 1 }, daily: { time: ['2026-12-09'], temperature_2m_max: [22], temperature_2m_min: [10], weather_code: [0] } }
const cacheNow = 1796750000000
const goodCache = JSON.stringify({
  version: 1,
  provider: 'wttr.in+open-meteo|default',
  location: 'Paris',
  updatedAt: cacheNow - 60000,
  report: cacheWttr,
  daily: cacheDaily
})
const parsedCache = Model.parseWeatherCache(goodCache, 'wttr.in+open-meteo|default', 'Paris', cacheNow)
assert.ok(parsedCache && parsedCache.report && parsedCache.daily)
assert.strictEqual(parsedCache.updatedAt, cacheNow - 60000)

// Rejects mismatched provider/location/version, future timestamp, empty payload, and schema-invalid report/daily
assert.strictEqual(Model.parseWeatherCache(goodCache, 'wttr.in+open-meteo|other', 'Paris', cacheNow), null)
assert.strictEqual(Model.parseWeatherCache(goodCache, 'wttr.in+open-meteo|default', 'London', cacheNow), null)
assert.strictEqual(Model.parseWeatherCache(JSON.stringify({ version: 2, provider: 'p', location: 'l', updatedAt: cacheNow, report: cacheWttr }), 'p', 'l', cacheNow), null)
assert.strictEqual(Model.parseWeatherCache(JSON.stringify({ version: 1, provider: 'p', location: 'l', updatedAt: cacheNow + 400000, report: cacheWttr }), 'p', 'l', cacheNow), null)
assert.strictEqual(Model.parseWeatherCache(JSON.stringify({ version: 1, provider: 'p', location: 'l', updatedAt: cacheNow, report: null, daily: null }), 'p', 'l', cacheNow), null)
assert.strictEqual(Model.parseWeatherCache(JSON.stringify({ version: 1, provider: 'p', location: 'l', updatedAt: cacheNow, report: { current_condition: { length: 1000000000 } } }), 'p', 'l', cacheNow), null)
assert.strictEqual(Model.parseWeatherCache(JSON.stringify({ version: 1, provider: 'p', location: 'l', updatedAt: cacheNow, daily: { daily: { time: ['not-a-date'] } } }), 'p', 'l', cacheNow), null)
assert.strictEqual(Model.parseWeatherCache(JSON.stringify({ version: 1, provider: 'p', location: 'l', updatedAt: cacheNow, report: cacheWttr, daily: { current: { temperature_2m: 'NaN' } } }), 'p', 'l', cacheNow), null)
assert.strictEqual(Model.parseWeatherCache(' '.repeat(Model.WEATHER_CACHE_MAX_BYTES + 1), 'p', 'l', cacheNow), null)

console.log('Weather model and transfer validation tests passed')
