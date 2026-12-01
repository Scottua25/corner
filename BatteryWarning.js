.pragma library
// Percentage is UPower's normalized 0..1 value.
function state(present, onBattery, charging, percentage, showExternal, showLow) {
  if (!present) return "hidden"
  if (!onBattery) return showExternal ? (charging ? "charging" : "external") : "hidden"
  if (!showLow || typeof percentage !== "number" || !isFinite(percentage) || percentage < 0 || percentage > 1) return "hidden"
  if (percentage < 0.05) return "red-blink"
  if (percentage < 0.10) return "orange-red"
  if (percentage < 0.15) return "orange-blink"
  return "hidden"
}
