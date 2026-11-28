function clampIndex(index, length) {
  if (length <= 0) return 0
  return Math.max(0, Math.min(length - 1, index))
}

function selectProfileIndex(index, delta, profiles) {
  var values = Array.isArray(profiles) ? profiles : []
  if (values.length === 0) return 0
  return clampIndex(index + delta, values.length)
}

function parseKeyValue(raw) {
  var next = {}
  var lines = String(raw || "").split("\n")
  for (var i = 0; i < lines.length; i++) {
    var idx = lines[i].indexOf("\t")
    if (idx <= 0) continue
    next[lines[i].substring(0, idx)] = lines[i].substring(idx + 1).trim()
  }
  return next
}

function parseProfiles(raw, previousIndex) {
  var lines = String(raw || "").split("\n")
  var list = []
  var active = ""
  for (var i = 0; i < lines.length; i++) {
    var line = lines[i].trim()
    if (!line) continue
    var parts = line.split("\t")
    list.push(parts[0])
    if (parts[1] === "1") active = parts[0]
  }
  return {
    profiles: list,
    activeProfile: active,
    profileIndex: clampIndex(previousIndex || 0, list.length)
  }
}

function profileIcon(name) {
  if (name === "power-saver") return "󰌪"
  if (name === "balanced") return "󰊚"
  if (name === "performance") return "󰓅"
  return "󰂄"
}

function batteryFraction(device) {
  return device && device.isPresent ? Math.max(0, Math.min(1, device.percentage)) : 0
}

function number(raw, signed) {
  var text = String(raw === undefined || raw === null ? "" : raw).trim()
  if (!(signed ? /^-?\d+$/ : /^\d+$/).test(text)) return null
  var n = Number(text)
  return Number.isSafeInteger(n) ? n : null
}

function telemetry(raw) {
  var d = raw || {}, energyFull = number(d.energy_full), energyDesign = number(d.energy_full_design)
  var chargeFull = number(d.charge_full), chargeDesign = number(d.charge_full_design)
  var voltage = number(d.voltage_now), current = number(d.current_now, true), watts = number(d.power_now, true)
  var limit = number(d.charge_control_end_threshold), start = number(d.charge_control_start_threshold)
  var capacity = number(d.capacity)
  var useEnergy = energyFull !== null && energyDesign > 0 ? true
    : chargeFull !== null && chargeDesign > 0 ? false
    : energyFull !== null || energyDesign !== null
  var full = useEnergy ? energyFull : chargeFull
  var design = useEnergy ? energyDesign : chargeDesign
  var unit = useEnergy ? "Wh" : "Ah"
  return {
    device: String(d.device || ""), status: String(d.status || ""),
    capacity: capacity !== null && capacity <= 100 ? capacity : null,
    full: full !== null && full > 0 ? full / 1000000 : null,
    design: design !== null && design > 0 ? design / 1000000 : null,
    capacityUnit: unit,
    health: full !== null && full > 0 && design !== null && design > 0 ? full * 100 / design : null,
    voltage: voltage !== null && voltage > 0 ? voltage / 1000000 : null,
    current: current !== null ? Math.abs(current) / 1000000 : null,
    power: watts !== null ? Math.abs(watts) / 1000000 : voltage !== null && voltage > 0 && current !== null ? Math.abs(current) * voltage / 1000000000000 : null,
    cycles: number(d.cycle_count),
    limit: limit !== null && limit > 0 && limit <= 100 ? limit : null,
    start: start !== null && start <= 100 ? start : null
  }
}

function batteryState(device, onBattery, states, data) {
  var d = device || {}, s = states || {}, t = data || {}
  if (!d.isPresent) return "unavailable"
  var status = String(t.status || "").toLowerCase()
  if (status === "charging") return "charging"
  if (status === "discharging") return "discharging"
  if (status === "full") return "full"
  // An exposed limit and a stopped charge do not prove why charging stopped.
  // Only report holding when the hardware explicitly reports that condition.
  if ((status === "threshold holding" || status === "charge limit holding") && t.limit !== null && t.limit !== undefined) return "holding"
  if (status === "not charging") {
    return onBattery ? "discharging" : "plugged"
  }
  if (onBattery || d.state === s.Discharging) return "discharging"
  if (d.state === s.Charging) return "charging"
  if (d.state === s.FullyCharged && d.percentage >= 0.995) return "full"
  return "plugged"
}

function batteryIcon(device, onBattery, states, data) {
  var d = device || {}
  if (!d.isPresent) return ""

  var chargingIcons = ["󰢜", "󰂆", "󰂇", "󰂈", "󰢝", "󰂉", "󰢞", "󰂊", "󰂋", "󰂅"]
  var defaultIcons = ["󰁺", "󰁻", "󰁼", "󰁽", "󰁾", "󰁿", "󰂀", "󰂁", "󰂂", "󰁹"]
  var index = Math.max(0, Math.min(9, Math.floor(d.percentage * 10)))
  var state = batteryState(d, onBattery, states, data)
  if (state === "full") return "󰂅"
  if (state === "charging") return chargingIcons[index]
  return defaultIcons[index]
}

function modeLabel(device, onBattery, states, data) {
  var names = { charging: "Charging", discharging: "Discharging", plugged: "Plugged in · not charging", full: "Fully charged", holding: "Charge limit holding", unavailable: "Battery unavailable" }
  return names[batteryState(device, onBattery, states, data)]
}

// omarchy-battery-status --shell answers in plain digits with the unit
// attached ("13.1W", "75-80%"); the panel writes each number in the
// language's digits and decimal separator, keeping its decimals and unit.
function localizeReading(raw, fmt) {
  var f = typeof fmt === "function" ? fmt : function(v, d) { return d === undefined ? String(v) : Number(v).toFixed(d) }
  return String(raw === undefined || raw === null ? "" : raw).replace(/\d+(?:\.\d+)?/g, function(number) {
    var dot = number.indexOf(".")
    return f(Number(number), dot < 0 ? undefined : number.length - dot - 1)
  })
}

function profileLabel(name, tr) {
  var t = typeof tr === "function" ? tr : function(key, english) { return english }
  var value = String(name || "")
  if (value === "power-saver") return t("power.profilePowerSaver", "Power-saver")
  if (value === "balanced") return t("power.profileBalanced", "Balanced")
  if (value === "performance") return t("power.profilePerformance", "Performance")
  return value.charAt(0).toUpperCase() + value.slice(1)
}

if (typeof module !== "undefined") {
  module.exports = {
    clampIndex: clampIndex,
    selectProfileIndex: selectProfileIndex,
    parseKeyValue: parseKeyValue,
    parseProfiles: parseProfiles,
    profileIcon: profileIcon,
    batteryFraction: batteryFraction,
    number: number,
    telemetry: telemetry,
    batteryState: batteryState,
    batteryIcon: batteryIcon,
    modeLabel: modeLabel,
    profileLabel: profileLabel,
    localizeReading: localizeReading
  }
}
