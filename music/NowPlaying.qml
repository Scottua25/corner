pragma ComponentBehavior: Bound
import QtQuick
import qs.Ui as Ui
import "Model.js" as Model

// Persistent Now Playing header card for the expanded Music panel (Section 4.2).
Rectangle {
  id: root

  property var backend: null
  property color foreground: "white"
  property color accent: "white"
  property string fontFamily: "sans"
  property int animDuration: 120
  property string artworkUrl: ""
  property bool handoffPending: false
  readonly property bool artworkReady: cover.status === Image.Ready

  signal playPauseRequested()
  signal previousRequested()
  signal nextRequested()
  signal seekRequested(real seconds)
  signal shuffleToggleRequested()
  signal repeatToggleRequested()

  readonly property bool enabledMode: backend ? backend.enabled : false
  readonly property bool connected: backend ? backend.connected : false
  readonly property bool reconnecting: backend ? (backend.enabled && backend.watchDemand && !backend.connected && (backend.watching || backend.reconnectAttempt > 0)) : false
  readonly property var status: backend && backend.status ? backend.status : Model.emptyStatus()
  readonly property var currentSong: backend && backend.currentSong ? backend.currentSong : Model.emptySong()
  readonly property bool playing: connected && status.state === "play"
  readonly property bool hasTrack: connected && currentSong && currentSong.id >= 0
  readonly property real trackLength: hasTrack && status.duration > 0 ? status.duration : 0
  readonly property real elapsedPos: hasTrack ? (backend ? backend.interpolatedElapsed : status.elapsed) : -1
  readonly property real shownPosition: seekArea.pressed && trackLength > 0 ? seekArea.fraction * trackLength : elapsedPos
  readonly property bool canSeek: connected && hasTrack && trackLength > 0 && (!backend || backend.capabilities.seekcur !== false)
  readonly property bool canPlayPause: handoffPending || (connected && (playing || status.playlistLength > 0))
  readonly property bool canSkip: connected && status.playlistLength > 0
  readonly property var passiveBadges: connected ? Model.passiveModeBadges(status) : []

  readonly property string titleText: {
    if (!enabledMode) return "Native MPD disabled"
    if (!connected) return reconnecting ? "Reconnecting to MPD…" : "MPD unavailable"
    if (hasTrack) return currentSong.title || Model.fallbackTitleFromUri(currentSong.uri) || "Unknown track"
    return status.playlistLength > 0 ? "Playback stopped" : "Queue is empty"
  }

  readonly property string subtitleText: {
    if (!enabledMode) return "Enable native MPD in Music settings"
    if (!connected) return (backend && backend.lastError) ? backend.lastError : "Local MPD is not running"
    if (hasTrack) {
      let artist = currentSong.artist || currentSong.albumArtist || "Unknown artist"
      return currentSong.album ? (artist + " — " + currentSong.album) : artist
    }
    if (status.playlistLength > 0) {
      return status.playlistLength === 1 ? "1 track in queue" : (status.playlistLength + " tracks in queue")
    }
    return "Add tracks from your MPD library or client"
  }

  implicitHeight: 104
  height: implicitHeight
  radius: 12
  color: Qt.alpha(root.foreground, 0.08)

  Rectangle {
    id: artworkBox
    objectName: "nowPlayingArtwork"
    x: 10
    y: 10
    width: 56
    height: 56
    radius: 10
    color: Qt.alpha(root.foreground, 0.09)
    clip: true

    Image {
      id: cover
      objectName: "nowPlayingArtworkImage"
      anchors.fill: parent
      fillMode: Image.PreserveAspectCrop
      asynchronous: true
      cache: false
      sourceSize.width: 128
      sourceSize.height: 128
      source: root.artworkUrl
      onStatusChanged: {
        if (status === Image.Error && root.artworkUrl !== "" && root.backend && typeof root.backend.handleArtworkImageError === "function") {
          let curUri = root.currentSong ? String(root.currentSong.uri || "") : ""
          if (curUri !== "") root.backend.handleArtworkImageError(Model.trackArtworkKey(curUri), true)
        }
      }
    }

    Text {
      anchors.centerIn: parent
      visible: cover.status !== Image.Ready
      text: "󰝚"
      textFormat: Text.PlainText
      font.family: root.fontFamily
      font.pixelSize: 23
      color: root.connected ? root.accent : Qt.alpha(root.foreground, 0.4)
    }
  }

  Column {
    x: 76
    y: 9
    width: Math.max(0, parent.width - 86)
    spacing: 2

    Text {
      objectName: "nowPlayingTitle"
      width: parent.width
      text: root.titleText
      textFormat: Text.PlainText
      elide: Text.ElideRight
      color: root.foreground
      font.family: root.fontFamily
      font.pixelSize: 13
      font.bold: true
    }

    Text {
      objectName: "nowPlayingSubtitle"
      width: parent.width
      text: root.subtitleText
      textFormat: Text.PlainText
      elide: Text.ElideRight
      color: Qt.alpha(root.foreground, 0.72)
      font.family: root.fontFamily
      font.pixelSize: 11
    }
  }

  Item {
    x: 76
    y: 44
    width: Math.max(0, parent.width - 86)
    height: 28

    Row {
      anchors.left: parent.left
      anchors.verticalCenter: parent.verticalCenter
      spacing: 6

      TransportButton {
        objectName: "nowPlayingShuffleBtn"
        width: 26
        height: 26
        label: "󰒟"
        iconSize: 13
        tooltipText: root.status.random ? "Disable Shuffle" : "Enable Shuffle"
        accessibleName: root.status.random ? "Disable shuffle" : "Enable shuffle"
        actionEnabled: root.connected
        toggled: root.connected && root.status.random
        onClicked: root.shuffleToggleRequested()
      }

      TransportButton {
        objectName: "nowPlayingPrevBtn"
        width: 26
        height: 26
        label: "󰒮"
        iconSize: 14
        tooltipText: "Previous Track"
        accessibleName: "Previous track"
        actionEnabled: root.canSkip
        onClicked: root.previousRequested()
      }

      TransportButton {
        objectName: "nowPlayingPlayPauseBtn"
        width: 28
        height: 28
        label: root.playing || root.handoffPending ? "󰏤" : "󰐊"
        iconSize: 15
        tooltipText: root.handoffPending ? "Cancel Handoff" : (root.playing ? "Pause" : "Play")
        accessibleName: root.handoffPending ? "Cancel playback handoff" : (root.playing ? "Pause" : "Play")
        actionEnabled: root.canPlayPause
        primary: true
        onClicked: root.playPauseRequested()
      }

      TransportButton {
        objectName: "nowPlayingNextBtn"
        width: 26
        height: 26
        label: "󰒭"
        iconSize: 14
        tooltipText: "Next Track"
        accessibleName: "Next track"
        actionEnabled: root.canSkip
        onClicked: root.nextRequested()
      }

      TransportButton {
        objectName: "nowPlayingRepeatBtn"
        width: 26
        height: 26
        label: "󰑖"
        iconSize: 13
        tooltipText: root.status.repeat ? "Disable Repeat" : "Enable Repeat"
        accessibleName: root.status.repeat ? "Disable repeat" : "Enable repeat"
        actionEnabled: root.connected
        toggled: root.connected && root.status.repeat
        onClicked: root.repeatToggleRequested()
      }
    }

    Row {
      objectName: "nowPlayingPassiveBadges"
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      spacing: 4
      visible: root.passiveBadges.length > 0

      Repeater {
        model: root.passiveBadges
        delegate: Rectangle {
          id: modeBadge
          required property var modelData
          objectName: modelData.id === "single" ? "nowPlayingSingleBadge" : "nowPlayingConsumeBadge"
          width: badgeText.implicitWidth + 10
          height: 18
          radius: 9
          color: Qt.alpha(root.accent, 0.16)
          border.width: 1
          border.color: Qt.alpha(root.accent, 0.5)

          Text {
            id: badgeText
            anchors.centerIn: parent
            text: modeBadge.modelData.label
            textFormat: Text.PlainText
            color: root.foreground
            font.family: root.fontFamily
            font.pixelSize: 9
            font.bold: true
          }

          Accessible.role: Accessible.StaticText
          Accessible.name: "MPD " + modeBadge.modelData.label + " mode active"
        }
      }
    }
  }

  Row {
    x: 10
    y: 80
    width: parent.width - 20
    height: 16
    spacing: 7

    Text {
      id: elapsedLabel
      objectName: "nowPlayingElapsed"
      width: Math.max(36, implicitWidth)
      anchors.verticalCenter: parent.verticalCenter
      text: Model.formatDuration(root.shownPosition)
      textFormat: Text.PlainText
      color: Qt.alpha(root.foreground, 0.65)
      font.family: root.fontFamily
      font.pixelSize: 10
      font.features: ({ "tnum": 1 })
    }

    Item {
      id: progressTrack
      width: Math.max(0, parent.width - elapsedLabel.width - durationLabel.width - parent.spacing * 2)
      height: parent.height

      Rectangle {
        anchors.verticalCenter: parent.verticalCenter
        width: parent.width
        height: 4
        radius: 2
        color: Qt.alpha(root.foreground, 0.16)

        Rectangle {
          height: parent.height
          radius: 2
          width: parent.width * (root.trackLength > 0 && root.shownPosition >= 0
            ? Math.max(0, Math.min(1, root.shownPosition / root.trackLength))
            : 0)
          color: root.accent
        }
      }

      MouseArea {
        id: seekArea
        objectName: "nowPlayingSeekArea"
        anchors.fill: parent
        enabled: progressTrack.width > 0
        cursorShape: root.canSeek ? Qt.PointingHandCursor : Qt.ArrowCursor
        property real fraction: 0
        function update(mx) {
          fraction = Math.max(0, Math.min(1, mx / progressTrack.width))
        }
        onPressed: function(mouse) {
          if (!root.canSeek) return
          update(mouse.x)
        }
        onPositionChanged: function(mouse) {
          if (pressed && root.canSeek) update(mouse.x)
        }
        onReleased: {
          if (!root.canSeek) return
          root.seekRequested(fraction * root.trackLength)
        }
      }

      Accessible.role: Accessible.Slider
      Accessible.name: "Seek MPD playback"
    }

    Text {
      id: durationLabel
      objectName: "nowPlayingDuration"
      width: Math.max(36, implicitWidth)
      anchors.verticalCenter: parent.verticalCenter
      horizontalAlignment: Text.AlignRight
      text: Model.formatDuration(root.trackLength > 0 ? root.trackLength : -1)
      textFormat: Text.PlainText
      color: Qt.alpha(root.foreground, 0.65)
      font.family: root.fontFamily
      font.pixelSize: 10
      font.features: ({ "tnum": 1 })
    }
  }

  component TransportButton: Rectangle {
    id: btn
    property string label: ""
    property string tooltipText: ""
    property string accessibleName: ""
    property int iconSize: 14
    property bool actionEnabled: true
    property bool toggled: false
    property bool primary: false
    signal clicked()

    radius: width / 2
    color: !actionEnabled
      ? Qt.alpha(root.foreground, 0.04)
      : toggled
        ? Qt.alpha(root.accent, mouse.pressed ? 0.5 : mouse.containsMouse ? 0.42 : 0.3)
        : primary
          ? Qt.alpha(root.foreground, mouse.pressed ? 0.26 : mouse.containsMouse ? 0.18 : 0.11)
          : Qt.alpha(root.foreground, mouse.pressed ? 0.2 : mouse.containsMouse ? 0.14 : 0.06)
    border.width: toggled ? 1 : 0
    border.color: root.accent
    opacity: actionEnabled ? 1 : 0.38
    Behavior on color { ColorAnimation { duration: root.animDuration } }

    Text {
      anchors.centerIn: parent
      text: btn.label
      textFormat: Text.PlainText
      color: btn.toggled ? root.accent : root.foreground
      font.family: root.fontFamily
      font.pixelSize: btn.iconSize
    }

    MouseArea {
      id: mouse
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: btn.actionEnabled ? Qt.PointingHandCursor : Qt.ArrowCursor
      onClicked: if (btn.actionEnabled) btn.clicked()
    }

    Ui.PanelToolTip {
      objectName: "actionToolTip"
      visible: btn.visible && btn.actionEnabled && btn.tooltipText !== "" && mouse.containsMouse
      text: btn.tooltipText
      fontFamily: root.fontFamily
    }

    Accessible.role: Accessible.Button
    Accessible.name: btn.accessibleName
  }
}
