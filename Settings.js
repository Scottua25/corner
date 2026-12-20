.pragma library
function oneOf(value, choices, fallback) { return choices.indexOf(value) >= 0 ? value : fallback }
function object(value) { return value && typeof value === "object" && !Array.isArray(value) ? value : {} }
function string(value, fallback, limit) { return typeof value === "string" && value.length <= limit ? value : fallback }
function validDateFormat(value) {
  if (typeof value !== "string" || !value.trim() || value.length > 120) return false
  var quoted = false
  for (var i = 0; i < value.length; i++) if (value[i] === "'") { if (value[i + 1] === "'") i++; else quoted = !quoted }
  return !quoted
}
function validExternalFrontend(value) {
  if (typeof value !== "string") return false
  if (value === "") return true
  if (value.length > 128) return false
  if (/[\x00-\x1f\x7f\s;|&$`'"\\<>()\[\]{}*?~!#]/.test(value)) return false
  if (value.indexOf("..") >= 0 || value.indexOf("//") >= 0) return false
  if (/^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.desktop$/.test(value)) return true
  if (/^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$/.test(value)) return true
  if (/^\/[A-Za-z0-9._+\/-]{1,127}$/.test(value) && value.charAt(value.length - 1) !== "/") return true
  return false
}
// QML signals can turn JavaScript arrays into QVariantList objects. Convert
// only the known list-valued settings before applying the usual validation.
function inputValue(group, key, value) {
  var path = group ? group + "." + key : key
  if (["controls.order", "controls.hidden", "calendar.hiddenCalendars"].indexOf(path) < 0 || Array.isArray(value)) return value
  if (!value || typeof value !== "object" || !Number.isInteger(value.length) || value.length < 0 || value.length > 50) return value
  return Array.from(value)
}
function valid(group, key, value) {
  var path = group ? group + "." + key : key
  var enums = { position: ["top-left", "top-right", "bottom-left", "bottom-right"], clockFormat: ["h:mm AP", "HH:mm"], animations: ["system", "off"], "workspace.orientation": ["horizontal", "vertical"], "workspace.sidebarPosition": ["automatic", "left", "right"], "workspace.mode": ["fixed", "dynamic"], "weather.units": ["system", "metric", "imperial"], "calendar.weekStart": ["locale", "monday", "sunday"], "music.mpdMode": ["auto", "off"], "music.cardAction": ["panel", "external", "none"], "music.albumView": ["list", "grid"] }
  if (enums[path]) return enums[path].indexOf(value) >= 0
  if (["hoverEnabled", "confirmPower", "controls.showWeather", "controls.showCalendar", "controls.showMedia", "controls.showAgents", "weather.enabled", "calendar.enabled", "calendar.showUpcoming", "indicators.persistent", "indicators.contextual", "indicators.caffeine", "indicators.dnd", "indicators.mute", "indicators.charging", "indicators.lowBattery", "music.rememberPosition"].indexOf(path) >= 0) return typeof value === "boolean"
  if (path === "dateFormat") return validDateFormat(value)
  if (path === "music.externalFrontend") return validExternalFrontend(value)
  if (path === "weather.location") return typeof value === "string" && value.length <= 160
  if (path === "agents.provider" || path === "agents.window") return typeof value === "string" && (value === "auto" || /^[a-z0-9][a-z0-9_-]{0,63}$/.test(value))
  if (path === "controls.order" || path === "controls.hidden") return Array.isArray(value) && value.every(function(x, i) { return ["wifi", "bluetooth", "caffeine", "dnd", "battery", "audio", "agents"].indexOf(x) >= 0 && value.indexOf(x) === i })
  if (path === "calendar.hiddenCalendars") return Array.isArray(value) && value.length <= 50 && value.every(function(x, i) { return typeof x === "string" && x.length > 0 && x.length <= 128 && value.indexOf(x) === i })
  var ranges = { quickControlsScale: [25, 200], idleClockSize: [8, 32], "workspace.count": [1, 10], "weather.refreshMinutes": [5, 1440], "calendar.syncMinutes": [5, 1440], animationDuration: [0, 500], hoverExitDelay: [0, 2000] }
  return !!ranges[path] && Number.isInteger(value) && value >= ranges[path][0] && value <= ranges[path][1]
}
function normalize(raw) {
  var v = object(raw), w = object(v.workspace), c = object(v.controls), cal = object(v.calendar), weather = object(v.weather), indicators = object(v.indicators), agents = object(v.agents), music = object(v.music);
  var ids = ["wifi", "bluetooth", "caffeine", "dnd", "battery", "audio", "agents"];
  function idsOnly(list) { return Array.isArray(list) ? list.filter(function(x, i) { return ids.indexOf(x) >= 0 && list.indexOf(x) === i }) : [] }
  function agentChoice(value) { return typeof value === "string" && (value === "auto" || /^[a-z0-9][a-z0-9_-]{0,63}$/.test(value)) ? value : "auto" }
  var hiddenControls = idsOnly(c.hidden);
  var count = Number(w.count), format = string(v.clockFormat, "h:mm AP", 80);
  return {
    version: 1, idleClockSize: Number.isInteger(Number(v.idleClockSize)) && Number(v.idleClockSize) >= 8 && Number(v.idleClockSize) <= 32 ? Number(v.idleClockSize) : 14, quickControlsScale: Number.isInteger(Number(v.quickControlsScale)) && Number(v.quickControlsScale) >= 25 && Number(v.quickControlsScale) <= 200 ? Number(v.quickControlsScale) : 100, clockFormat: format || "h:mm AP", dateFormat: string(v.dateFormat, "ddd, MMM d", 120) || "ddd, MMM d",
    position: oneOf(v.position === "top-center" ? "top-right" : v.position === "bottom-center" ? "bottom-right" : v.position === "middle-left" ? "bottom-left" : v.position === "middle-right" ? "bottom-right" : v.position, ["top-left", "top-right", "bottom-left", "bottom-right"], "bottom-right"),
    workspaceCount: Number.isInteger(count) && count >= 1 && count <= 10 ? count : 5,
    workspaceOrientation: oneOf(w.orientation, ["horizontal", "vertical"], "horizontal"),
    workspaceSidebarPosition: oneOf(w.sidebarPosition, ["automatic", "left", "right"], "automatic"),
    workspaceMode: oneOf(w.mode, ["fixed", "dynamic"], "fixed"),
    controlOrder: idsOnly(c.order), hiddenControls: hiddenControls,
    showWeather: c.showWeather !== false, showCalendar: c.showCalendar !== false, showMedia: c.showMedia !== false, showAgents: c.showAgents === true && hiddenControls.indexOf("agents") < 0,
    agentsProvider: agentChoice(agents.provider),
    agentsWindow: agentChoice(agents.window),
    calendarEnabled: cal.enabled === true,
    calendarSyncMinutes: Number.isInteger(Number(cal.syncMinutes)) && Number(cal.syncMinutes) >= 5 && Number(cal.syncMinutes) <= 1440 ? Number(cal.syncMinutes) : 15,
    calendarWeekStart: oneOf(cal.weekStart, ["locale", "monday", "sunday"], "locale"),
    calendarShowUpcoming: cal.showUpcoming !== false,
    calendarHidden: Array.isArray(cal.hiddenCalendars) ? cal.hiddenCalendars.filter(function(x, i) { return typeof x === "string" && x.length > 0 && x.length <= 128 && cal.hiddenCalendars.indexOf(x) === i }).slice(0, 50) : [],
    weatherEnabled: weather.enabled !== false, weatherProvider: string(weather.provider, "default", 80), weatherLocation: string(weather.location, "", 160),
    weatherUnits: oneOf(weather.units, ["system", "metric", "imperial"], "system"),
    weatherRefreshMinutes: Number.isInteger(Number(weather.refreshMinutes)) && Number(weather.refreshMinutes) >= 5 && Number(weather.refreshMinutes) <= 1440 ? Number(weather.refreshMinutes) : 30,
    caffeineIndicator: typeof indicators.caffeine === "boolean" ? indicators.caffeine : indicators.persistent !== false,
    dndIndicator: typeof indicators.dnd === "boolean" ? indicators.dnd : indicators.persistent !== false,
    muteIndicator: typeof indicators.mute === "boolean" ? indicators.mute : indicators.persistent !== false,
    externalPowerIndicator: indicators.charging !== false,
    lowBatteryWarning: typeof indicators.lowBattery === "boolean" ? indicators.lowBattery : indicators.contextual !== false,
    animations: oneOf(v.animations, ["system", "off"], "system"),
    animationDuration: Number.isInteger(Number(v.animationDuration)) && Number(v.animationDuration) >= 0 && Number(v.animationDuration) <= 500 ? Number(v.animationDuration) : 220,
    hoverEnabled: v.hoverEnabled !== false,
    hoverExitDelay: Number.isInteger(Number(v.hoverExitDelay)) && Number(v.hoverExitDelay) >= 0 && Number(v.hoverExitDelay) <= 2000 ? Number(v.hoverExitDelay) : 180,
    confirmPower: v.confirmPower !== false,
    musicMpdMode: oneOf(music.mpdMode, ["auto", "off"], "auto"),
    musicCardAction: oneOf(music.cardAction, ["panel", "external", "none"], "panel"),
    musicExternalFrontend: validExternalFrontend(music.externalFrontend) ? music.externalFrontend : "",
    musicAlbumView: oneOf(music.albumView, ["list", "grid"], "list"),
    musicRememberPosition: music.rememberPosition !== false
  };
}
