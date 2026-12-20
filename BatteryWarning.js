.pragma library
// Percentage is UPower's normalized 0..1 value.

var COLOR_RED = "#ff4545"
var COLOR_AMBER = "#ffb340"
var COLOR_GREEN = "#30d158"
var GLYPH_BATTERY = "󰁹"
var GLYPH_PLUG = "󰚥"

function validPercentage(percentage) {
  return typeof percentage === "number" && isFinite(percentage) && percentage >= 0 && percentage <= 1
}

function displayPercent(percentage) {
  if (!validPercentage(percentage)) return 0
  return Math.max(0, Math.min(100, Math.floor(percentage * 100 + 1e-9)))
}

function colorForPercentage(percentage) {
  if (!validPercentage(percentage)) return ""
  if (percentage < 0.15) return COLOR_RED
  if (percentage < 0.76) return COLOR_AMBER
  return COLOR_GREEN
}

function state(present, onBattery, charging, percentage, showExternal, showLow) {
  if (!present || !validPercentage(percentage)) return "hidden"
  if (!onBattery) return showExternal ? (charging ? "charging" : "external") : "hidden"
  if (!showLow) return "hidden"
  if (percentage < 0.05) return "critical"
  if (percentage < 0.15) return "low"
  return "hidden"
}

function describe(present, onBattery, charging, percentage, showExternal, showLow) {
  var mode = state(present, onBattery, charging, percentage, showExternal, showLow)
  if (mode === "hidden") {
    return {
      visible: false,
      mode: "hidden",
      level: 0,
      percent: 0,
      percentText: "",
      color: "",
      symbol: "",
      sweep: false,
      flash: false,
      accessibleName: "Open power management"
    }
  }
  var pct = displayPercent(percentage)
  var onAc = mode === "charging" || mode === "external"
  var accessibleName = mode === "charging"
    ? "Battery charging, " + pct + "%, open power management"
    : mode === "external"
    ? "External power connected, " + pct + "%, open power management"
    : mode === "critical"
    ? "Critical battery warning, " + pct + "%, open power management"
    : "Low battery warning, " + pct + "%, open power management"
  return {
    visible: true,
    mode: mode,
    level: percentage,
    percent: pct,
    percentText: String(pct),
    color: colorForPercentage(percentage),
    symbol: onAc ? GLYPH_PLUG : GLYPH_BATTERY,
    sweep: mode === "charging",
    flash: mode === "critical",
    accessibleName: accessibleName
  }
}
