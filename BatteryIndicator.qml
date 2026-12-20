// Miniature circular battery indicator for the idle pill.
// Matches Island.BarGlyph's 24x24 footprint, alignment, and click/hover behavior.
import QtQuick
import QtQuick.Shapes

Item {
  id: indicator
  property real level: 0                  // 0..1 actual battery charge level
  property string percentText: ""         // numeric percentage without '%'
  property color indicatorColor: "#30d158"
  property string symbol: ""              // battery or plug glyph
  property bool chargingSweep: false
  property bool criticalFlash: false
  property bool active: true              // false while idle row is faded out (hover/pinned)
  property bool animationsEnabled: true
  property int alternateInterval: 2000
  property int hoverDuration: 110
  property int transitionDuration: 180
  property int sweepPauseDuration: 1400
  property int sweepDuration: 900
  property int flashDuration: 1000
  property string textFont: "sans-serif"
  property string glyphFont: "monospace"
  signal clicked()

  // Live animation state (exposed for deterministic QML tests and preview).
  property bool showSymbol: false
  property real sweepProgress: 0
  property real flashPhase: 0

  readonly property real clampedLevel: Math.max(0, Math.min(1, isFinite(level) ? level : 0))
  readonly property bool animate: visible && active && animationsEnabled
  readonly property real displayLevel: Math.max(0, Math.min(1, clampedLevel + (1 - clampedLevel) * sweepProgress))
  readonly property real visualOpacity: criticalFlash ? (1 - 0.72 * flashPhase) : (hover.hovered ? 1 : 0.88)

  implicitWidth: 24
  implicitHeight: 24
  height: 24
  anchors.verticalCenter: parent ? parent.verticalCenter : undefined

  Timer {
    id: alternateTimer
    interval: Math.max(1, indicator.alternateInterval)
    repeat: true
    running: indicator.animate && indicator.symbol !== ""
    onTriggered: indicator.showSymbol = !indicator.showSymbol
    onRunningChanged: if (!running) indicator.showSymbol = false
  }

  SequentialAnimation {
    id: sweepAnimation
    running: indicator.animate && indicator.chargingSweep && indicator.sweepDuration > 0
    loops: Animation.Infinite
    onRunningChanged: if (!running) indicator.sweepProgress = 0
    PauseAnimation { duration: Math.max(0, indicator.sweepPauseDuration) }
    NumberAnimation {
      target: indicator
      property: "sweepProgress"
      from: 0
      to: 1
      duration: Math.max(1, indicator.sweepDuration)
      easing.type: Easing.InOutCubic
    }
    PauseAnimation { duration: Math.max(0, Math.round(indicator.sweepDuration * 0.2)) }
    NumberAnimation {
      target: indicator
      property: "sweepProgress"
      from: 1
      to: 0
      duration: Math.max(1, Math.round(indicator.sweepDuration * 0.65))
      easing.type: Easing.InOutCubic
    }
  }

  SequentialAnimation {
    id: flashAnimation
    running: indicator.animate && indicator.criticalFlash && indicator.flashDuration > 0
    loops: Animation.Infinite
    onRunningChanged: if (!running) indicator.flashPhase = 0
    NumberAnimation {
      target: indicator
      property: "flashPhase"
      from: 0
      to: 1
      duration: Math.max(1, Math.round(indicator.flashDuration / 2))
      easing.type: Easing.InOutSine
    }
    NumberAnimation {
      target: indicator
      property: "flashPhase"
      from: 1
      to: 0
      duration: Math.max(1, Math.round(indicator.flashDuration / 2))
      easing.type: Easing.InOutSine
    }
  }

  // Ring visual geometry (exposed for tests).
  readonly property int ringDiameter: visual.width
  readonly property real ringRadius: 8.5
  readonly property real ringStrokeWidth: 2

  Item {
    id: visual
    anchors.centerIn: parent
    width: 20
    height: 20
    opacity: indicator.visualOpacity
    scale: tap.pressed ? 0.85 : hover.hovered ? 1.12 : 1
    Behavior on scale {
      NumberAnimation {
        duration: indicator.animationsEnabled ? indicator.hoverDuration : 0
        easing.type: Easing.OutCubic
      }
    }

    Shape {
      id: ringShape
      anchors.fill: parent
      preferredRendererType: Shape.CurveRenderer
      ShapePath {
        strokeColor: Qt.alpha(indicator.indicatorColor, 0.24)
        strokeWidth: indicator.ringStrokeWidth
        fillColor: "transparent"
        capStyle: ShapePath.RoundCap
        PathAngleArc {
          centerX: 10
          centerY: 10
          radiusX: indicator.ringRadius
          radiusY: indicator.ringRadius
          startAngle: 0
          sweepAngle: 360
        }
      }
      ShapePath {
        strokeColor: indicator.indicatorColor
        strokeWidth: indicator.ringStrokeWidth
        fillColor: "transparent"
        capStyle: ShapePath.RoundCap
        PathAngleArc {
          centerX: 10
          centerY: 10
          radiusX: indicator.ringRadius
          radiusY: indicator.ringRadius
          startAngle: -90
          sweepAngle: 360 * indicator.displayLevel
        }
      }
    }

    Item {
      id: centerBox
      anchors.centerIn: parent
      width: 15
      height: 13

      Text {
        id: percentLabel
        anchors.fill: parent
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        text: indicator.percentText
        textFormat: Text.PlainText
        color: indicator.indicatorColor
        opacity: indicator.showSymbol ? 0 : 1
        font.family: indicator.textFont
        font.pixelSize: indicator.percentText.length >= 3 ? 7 : 9
        font.weight: Font.Bold
        font.features: ({ "tnum": 1 })
        Behavior on opacity {
          NumberAnimation {
            duration: indicator.animationsEnabled ? indicator.transitionDuration : 0
          }
        }
      }

      Text {
        id: symbolLabel
        anchors.fill: parent
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        text: indicator.symbol
        textFormat: Text.PlainText
        color: indicator.indicatorColor
        opacity: indicator.showSymbol ? 1 : 0
        font.family: indicator.glyphFont
        font.pixelSize: 10
        Behavior on opacity {
          NumberAnimation {
            duration: indicator.animationsEnabled ? indicator.transitionDuration : 0
          }
        }
      }
    }
  }

  HoverHandler { id: hover; cursorShape: Qt.PointingHandCursor }
  TapHandler { id: tap; gesturePolicy: TapHandler.ReleaseWithinBounds; onTapped: indicator.clicked() }
}
