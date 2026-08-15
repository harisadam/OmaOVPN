import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Ui

// Bar entry point: an icon that answers "am I on?", and the host for the
// panel that answers "which one?".
BarWidget {
  id: root
  moduleName: "aac.openvpn"

  readonly property string vpnState: service.state
  readonly property color activeColor: bar ? bar.foreground : Color.foreground
  readonly property color idleColor: Qt.darker(activeColor, 1.55)
  readonly property color urgentColor: bar ? bar.urgent : Color.urgent

  // Shown as the icon's tooltip: the state in words, for when the colour
  // difference alone is not enough to answer "am I on?".
  readonly property string labelText: vpnState === "connected" ? "OmaOVPN on" : "OmaOVPN"

  readonly property color iconColor: {
    if (vpnState === "error") return urgentColor
    return vpnState === "connected" ? activeColor : idleColor
  }

  Service {
    id: service
    settings: root.settings
  }

  // Right click acts on the obvious target without opening anything: what is
  // up, else what was up last, else the only config there is.
  property string lastConnected: ""

  function configExists(name) {
    for (var i = 0; i < service.configs.length; i++) {
      if (String(service.configs[i].name) === name) return true
    }
    return false
  }

  function quickTarget() {
    if (service.activeName !== "") return service.activeName
    if (lastConnected !== "") {
      if (configExists(lastConnected)) return lastConnected
      lastConnected = ""
    }
    if (service.configs.length === 1) return String(service.configs[0].name)
    return ""
  }

  function quickToggle() {
    var target = quickTarget()
    if (target === "") root.togglePanel()
    else service.toggleConfig(target)
  }

  Connections {
    target: service
    function onActiveNameChanged() {
      if (service.activeName !== "") root.lastConnected = service.activeName
    }
  }

  // ---- Panel hosting. Shape contract for shell.summon/hide/toggle routing:
  //      Bar.findPanelWidget requires open/close/opened on the bar-widget root.
  readonly property bool opened: panelLoader.item ? panelLoader.item.opened === true : false
  readonly property bool popoutSwitchClosing: panelLoader.item ? panelLoader.item.popoutSwitchClosing === true : false

  function open() { if (panelLoader.item) panelLoader.item.open() }
  function close() { if (panelLoader.item) panelLoader.item.close() }
  function togglePanel() { if (panelLoader.item) panelLoader.item.toggle() }
  function closeForPopoutSwitch() { if (panelLoader.item) panelLoader.item.closeForPopoutSwitch() }

  function injectPanel() {
    var target = panelLoader.item
    if (!target) return
    if ("bar" in target) target.bar = root.bar
    if ("settings" in target) target.settings = root.settings
    if ("anchorItem" in target) target.anchorItem = button
    if ("hostWidget" in target) target.hostWidget = root
    if ("service" in target) target.service = service
  }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  onBarChanged: injectPanel()
  onSettingsChanged: injectPanel()

  Loader {
    id: panelLoader
    active: true
    source: Qt.resolvedUrl("Panel.qml")
    visible: false
    onLoaded: {
      root.injectPanel()
      Qt.callLater(root.injectPanel)
    }
  }

  IpcHandler {
    target: "aac.openvpn"

    function open(): void { root.open() }
    function close(): void { root.close() }
    function toggle(): void { root.togglePanel() }
    function refresh(): void { service.refresh() }
    function disconnect(): void { service.disconnectAll() }
  }

  // An SVG, not a font glyph. Two glyph attempts painted nothing and then a
  // missing-glyph box, because the bar's font family is the literal string
  // "monospace", which fontconfig resolves to Liberation Mono on this
  // machine — a font carrying no Nerd Font glyphs at all. An SVG brings its
  // own artwork and depends on no font being installed.
  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    iconComponent: iconArt
    // The label the icon replaced still says the state in words, on hover.
    tooltipText: root.labelText
    // Pulse while connecting by toggling `dimmed`, which WidgetButton already
    // owns, rather than animating `opacity` — that property carries a binding
    // of its own, and an animation halted mid-cycle used to strand the icon
    // half-faded. A boolean cannot be stranded: not connecting means not dim.
    dimmed: root.vpnState === "connecting" && root.pulseOff

    onPressed: function(b) {
      if (b === Qt.RightButton) root.quickToggle()
      else root.togglePanel()
    }
  }

  // BarIconButton loads this into its optical canvas — where every shipped
  // bar icon is centred and sized from.
  Component {
    id: iconArt

    Item {
      Image {
        id: iconImage
        anchors.fill: parent
        fillMode: Image.PreserveAspectFit
        source: Qt.resolvedUrl("icon.svg")
        // Decode at physical pixels. An SVG is rasterised once at sourceSize,
        // so asking for logical pixels leaves it soft on a HiDPI display.
        sourceSize.width: Math.round(width * Screen.devicePixelRatio)
        sourceSize.height: Math.round(height * Screen.devicePixelRatio)
        // Hidden, and kept as a layer so MultiEffect can sample it as a
        // texture — the arrangement the shipped tray uses for symbolic icons.
        visible: false
        layer.enabled: true
      }

      // Paints the icon in the bar's colour for the current state. This is
      // why the source artwork must be white: colorization keeps the source
      // luminance and swaps the hue, so a black source would stay black.
      MultiEffect {
        anchors.fill: iconImage
        source: iconImage
        colorization: 1.0
        colorizationColor: root.iconColor
      }
    }
  }

  property bool pulseOff: false

  Timer {
    interval: 600
    repeat: true
    running: root.vpnState === "connecting"
    onTriggered: root.pulseOff = !root.pulseOff
    onRunningChanged: if (!running) root.pulseOff = false
  }
}
