// Compact playback card adapted from Island's MediaView.qml (MIT).
import QtQuick
import QtQuick.Controls
import Quickshell
import Quickshell.Widgets
import Quickshell.Hyprland
import Quickshell.Services.Mpris
import qs.Commons as Commons
import qs.Ui as Ui
import "MediaModel.js" as Model

Rectangle {
  id: card
  property bool active: false
  property bool showMedia: true
  property var mediaService: null
  property color foreground: "white"
  property color accent: "white"
  property string fontFamily: "sans"
  property string selectedKey: ""
  signal dismissRequested()
  property var handoff: null
  property double handoffDeadline: 0
  property string handoffMessage: ""
  readonly property var players: Mpris.players ? Mpris.players.values : []
  readonly property var sources: Model.candidates(players)
  readonly property var sourceRows: Model.rows(players)
  readonly property var player: Model.choose(players, selectedKey, mediaService ? mediaService.activePlayer : null)
  readonly property bool canOpenPlayer: !!Model.openMethod(player, players, Hyprland.toplevels.values)
  readonly property bool playing: !!player && player.isPlaying
  readonly property bool progressActive: progressTimer.running
  readonly property bool artworkRequested: String(cover.url) !== ""
  readonly property bool artworkReady: cover.status === Image.Ready
  readonly property bool canSeek: !!player && player.canControl && player.canSeek && player.positionSupported && player.lengthSupported && isFinite(player.length) && player.length > 0
  readonly property real trackLength: player && player.lengthSupported && isFinite(player.length) && player.length > 0 ? player.length : 0
  property real sampledPosition: -1
  readonly property real shownPosition: seekArea.pressed ? seekArea.fraction * trackLength : sampledPosition
  visible: showMedia && !!player
  implicitHeight: 120
  height: implicitHeight
  radius: 16
  color: Qt.alpha(foreground, 0.08)

  function openSelectedPlayer() {
    if (!canOpenPlayer || !player) return
    const id = Model.key(player)
    if (!id) return
    dismissRequested()
    Qt.callLater(function() {
      const target = Model.find(card.players, id)
      if (target) Model.openPlayer(target, card.players, Hyprland.toplevels.values)
    })
  }
  function samplePosition() {
    if (!active || !visible || !player || !player.positionSupported) { sampledPosition = -1; return }
    var p = Number(player.position)
    sampledPosition = isFinite(p) && p >= 0 ? p : -1
  }
  onPlayersChanged: {
    if (selectedKey && !Model.contains(players, selectedKey)) selectedKey = ""
    if (handoff && !Model.contains(players, handoff.selected)) handoff = null
  }
  onSelectedKeyChanged: if (handoff && selectedKey !== handoff.selected) handoff = null
  function togglePlayback() {
    handoffMessage = ""
    if (handoff) {
      handoff = null
      if (player && player.isPlaying) Model.perform(player, "playPause")
      return
    }
    if (!player) return
    if (player.isPlaying) { Model.perform(player, "playPause"); return }
    var target = player
    if (!Model.canAct(target, "playPause")) return
    selectedKey = Model.key(target)
    handoff = Model.beginHandoff(players, target)
    if (!handoff) return
    handoffDeadline = Date.now() + 1500
    advanceHandoff()
  }
  function advanceHandoff() {
    if (!handoff) return
    var result = Model.handoffStatus(players, handoff, Date.now() >= handoffDeadline)
    if (result === "waiting") return
    var target = Model.find(players, handoff.selected)
    handoff = null
    if (result === "ready") {
      try { if (!Model.playSelected(target)) handoffMessage = "Player cannot start" }
      catch (e) { handoffMessage = "Player could not start" }
    } else if (result === "timeout") handoffMessage = "Could not pause other player"
    if (handoffMessage) handoffMessageTimer.restart()
  }
  onPlayerChanged: samplePosition()
  onActiveChanged: if (active) samplePosition()
  onVisibleChanged: if (visible && active) samplePosition()
  Connections {
    target: card.player
    ignoreUnknownSignals: true
    function onPositionChanged() { if (card.active) card.samplePosition() }
    function onTrackChanged() { if (card.active) card.samplePosition() }
    function onIsPlayingChanged() { if (card.active) card.samplePosition() }
  }
  Timer {
    id: progressTimer
    interval: 1000; repeat: true
    running: card.active && card.visible && card.playing && !!card.player && card.player.positionSupported
    onTriggered: card.samplePosition()
  }
  Timer { interval: 75; repeat: true; running: !!card.handoff; onTriggered: card.advanceHandoff() }
  Timer { id: handoffMessageTimer; interval: 4000; onTriggered: card.handoffMessage = "" }

  Rectangle {
    id: artwork
    x: 10; y: 10; width: 56; height: 56; radius: 10
    color: Qt.alpha(card.foreground, 0.09); clip: true
    Ui.SizedImage {
      id: cover; anchors.fill: parent; crop: true
      url: card.active && card.visible && card.player ? Model.artUrl(card.player.trackArtUrl) : ""
    }
    Text { anchors.centerIn: parent; visible: cover.status !== Image.Ready; text: "󰝚"; textFormat: Text.PlainText; font.family: card.fontFamily; font.pixelSize: 23; color: card.accent }
    Rectangle { anchors.fill: parent; radius: artwork.radius; color: Qt.alpha(card.foreground, artworkMouse.pressed ? 0.22 : 0.12); visible: artworkMouse.containsMouse }
    MouseArea { id: artworkMouse; anchors.fill: parent; enabled: card.canOpenPlayer; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: card.openSelectedPlayer() }
    Accessible.role: card.canOpenPlayer ? Accessible.Button : Accessible.NoRole
    Accessible.name: card.canOpenPlayer ? "Open " + Model.playerName(card.player) : "Album artwork"
    activeFocusOnTab: card.canOpenPlayer
    Keys.onReturnPressed: card.openSelectedPlayer()
    Keys.onEnterPressed: card.openSelectedPlayer()
    Keys.onSpacePressed: card.openSelectedPlayer()
  }
  Ui.PanelToolTip { visible: artworkMouse.containsMouse && card.active && card.canOpenPlayer; text: "Open " + Model.playerName(card.player); x: artwork.x; y: artwork.y + artwork.height + 4 }
  Column {
    x: 76; y: 9; width: Math.max(0, parent.width - 86 - (playerStrip.visible ? playerStrip.width + 6 : 0)); spacing: 2
    Text { width: parent.width; text: card.player && card.player.trackTitle ? card.player.trackTitle : "Unknown track"; textFormat: Text.PlainText; elide: Text.ElideRight; color: card.foreground; font.family: card.fontFamily; font.pixelSize: 13; font.bold: true }
    Text { width: parent.width; text: card.player && card.player.trackArtist ? card.player.trackArtist : "Unknown artist"; textFormat: Text.PlainText; elide: Text.ElideRight; color: Qt.alpha(card.foreground, 0.72); font.family: card.fontFamily; font.pixelSize: 11 }
    Text { width: parent.width; text: card.player ? (card.player.identity || card.player.desktopEntry || "Media player") : ""; textFormat: Text.PlainText; elide: Text.ElideRight; color: Qt.alpha(card.foreground, 0.55); font.family: card.fontFamily; font.pixelSize: 10 }
  }
  Flickable {
    id: playerStrip
    anchors.right: parent.right; anchors.rightMargin: 9; y: 10
    width: Math.min(playerRow.implicitWidth, Math.max(0, Math.min(150, card.width - 90)))
    height: 34; contentWidth: playerRow.implicitWidth; contentHeight: height
    visible: card.sourceRows.length > 1 && width > 0
    flickableDirection: Flickable.HorizontalFlick; boundsBehavior: Flickable.StopAtBounds
    clip: true
    ScrollBar.horizontal: ScrollBar { policy: ScrollBar.AsNeeded }
    Row {
      id: playerRow; spacing: 3
      Repeater {
        model: card.sourceRows
        delegate: Rectangle {
          id: playerIcon
          required property var modelData
          readonly property bool selected: !!card.player && Model.key(card.player) === modelData.key
          readonly property string description: modelData.name + " · " + modelData.state
          readonly property var desktop: DesktopEntries.heuristicLookup(modelData.desktopEntry || modelData.name)
          readonly property string iconName: desktop && desktop.icon ? desktop.icon : (modelData.desktopEntry || modelData.name)
          width: 28; height: 28; radius: 7
          color: selected ? Qt.alpha(card.accent, 0.3) : iconMouse.containsMouse ? Qt.alpha(card.foreground, 0.14) : Qt.alpha(card.foreground, 0.06)
          border.width: selected ? 1 : 0; border.color: card.accent
          activeFocusOnTab: true
          Keys.onReturnPressed: card.selectedKey = modelData.key
          Keys.onEnterPressed: card.selectedKey = modelData.key
          Keys.onSpacePressed: card.selectedKey = modelData.key
          IconImage { id: appIcon; anchors.centerIn: parent; width: 19; height: 19; source: !playerIcon.iconName ? "" : playerIcon.iconName.indexOf("file://") === 0 || playerIcon.iconName.indexOf("image://") === 0 ? playerIcon.iconName : playerIcon.iconName.charAt(0) === "/" ? Commons.Util.fileUrl(playerIcon.iconName) : Quickshell.iconPath(playerIcon.iconName, true) }
          Text { anchors.centerIn: parent; visible: appIcon.status !== Image.Ready; text: "󰝚"; textFormat: Text.PlainText; color: card.foreground; font.family: card.fontFamily; font.pixelSize: 15 }
          Rectangle { width: 6; height: 6; radius: 3; anchors.right: parent.right; anchors.bottom: parent.bottom; anchors.margins: 1; color: modelData.state === "Playing" ? "#30d158" : modelData.state === "Paused" ? "#ffb340" : Qt.alpha(card.foreground, 0.4) }
          MouseArea { id: iconMouse; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: card.selectedKey = modelData.key }
          Ui.PanelToolTip { visible: iconMouse.containsMouse && card.active; text: playerIcon.description; x: Math.round((playerIcon.width - width) / 2); y: -height - 4 }
          Accessible.role: Accessible.Button; Accessible.name: playerIcon.description
        }
      }
    }
  }
  Row {
    x: 76; y: 65; spacing: 8
    ControlButton { label: "󰒮"; accessibleName: "Previous track"; enabled: Model.canAct(card.player, "previous"); onClicked: Model.perform(card.player, "previous") }
    ControlButton { label: card.playing || card.handoff ? "󰏤" : "󰐊"; accessibleName: card.handoff ? "Cancel playback handoff" : card.playing ? "Pause" : "Play"; enabled: !!card.handoff || Model.canAct(card.player, "playPause"); onClicked: card.togglePlayback() }
    ControlButton { label: "󰒭"; accessibleName: "Next track"; enabled: Model.canAct(card.player, "next"); onClicked: Model.perform(card.player, "next") }
  }
  Text { x: 190; y: 72; width: Math.max(0, parent.width - x - 8); visible: card.handoffMessage !== ""; text: card.handoffMessage; textFormat: Text.PlainText; elide: Text.ElideRight; color: Commons.Color.urgent; font.family: card.fontFamily; font.pixelSize: 10 }
  Row {
    x: 10; y: 98; width: parent.width - 20; height: 16; spacing: 7
    Text { id: elapsed; width: Math.max(36, implicitWidth); anchors.verticalCenter: parent.verticalCenter; text: Model.time(card.shownPosition); textFormat: Text.PlainText; color: Qt.alpha(card.foreground, 0.65); font.family: card.fontFamily; font.pixelSize: 10 }
    Item {
      id: progress; width: Math.max(0, parent.width - elapsed.width - duration.width - parent.spacing * 2); height: parent.height
      Rectangle { anchors.verticalCenter: parent.verticalCenter; width: parent.width; height: 4; radius: 2; color: Qt.alpha(card.foreground, 0.16)
        Rectangle { height: parent.height; radius: 2; width: parent.width * (card.trackLength > 0 && card.shownPosition >= 0 ? Math.max(0, Math.min(1, card.shownPosition / card.trackLength)) : 0); color: card.accent }
      }
      MouseArea {
        id: seekArea; anchors.fill: parent; enabled: card.canSeek && progress.width > 0
        property real fraction: 0
        function update(x) { fraction = Math.max(0, Math.min(1, x / progress.width)) }
        onPressed: function(mouse) { update(mouse.x) }
        onPositionChanged: function(mouse) { if (pressed) update(mouse.x) }
        onReleased: { if (Model.seek(card.player, fraction)) card.sampledPosition = fraction * card.trackLength }
      }
      Accessible.role: Accessible.Slider; Accessible.name: "Seek playback"
    }
    Text { id: duration; width: Math.max(36, implicitWidth); anchors.verticalCenter: parent.verticalCenter; horizontalAlignment: Text.AlignRight; text: Model.time(card.trackLength > 0 ? card.trackLength : -1); textFormat: Text.PlainText; color: Qt.alpha(card.foreground, 0.65); font.family: card.fontFamily; font.pixelSize: 10 }
  }
  component ControlButton: Rectangle {
    id: button
    property string label: ""
    property string accessibleName: ""
    signal clicked()
    width: 28; height: 28; radius: 14
    color: Qt.alpha(card.foreground, mouse.pressed ? 0.2 : mouse.containsMouse ? 0.14 : 0.06)
    opacity: enabled ? 1 : 0.35
    Text { anchors.centerIn: parent; text: button.label; textFormat: Text.PlainText; color: card.foreground; font.family: card.fontFamily; font.pixelSize: 15 }
    MouseArea { id: mouse; anchors.fill: parent; hoverEnabled: true; onClicked: button.clicked() }
    Accessible.role: Accessible.Button; Accessible.name: button.accessibleName
  }
}
