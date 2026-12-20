pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import qs.Ui as Ui
import "Model.js" as Model

// Virtualized Stored Playlists browser & detail view (M6; REQ-PL-01..06, Sections 4.3, 8.4).
// Supports browsing stored playlists, inspecting ordered tracks, Play Now/Next/Append,
// Rename, Delete (inline confirm in Panel.qml), track removal (`playlistdelete`), and
// drag-and-drop + keyboard track reordering (`playlistmove`) guarded by pre-flight
// full ordered-URI fingerprint verification.
Item {
  id: root

  property bool destroying: false
  property bool connected: false
  property string activePlaylistName: ""
  property string activePlaylistDisplayName: ""

  // Stored playlists list state
  property var playlistItems: []
  property bool listLoading: false
  property bool listCurrent: false
  property string listContextKey: ""
  property string listError: ""
  property string listWarning: ""

  // Active playlist detail state
  property var trackItems: []
  property int pageStart: 0
  property int totalLength: -1
  property bool detailLoading: false
  property bool detailCurrent: false
  property string detailContextKey: ""
  property var detailContext: null
  property string detailFingerprint: ""
  property bool detailVerifiable: false
  property string detailEditDisabledReason: ""
  property string detailError: ""
  property string detailWarning: ""

  // Capability flags
  property bool canPlayNow: true
  property bool canQueue: true
  property bool canCreate: true
  property bool canRename: true
  property bool canDelete: true
  property bool canDeleteEntry: true
  property bool canMoveEntry: true

  property color foreground: "white"
  property color accent: "white"
  property color urgent: "#ff4545"
  property string fontFamily: "sans"
  property int animDuration: 120

  property int selectedIndex: -1
  property real initialScrollY: 0
  property int expectedScrollPageStart: -1
  property bool pendingScrollRestore: false

  // Drag-and-drop reorder state for playlist detail entries
  property int dragOriginIndex: -1
  property int dragTargetIndex: -1
  property int dragFromPos: -1
  property string dragPlaylistName: ""
  property string dragFingerprint: ""
  property var dragOriginContext: null
  readonly property bool dragging: dragOriginIndex >= 0 && dragPlaylistName !== ""

  readonly property bool inDetail: activePlaylistName !== ""
  readonly property bool activeLoading: inDetail ? detailLoading : listLoading
  readonly property bool resultsCurrent: inDetail ? detailCurrent : listCurrent
  readonly property string activeError: inDetail ? detailError : listError
  readonly property string activeWarning: {
    if (!resultsCurrent) return ""
    if (inDetail) return detailWarning || (!detailVerifiable && detailEditDisabledReason ? detailEditDisabledReason : "")
    return listWarning
  }
  readonly property bool canReorderEntries: connected && inDetail && detailCurrent && canMoveEntry && detailVerifiable && detailFingerprint !== ""
  readonly property bool canRemoveEntries: connected && inDetail && detailCurrent && canDeleteEntry && detailVerifiable && detailFingerprint !== ""
  readonly property var effectivePlaylists: listCurrent && Array.isArray(playlistItems) ? playlistItems : []
  readonly property var effectiveTracks: detailCurrent && Array.isArray(trackItems) ? trackItems : []
  readonly property real listContentY: inDetail ? tracksList.contentY : playlistsList.contentY
  readonly property real trackRowHeight: 36

  signal openPlaylistRequested(string exactName, string displayName)
  signal newPlaylistRequested()
  signal renamePlaylistRequested(string exactName, string displayName)
  signal deletePlaylistRequested(string exactName, string displayName)
  signal playPlaylistNowRequested(string exactName, var originContext)
  signal playPlaylistNextRequested(string exactName, var originContext)
  signal appendPlaylistRequested(string exactName, var originContext)
  signal playTrackNowRequested(string uri, var originContext)
  signal playTrackNextRequested(string uri, var originContext)
  signal appendTrackRequested(string uri, var originContext)
  signal removeEntryRequested(string exactName, int pos, string expectedFingerprint, var originContext)
  signal moveEntryRequested(string exactName, int fromPos, int toPos, string expectedFingerprint, var originContext)
  signal navigateUpRequested()
  signal scrollPositionChanged(real contentY)

  function cancelDrag() {
    dragOriginIndex = -1
    dragTargetIndex = -1
    dragFromPos = -1
    dragPlaylistName = ""
    dragFingerprint = ""
    dragOriginContext = null
  }

  function _originContextForPlaylistItem(item) {
    if (!item || typeof item !== "object") return null
    return {
      kind: "playlist_list",
      endpointId: item._endpointId || "",
      generation: item._generation !== undefined ? item._generation : 0,
      contextKey: item._contextKey || listContextKey || ""
    }
  }

  function _originContextForTrackItem(item) {
    if (!item || typeof item !== "object") return null
    return {
      kind: "playlist_detail",
      endpointId: item._endpointId || (detailContext && detailContext.endpointId) || "",
      generation: item._generation !== undefined ? item._generation : ((detailContext && detailContext.generation) || 0),
      contextKey: item._contextKey || detailContextKey || "",
      playlistName: item._playlistName || activePlaylistName,
      fingerprint: item._fingerprint || detailFingerprint
    }
  }

  function playlistItemIsActionable(item) {
    if (!connected || !listCurrent || !item || typeof item !== "object" || !item.name) return false
    if (listContextKey !== "" && item._contextKey && item._contextKey !== listContextKey) return false
    return true
  }

  function trackItemIsActionable(item) {
    if (!connected || !detailCurrent || !item || typeof item !== "object" || !item.uri) return false
    if (detailContextKey !== "" && item._contextKey && item._contextKey !== detailContextKey) return false
    return true
  }

  function _trackPosAt(idx) {
    if (!Array.isArray(effectiveTracks) || idx < 0 || idx >= effectiveTracks.length) return -1
    let item = effectiveTracks[idx]
    if (item && typeof item.pos === "number" && item.pos >= 0) return item.pos
    return pageStart + idx
  }

  function moveSelection(delta) {
    let arr = inDetail ? effectiveTracks : effectivePlaylists
    if (!Array.isArray(arr) || arr.length === 0) {
      selectedIndex = -1
      return false
    }
    let nextIdx = selectedIndex < 0 ? (delta > 0 ? 0 : arr.length - 1) : (selectedIndex + delta)
    nextIdx = Math.max(0, Math.min(arr.length - 1, nextIdx))
    selectedIndex = nextIdx
    if (inDetail) tracksList.positionViewAtIndex(nextIdx, ListView.Contain)
    else playlistsList.positionViewAtIndex(nextIdx, ListView.Contain)
    return true
  }

  function activateSelected() {
    if (inDetail) {
      if (!canPlayNow || selectedIndex < 0 || selectedIndex >= effectiveTracks.length) return false
      let tr = effectiveTracks[selectedIndex]
      if (!trackItemIsActionable(tr)) return false
      playTrackNowRequested(tr.uri, _originContextForTrackItem(tr))
      return true
    }
    if (selectedIndex < 0 || selectedIndex >= effectivePlaylists.length) return false
    let pl = effectivePlaylists[selectedIndex]
    if (!playlistItemIsActionable(pl)) return false
    openPlaylistRequested(pl.name, pl.displayName || pl.name)
    return true
  }

  function removeSelectedEntry() {
    if (!inDetail || !canRemoveEntries || selectedIndex < 0 || selectedIndex >= effectiveTracks.length) return false
    let tr = effectiveTracks[selectedIndex]
    if (!trackItemIsActionable(tr)) return false
    let pos = _trackPosAt(selectedIndex)
    if (pos < 0) return false
    removeEntryRequested(activePlaylistName, pos, detailFingerprint, _originContextForTrackItem(tr))
    return true
  }

  function reorderSelectedEntry(delta) {
    if (!inDetail || !canReorderEntries || selectedIndex < 0 || selectedIndex >= effectiveTracks.length) return false
    let tr = effectiveTracks[selectedIndex]
    if (!trackItemIsActionable(tr)) return false
    let curPos = _trackPosAt(selectedIndex)
    if (curPos < 0) return false
    let maxPos = totalLength > 0 ? (totalLength - 1) : (pageStart + effectiveTracks.length - 1)
    let targetPos = Math.max(0, Math.min(maxPos, curPos + delta))
    if (targetPos === curPos) return false
    moveEntryRequested(activePlaylistName, curPos, targetPos, detailFingerprint, _originContextForTrackItem(tr))
    return true
  }

  function commitDragReorder(fromIndex, toIndex) {
    if (!inDetail || !canReorderEntries) return false
    if (fromIndex < 0 || fromIndex >= effectiveTracks.length || toIndex < 0 || toIndex >= effectiveTracks.length) return false
    if (fromIndex === toIndex) return false
    let tr = effectiveTracks[fromIndex]
    if (!trackItemIsActionable(tr)) return false
    let fromPos = _trackPosAt(fromIndex)
    let toPos = _trackPosAt(toIndex)
    if (fromPos < 0 || toPos < 0 || fromPos === toPos) return false
    moveEntryRequested(activePlaylistName, fromPos, toPos, detailFingerprint, _originContextForTrackItem(tr))
    return true
  }

  function handleKeyEvent(event) {
    if (!event || !connected) return false
    let shift = (event.modifiers & Qt.ShiftModifier) !== 0
    if (event.key === Qt.Key_Up || event.key === Qt.Key_K) {
      if (inDetail && shift) {
        if (selectedIndex < 0 && effectiveTracks.length > 0) selectedIndex = 0
        reorderSelectedEntry(-1)
      } else {
        moveSelection(-1)
      }
      event.accepted = true
      return true
    }
    if (event.key === Qt.Key_Down || event.key === Qt.Key_J) {
      if (inDetail && shift) {
        if (selectedIndex < 0 && effectiveTracks.length > 0) selectedIndex = 0
        reorderSelectedEntry(1)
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
    if (inDetail && event.key === Qt.Key_Delete) {
      if (removeSelectedEntry()) {
        event.accepted = true
        return true
      }
    }
    if (inDetail && (event.key === Qt.Key_Backspace || event.key === Qt.Key_Left)) {
      navigateUpRequested()
      event.accepted = true
      return true
    }
    return false
  }

  function requestScrollRestore(offsetY, targetPageStart) {
    initialScrollY = Math.max(0, Model.finiteNumber(offsetY, 0))
    expectedScrollPageStart = (targetPageStart !== undefined && targetPageStart !== null)
      ? Math.max(0, Model.finiteInt(targetPageStart, 0))
      : -1
    pendingScrollRestore = initialScrollY > 0
    if (pendingScrollRestore && resultsCurrent) {
      let arr = inDetail ? effectiveTracks : effectivePlaylists
      if (arr.length > 0 && (!inDetail || expectedScrollPageStart < 0 || pageStart === expectedScrollPageStart)) {
        _applyPendingScrollRestore()
      }
    }
  }

  function _applyPendingScrollRestore() {
    if (destroying || !pendingScrollRestore || !resultsCurrent) return
    if (inDetail && expectedScrollPageStart >= 0 && pageStart !== expectedScrollPageStart) return
    Qt.callLater(function() {
      if (!root || root.destroying || !root.pendingScrollRestore || !root.resultsCurrent) return
      let arr = root.inDetail ? root.effectiveTracks : root.effectivePlaylists
      if (arr.length === 0) return
      if (root.inDetail && root.expectedScrollPageStart >= 0 && root.pageStart !== root.expectedScrollPageStart) return
      if (root.inDetail) {
        let maxY = Math.max(0, tracksList.contentHeight - tracksList.height)
        tracksList.contentY = Math.max(0, Math.min(maxY, root.initialScrollY))
      } else {
        let maxP = Math.max(0, playlistsList.contentHeight - playlistsList.height)
        playlistsList.contentY = Math.max(0, Math.min(maxP, root.initialScrollY))
      }
      root.pendingScrollRestore = false
      root.expectedScrollPageStart = -1
    })
  }

  onActivePlaylistNameChanged: {
    cancelDrag()
    selectedIndex = -1
  }

  onResultsCurrentChanged: {
    if (pendingScrollRestore && resultsCurrent) _applyPendingScrollRestore()
  }

  onPageStartChanged: {
    if (pendingScrollRestore && resultsCurrent) _applyPendingScrollRestore()
  }

  onEffectiveTracksChanged: {
    cancelDrag()
    if (inDetail) {
      if (selectedIndex >= effectiveTracks.length) selectedIndex = effectiveTracks.length > 0 ? effectiveTracks.length - 1 : -1
      if (pendingScrollRestore && resultsCurrent && effectiveTracks.length > 0) _applyPendingScrollRestore()
    }
  }

  onEffectivePlaylistsChanged: {
    if (!inDetail) {
      if (selectedIndex >= effectivePlaylists.length) selectedIndex = -1
      if (pendingScrollRestore && resultsCurrent && effectivePlaylists.length > 0) _applyPendingScrollRestore()
    }
  }

  onVisibleChanged: {
    if (!visible) cancelDrag()
  }

  Component.onDestruction: {
    destroying = true
    cancelDrag()
  }

  Column {
    id: outerCol
    anchors.fill: parent
    spacing: 6

    // Explicit overflow / unverifiable-playlist disclosure banner
    Rectangle {
      id: warningBanner
      objectName: "playlistOverflowBanner"
      visible: root.connected && root.activeWarning !== ""
      width: parent.width
      height: visible ? Math.max(24, warningBannerText.implicitHeight + 8) : 0
      radius: 7
      color: Qt.alpha(root.accent, 0.12)
      border.width: 1
      border.color: Qt.alpha(root.accent, 0.4)

      Text {
        id: warningBannerText
        objectName: "playlistOverflowText"
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.margins: 8
        anchors.verticalCenter: parent.verticalCenter
        text: root.activeWarning
        textFormat: Text.PlainText
        wrapMode: Text.WordWrap
        maximumLineCount: 3
        elide: Text.ElideRight
        color: Qt.alpha(root.foreground, 0.88)
        font.family: root.fontFamily
        font.pixelSize: 10
      }
    }

    // Inline error banner (preserves last-known-good state when same-context)
    Rectangle {
      id: errorBanner
      objectName: "playlistErrorBanner"
      visible: root.connected && root.activeError !== ""
      width: parent.width
      height: visible ? Math.max(24, errorBannerText.implicitHeight + 8) : 0
      radius: 7
      color: Qt.alpha(root.urgent, 0.15)
      border.width: 1
      border.color: Qt.alpha(root.urgent, 0.45)

      Text {
        id: errorBannerText
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.margins: 8
        anchors.verticalCenter: parent.verticalCenter
        text: root.activeError
        textFormat: Text.PlainText
        wrapMode: Text.WordWrap
        maximumLineCount: 2
        elide: Text.ElideRight
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: 10
      }
    }

    Item {
      id: viewport
      width: parent.width
      height: Math.max(
        48,
        outerCol.height
          - (warningBanner.visible ? warningBanner.height + outerCol.spacing : 0)
          - (errorBanner.visible ? errorBanner.height + outerCol.spacing : 0)
      )

      // Loading text
      Text {
        objectName: "playlistsLoadingText"
        anchors.centerIn: parent
        visible: root.connected && root.activeLoading && (root.inDetail ? root.effectiveTracks.length === 0 : root.effectivePlaylists.length === 0)
        text: root.inDetail ? "Loading playlist…" : "Loading playlists…"
        textFormat: Text.PlainText
        color: Qt.alpha(root.foreground, 0.65)
        font.family: root.fontFamily
        font.pixelSize: 12
      }

      // Empty state (root playlists list)
      Column {
        objectName: "playlistsEmptyState"
        anchors.centerIn: parent
        width: Math.min(parent.width - 28, 320)
        spacing: 6
        visible: root.connected && !root.inDetail && !root.listLoading && root.listCurrent && root.effectivePlaylists.length === 0

        Text {
          anchors.horizontalCenter: parent.horizontalCenter
          text: "󰲹"
          textFormat: Text.PlainText
          font.family: root.fontFamily
          font.pixelSize: 28
          color: Qt.alpha(root.foreground, 0.35)
        }

        Text {
          width: parent.width
          horizontalAlignment: Text.AlignHCenter
          text: "No stored playlists"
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
          text: "Create a new playlist or save the active queue from the Queue tab."
          textFormat: Text.PlainText
          color: Qt.alpha(root.foreground, 0.62)
          font.family: root.fontFamily
          font.pixelSize: 11
        }

        RowActionButton {
          objectName: "playlistsEmptyNewBtn"
          visible: root.canCreate
          anchors.horizontalCenter: parent.horizontalCenter
          width: 112
          height: 26
          label: "+ New Playlist"
          iconSize: 11
          tooltipText: "New Playlist"
          accessibleName: "Create new playlist"
          onClicked: root.newPlaylistRequested()
        }
      }

      // Empty state (open playlist has 0 tracks)
      Column {
        objectName: "playlistDetailEmptyState"
        anchors.centerIn: parent
        width: Math.min(parent.width - 28, 320)
        spacing: 6
        visible: root.connected && root.inDetail && !root.detailLoading && root.detailCurrent && root.effectiveTracks.length === 0

        Text {
          anchors.horizontalCenter: parent.horizontalCenter
          text: "󰝚"
          textFormat: Text.PlainText
          font.family: root.fontFamily
          font.pixelSize: 28
          color: Qt.alpha(root.foreground, 0.35)
        }

        Text {
          width: parent.width
          horizontalAlignment: Text.AlignHCenter
          text: "Playlist is empty"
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
          text: "Add tracks or albums from Library or Search to populate this playlist."
          textFormat: Text.PlainText
          color: Qt.alpha(root.foreground, 0.62)
          font.family: root.fontFamily
          font.pixelSize: 11
        }
      }

      // Virtualized Stored Playlists Browser (root)
      ListView {
        id: playlistsList
        objectName: "musicPlaylistsList"
        anchors.fill: parent
        visible: root.connected && !root.inDetail && root.listCurrent && root.effectivePlaylists.length > 0
        clip: true
        spacing: 2
        boundsBehavior: Flickable.StopAtBounds
        cacheBuffer: Math.min(Math.max(height * 2, 160), 720)
        model: (!root.inDetail && root.listCurrent) ? root.effectivePlaylists : []
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        onContentYChanged: {
          if (!root.destroying && !root.pendingScrollRestore && root.visible && !root.inDetail && root.listCurrent && root.effectivePlaylists.length > 0) {
            root.scrollPositionChanged(contentY)
          }
        }

        delegate: Rectangle {
          id: plRow
          required property var modelData
          required property int index

          readonly property bool isSelected: !root.inDetail && root.selectedIndex === index

          width: playlistsList.width
          height: 38
          radius: 8
          color: isSelected
            ? Qt.alpha(root.foreground, plRowMouse.containsMouse ? 0.16 : 0.12)
            : plRowMouse.containsMouse
              ? Qt.alpha(root.foreground, 0.09)
              : "transparent"
          border.width: isSelected ? 1 : 0
          border.color: Qt.alpha(root.accent, 0.65)

          MouseArea {
            id: plRowMouse
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: {
              root.selectedIndex = plRow.index
              if (root.playlistItemIsActionable(plRow.modelData)) {
                root.openPlaylistRequested(plRow.modelData.name, plRow.modelData.displayName || plRow.modelData.name)
              }
            }
          }

          Text {
            id: plIcon
            anchors.left: parent.left
            anchors.leftMargin: 8
            anchors.verticalCenter: parent.verticalCenter
            width: 18
            horizontalAlignment: Text.AlignHCenter
            text: "󰲹"
            textFormat: Text.PlainText
            color: Qt.alpha(root.foreground, 0.62)
            font.family: root.fontFamily
            font.pixelSize: 13
          }

          Column {
            anchors.left: plIcon.right
            anchors.leftMargin: 8
            anchors.right: plActions.left
            anchors.rightMargin: 6
            anchors.verticalCenter: parent.verticalCenter
            spacing: 1

            Text {
              width: parent.width
              text: plRow.modelData.displayName || plRow.modelData.name || ""
              textFormat: Text.PlainText
              elide: Text.ElideRight
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: 12
              font.bold: true
            }

            Text {
              width: parent.width
              visible: text !== ""
              text: plRow.modelData.lastModified ? ("Updated " + plRow.modelData.lastModified.substring(0, 10)) : ""
              textFormat: Text.PlainText
              elide: Text.ElideRight
              color: Qt.alpha(root.foreground, 0.52)
              font.family: root.fontFamily
              font.pixelSize: 9
            }
          }

          Row {
            id: plActions
            anchors.right: parent.right
            anchors.rightMargin: 6
            anchors.verticalCenter: parent.verticalCenter
            spacing: 3
            z: 2

            RowActionButton {
              objectName: "playlistPlayNowBtn"
              visible: root.canPlayNow
              width: 22
              height: 22
              label: "󰐊"
              iconSize: 12
              tooltipText: "Play Now"
              accessibleName: "Play playlist now: " + (plRow.modelData.displayName || plRow.modelData.name || "")
              onClicked: {
                if (root.playlistItemIsActionable(plRow.modelData)) {
                  root.playPlaylistNowRequested(plRow.modelData.name, root._originContextForPlaylistItem(plRow.modelData))
                }
              }
            }

            RowActionButton {
              objectName: "playlistPlayNextBtn"
              visible: root.canQueue
              width: 24
              height: 22
              label: "+1"
              iconSize: 9
              tooltipText: "Play Next"
              accessibleName: "Play playlist next: " + (plRow.modelData.displayName || plRow.modelData.name || "")
              onClicked: {
                if (root.playlistItemIsActionable(plRow.modelData)) {
                  root.playPlaylistNextRequested(plRow.modelData.name, root._originContextForPlaylistItem(plRow.modelData))
                }
              }
            }

            RowActionButton {
              objectName: "playlistAppendBtn"
              visible: root.canQueue
              width: 22
              height: 22
              label: "+"
              iconSize: 13
              tooltipText: "Append to Queue"
              accessibleName: "Append playlist to queue: " + (plRow.modelData.displayName || plRow.modelData.name || "")
              onClicked: {
                if (root.playlistItemIsActionable(plRow.modelData)) {
                  root.appendPlaylistRequested(plRow.modelData.name, root._originContextForPlaylistItem(plRow.modelData))
                }
              }
            }

            RowActionButton {
              objectName: "playlistRenameBtn"
              visible: root.canRename
              width: 22
              height: 22
              label: "✎"
              iconSize: 11
              tooltipText: "Rename Playlist"
              accessibleName: "Rename playlist: " + (plRow.modelData.displayName || plRow.modelData.name || "")
              onClicked: {
                if (root.playlistItemIsActionable(plRow.modelData)) {
                  root.renamePlaylistRequested(plRow.modelData.name, plRow.modelData.displayName || plRow.modelData.name)
                }
              }
            }

            RowActionButton {
              objectName: "playlistDeleteBtn"
              visible: root.canDelete
              width: 22
              height: 22
              label: "×"
              iconSize: 13
              dangerStyle: true
              tooltipText: "Delete Playlist"
              accessibleName: "Delete playlist: " + (plRow.modelData.displayName || plRow.modelData.name || "")
              onClicked: {
                if (root.playlistItemIsActionable(plRow.modelData)) {
                  root.deletePlaylistRequested(plRow.modelData.name, plRow.modelData.displayName || plRow.modelData.name)
                }
              }
            }

            Text {
              anchors.verticalCenter: parent.verticalCenter
              text: "›"
              textFormat: Text.PlainText
              color: Qt.alpha(root.foreground, 0.45)
              font.family: root.fontFamily
              font.pixelSize: 14
            }
          }

          Accessible.role: Accessible.ListItem
          Accessible.name: plRow.modelData.displayName || plRow.modelData.name || "Playlist"
        }
      }

      // Virtualized Playlist Detail Track List with drag-and-drop & keyboard reordering
      ListView {
        id: tracksList
        objectName: "musicPlaylistTracksList"
        anchors.fill: parent
        visible: root.connected && root.inDetail && root.detailCurrent && root.effectiveTracks.length > 0
        clip: true
        spacing: 2
        boundsBehavior: Flickable.StopAtBounds
        cacheBuffer: Math.min(Math.max(height * 2, 160), 720)
        interactive: !root.dragging
        model: (root.inDetail && root.detailCurrent) ? root.effectiveTracks : []
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        onContentYChanged: {
          if (!root.destroying && !root.pendingScrollRestore && root.visible && root.inDetail && root.detailCurrent && root.effectiveTracks.length > 0) {
            root.scrollPositionChanged(contentY)
          }
        }

        delegate: Rectangle {
          id: trRow
          required property var modelData
          required property int index

          readonly property bool isSelected: root.inDetail && root.selectedIndex === index
          readonly property bool isDragged: root.dragging && root.dragOriginIndex === index
          readonly property int entryPos: (typeof modelData.pos === "number" && modelData.pos >= 0) ? modelData.pos : (root.pageStart + index)

          width: tracksList.width
          height: root.trackRowHeight
          radius: 8
          color: isDragged
            ? Qt.alpha(root.accent, 0.24)
            : isSelected
              ? Qt.alpha(root.foreground, trRowMouse.containsMouse ? 0.16 : 0.12)
              : trRowMouse.containsMouse
                ? Qt.alpha(root.foreground, 0.09)
                : "transparent"
          border.width: isSelected ? 1 : 0
          border.color: Qt.alpha(root.accent, 0.65)

          // Drop target indicator line
          Rectangle {
            visible: root.dragging && root.dragTargetIndex === trRow.index && root.dragOriginIndex !== trRow.index
            anchors.left: parent.left
            anchors.right: parent.right
            y: root.dragTargetIndex > root.dragOriginIndex ? parent.height - 2 : 0
            height: 2
            radius: 1
            color: root.accent
            z: 5
          }

          MouseArea {
            id: trRowMouse
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: root.canPlayNow ? Qt.PointingHandCursor : Qt.ArrowCursor
            onClicked: {
              root.selectedIndex = trRow.index
              if (root.canPlayNow && root.trackItemIsActionable(trRow.modelData)) {
                root.playTrackNowRequested(trRow.modelData.uri, root._originContextForTrackItem(trRow.modelData))
              }
            }
          }

          // Drag handle for verified `playlistmove` reordering
          Item {
            id: plDragHandle
            objectName: "playlistDragHandle"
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
              color: Qt.alpha(root.foreground, root.canReorderEntries ? (plDragMouse.containsMouse || trRow.isDragged ? 0.9 : 0.42) : 0.16)
            }

            MouseArea {
              id: plDragMouse
              anchors.fill: parent
              hoverEnabled: true
              enabled: root.canReorderEntries && root.trackItemIsActionable(trRow.modelData)
              cursorShape: pressed ? Qt.ClosedHandCursor : (enabled ? Qt.OpenHandCursor : Qt.ArrowCursor)
              preventStealing: true

              onPressed: {
                root.selectedIndex = trRow.index
                root.dragOriginIndex = trRow.index
                root.dragTargetIndex = trRow.index
                root.dragFromPos = trRow.entryPos
                root.dragPlaylistName = root.activePlaylistName
                root.dragFingerprint = root.detailFingerprint
                root.dragOriginContext = root._originContextForTrackItem(trRow.modelData)
              }

              onPositionChanged: function(mouse) {
                if (!root.dragging) return
                let pt = plDragHandle.mapToItem(tracksList, mouse.x, mouse.y)
                let stride = root.trackRowHeight + tracksList.spacing
                let rawIdx = Math.floor((pt.y + tracksList.contentY) / stride)
                root.dragTargetIndex = Math.max(0, Math.min(root.effectiveTracks.length - 1, rawIdx))
              }

              onReleased: {
                let plName = root.dragPlaylistName
                let fromIdx = root.dragOriginIndex
                let toIdx = root.dragTargetIndex
                let fromPos = root.dragFromPos
                let fp = root.dragFingerprint
                let origin = root.dragOriginContext
                root.cancelDrag()
                if (plName && fromIdx >= 0 && toIdx >= 0 && toIdx !== fromIdx && fromPos >= 0 && fp !== "") {
                  let toPos = root._trackPosAt(toIdx)
                  if (toPos >= 0 && toPos !== fromPos) {
                    root.moveEntryRequested(plName, fromPos, toPos, fp, origin)
                  }
                }
              }

              onCanceled: root.cancelDrag()
            }

            Ui.PanelToolTip {
              objectName: "actionToolTip"
              visible: plDragHandle.visible && plDragMouse.enabled && !root.dragging && plDragMouse.containsMouse
              text: "Drag to Reorder"
              fontFamily: root.fontFamily
            }

            Accessible.role: Accessible.Button
            Accessible.name: "Drag to reorder " + (trRow.modelData.title || "")
          }

          // 1-based position label
          Text {
            id: trPosLabel
            anchors.left: plDragHandle.right
            anchors.leftMargin: 2
            anchors.verticalCenter: parent.verticalCenter
            width: 22
            horizontalAlignment: Text.AlignRight
            text: String(trRow.entryPos + 1)
            textFormat: Text.PlainText
            color: Qt.alpha(root.foreground, 0.52)
            font.family: root.fontFamily
            font.pixelSize: 10
            font.features: ({ "tnum": 1 })
          }

          // Title & artist
          Column {
            anchors.left: trPosLabel.right
            anchors.leftMargin: 7
            anchors.right: trRightControls.left
            anchors.rightMargin: 6
            anchors.verticalCenter: parent.verticalCenter
            spacing: 1

            Text {
              width: parent.width
              text: trRow.modelData.title || Model.fallbackTitleFromUri(trRow.modelData.uri) || "Unknown track"
              textFormat: Text.PlainText
              elide: Text.ElideRight
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: 12
            }

            Text {
              width: parent.width
              visible: text !== ""
              text: {
                let ar = trRow.modelData.displayArtist || trRow.modelData.displayAlbumArtist || trRow.modelData.artist || ""
                let alb = trRow.modelData.displayAlbum || trRow.modelData.album || ""
                return (ar && alb) ? (ar + " · " + alb) : (ar || alb)
              }
              textFormat: Text.PlainText
              elide: Text.ElideRight
              color: Qt.alpha(root.foreground, 0.58)
              font.family: root.fontFamily
              font.pixelSize: 10
            }
          }

          Row {
            id: trRightControls
            anchors.right: parent.right
            anchors.rightMargin: 6
            anchors.verticalCenter: parent.verticalCenter
            spacing: 3
            z: 2

            Text {
              visible: trRow.modelData.duration > 0
              anchors.verticalCenter: parent.verticalCenter
              text: Model.formatDuration(trRow.modelData.duration)
              textFormat: Text.PlainText
              color: Qt.alpha(root.foreground, 0.55)
              font.family: root.fontFamily
              font.pixelSize: 10
              font.features: ({ "tnum": 1 })
            }

            RowActionButton {
              objectName: "playlistTrackPlayNext"
              visible: root.canQueue
              width: 24
              height: 22
              label: "+1"
              iconSize: 9
              tooltipText: "Play Next"
              accessibleName: "Play next: " + (trRow.modelData.title || "")
              onClicked: {
                if (root.trackItemIsActionable(trRow.modelData)) {
                  root.playTrackNextRequested(trRow.modelData.uri, root._originContextForTrackItem(trRow.modelData))
                }
              }
            }

            RowActionButton {
              objectName: "playlistTrackAppend"
              visible: root.canQueue
              width: 22
              height: 22
              label: "+"
              iconSize: 13
              tooltipText: "Append to Queue"
              accessibleName: "Append to queue: " + (trRow.modelData.title || "")
              onClicked: {
                if (root.trackItemIsActionable(trRow.modelData)) {
                  root.appendTrackRequested(trRow.modelData.uri, root._originContextForTrackItem(trRow.modelData))
                }
              }
            }

            RowActionButton {
              objectName: "playlistTrackRemoveBtn"
              visible: root.canDeleteEntry
              enabled: root.canRemoveEntries
              width: 22
              height: 22
              label: "×"
              iconSize: 13
              dangerStyle: true
              tooltipText: "Remove"
              accessibleName: "Remove " + (trRow.modelData.title || "") + " from playlist"
              onClicked: {
                if (root.canRemoveEntries && root.trackItemIsActionable(trRow.modelData)) {
                  root.removeEntryRequested(root.activePlaylistName, trRow.entryPos, root.detailFingerprint, root._originContextForTrackItem(trRow.modelData))
                }
              }
            }
          }

          Accessible.role: Accessible.ListItem
          Accessible.name: (trRow.modelData.title || "Track") + (trRow.modelData.artist ? ", " + trRow.modelData.artist : "")
        }
      }
    }
  }

  component RowActionButton: Rectangle {
    id: rbtn
    property string label: ""
    property string tooltipText: ""
    property string accessibleName: ""
    property int iconSize: 11
    property bool dangerStyle: false
    signal clicked()

    radius: 5
    opacity: enabled ? 1 : 0.35
    color: !enabled
      ? Qt.alpha(root.foreground, 0.04)
      : dangerStyle
        ? (rmouse.pressed ? Qt.alpha(root.urgent, 0.42) : rmouse.containsMouse ? Qt.alpha(root.urgent, 0.26) : Qt.alpha(root.foreground, 0.06))
        : (rmouse.pressed ? Qt.alpha(root.accent, 0.42) : rmouse.containsMouse ? Qt.alpha(root.accent, 0.25) : Qt.alpha(root.foreground, 0.08))
    Behavior on color { ColorAnimation { duration: root.animDuration } }

    Text {
      anchors.centerIn: parent
      text: rbtn.label
      textFormat: Text.PlainText
      color: rbtn.dangerStyle && rmouse.containsMouse ? root.urgent : root.foreground
      font.family: root.fontFamily
      font.pixelSize: rbtn.iconSize
      font.bold: true
    }

    MouseArea {
      id: rmouse
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: rbtn.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
      onClicked: if (rbtn.enabled) rbtn.clicked()
    }

    Ui.PanelToolTip {
      objectName: "actionToolTip"
      visible: rbtn.visible && rbtn.enabled && rbtn.tooltipText !== "" && rmouse.containsMouse
      text: rbtn.tooltipText
      fontFamily: root.fontFamily
    }

    Accessible.role: Accessible.Button
    Accessible.name: rbtn.accessibleName || rbtn.label
  }
}
