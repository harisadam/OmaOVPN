import QtQuick
import QtQuick.Layouts
import Quickshell
import qs.Commons
import qs.Ui
import "Model.js" as Model

Panel {
  id: root
  moduleName: "aac.openvpn"
  ipcTarget: "aac.openvpn"
  manageIpc: false

  property var service: null
  property int cursorIndex: 0
  property bool cursorActive: false

  // BarWidget.injectPanel() assigns these with `if ("anchorItem" in target)`,
  // so a panel that does not declare them is silently skipped and ends up
  // with nothing to anchor its popup to.
  property var anchorItem: null
  property var hostWidget: null
  readonly property var barIdentity: hostWidget || root

  readonly property color foreground: bar ? bar.foreground : Color.foreground
  readonly property color dim: Qt.darker(foreground, 1.55)
  readonly property color urgent: bar ? bar.urgent : Color.urgent
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family
  readonly property var configs: service ? service.configs : []
  readonly property string hero: service && service.available
    ? Model.heroText({ ok: true, active: service.activeName, configs: configs })
    : "openvpn3 not available"
  // Traffic goes on the hero's own second line rather than into the title,
  // which is a single elided row and used to cut the counters mid-number.
  readonly property string heroMeta: service && service.available
    ? Model.heroMeta({ ok: true, active: service.activeName, configs: configs })
    : ""

  function clampCursor() {
    if (configs.length === 0) { cursorIndex = 0; return }
    if (cursorIndex < 0) cursorIndex = 0
    if (cursorIndex > configs.length - 1) cursorIndex = configs.length - 1
  }

  function moveCursor(delta) {
    cursorActive = true
    cursorIndex += delta
    clampCursor()
  }

  function activateCursor() {
    if (configs.length === 0) return
    clampCursor()
    root.toggleRow(String(configs[cursorIndex].name))
  }

  function toggleRow(name) {
    if (!service) return
    var cfg = Model.configByName({ configs: configs }, name)
    if (!cfg) return
    // Nothing to connect to if the profile wants credentials (flag or state,
    // same rule as row.blocked below) or could not be read; the row already
    // says why. A pending row needs no explicit guard here — Service's own
    // connectConfig/disconnectAll already no-op while an action is already
    // in flight, so a stray dispatch on a pending row is harmless.
    if (cfg.needsCredentials === true || service.displayState(name) === "auth-required"
      || String(cfg.error || "") !== "") return
    service.toggleConfig(name)
  }

  onOpenedChanged: if (opened && service) service.refresh()

  // KeyboardPanel is the popup surface. The `Panel` base is an invisible Item
  // that owns only the open/close controller — it draws nothing, and the bar
  // hosts it inside a `visible: false` Loader. Content placed directly under
  // the base therefore never appears on screen: opening the panel flips the
  // controller and nothing renders. Every shipped panel wraps its content in
  // this, and so must we.
  KeyboardPanel {
    id: panel
    anchorItem: root.anchorItem
    owner: root.barIdentity
    bar: root.bar
    open: root.opened
    focusTarget: keyCatcher
    contentWidth: panel.fittedContentWidth(Style.space(360))
    contentHeight: panel.fittedContentHeight(column.implicitHeight)

  // PanelKeyCatcher already maps the keys and emits semantic signals:
  // j/k and the arrows become moveRequested(dx, dy), enter/space become
  // activateRequested, escape becomes closeRequested, and any other single
  // character arrives as textKey.
  PanelKeyCatcher {
    id: keyCatcher
    anchors.fill: parent

    onMoveRequested: function(dx, dy) {
      // First press only wakes the cursor, as in the tailscale panel, so the
      // highlight appears where the eye already is.
      if (!root.cursorActive) { root.cursorActive = true; return }
      if (dy !== 0) root.moveCursor(dy)
    }
    onActivateRequested: if (root.cursorActive) root.activateCursor()
    onCloseRequested: root.close()
    onTextKey: function(t) {
      if (!root.service) return
      if (t === "d" || t === "D") root.service.disconnectAll()
      else if (t === "r" || t === "R") root.service.syncNow()
    }

    ColumnLayout {
      id: column
      anchors.fill: parent
      anchors.margins: Style.space(12)
      spacing: Style.space(8)

      PanelHero {
        Layout.fillWidth: true
        title: root.hero
        meta: root.heroMeta
        foreground: root.foreground
        fontFamily: root.fontFamily
      }

      Text {
        Layout.fillWidth: true
        visible: root.configs.length === 0 && root.service && root.service.available
        text: "No configs — drop .ovpn files into " + (root.service ? root.service.configDir : "")
        color: root.dim
        font.family: root.fontFamily
        wrapMode: Text.WordWrap
      }

      Repeater {
        model: root.configs

        RowLayout {
          id: row
          required property var modelData
          required property int index

          readonly property string rowState: root.service ? root.service.displayState(modelData.name) : "disconnected"
          // Must stay in lockstep with what Model.stateLabel decides to print:
          // it says "Needs credentials" on needsCredentials OR state ===
          // "auth-required", so blocked has to key off both too, or a row
          // could show that label above a switch that still responds to clicks.
          readonly property bool blocked: modelData.needsCredentials === true || rowState === "auth-required"

          Layout.fillWidth: true
          spacing: Style.space(8)

          Text {
            Layout.fillWidth: true
            text: modelData.name
            color: row.blocked ? root.dim : root.foreground
            font.family: root.fontFamily
            elide: Text.ElideRight
          }

          readonly property string rowError: String(modelData.error || "")

          Text {
            text: row.rowError !== "" ? row.rowError
              : Model.stateLabel(row.rowState, row.blocked, row.modelData.webAuth === true)
            color: row.rowError !== "" || row.rowState === "error" || row.blocked
              ? root.urgent : root.dim
            font.family: root.fontFamily
            elide: Text.ElideRight
            // Measured against the popup's own content width: `root` is the
            // invisible base Item and has no width to divide.
            Layout.maximumWidth: panel.contentWidth * 0.5
          }

          ToggleSwitch {
            checked: row.rowState === "connected" || row.rowState === "connecting"
            busy: row.blocked || row.rowError !== ""
              || (root.service ? root.service.isPending(modelData.name) : false)
            hasCursor: root.cursorActive && root.cursorIndex === row.index
            foreground: root.foreground
            onToggled: root.toggleRow(String(row.modelData.name))
          }
        }
      }

      Text {
        Layout.fillWidth: true
        visible: root.service && root.service.lastError !== ""
        text: root.service ? root.service.lastError : ""
        color: root.urgent
        font.family: root.fontFamily
        wrapMode: Text.WordWrap
      }
    }
  }
  }
}
