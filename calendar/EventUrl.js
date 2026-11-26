.pragma library

function pad(n) { return String(n).padStart(2, "0") }
function dayParts(value) {
  var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(value))
  if (!m) throw new Error("Enter the date as YYYY-MM-DD")
  var y = Number(m[1]), month = Number(m[2]), day = Number(m[3]), date = new Date(Date.UTC(y, month - 1, day))
  if (y < 1900 || y > 9998 || date.getUTCFullYear() !== y || date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) throw new Error("Enter a valid date")
  return { year: y, month: month, day: day }
}
function localTime(parts, value) {
  var m = /^(\d{2}):(\d{2})$/.exec(String(value))
  if (!m || Number(m[1]) > 23 || Number(m[2]) > 59) throw new Error("Enter times as HH:MM")
  var h = Number(m[1]), min = Number(m[2]), date = new Date(parts.year, parts.month - 1, parts.day, h, min)
  if (date.getFullYear() !== parts.year || date.getMonth() !== parts.month - 1 || date.getDate() !== parts.day || date.getHours() !== h || date.getMinutes() !== min) throw new Error("That local time does not exist")
  return date
}
function utcStamp(date) { return date.getUTCFullYear() + pad(date.getUTCMonth() + 1) + pad(date.getUTCDate()) + "T" + pad(date.getUTCHours()) + pad(date.getUTCMinutes()) + "00Z" }
function build(data) {
  var title = String(data.title || "").trim(), location = String(data.location || ""), description = String(data.description || "")
  if (!title || title.length > 200 || location.length > 500 || description.length > 2000) throw new Error("Enter a title and keep fields within their limits")
  var parts = dayParts(data.date), dates
  if (data.allDay) {
    var next = new Date(Date.UTC(parts.year, parts.month - 1, parts.day + 1))
    dates = parts.year + pad(parts.month) + pad(parts.day) + "/" + next.getUTCFullYear() + pad(next.getUTCMonth() + 1) + pad(next.getUTCDate())
  } else {
    var start = localTime(parts, data.start), end = localTime(parts, data.end)
    if (end.getTime() <= start.getTime()) throw new Error("End time must be after start time")
    dates = utcStamp(start) + "/" + utcStamp(end)
  }
  return "https://calendar.google.com/calendar/render?action=TEMPLATE&text=" + encodeURIComponent(title) + "&dates=" + encodeURIComponent(dates) + "&location=" + encodeURIComponent(location) + "&details=" + encodeURIComponent(description)
}
