import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import "Model.js" as Model

// Headless owner of every helper invocation. Holds no visuals so the panel
// can change shape without touching any of this.
Item {
  id: root

  property var settings: ({})

  property bool available: true
  property bool dirExists: false
  property var configs: []
  property string activeName: ""
  property string lastError: ""
  property bool refreshing: false
  property bool stale: false

  // Optimistic target state, so a flipped switch throws instantly instead of
  // waiting for the next poll. Empty string means "just follow reality".
  property string pendingName: ""
  property string pendingAction: ""

  readonly property string configDir: String(setting("configDir", "~/.config/omarchy/openvpn"))
  readonly property int refreshIntervalSec: intSetting("refreshIntervalSec", 5, 2, 60)
  readonly property bool busy: actionProcess.running || syncProcess.running

  readonly property string pluginDir: Qt.resolvedUrl(".").toString().replace(/^file:\/\//, "")
  readonly property string helperPath: pluginDir + "ovpn3ctl.py"

  readonly property string state: {
    if (!available) return "error"
    if (pendingName !== "") return pendingAction === "connect" ? "connecting" : "disconnected"
    if (activeName === "") return "disconnected"
    var cfg = Model.configByName({ configs: configs }, activeName)
    return cfg ? cfg.state : "disconnected"
  }

  property string _lastFingerprint: ""
  property string _statusOutput: ""
  property string _actionOutput: ""
  property string _syncOutput: ""

  function setting(name, fallback) {
    var value = settings ? settings[name] : undefined
    return value === undefined || value === null ? fallback : value
  }

  function intSetting(name, fallback, min, max) {
    var n = parseInt(String(setting(name, fallback)), 10)
    if (!isFinite(n)) n = fallback
    if (n < min) n = min
    if (n > max) n = max
    return n
  }

  function helperCommand(args) {
    return ["python3", helperPath].concat(args).concat(["--dir", configDir])
  }

  function refresh() {
    if (statusProcess.running) return
    _statusOutput = ""
    refreshing = true
    statusProcess.command = helperCommand(["status"])
    statusProcess.running = true
    if (!watchdog.running) watchdog.restart()
  }

  function syncNow() {
    if (syncProcess.running) return
    _syncOutput = ""
    syncProcess.command = helperCommand(["sync"])
    syncProcess.running = true
    armActionWatchdog()
  }

  function connectConfig(name) {
    if (actionProcess.running || name === "") return
    pendingName = name
    pendingAction = "connect"
    lastError = ""
    _actionOutput = ""
    actionProcess.command = helperCommand(["connect", name])
    actionProcess.running = true
    ramp.restart()
    armActionWatchdog()
  }

  function disconnectAll() {
    if (actionProcess.running) return
    pendingName = activeName !== "" ? activeName : "*"
    pendingAction = "disconnect"
    lastError = ""
    _actionOutput = ""
    actionProcess.command = helperCommand(["disconnect"])
    actionProcess.running = true
    ramp.restart()
    armActionWatchdog()
  }

  // actionProcess and syncProcess run independently and can overlap (e.g. a
  // sync triggered by a fingerprint change while a connect is in flight), so
  // the shared watchdog is armed on whichever launch needs it and left alone
  // after that — restarting it on every launch would keep pushing a hung
  // process's deadline out forever.
  function armActionWatchdog() {
    if (!actionWatchdog.running) actionWatchdog.restart()
  }

  function toggleConfig(name) {
    if (displayState(name) === "connected" || displayState(name) === "connecting") disconnectAll()
    else connectConfig(name)
  }

  function isPending(name) {
    return pendingName === name || pendingName === "*"
  }

  // What the UI should draw for one config, optimism included.
  function displayState(name) {
    if (pendingName === name) return pendingAction === "connect" ? "connecting" : "disconnected"
    if (pendingName === "*" && pendingAction === "disconnect") return "disconnected"
    var cfg = Model.configByName({ configs: configs }, name)
    return cfg ? cfg.state : "disconnected"
  }

  function clearPending() {
    pendingName = ""
    pendingAction = ""
  }

  function applyStatus(raw) {
    var parsed = Model.parseStatus(raw)
    if (!parsed.ok) {
      available = parsed.reason !== "unavailable" ? available : false
      if (parsed.reason === "unavailable") {
        configs = []
        activeName = ""
      }
      lastError = parsed.error || "Could not read VPN status"
      return
    }
    available = true
    // Only a poll that actually produced usable data proves the widget is no
    // longer stuck on stale data — a killed, still-unparseable poll must
    // leave the flag as the watchdog left it, not clear it out from under it.
    stale = false
    dirExists = parsed.dirExists
    configs = parsed.configs
    activeName = parsed.active ? String(parsed.active) : ""
    // An action/sync error is still worth showing while errorHold is running
    // — this routine poll succeeding is not proof the error is stale.
    if (!errorHold.running) lastError = ""

    // Reality caught up with the optimistic state — stop overriding it.
    if (pendingName !== "" && !actionProcess.running) clearPending()

    if (parsed.fingerprint !== _lastFingerprint) {
      _lastFingerprint = parsed.fingerprint
      syncNow()
    }
  }

  Timer {
    id: refreshTimer
    interval: root.refreshIntervalSec * 1000
    repeat: true
    running: true
    triggeredOnStart: true
    onTriggered: root.refresh()
  }

  // Fast poll for a few seconds after an action, so a connect looks live
  // without polling at 1s forever.
  Timer {
    id: ramp
    property int ticks: 0
    interval: 1000
    repeat: true
    onTriggered: {
      ticks += 1
      root.refresh()
      if (ticks >= 15) { ramp.running = false; ticks = 0 }
    }
    onRunningChanged: if (running) ticks = 0
  }

  // A status poll that never returns would otherwise freeze the widget on old
  // data forever, because every later poll is skipped while it is running.
  Timer {
    id: watchdog
    interval: 15000
    repeat: false
    onTriggered: {
      if (statusProcess.running) {
        statusProcess.running = false
        root.stale = true
        root.lastError = "OmaOVPN helper stopped responding"
      }
    }
  }

  // Keeps an action/sync error message on screen long enough for the user to
  // read it, even though the status poll that follows it lands well under a
  // second later and would otherwise wipe it out on success.
  Timer {
    id: errorHold
    interval: 6000
    repeat: false
  }

  // connect has a 25s deadline and imports a 30s timeout inside the helper
  // itself, but disconnect's D-Bus calls have no such bound — so without this,
  // a hang here leaves busy/pendingName stuck forever instead of just until
  // the next status poll. 45s stays clear of the helper's own deadlines.
  Timer {
    id: actionWatchdog
    interval: 45000
    repeat: false
    onTriggered: {
      if (actionProcess.running) actionProcess.running = false
      if (syncProcess.running) syncProcess.running = false
      root.clearPending()
      root.lastError = "OmaOVPN command timed out"
      errorHold.restart()
    }
  }

  Process {
    id: statusProcess
    running: false
    command: []
    stdout: StdioCollector { id: statusOut; waitForEnd: true; onStreamFinished: root._statusOutput = text }
    stderr: StdioCollector { id: statusErr; waitForEnd: true }
    onExited: function(exitCode) {
      root.refreshing = false
      watchdog.stop()
      root.applyStatus(String(statusOut.text || root._statusOutput || ""))
    }
  }

  Process {
    id: actionProcess
    running: false
    command: []
    stdout: StdioCollector { id: actionOut; waitForEnd: true; onStreamFinished: root._actionOutput = text }
    stderr: StdioCollector { id: actionErr; waitForEnd: true }
    onExited: function(exitCode) {
      var parsed = Model.parseStatus(String(actionOut.text || root._actionOutput || ""))
      if (!parsed.ok) {
        root.lastError = parsed.error || "OmaOVPN command failed"
        errorHold.restart()
      }
      root.clearPending()
      if (!syncProcess.running) actionWatchdog.stop()
      root.refresh()
    }
  }

  Process {
    id: syncProcess
    running: false
    command: []
    stdout: StdioCollector { id: syncOut; waitForEnd: true; onStreamFinished: root._syncOutput = text }
    stderr: StdioCollector { id: syncErr; waitForEnd: true }
    onExited: function(exitCode) {
      // sync returns ok:true even when individual files failed, so the
      // per-file failures are what actually need surfacing here.
      var parsed = Model.parseSync(String(syncOut.text || root._syncOutput || ""))
      root.lastError = parsed.firstError
      if (parsed.firstError !== "") errorHold.restart()
      if (!actionProcess.running) actionWatchdog.stop()
      root.refresh()
    }
  }
}
