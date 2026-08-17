// Pure helpers shared by Panel.qml and BarWidget.qml. No Qt objects here:
// this file is loaded by `node --test` as well as by the shell.

function parseStatus(raw) {
  var empty = { ok: false, dirExists: false, fingerprint: "", active: null,
                configs: [], reason: "", error: "" }
  var text = String(raw || "").trim()
  if (text === "") {
    empty.error = "helper produced no output"
    return empty
  }
  var data
  try {
    data = JSON.parse(text)
  } catch (e) {
    empty.error = "helper produced unreadable output"
    return empty
  }
  if (data === null || typeof data !== "object") {
    empty.error = "helper output is not an object"
    return empty
  }
  return {
    ok: data.ok === true,
    dirExists: data.dirExists === true,
    fingerprint: String(data.fingerprint || ""),
    active: data.active || null,
    configs: data.configs instanceof Array ? data.configs : [],
    reason: String(data.reason || ""),
    error: String(data.error || "")
  }
}

function parseSync(raw) {
  var out = { ok: false, imported: [], updated: [], removed: [], failed: [],
              firstError: "", error: "" }
  var text = String(raw || "").trim()
  var data
  try {
    data = JSON.parse(text)
  } catch (e) {
    out.error = "sync produced unreadable output"
    out.firstError = out.error
    return out
  }
  if (data === null || typeof data !== "object") {
    out.error = "sync output is not an object"
    out.firstError = out.error
    return out
  }
  out.ok = data.ok === true
  out.error = String(data.error || "")
  var lists = ["imported", "updated", "removed", "failed"]
  for (var i = 0; i < lists.length; i++)
    if (data[lists[i]] instanceof Array) out[lists[i]] = data[lists[i]]
  if (out.failed.length > 0) {
    var f = out.failed[0]
    out.firstError = String(f.file || "") + ": " + String(f.error || "failed")
  } else if (!out.ok) {
    out.firstError = out.error || "sync failed"
  }
  return out
}

function stateLabel(state, needsCredentials, webAuth) {
  if (needsCredentials === true || state === "auth-required") return "Needs credentials"
  // Still a "connecting" row — but one that is waiting on a person, not on
  // the network, and says so rather than looking hung.
  if (webAuth === true) return "Sign in in browser…"
  if (state === "connected") return "Connected"
  if (state === "connecting") return "Connecting…"
  if (state === "error") return "Failed"
  return "Off"
}

function formatBytes(n) {
  var value = Number(n) || 0
  if (value < 1024) return value + " B"
  var units = ["KB", "MB", "GB", "TB"]
  var i = -1
  do {
    value = value / 1024
    i++
  } while (value >= 1024 && i < units.length - 1)
  return value.toFixed(1) + " " + units[i]
}

function formatDuration(seconds) {
  var s = Math.max(0, Math.floor(Number(seconds) || 0))
  if (s < 60) return s + "s"
  var m = Math.floor(s / 60)
  if (m < 60) return m + "m"
  var h = Math.floor(m / 60)
  return h + "h " + (m % 60) + "m"
}

function configByName(payload, name) {
  var configs = payload && payload.configs instanceof Array ? payload.configs : []
  for (var i = 0; i < configs.length; i++) if (configs[i].name === name) return configs[i]
  return null
}

// The hero is one elided line, so everything it carries competes for the same
// width. Traffic counters are the part that loses: they are the longest, the
// least stable, and the least useful truncated ("↓29.…" tells you nothing).
// heroText is therefore the identity — state and name — and heroMeta is the
// traffic, rendered on PanelHero's own second line where it has the full
// width to itself.
function heroText(payload) {
  if (!payload || !payload.active) return "Disconnected"
  var cfg = configByName(payload, payload.active)
  if (!cfg) return "Disconnected"
  return stateLabel(cfg.state, cfg.needsCredentials, cfg.webAuth) + " · " + cfg.name
}

function heroMeta(payload) {
  if (!payload || !payload.active) return ""
  var cfg = configByName(payload, payload.active)
  if (!cfg || cfg.state !== "connected") return ""
  return "↓" + formatBytes(cfg.bytesIn) + " · ↑" + formatBytes(cfg.bytesOut)
}

if (typeof module !== "undefined") {
  module.exports = { parseStatus: parseStatus, parseSync: parseSync,
                     stateLabel: stateLabel,
                     formatBytes: formatBytes, formatDuration: formatDuration,
                     configByName: configByName, heroText: heroText,
                     heroMeta: heroMeta }
}
