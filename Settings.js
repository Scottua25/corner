.pragma library
function oneOf(value, choices, fallback) { return choices.indexOf(value) >= 0 ? value : fallback }
function object(value) { return value && typeof value === "object" && !Array.isArray(value) ? value : {} }
function string(value, fallback, limit) { return typeof value === "string" && value.length <= limit ? value : fallback }
function normalize(raw) {
  var v = object(raw), w = object(v.workspace), c = object(v.controls), cal = object(v.calendar), weather = object(v.weather), indicators = object(v.indicators);
  var ids = ["wifi", "bluetooth", "caffeine", "dnd", "battery", "audio"];
  function idsOnly(list) { return Array.isArray(list) ? list.filter(function(x, i) { return ids.indexOf(x) >= 0 && list.indexOf(x) === i }) : [] }
  var count = Number(w.count), format = string(v.clockFormat, "h:mm AP", 80);
  return {
    version: 1, clockFormat: format || "h:mm AP", dateFormat: string(v.dateFormat, "ddd, MMM d", 120) || "ddd, MMM d",
    position: oneOf(v.position, ["top-left", "top-center", "top-right", "bottom-left", "bottom-center", "bottom-right"], "bottom-right"),
    workspaceCount: Number.isInteger(count) && count >= 1 && count <= 10 ? count : 5,
    workspaceOrientation: oneOf(w.orientation, ["horizontal", "vertical"], "horizontal"),
    workspaceMode: oneOf(w.mode, ["fixed", "dynamic"], "fixed"),
    controlOrder: idsOnly(c.order), hiddenControls: idsOnly(c.hidden),
    calendarSource: string(cal.source, "default", 80),
    calendarEnabled: cal.enabled === true,
    calendarSyncMinutes: Number.isInteger(Number(cal.syncMinutes)) && Number(cal.syncMinutes) >= 5 && Number(cal.syncMinutes) <= 1440 ? Number(cal.syncMinutes) : 15,
    weatherProvider: string(weather.provider, "default", 80), weatherLocation: string(weather.location, "", 160),
    weatherUnits: oneOf(weather.units, ["system", "metric", "imperial"], "system"),
    weatherRefreshMinutes: Number.isInteger(Number(weather.refreshMinutes)) && Number(weather.refreshMinutes) >= 5 && Number(weather.refreshMinutes) <= 1440 ? Number(weather.refreshMinutes) : 30,
    persistentIndicators: typeof indicators.persistent === "boolean" ? indicators.persistent : true,
    contextualIndicators: typeof indicators.contextual === "boolean" ? indicators.contextual : true,
    animations: oneOf(v.animations, ["system", "off"], "system")
  };
}
