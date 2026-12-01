.pragma library
// Toplevels are provided by Hyprland; this function never activates a window.
function forWorkspace(toplevels, workspaceId) {
  if (!toplevels || typeof toplevels.length !== "number" || workspaceId < 1) return []
  var result = [], seen = Object.create(null)
  for (var i = 0; i < toplevels.length; i++) {
    var t = toplevels[i]
    if (!t || !t.workspace || t.workspace.id !== workspaceId) continue
    var window = t.wayland
    if (window && window.parent) continue
    var appId = String((window && window.appId) || (t.lastIpcObject && t.lastIpcObject.class) || "").trim()
    if (!appId || seen[appId]) continue
    seen[appId] = true
    result.push(appId)
  }
  return result
}
