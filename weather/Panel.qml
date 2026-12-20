import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import ".." as Corner
import "Model.js" as Model

Panel {
  id: root
  property bool destroying: false
  moduleName: "omarchy.weather"
  ipcTarget: ""
  readonly property real preferredContentHeight: keyCatcher.implicitHeight
  property bool viewActive: false
  property bool weatherEnabled: true
  property bool displayActive: false
  property string cornerLocation: ""
  property string cornerClockFormat: "h:mm AP"
  readonly property string cacheKey: cornerLocation
  property string cornerProvider: "default"
  readonly property string cacheProvider: "wttr.in+open-meteo|" + cornerProvider
  property double updatedAt: 0
  property bool lastFailure: false
  property int nextRefreshDelay: 1800000
  property double nowMs: Date.now()
  readonly property bool fetching: forecastProc.busy || dailyForecastProc.busy || locationProc.busy
  readonly property bool stale: updatedAt > 0 && (lastFailure || nowMs - updatedAt >= refreshMinutes * 60000)
  readonly property string updatedLabel: !weatherEnabled ? "Updates disabled" : updatedAt ? (stale ? "Stale · " : "Updated ") + Qt.formatTime(new Date(updatedAt), cornerClockFormat) : "Not updated"
  Timer { interval: 60000; repeat: true; running: root.weatherEnabled && root.displayActive; onTriggered: root.nowMs = Date.now() }
  onDisplayActiveChanged: if (displayActive) nowMs = Date.now()
  onWeatherEnabledChanged: {
    if (weatherEnabled) {
      loadCache()
      startupRefresh.restart()
    } else {
      startupRefresh.stop(); refreshTimer.stop(); forecastRetryTimer.stop(); dailyForecastRetryTimer.stop(); geocodeDebounce.stop()
      forecastProc.cancel(); dailyForecastProc.cancel(); locationProc.cancel(); geocodeProc.cancel(); cacheReadProc.cancel()
      detectingLocation = false
      if (editingLocation) cancelEditingLocation()
    }
  }
  readonly property string cacheDir: (Quickshell.env("XDG_CACHE_HOME") || Quickshell.env("HOME") + "/.cache") + "/omarchy-corner"
  readonly property string cachePath: cacheDir + "/weather.json"
  Corner.BoundedProcess {
    id: cacheReadProc
    maxBytes: Model.WEATHER_CACHE_MAX_BYTES
    timeoutMs: 4000
    onCompleted: function(ok, output) {
      if (!root || root.destroying || !root.weatherEnabled || !ok || output === "") return
      let cached = Model.parseWeatherCache(output, root.cacheProvider, root.cacheKey, Date.now())
      if (!cached) { console.warn("corner: invalid weather cache"); return }
      if (cached.report) root.report = cached.report
      if (cached.daily) root.dailyForecastReport = cached.daily
      root.updatedAt = cached.updatedAt
      root.nowMs = Date.now()
      root.label = Model.currentIcon(root.current, root.label)
    }
  }
  FileView {
    id: cacheFile
    path: root.cachePath
    preload: false
    blockLoading: false
    watchChanges: false
    atomicWrites: true
    printErrors: false
  }
  function loadCache() {
    if (destroying || !weatherEnabled) return
    cacheReadProc.startCommand([
      "sh", "-c",
      "mkdir -p -- \"$1\" && [ -f \"$2\" ] && [ ! -L \"$2\" ] && cat -- \"$2\"",
      "corner-weather-cache", root.cacheDir, root.cachePath
    ], true)
  }
  function saveCache() {
    if (destroying || (!report && !dailyForecastReport)) return
    let payload = JSON.stringify({ version: 1, provider: cacheProvider, location: cacheKey, updatedAt: updatedAt, report: report, daily: dailyForecastReport })
    if (Model.utf8ByteLength(payload) > Model.WEATHER_CACHE_MAX_BYTES) return
    cacheFile.setText(payload)
  }
  function acceptWeather() {
    updatedAt = Date.now(); nowMs = updatedAt; lastFailure = false
    saveCache(); nextRefreshDelay = refreshMinutes * 60000; if (weatherEnabled) refreshTimer.restart()
  }
  function invalidateCache() { report = null; dailyForecastReport = null; updatedAt = 0; lastFailure = false; loadCache() }
  Component.onCompleted: if (weatherEnabled) loadCache()
  Component.onDestruction: {
    destroying = true
    startupRefresh.stop(); refreshTimer.stop(); forecastRetryTimer.stop(); dailyForecastRetryTimer.stop(); geocodeDebounce.stop()
    forecastProc.cancel(); dailyForecastProc.cancel(); locationProc.cancel(); geocodeProc.cancel(); cacheReadProc.cancel()
    curlVersionProc.cancelCheck()
  }
  onCacheKeyChanged: { invalidateCache(); if (weatherEnabled) startupRefresh.restart() }
  onCacheProviderChanged: { invalidateCache(); if (weatherEnabled) startupRefresh.restart() }
  onRefreshMinutesChanged: if (weatherEnabled) startupRefresh.restart()
  signal cornerLocationRequested(string value)
  function applyLocation() { configuredLocationState = {name: cornerLocation, latitude: null, longitude: null} }
  onCornerLocationChanged: applyLocation()
  signal backRequested()
  onViewActiveChanged: { if (viewActive) controller.show(); else close() }
  manageIpc: false

  property var anchorItem: null
  property bool openedFromHotkey: false

  // The bar tracks the widget mounted in its slot — BarWidget.qml — not this
  // nested panel. Everything the bar identifies a panel by has to be that
  // widget: the popout coordinator (and with it the open-panel dot under the
  // pill) compares against `slot.activeItem`, and switchPanelFrom looks the
  // slot up the same way.
  property var hostWidget: null
  readonly property var barIdentity: hostWidget || root

  function open() {
    openedFromHotkey = false
    setCenterHoverRevealSuppressed(false)
    root.controller.show()
    if (weatherEnabled && (!updatedAt || Date.now() - updatedAt >= refreshMinutes * 60000)) startupRefresh.restart()
  }

  function openFromHotkey() {
    openedFromHotkey = true
    root.controller.show()
    if (weatherEnabled && (!updatedAt || Date.now() - updatedAt >= refreshMinutes * 60000)) startupRefresh.restart()
    // Set after showing, not before: showing hands the popout coordinator
    // over, which closes whichever panel was open, and that close clears the
    // shared flag. Deferring means the panel taking over always wins, while
    // a handoff to a panel that does not manage the flag still leaves it
    // cleared rather than stuck on.
    Qt.callLater(function() {
      if (root && !root.destroying && root.opened) setCenterHoverRevealSuppressed(true)
    })
  }

  function close() {
    setCenterHoverRevealSuppressed(false)
    if (root.editingLocation) root.cancelEditingLocation()
    root.controller.hide()
  }

  function toggle() {
    if (root.opened) root.close()
    else root.openFromHotkey()
  }

  function switchPanel(direction) {
    if (root.bar && typeof root.bar.switchPanelFrom === "function")
      return root.bar.switchPanelFrom(root.barIdentity, direction)
    return false
  }

  function setCenterHoverRevealSuppressed(value) {
    if (root.bar && typeof root.bar.setCenterHoverRevealSuppressed === "function")
      root.bar.setCenterHoverRevealSuppressed(value)
    else if (root.bar && "centerHoverRevealSuppressed" in root.bar)
      root.bar.centerHoverRevealSuppressed = value
  }

  // Parsed wttr.in j1 response. Kept on failure so stale data stays visible.
  property var report: null
  property var dailyForecastReport: null

  // Configured location, read from the weather.json state file (owned by
  // omarchy-weather-location). The watch makes hand edits take effect live.
  property var configuredLocationState: ({ name: "", latitude: null, longitude: null })
  readonly property string configuredLocation: configuredLocationState.name

  // With nothing configured, where geo.omarchy.org places this network, in the
  // same shape. Kept when a later lookup fails.
  property var detectedLocationState: ({ name: "", latitude: null, longitude: null })
  property bool detectingLocation: false
  readonly property bool autoLocation: Model.isAutoLocation(configuredLocationState)
  // Location detection is scheduled after the cache has loaded.

  // The query is the wttr.in path segment (coordinates when known, else the
  // encoded name); empty means wttr.in's own IP auto-detect, used only when
  // geo.omarchy.org could not answer.
  readonly property var locationState: Model.effectiveLocation(configuredLocationState, detectedLocationState)
  readonly property string locationQuery: Model.wttrLocationQuery(locationState.name, locationState.latitude, locationState.longitude)

  // Keep the previous report visible while the new location loads. The
  // editor remains open with a spinner, so stale data is never presented
  // under the newly configured location label.
  onLocationQueryChanged: {
    if (savingLocation) savingLocationQueryStarted = true
    forecastRetries = 0
    dailyForecastRetries = 0
    forecastProc.cancel()
    dailyForecastProc.cancel()
    if (weatherEnabled) startupRefresh.restart()
  }

  property string wttrBaseUrl: "https://wttr.in/"
  property string openMeteoForecastBaseUrl: "https://api.open-meteo.com/v1/forecast"
  property string openMeteoGeocodeBaseUrl: "https://geocoding-api.open-meteo.com/v1/search"
  property string locationServiceUrl: "https://geo.omarchy.org/"
  property int wttrTimeoutSeconds: 10
  property int openMeteoTimeoutSeconds: 5
  property int geocodeTimeoutSeconds: 5
  property int locationTimeoutSeconds: 4
  property string curlBinary: "curl"
  property string curlSupportState: "unknown"
  onCurlBinaryChanged: {
    curlVersionProc.cancelCheck()
    curlSupportState = "unknown"
  }

  function ensureCurlChecked() {
    if (curlSupportState !== "unknown") return
    curlSupportState = "checking"
    curlVersionProc.startCheck()
  }

  property int forecastRetries: 0
  property int dailyForecastRetries: 0

  // Click-to-edit state for the location label.
  property bool editingLocation: false
  property bool savingLocation: false
  property bool savingLocationQueryStarted: false
  property var locationSuggestions: []
  property int suggestionIndex: 0
  property string geocodePendingQuery: ""
  property string geocodeActiveQuery: ""

  // Shared hero/bar icon state, updated with each successful weather response.
  property string label: ""

  // wttr's current conditions when available; open-meteo's (bundled with the
  // much faster daily forecast fetch) fill the hero while wttr is in flight.
  readonly property bool hasConfiguredCoordinates: Model.parseCoordinate(configuredLocationState.latitude, -90, 90) !== null && Model.parseCoordinate(configuredLocationState.longitude, -180, 180) !== null
  readonly property bool hasCoordinates: Model.parseCoordinate(locationState.latitude, -90, 90) !== null && Model.parseCoordinate(locationState.longitude, -180, 180) !== null
  readonly property var openMeteoCurrent: Model.openMeteoCurrentCondition(dailyForecastReport)
  readonly property var current: (hasCoordinates && openMeteoCurrent) ? openMeteoCurrent : ((report && report.current_condition && report.current_condition[0]) ? report.current_condition[0] : openMeteoCurrent)
  readonly property var areaInfo: report && report.nearest_area && report.nearest_area[0] ? report.nearest_area[0] : null
  readonly property var forecastDays: buildForecastDays()
  readonly property string reportCountry: areaInfo && areaInfo.country && areaInfo.country[0] ? areaInfo.country[0].value : ""

  readonly property bool useImperial: Model.shouldUseImperial(setting("unit", ""), Qt.locale().name, reportCountry)

  // Auto-refresh interval in minutes; clamped to a sane minimum.
  readonly property int refreshMinutes: Math.max(5, parseInt(setting("refreshMinutes", 30), 10) || 30)

  readonly property string reportLocation:  configuredLocation || (autoLocation ? detectedLocationState.name : "") || (areaInfo && areaInfo.areaName && areaInfo.areaName[0] ? areaInfo.areaName[0].value : "")
  readonly property string reportTempNum:   current ? displayNumber(useImperial ? current.temp_F : current.temp_C) : ""
  readonly property string tempUnit:        "°" + (useImperial ? "F" : "C")
  readonly property string reportFeels:     current ? formatTemp(useImperial ? current.FeelsLikeF : current.FeelsLikeC) : ""
  readonly property string reportWind:      current ? (useImperial ? (displayNumber(current.windspeedMiles) + " mph") : (displayNumber(current.windspeedKmph) + " km/h")) : ""
  readonly property string reportHumidity:  current ? (displayNumber(current.humidity) + "%") : ""

  // The report's numbers arrive as strings ("13"), and blank when missing.
  function displayNumber(value) {
    if (value === undefined || value === null || value === "") return ""
    return Commons.I18n.formatNumber(value)
  }

  function startForecast() {
    if (!weatherEnabled || forecastProc.busy) return
    forecastProc.startUrl(wttrBaseUrl + root.locationQuery + "?format=j1")
  }

  function refresh() {
    if (!weatherEnabled || fetching) return
    forecastRetryTimer.stop(); dailyForecastRetryTimer.stop()
    // Each full refresh cycle gets a fresh retry budget, so an earlier
    // exhausted round (e.g. waking with the network still down) doesn't
    // starve retries for the rest of the session.
    forecastRetries = 0
    dailyForecastRetries = 0
    // Until geo.omarchy.org answers there is nothing to ask for: wait for it
    // rather than have wttr.in look this machine up. Its answer, or its
    // failure, refreshes again.
    if (detectingLocation && locationQuery === "") return
    startForecast()
    // With coordinates this fetches open-meteo right away — no need to wait
    // for the slow wttr response. Without them it's a no-op until wttr
    // reports the area.
    refreshDailyForecast(null)
  }

  function detectLocation() {
    if (!weatherEnabled || locationProc.busy) return
    detectingLocation = true
    locationProc.startUrl(locationServiceUrl)
  }

  function refreshDailyForecast(sourceReport) {
    if (!weatherEnabled || dailyForecastProc.busy) return

    var lat = Model.parseCoordinate(root.locationState.latitude, -90, 90)
    var lon = Model.parseCoordinate(root.locationState.longitude, -180, 180)
    if (lat === null || lon === null) {
      var area = sourceReport && sourceReport.nearest_area && sourceReport.nearest_area[0] ? sourceReport.nearest_area[0] : root.areaInfo
      if (!area) return
      lat = Model.parseCoordinate(area.latitude, -90, 90)
      lon = Model.parseCoordinate(area.longitude, -180, 180)
    }
    if (lat === null || lon === null) return

    var url = openMeteoForecastBaseUrl
      + "?latitude=" + encodeURIComponent(String(lat))
      + "&longitude=" + encodeURIComponent(String(lon))
      + "&daily=weather_code,temperature_2m_max,temperature_2m_min"
      + "&current=temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code,is_day"
      + "&forecast_days=4"
      + "&timezone=auto"
    dailyForecastProc.startUrl(url)
  }

  // ---- Location editing. Clicking the location label swaps it for a search
  //      field; picking a geocoded suggestion persists name + coordinates to
  //      the module's shell.json entry. An empty commit returns to auto.
  // The search field lives in the panel's lazily built content.
  function locationInput() {
    return panel.loadedContent ? panel.loadedContent.locationField : null
  }

  function startEditingLocation() {
    if (!weatherEnabled) return
    editingLocation = true
    savingLocation = false
    savingLocationQueryStarted = false
    locationSuggestions = []
    suggestionIndex = 0
    Qt.callLater(function() {
      if (!root || root.destroying || !root.editingLocation) return
      var locationField = root.locationInput()
      if (!locationField) return
      locationField.text = root.configuredLocation
      locationField.selectAll()
      locationField.forceActiveFocus()
    })
  }

  function cancelEditingLocation() {
    editingLocation = false
    savingLocation = false
    savingLocationQueryStarted = false
    locationSuggestions = []
    geocodePendingQuery = ""
    geocodeActiveQuery = ""
    geocodeDebounce.stop()
    geocodeProc.cancel()
    Qt.callLater(function() { if (root && !root.destroying && panel && panel.loadedContent) panel.loadedContent.forceActiveFocus() })
  }

  function commitLocation() {
    var locationField = root.locationInput()
    if (!locationField) return
    var location = Model.locationCommit(locationField.text, locationSuggestions, suggestionIndex)
    if (location.name === "") {
      clearLocation()
      return
    }
    savingLocation = true
    savingLocationQueryStarted = false
    configuredLocationState = {
      name: location.name,
      latitude: location.latitude,
      longitude: location.longitude
    }
    persistLocation(location.name, location.latitude, location.longitude)
  }

  function clearLocation() {
    persistLocation("", null, null)
    cancelEditingLocation()
  }

  function pickSuggestion(suggestion) {
    if (!suggestion) return
    savingLocation = true
    savingLocationQueryStarted = false
    configuredLocationState = {
      name: suggestion.name,
      latitude: suggestion.latitude,
      longitude: suggestion.longitude
    }
    persistLocation(suggestion.name, suggestion.latitude, suggestion.longitude)
  }

  function finishSavingLocation() {
    if (savingLocation && savingLocationQueryStarted) cancelEditingLocation()
  }

  function persistLocation(name, latitude, longitude) {
    cornerLocationRequested(name)
    Qt.callLater(function() {
      if (!root || root.destroying) return
      if (root.cornerLocation !== name) { root.applyLocation(); root.cancelEditingLocation(); return }
      if (root.savingLocation && !root.savingLocationQueryStarted) { root.savingLocationQueryStarted = true; root.refresh() }
    })
  }

  // Debounced geocoding. Only one curl runs at a time; if the query moved on
  // while a fetch was in flight, the latest query is fetched right after.
  function requestGeocode() {
    if (!weatherEnabled) return
    var locationField = root.locationInput()
    var query = locationField ? locationField.text.trim() : ""
    if (query.length < 2) {
      locationSuggestions = []
      geocodePendingQuery = ""
      geocodeActiveQuery = ""
      geocodeProc.cancel()
      return
    }
    geocodePendingQuery = query
    if (!geocodeProc.busy) startGeocode()
  }

  function startGeocode() {
    if (!weatherEnabled) return
    geocodeActiveQuery = geocodePendingQuery
    geocodeProc.startUrl(openMeteoGeocodeBaseUrl
      + "?name=" + encodeURIComponent(geocodeActiveQuery)
      + "&count=5&language=en&format=json")
  }

  function buildForecastDays() {
    return Model.buildForecastDays(report, dailyForecastReport, Qt.formatDate(new Date(), "yyyy-MM-dd"))
  }

  function openMeteoForecastDays() {
    return Model.openMeteoForecastDays(dailyForecastReport, Qt.formatDate(new Date(), "yyyy-MM-dd"))
  }

  function wttrNextForecastDays() {
    return Model.wttrNextForecastDays(report, Qt.formatDate(new Date(), "yyyy-MM-dd"))
  }

  function isFutureForecastDate(dateString) {
    return Model.isFutureForecastDate(dateString, Qt.formatDate(new Date(), "yyyy-MM-dd"))
  }

  function roundedTemp(value) {
    return Model.roundedTemp(value)
  }

  function celsiusToFahrenheit(value) {
    return Model.celsiusToFahrenheit(value)
  }

  function formatTemp(value) {
    return Model.formatTemp(value, useImperial, Commons.I18n.formatNumber)
  }

  function dayName(dateString) {
    var locale = Qt.locale(Commons.I18n.formatLocale)
    return Model.dayName(dateString, function(date) { return locale.standaloneDayName(date.getDay(), Locale.LongFormat) })
  }

  // Bare degree value (no unit letter), used in the forecast row.
  function bareTempForDay(day, kind) {
    return Model.bareTempForDay(day, kind, useImperial, Commons.I18n.formatNumber)
  }

  // Representative icon for a forecast day: the hourly entry nearest noon.
  function dayIcon(day) {
    return Model.dayIcon(day)
  }

  function iconForOpenMeteoCode(code) {
    return Model.iconForOpenMeteoCode(code)
  }

  // Mirrors omarchy-weather-icon's wttr.in code → nerd-font glyph mapping.
  function iconForCode(code, night) {
    return Model.iconForCode(code, night)
  }

  // Verify once per panel session that curl >= 8.4.0 is available so
  // --max-filesize enforces pre-buffering caps on chunked/unknown-length
  // transfers. Fails closed before any remote retrieval on older/missing curl.
  Process {
    id: curlVersionProc
    property int checkId: 0
    property int activeCheckId: 0
    property bool hasStarted: false
    property bool hasExited: false
    property bool hasStreamFinished: false
    property bool settled: false
    property int lastExitCode: -1
    property int lastExitStatus: -1
    property string versionText: ""
    property int versionBytes: 0

    property Timer curlVersionDeadline: Timer {
      interval: 5000
      repeat: false
      onTriggered: {
        if (!root || root.destroying || curlVersionProc.settled || curlVersionProc.activeCheckId === 0) return
        curlVersionProc.finishCheck(false)
        if (curlVersionProc.running) curlVersionProc.signal(15)
      }
    }

    function startCheck() {
      if (running) cancelCheck()
      checkId += 1
      activeCheckId = checkId
      hasStarted = false
      hasExited = false
      hasStreamFinished = false
      settled = false
      lastExitCode = -1
      lastExitStatus = -1
      versionText = ""
      versionBytes = 0
      command = Model.buildCurlVersionCommand(root.curlBinary)
      curlVersionDeadline.restart()
      running = true
    }

    function cancelCheck() {
      curlVersionDeadline.stop()
      checkId += 1
      activeCheckId = 0
      hasStarted = false
      hasExited = false
      hasStreamFinished = false
      settled = true
      lastExitCode = -1
      lastExitStatus = -1
      versionText = ""
      versionBytes = 0
      if (running) running = false
    }

    function finishCheck(supported) {
      curlVersionDeadline.stop()
      settled = true
      activeCheckId = 0
      versionText = ""
      versionBytes = 0
      if (!supported) console.warn("corner: curl >= 8.4.0 is required for bounded weather fetches")
      if (root && !root.destroying) root.curlSupportState = supported ? "supported" : "unsupported"
    }

    function maybeResolve(expectedId) {
      if (settled || expectedId === 0 || expectedId !== activeCheckId) return
      if (!hasExited) return
      if (lastExitStatus !== Model.CURL_NORMAL_EXIT || lastExitCode !== 0) {
        finishCheck(false)
        return
      }
      if (!hasStreamFinished) return
      let supported = versionBytes <= Model.CURL_VERSION_MAX_BYTES && Model.isCurlVersionSupported(versionText)
      finishCheck(supported)
    }

    onStarted: if (!settled && activeCheckId !== 0) hasStarted = true
    onExited: function(exitCode, exitStatus) {
      let expectedId = activeCheckId
      if (settled || expectedId === 0 || !hasStarted) return
      hasExited = true
      lastExitCode = exitCode
      lastExitStatus = exitStatus
      maybeResolve(expectedId)
    }
    onRunningChanged: {
      if (!running && !settled && activeCheckId !== 0 && !hasStarted) {
        let failedId = activeCheckId
        Qt.callLater(function() {
          if (!root || root.destroying || !curlVersionProc || curlVersionProc.settled || curlVersionProc.activeCheckId !== failedId || curlVersionProc.running || curlVersionProc.hasStarted) return
          curlVersionProc.finishCheck(false)
        })
      }
    }
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        let expectedId = curlVersionProc.activeCheckId
        if (curlVersionProc.settled || expectedId === 0 || !curlVersionProc.hasStarted) return
        curlVersionProc.hasStreamFinished = true
        let hasBytes = data !== undefined && data !== null && typeof data.byteLength === "number"
        let byteCount = hasBytes ? data.byteLength : Model.utf8ByteLength(String(text || ""))
        curlVersionProc.versionBytes = byteCount
        curlVersionProc.versionText = byteCount <= Model.CURL_VERSION_MAX_BYTES ? String(text || "") : ""
        curlVersionProc.maybeResolve(expectedId)
      }
    }
  }

  BoundedFetch {
    id: forecastProc
    curlBinary: root.curlBinary
    curlSupportState: root.curlSupportState
    onCurlCheckNeeded: root.ensureCurlChecked()
    timeoutSeconds: root.wttrTimeoutSeconds
    maxBytes: Model.RESPONSE_LIMITS.wttrForecast
    onCompleted: function(ok, responseText) {
      if (!root.weatherEnabled) return
      var parsed = ok ? Model.parseWttrReport(responseText) : null
      if (!parsed) {
        // Keep last-good report visible, but try again shortly.
        root.scheduleForecastRetry()
        return
      }
      root.report = parsed
      root.acceptWeather()
      if (!root.hasConfiguredCoordinates)
        root.label = Model.provisionalCurrentIcon(parsed.current_condition && parsed.current_condition[0], root.label)
      root.forecastRetries = 0
      if (Model.weatherResponseCompletesSave(root.hasConfiguredCoordinates, "wttr"))
        root.finishSavingLocation()
      // Known coordinates already drove the fast open-meteo fetch from
      // refresh(); only a name, or wttr's own IP lookup, needs the area
      // wttr reported.
      if (!root.hasCoordinates)
        root.refreshDailyForecast(parsed)
    }
  }

  // wttr.in can be slow or flaky, especially for a location it hasn't
  // cached yet. Retry a few times before leaving it to the refresh timer.
  function scheduleForecastRetry() {
    if (!weatherEnabled) return
    lastFailure = true; nowMs = Date.now()
    if (curlSupportState === "unsupported") return
    if (forecastRetries >= 3) return
    forecastRetries++
    forecastRetryTimer.restart()
  }

  Timer {
    id: forecastRetryTimer
    interval: Math.min(600000, 60000 * Math.pow(2, Math.max(0, root.forecastRetries - 1)))
    onTriggered: root.startForecast()
  }

  // With configured coordinates this fetch is the only thing that updates the
  // bar icon, so a dropped response (e.g. waking before the network is back)
  // must retry rather than wait out the refresh timer with a stale icon.
  function scheduleDailyForecastRetry() {
    if (!weatherEnabled) return
    lastFailure = true; nowMs = Date.now()
    if (curlSupportState === "unsupported") return
    if (dailyForecastRetries >= 3) return
    dailyForecastRetries++
    dailyForecastRetryTimer.restart()
  }

  Timer {
    id: dailyForecastRetryTimer
    interval: Math.min(600000, 60000 * Math.pow(2, Math.max(0, root.dailyForecastRetries - 1)))
    onTriggered: root.refreshDailyForecast(null)
  }

  BoundedFetch {
    id: dailyForecastProc
    curlBinary: root.curlBinary
    curlSupportState: root.curlSupportState
    userAgent: Model.OPEN_METEO_USER_AGENT
    onCurlCheckNeeded: root.ensureCurlChecked()
    timeoutSeconds: root.openMeteoTimeoutSeconds
    maxBytes: Model.RESPONSE_LIMITS.openMeteoForecast
    onCompleted: function(ok, responseText) {
      if (!root.weatherEnabled) return
      var parsed = ok ? Model.parseOpenMeteoForecast(responseText) : null
      if (!parsed) {
        // Keep last-good daily forecast visible, but try again shortly.
        root.scheduleDailyForecastRetry()
        return
      }
      var parsedCurrent = Model.openMeteoCurrentCondition(parsed)
      root.dailyForecastReport = parsed
      root.acceptWeather()
      root.label = Model.currentIcon(parsedCurrent, root.label)
      root.dailyForecastRetries = 0
      if (Model.weatherResponseCompletesSave(root.hasConfiguredCoordinates, "open-meteo"))
        root.finishSavingLocation()
    }
  }

  BoundedFetch {
    id: geocodeProc
    curlBinary: root.curlBinary
    curlSupportState: root.curlSupportState
    userAgent: Model.OPEN_METEO_USER_AGENT
    onCurlCheckNeeded: root.ensureCurlChecked()
    timeoutSeconds: root.geocodeTimeoutSeconds
    maxBytes: Model.RESPONSE_LIMITS.openMeteoGeocode
    onCompleted: function(ok, responseText) {
      if (!root.weatherEnabled) return
      root.locationSuggestions = (ok && root.editingLocation) ? Model.parseGeocodingResults(responseText) : []
      root.suggestionIndex = 0
      if (root.editingLocation && root.geocodePendingQuery !== root.geocodeActiveQuery) Qt.callLater(function() { if (root && !root.destroying && root.editingLocation) root.startGeocode() })
    }
  }

  Timer {
    id: geocodeDebounce
    interval: 300
    onTriggered: root.requestGeocode()
  }

  // Omarchy's own lookup: city and coordinates from Cloudflare's view of
  // this network, in weather.json's shape.
  BoundedFetch {
    id: locationProc
    curlBinary: root.curlBinary
    curlSupportState: root.curlSupportState
    onCurlCheckNeeded: root.ensureCurlChecked()
    timeoutSeconds: root.locationTimeoutSeconds
    maxBytes: Model.RESPONSE_LIMITS.ipLocation
    onCompleted: function(ok, responseText) {
      if (!root.weatherEnabled) return
      root.detectingLocation = false
      var detected = ok ? Model.parseLocationFile(responseText) : Model.parseLocationFile("")
      var query = Model.wttrLocationQuery(detected.name, detected.latitude, detected.longitude)
      // A new place changes locationQuery, which refreshes. An unchanged
      // one was already fetched; a failure keeps the last place, or with
      // none falls back to wttr.in's own lookup.
      if (query !== "" && query !== root.locationQuery)
        root.detectedLocationState = detected
      else if (root.locationQuery === "")
        root.refresh()
    }
  }

  Timer {
    id: startupRefresh; interval: 1500; running: root.weatherEnabled
    onTriggered: {
      if (!root.weatherEnabled) return
      if (root.updatedAt && Date.now() - root.updatedAt < root.refreshMinutes * 60000) { root.nextRefreshDelay = Math.max(1000, root.refreshMinutes * 60000 - (Date.now() - root.updatedAt)); refreshTimer.restart() }
      else if (root.autoLocation && !root.detectedLocationState.name) root.detectLocation()
      else root.refresh()
    }
  }
  Timer {
    id: refreshTimer
    interval: root.nextRefreshDelay
    repeat: false
    onTriggered: root.refresh()
  }

  Item {
    id: panel
    anchors.fill: parent
    property var loadedContent: keyCatcher
    PanelKeyCatcher {
      id: keyCatcher
      property alias locationField: locationField
      implicitHeight: weatherColumn.implicitHeight
      anchors.fill: parent
      blocked: root.editingLocation
      onReturnRequested: root.startEditingLocation()
      onCloseRequested: root.backRequested()
      onTabRequested: function(direction) { root.switchPanel(direction) }

      Flickable {
        id: weatherScroll
        anchors.fill: parent
        contentWidth: width
        contentHeight: weatherColumn.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        interactive: contentHeight > height

        Column {
          id: weatherColumn
          width: weatherScroll.width
          spacing: Style.space(14)

      // ---- Hero row: big icon + temp on the left; location and stats stacked on the right.
      Item {
        width: parent.width
        height: Math.max(heroLeft.height, heroRight.height)

        Row {
          id: heroLeft
          anchors.left: parent.left
          anchors.leftMargin: Style.space(16)
          anchors.verticalCenter: parent.verticalCenter
          spacing: Style.space(16)

          Text {
            id: heroIcon
            textFormat: Text.PlainText
            anchors.verticalCenter: parent.verticalCenter
            anchors.verticalCenterOffset: 5
            text: root.label || "—"
            color: root.bar.foreground
            font.family: root.bar.fontFamily
            // Decorative condition emoji; intentionally larger than the
            // Style.font.* scale's displayLarge (28).
            font.pixelSize: 64
          }

          Row {
            anchors.verticalCenter: parent.verticalCenter
            spacing: Style.space(2)
            // A reading and its unit ("13 °C") stay in that order in a
            // right-to-left layout too, the way bidi text keeps them.
            LayoutMirroring.enabled: false

            Text {
              id: tempBig
              textFormat: Text.PlainText
              text: root.reportTempNum || "—"
              color: root.bar.foreground
              font.family: root.bar.fontFamily
              // Hero temperature read-out; deliberately oversized, outside
              // the Style.font.* scale.
              font.pixelSize: 56
              font.bold: true
            }
            Text {
              textFormat: Text.PlainText
              text: root.current ? root.tempUnit : ""
              color: root.bar.foreground
              font.family: root.bar.fontFamily
              font.pixelSize: Style.font.display
              anchors.top: tempBig.top
              anchors.topMargin: Style.space(10)
            }
          }
        }

        Column {
          id: heroRight
          width: weatherStats.implicitWidth
          anchors.right: parent.right
          anchors.rightMargin: Style.space(20)
          anchors.verticalCenter: parent.verticalCenter
          spacing: Style.space(12)

          Row {
            visible: !root.editingLocation && root.reportLocation !== ""
            spacing: Style.space(6)

            TapHandler {
              onTapped: root.startEditingLocation()
            }
            HoverHandler {
              cursorShape: Qt.PointingHandCursor
            }

            Text {
              text: ""  // nf-fa-map_marker
              color: Qt.darker(root.bar.foreground, 1.4)
              font.family: root.bar.fontFamily
              font.pixelSize: Style.font.body
              anchors.verticalCenter: parent.verticalCenter
            }
            Text {
              textFormat: Text.PlainText
              text: (root.reportLocation || "").toUpperCase()
              color: Qt.darker(root.bar.foreground, 1.4)
              font.family: root.bar.fontFamily
              font.pixelSize: Style.font.body
              font.letterSpacing: 1
              anchors.verticalCenter: parent.verticalCenter
            }
          }

          Row {
            visible: root.editingLocation
            spacing: Style.space(6)

            TextField {
              id: locationField
              width: Style.space(190)
              enabled: !root.savingLocation
              placeholderText: Commons.I18n.t("weather.searchCity")
              foreground: root.bar.foreground
              font.family: root.bar.fontFamily

              onTextChanged: if (root.editingLocation && !root.savingLocation) geocodeDebounce.restart()

              Keys.onPressed: function(event) {
                if (event.key === Qt.Key_Escape) {
                  root.cancelEditingLocation()
                  event.accepted = true
                } else if (event.key === Qt.Key_Down) {
                  if (root.suggestionIndex < root.locationSuggestions.length - 1) root.suggestionIndex++
                  event.accepted = true
                } else if (event.key === Qt.Key_Up) {
                  if (root.suggestionIndex > 0) root.suggestionIndex--
                  event.accepted = true
                } else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
                  root.commitLocation()
                  event.accepted = true
                }
              }
            }

            // Clear back to IP auto-detect. While a committed location is
            // loading, this same compact affordance becomes a spinner.
            Rectangle {
              width: Style.space(18)
              height: Style.space(18)
              anchors.verticalCenter: parent.verticalCenter
              radius: Math.min(4, Style.cornerRadius)
              color: !root.savingLocation && clearLocationArea.containsMouse ? Style.hoverFillFor(root.bar.foreground, Commons.Color.accent) : "transparent"

              Text {
                textFormat: Text.PlainText
                anchors.centerIn: parent
                text: root.savingLocation ? "󰦖" : "✕"
                font.family: root.bar.fontFamily
                color: Qt.darker(root.bar.foreground, 1.4)
                font.pixelSize: Style.font.bodySmall

                RotationAnimator on rotation {
                  running: root.savingLocation && !Style.reduceMotion
                  from: 0; to: 360
                  duration: Style.duration(800)
                  loops: Animation.Infinite
                }
              }

              MouseArea {
                id: clearLocationArea
                anchors.fill: parent
                enabled: !root.savingLocation
                hoverEnabled: true
                cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                onClicked: root.clearLocation()
              }
            }
          }

          Row {
            id: weatherStats
            visible: !!root.current
            spacing: Style.space(36)

            Column {
              spacing: Style.space(5)
              Text {
                text: Commons.I18n.t("weather.feels")
                textFormat: Text.PlainText
                color: Qt.darker(root.bar.foreground, 1.5)
                font.family: root.bar.fontFamily
                font.pixelSize: Style.font.bodySmall
                font.letterSpacing: 1
              }
              Text {
                textFormat: Text.PlainText
                text: root.reportFeels
                color: root.bar.foreground
                font.family: root.bar.fontFamily
                font.pixelSize: Style.font.title
              }
            }

            Column {
              spacing: Style.space(5)
              Text {
                text: Commons.I18n.t("weather.wind")
                textFormat: Text.PlainText
                color: Qt.darker(root.bar.foreground, 1.5)
                font.family: root.bar.fontFamily
                font.pixelSize: Style.font.bodySmall
                font.letterSpacing: 1
              }
              Text {
                textFormat: Text.PlainText
                text: root.reportWind
                color: root.bar.foreground
                font.family: root.bar.fontFamily
                font.pixelSize: Style.font.title
              }
            }

            Column {
              spacing: Style.space(5)
              Text {
                text: Commons.I18n.t("weather.humid")
                textFormat: Text.PlainText
                color: Qt.darker(root.bar.foreground, 1.5)
                font.family: root.bar.fontFamily
                font.pixelSize: Style.font.bodySmall
                font.letterSpacing: 1
              }
              Text {
                textFormat: Text.PlainText
                text: root.reportHumidity
                color: root.bar.foreground
                font.family: root.bar.fontFamily
                font.pixelSize: Style.font.title
              }
            }
          }
        }
      }

      // ---- Geocoding suggestions while the location is being edited.
      Column {
        visible: root.editingLocation && !root.savingLocation && root.locationSuggestions.length > 0
        width: parent.width
        spacing: 0

        Repeater {
          model: root.locationSuggestions

          Rectangle {
            required property var modelData
            required property int index
            width: parent.width
            height: suggestionRow.implicitHeight + Style.space(12)
            radius: Style.cornerRadius
            color: index === root.suggestionIndex ? Style.hoverFillFor(root.bar.foreground, Commons.Color.accent) : "transparent"

            Row {
              id: suggestionRow
              anchors.left: parent.left
              anchors.leftMargin: Style.space(16)
              anchors.verticalCenter: parent.verticalCenter
              spacing: Style.space(8)

              Text {
                textFormat: Text.PlainText
                text: modelData.name
                color: index === root.suggestionIndex ? Style.hoverStateColor(root.bar.foreground, Commons.Color.accent) : root.bar.foreground
                font.family: root.bar.fontFamily
                font.pixelSize: Style.font.body
              }
              Text {
                textFormat: Text.PlainText
                visible: text !== ""
                text: modelData.description
                color: Qt.darker(root.bar.foreground, 1.5)
                font.family: root.bar.fontFamily
                font.pixelSize: Style.font.bodySmall
                anchors.verticalCenter: parent.verticalCenter
              }
            }

            MouseArea {
              anchors.fill: parent
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onPositionChanged: root.suggestionIndex = index
              onClicked: root.pickSuggestion(modelData)
            }
          }
        }
      }

      Text {
        visible: !root.current
        text: Commons.I18n.t("weather.fetching")
        textFormat: Text.PlainText
        color: Qt.darker(root.bar.foreground, 1.5)
        font.family: root.bar.fontFamily
        font.pixelSize: Style.font.bodySmall
        font.italic: true
      }

      // ---- Divider between current conditions and forecast.
      Rectangle {
        visible: root.forecastDays.length > 0
        width: parent.width
        height: Style.spacing.hairline
        color: root.bar.foreground
        opacity: 0.12
      }

      // ---- Forecast row: each cell has the day icon left of a day-name + hi/lo column.
      //      Wrapped in an Item so the block of cells can be centered within the popup.
      Item {
        visible: root.forecastDays.length > 0
        width: parent.width
        height: forecastRow.height

        Row {
          id: forecastRow
          anchors.horizontalCenter: parent.horizontalCenter
          spacing: Style.space(44)

          Repeater {
            model: root.forecastDays

            Row {
              required property var modelData
              required property int index
              spacing: Style.space(10)

              Text {
                textFormat: Text.PlainText
                anchors.verticalCenter: parent.verticalCenter
                text: root.dayIcon(modelData)
                color: root.bar.foreground
                font.family: root.bar.fontFamily
                font.pixelSize: Style.font.display
              }

              Column {
                anchors.verticalCenter: parent.verticalCenter
                spacing: Style.space(2)

                Text {
                  textFormat: Text.PlainText
                  text: root.dayName(modelData.date).toUpperCase()
                  color: Qt.darker(root.bar.foreground, 1.4)
                  font.family: root.bar.fontFamily
                  font.pixelSize: Style.font.caption
                  font.letterSpacing: 1
                }

                Row {
                  spacing: Style.space(6)

                  Text {
                    textFormat: Text.PlainText
                    text: root.bareTempForDay(modelData, "max")
                    color: root.bar.foreground
                    font.family: root.bar.fontFamily
                    font.pixelSize: Style.font.body
                  }
                  Text {
                    textFormat: Text.PlainText
                    text: root.bareTempForDay(modelData, "min")
                    color: Qt.darker(root.bar.foreground, 1.5)
                    font.family: root.bar.fontFamily
                    font.pixelSize: Style.font.body
                  }
                }
              }
            }
          }
        }
      }
    }
  }
  }
  }

}
