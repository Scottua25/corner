pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import qs.Ui as Ui
import "Model.js" as Model

// Virtualized Queue view with stable song-ID playback/removal and drag-and-drop
// + keyboard reordering guarded by pre-flight queue revision checks (Section 4.3, 8.3).
Item {
  id: root

  property bool destroying: false
  property var items: []
  property int totalLength: 0
  property int pageStart: 0
  property int pageEnd: 0
  property bool hasMore: false
  property int playlistVersion: -1
  property int currentSongId: -1
  property string playbackState: "stop"
  property bool randomActive: false
  property bool loading: false
  property bool connected: false
  property bool canPlayId: true
  property bool canDeleteId: true
  property bool canMoveId: true
  property color foreground: "white"
  property color accent: "white"
  property color urgent: "#ff4545"
  property string fontFamily: "sans"
  property int animDuration: 120
  property real initialScrollY: 0
  property int expectedScrollPageStart: -1
  property bool pendingScrollRestore: false

  // Track keyboard selection by stable MPD song ID (Finding 2), never by mutable index alone.
  property int selectedSongId: -1
  readonly property int selectedIndex: {
    if (selectedSongId < 0 || !Array.isArray(items) || items.length === 0) return -1
    for (let i = 0; i < items.length; i++) {
      if (items[i] && items[i].id === selectedSongId) return i
    }
    return -1
  }
  property int dragSongId: -1
  property int dragOriginIndex: -1
  property int dragTargetIndex: -1
  property int dragPlaylistVersion: -1
  readonly property bool dragging: dragSongId >= 0
  readonly property real rowHeight: 36
  readonly property real listContentY: queueList.contentY

  signal playItemRequested(int songId)
  signal removeItemRequested(int songId)
  signal reorderItemRequested(int songId, int targetPos, int expectedPlaylistVersion)
  signal scrollPositionChanged(real contentY)

  function cancelDrag() {
    dragSongId = -1
    dragOriginIndex = -1
    dragTargetIndex = -1
    dragPlaylistVersion = -1
  }

  function _itemPosAt(idx) {
    if (!Array.isArray(items) || idx < 0 || idx >= items.length) return -1
    let item = items[idx]
    if (item && typeof item.pos === "number" && item.pos >= 0) return item.pos
    return pageStart + idx
  }

  function selectByIndex(idx) {
    if (!Array.isArray(items) || idx < 0 || idx >= items.length) {
      selectedSongId = -1
      return false
    }
    let item = items[idx]
    if (!item || item.id < 0) {
      selectedSongId = -1
      return false
    }
    selectedSongId = item.id
    return true
  }

  function selectById(songId) {
    selectedSongId = Model.finiteInt(songId, -1)
    return selectedIndex >= 0
  }

  function moveSelection(delta) {
    if (!Array.isArray(items) || items.length === 0) {
      selectedSongId = -1
      return false
    }
    let curIdx = selectedIndex
    let nextIdx = curIdx < 0 ? (delta > 0 ? 0 : items.length - 1) : (curIdx + delta)
    nextIdx = Math.max(0, Math.min(items.length - 1, nextIdx))
    if (!selectByIndex(nextIdx)) return false
    queueList.positionViewAtIndex(nextIdx, ListView.Contain)
    return true
  }

  function activateSelected() {
    let curIdx = selectedIndex
    if (!canPlayId || curIdx < 0 || curIdx >= items.length) return false
    let item = items[curIdx]
    if (!item || item.id < 0) return false
    playItemRequested(item.id)
    return true
  }

  function removeSelected() {
    let curIdx = selectedIndex
    if (!canDeleteId || curIdx < 0 || curIdx >= items.length) return false
    let item = items[curIdx]
    if (!item || item.id < 0) return false
    removeItemRequested(item.id)
    return true
  }

  function reorderSelected(delta) {
    let curIdx = selectedIndex
    if (!canMoveId || !Array.isArray(items) || curIdx < 0 || curIdx >= items.length) return false
    if (playlistVersion < 0) return false
    let item = items[curIdx]
    if (!item || item.id < 0) return false
    let curPos = _itemPosAt(curIdx)
    if (curPos < 0) return false
    let maxPos = Math.max(0, totalLength - 1)
    let targetPos = Math.max(0, Math.min(maxPos, curPos + delta))
    if (targetPos === curPos) return false
    // Keep selectedSongId anchored to item.id; never optimistically select a neighbor track.
    selectedSongId = item.id
    reorderItemRequested(item.id, targetPos, playlistVersion)
    return true
  }

  function commitDragReorder(fromIndex, toIndex) {
    if (!canMoveId || !Array.isArray(items) || playlistVersion < 0) return false
    if (fromIndex < 0 || fromIndex >= items.length || toIndex < 0 || toIndex >= items.length) return false
    if (fromIndex === toIndex) return false
    let item = items[fromIndex]
    if (!item || item.id < 0) return false
    let targetPos = _itemPosAt(toIndex)
    if (targetPos < 0) return false
    // Keep selection anchored to the dragged track's stable song ID until authoritative refresh.
    selectedSongId = item.id
    reorderItemRequested(item.id, targetPos, playlistVersion)
    return true
  }

  function handleKeyEvent(event) {
    if (!event || !connected) return false
    let shift = (event.modifiers & Qt.ShiftModifier) !== 0
    if (event.key === Qt.Key_Up || event.key === Qt.Key_K) {
      if (shift) {
        if (selectedIndex < 0 && Array.isArray(items) && items.length > 0) selectByIndex(0)
        reorderSelected(-1)
      } else {
        moveSelection(-1)
      }
      event.accepted = true
      return true
    }
    if (event.key === Qt.Key_Down || event.key === Qt.Key_J) {
      if (shift) {
        if (selectedIndex < 0 && Array.isArray(items) && items.length > 0) selectByIndex(0)
        reorderSelected(1)
      } else {
        moveSelection(1)
      }
      event.accepted = true
      return true
    }
    if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
      if (activateSelected()) {
        event.accepted = true
        return true
      }
    }
    if (event.key === Qt.Key_Delete || event.key === Qt.Key_Backspace) {
      if (removeSelected()) {
        event.accepted = true
        return true
      }
    }
    return false
  }

  function requestScrollRestore(offsetY, targetPageStart) {
    initialScrollY = Math.max(0, Model.finiteNumber(offsetY, 0))
    expectedScrollPageStart = (targetPageStart !== undefined && targetPageStart !== null)
      ? Math.max(0, Model.finiteInt(targetPageStart, 0))
      : -1
    pendingScrollRestore = initialScrollY > 0
    if (pendingScrollRestore && Array.isArray(items) && items.length > 0 && (expectedScrollPageStart < 0 || pageStart === expectedScrollPageStart)) {
      _applyPendingScrollRestore()
    }
  }

  function _applyPendingScrollRestore() {
    if (destroying || !pendingScrollRestore) return
    if (expectedScrollPageStart >= 0 && pageStart !== expectedScrollPageStart) return
    Qt.callLater(function() {
      if (!root || root.destroying || !root.pendingScrollRestore) return
      if (!Array.isArray(root.items) || root.items.length === 0) return
      if (root.expectedScrollPageStart >= 0 && root.pageStart !== root.expectedScrollPageStart) return
      let maxY = Math.max(0, queueList.contentHeight - queueList.height)
      queueList.contentY = Math.max(0, Math.min(maxY, root.initialScrollY))
      root.pendingScrollRestore = false
      root.expectedScrollPageStart = -1
    })
  }

  onPageStartChanged: {
    if (pendingScrollRestore && Array.isArray(items) && items.length > 0 && (expectedScrollPageStart < 0 || pageStart === expectedScrollPageStart)) {
      _applyPendingScrollRestore()
    }
  }

  onItemsChanged: {
    cancelDrag()
    if (!Array.isArray(items) || items.length === 0) {
      if (totalLength === 0) selectedSongId = -1
    } else if (!pendingScrollRestore && selectedIndex >= 0) {
      let targetIdx = selectedIndex
      Qt.callLater(function() {
        if (root && !root.destroying && targetIdx >= 0 && targetIdx < queueList.count) {
          queueList.positionViewAtIndex(targetIdx, ListView.Contain)
        }
      })
    }
    if (pendingScrollRestore && Array.isArray(items) && items.length > 0 && (expectedScrollPageStart < 0 || pageStart === expectedScrollPageStart)) {
      _applyPendingScrollRestore()
    }
  }

  onVisibleChanged: {
    if (!visible) cancelDrag()
  }

  Component.onDestruction: {
    destroying = true
    cancelDrag()
  }

  Keys.onPressed: function(event) {
    handleKeyEvent(event)
  }

  // Empty queue state
  Column {
    objectName: "queueEmptyState"
    anchors.centerIn: parent
    width: Math.min(parent.width - 32, 320)
    spacing: 6
    visible: root.connected && !root.loading && root.totalLength === 0

    Text {
      anchors.horizontalCenter: parent.horizontalCenter
      text: "󰲸"
      textFormat: Text.PlainText
      font.family: root.fontFamily
      font.pixelSize: 28
      color: Qt.alpha(root.foreground, 0.35)
    }

    Text {
      width: parent.width
      horizontalAlignment: Text.AlignHCenter
      text: "Queue is empty"
      textFormat: Text.PlainText
      color: root.foreground
      font.family: root.fontFamily
      font.pixelSize: 13
      font.bold: true
    }

    Text {
      width: parent.width
      horizontalAlignment: Text.AlignHCenter
      wrapMode: Text.WordWrap
      text: "Tracks queued from Corner or another MPD client will appear here automatically."
      textFormat: Text.PlainText
      color: Qt.alpha(root.foreground, 0.62)
      font.family: root.fontFamily
      font.pixelSize: 11
    }
  }

  // Loading state when no items loaded yet
  Text {
    anchors.centerIn: parent
    visible: root.connected && root.loading && root.items.length === 0
    text: "Loading queue…"
    textFormat: Text.PlainText
    color: Qt.alpha(root.foreground, 0.65)
    font.family: root.fontFamily
    font.pixelSize: 12
  }

  ListView {
    id: queueList
    objectName: "musicQueueList"
    anchors.fill: parent
    visible: root.connected && root.items.length > 0
    clip: true
    spacing: 2
    boundsBehavior: Flickable.StopAtBounds
    cacheBuffer: Math.min(Math.max(height * 2, 160), 720)
    interactive: !root.dragging
    model: root.items
    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

    onContentYChanged: {
      if (!root.destroying && !root.pendingScrollRestore && root.visible && root.items.length > 0) {
        root.scrollPositionChanged(contentY)
      }
    }

    delegate: Rectangle {
      id: row
      required property var modelData
      required property int index

      readonly property bool isCurrent: root.currentSongId >= 0 && modelData.id === root.currentSongId
      readonly property bool isSelected: root.selectedSongId >= 0 && modelData.id === root.selectedSongId
      readonly property bool isDragged: root.dragging && root.dragSongId === modelData.id
      readonly property int displayPos: (modelData.pos >= 0 ? modelData.pos : (root.pageStart + index)) + 1

      width: queueList.width
      height: root.rowHeight
      radius: 8
      color: isDragged
        ? Qt.alpha(root.accent, 0.24)
        : isCurrent
          ? Qt.alpha(root.accent, rowMouse.containsMouse ? 0.24 : 0.16)
          : isSelected
            ? Qt.alpha(root.foreground, rowMouse.containsMouse ? 0.16 : 0.12)
            : rowMouse.containsMouse
              ? Qt.alpha(root.foreground, 0.09)
              : "transparent"
      border.width: isSelected ? 1 : 0
      border.color: Qt.alpha(root.accent, 0.65)

      // Drop target indicator line
      Rectangle {
        visible: root.dragging && root.dragTargetIndex === row.index && root.dragOriginIndex !== row.index
        anchors.left: parent.left
        anchors.right: parent.right
        y: root.dragTargetIndex > root.dragOriginIndex ? parent.height - 2 : 0
        height: 2
        radius: 1
        color: root.accent
        z: 5
      }

      // Main row click plays in place by stable song ID (Scenario 6: no duplicate insertion)
      MouseArea {
        id: rowMouse
        objectName: "queueRowMouse"
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: root.canPlayId ? Qt.PointingHandCursor : Qt.ArrowCursor
        onClicked: {
          root.selectedSongId = row.modelData.id
          if (root.canPlayId && row.modelData.id >= 0) {
            root.playItemRequested(row.modelData.id)
          }
        }
      }

      // Left drag handle for drag-and-drop moveid reordering
      Item {
        id: dragHandle
        objectName: "queueDragHandle"
        anchors.left: parent.left
        anchors.leftMargin: 4
        anchors.verticalCenter: parent.verticalCenter
        width: 20
        height: 28
        z: 2

        Text {
          anchors.centerIn: parent
          text: "≡"
          textFormat: Text.PlainText
          font.family: root.fontFamily
          font.pixelSize: 13
          color: Qt.alpha(root.foreground, root.canMoveId ? (dragMouse.containsMouse || row.isDragged ? 0.9 : 0.42) : 0.18)
        }

        MouseArea {
          id: dragMouse
          anchors.fill: parent
          hoverEnabled: true
          enabled: root.canMoveId && root.playlistVersion >= 0 && row.modelData.id >= 0
          cursorShape: pressed ? Qt.ClosedHandCursor : Qt.OpenHandCursor
          preventStealing: true

          onPressed: {
            root.selectedSongId = row.modelData.id
            root.dragSongId = row.modelData.id
            root.dragOriginIndex = row.index
            root.dragTargetIndex = row.index
            root.dragPlaylistVersion = root.playlistVersion
          }

          onPositionChanged: function(mouse) {
            if (!root.dragging) return
            let pt = dragHandle.mapToItem(queueList, mouse.x, mouse.y)
            let stride = root.rowHeight + queueList.spacing
            let rawIdx = Math.floor((pt.y + queueList.contentY) / stride)
            root.dragTargetIndex = Math.max(0, Math.min(root.items.length - 1, rawIdx))
          }

          onReleased: {
            let sid = root.dragSongId
            let fromIdx = root.dragOriginIndex
            let toIdx = root.dragTargetIndex
            let expVer = root.dragPlaylistVersion
            root.cancelDrag()
            if (sid >= 0 && fromIdx >= 0 && toIdx >= 0 && toIdx !== fromIdx && expVer >= 0) {
              let targetPos = root._itemPosAt(toIdx)
              if (targetPos >= 0) {
                root.selectedSongId = sid
                root.reorderItemRequested(sid, targetPos, expVer)
              }
            }
          }

          onCanceled: root.cancelDrag()
        }

        Ui.PanelToolTip {
          objectName: "actionToolTip"
          visible: dragHandle.visible && dragMouse.enabled && !root.dragging && dragMouse.containsMouse
          text: "Drag to Reorder"
          fontFamily: root.fontFamily
        }

        Accessible.role: Accessible.Button
        Accessible.name: "Drag to reorder " + row.modelData.title
      }

      // Position / active playback indicator
      Text {
        id: posLabel
        anchors.left: dragHandle.right
        anchors.leftMargin: 2
        anchors.verticalCenter: parent.verticalCenter
        width: 24
        horizontalAlignment: Text.AlignRight
        text: row.isCurrent ? (root.playbackState === "play" ? "󰐊" : "󰏤") : String(row.displayPos)
        textFormat: Text.PlainText
        color: row.isCurrent ? root.accent : Qt.alpha(root.foreground, 0.52)
        font.family: root.fontFamily
        font.pixelSize: row.isCurrent ? 12 : 10
        font.features: ({ "tnum": 1 })
      }

      // Track title & artist
      Column {
        anchors.left: posLabel.right
        anchors.leftMargin: 8
        anchors.right: rightControls.left
        anchors.rightMargin: 6
        anchors.verticalCenter: parent.verticalCenter
        spacing: 1

        Text {
          width: parent.width
          text: row.modelData.title || Model.fallbackTitleFromUri(row.modelData.uri) || "Unknown track"
          textFormat: Text.PlainText
          elide: Text.ElideRight
          color: row.isCurrent ? root.accent : root.foreground
          font.family: root.fontFamily
          font.pixelSize: 12
          font.bold: row.isCurrent
        }

        Text {
          width: parent.width
          visible: text !== ""
          text: row.modelData.artist || row.modelData.albumArtist || ""
          textFormat: Text.PlainText
          elide: Text.ElideRight
          color: Qt.alpha(root.foreground, 0.58)
          font.family: root.fontFamily
          font.pixelSize: 10
        }
      }

      Row {
        id: rightControls
        anchors.right: parent.right
        anchors.rightMargin: 6
        anchors.verticalCenter: parent.verticalCenter
        spacing: 4
        z: 2

        // Optional passive priority badge when shuffle is active and song has boosted priority
        Rectangle {
          visible: root.randomActive && row.modelData.prio > 0
          anchors.verticalCenter: parent.verticalCenter
          width: prioText.implicitWidth + 8
          height: 16
          radius: 8
          color: Qt.alpha(root.accent, 0.18)

          Text {
            id: prioText
            anchors.centerIn: parent
            text: "P" + row.modelData.prio
            textFormat: Text.PlainText
            color: root.accent
            font.family: root.fontFamily
            font.pixelSize: 9
            font.bold: true
            font.features: ({ "tnum": 1 })
          }
        }

        Text {
          anchors.verticalCenter: parent.verticalCenter
          text: Model.formatDuration(row.modelData.duration > 0 ? row.modelData.duration : -1)
          textFormat: Text.PlainText
          color: Qt.alpha(root.foreground, 0.58)
          font.family: root.fontFamily
          font.pixelSize: 10
          font.features: ({ "tnum": 1 })
        }

        Rectangle {
          id: removeBtn
          objectName: "queueRemoveBtn"
          anchors.verticalCenter: parent.verticalCenter
          width: 22
          height: 22
          radius: 6
          visible: root.canDeleteId
          color: removeMouse.pressed
            ? Qt.alpha(root.urgent, 0.35)
            : removeMouse.containsMouse
              ? Qt.alpha(root.urgent, 0.22)
              : "transparent"

          Text {
            anchors.centerIn: parent
            text: "×"
            textFormat: Text.PlainText
            color: removeMouse.containsMouse ? root.urgent : Qt.alpha(root.foreground, rowMouse.containsMouse || row.isSelected ? 0.72 : 0.35)
            font.family: root.fontFamily
            font.pixelSize: 14
            font.bold: true
          }

          MouseArea {
            id: removeMouse
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: {
              if (row.modelData.id >= 0) root.removeItemRequested(row.modelData.id)
            }
          }

          Ui.PanelToolTip {
            objectName: "actionToolTip"
            visible: removeBtn.visible && removeMouse.containsMouse
            text: "Remove"
            fontFamily: root.fontFamily
          }

          Accessible.role: Accessible.Button
          Accessible.name: "Remove " + row.modelData.title + " from queue"
        }
      }

      Accessible.role: Accessible.ListItem
      Accessible.name: row.modelData.title + (row.modelData.artist ? ", " + row.modelData.artist : "")
    }
  }
}
