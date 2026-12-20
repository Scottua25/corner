import QtQuick
import QtTest
import ".." as Corner
import "../BatteryWarning.js" as Warning

TestCase {
  name: "BatteryIndicator"
  when: windowShown
  visible: true
  width: 120
  height: 120

  Component { id: factory; Corner.BatteryIndicator {} }
  Component { id: spyFactory; SignalSpy {} }

  function test_footprint_alignment_and_click() {
    let item = createTemporaryObject(factory, this, {
      level: 0.85,
      percentText: "85",
      indicatorColor: "#30d158",
      symbol: Warning.GLYPH_PLUG,
      animationsEnabled: false
    })
    verify(item !== null)
    compare(item.implicitWidth, 24)
    compare(item.implicitHeight, 24)
    compare(item.width, 24)
    compare(item.height, 24)
    compare(item.ringDiameter, 20)
    compare(item.ringRadius, 8.5)
    compare(item.ringStrokeWidth, 2)
    compare(item.alternateInterval, 2000)

    // Dimensions remain identical across 1-, 2-, 3-digit numbers and symbol alternation.
    for (const text of ["4", "45", "100"]) {
      item.percentText = text
      item.showSymbol = false
      compare(item.width, 24)
      compare(item.height, 24)
      item.showSymbol = true
      compare(item.width, 24)
      compare(item.height, 24)
    }

    let spy = createTemporaryObject(spyFactory, this, {
      target: item,
      signalName: "clicked"
    })
    mouseClick(item, item.width / 2, item.height / 2)
    compare(spy.count, 1)
  }

  function test_model_driven_color_and_power_source_transitions() {
    let item = createTemporaryObject(factory, this, {
      alternateInterval: 60,
      sweepPauseDuration: 20,
      sweepDuration: 100,
      flashDuration: 120,
      animationsEnabled: true
    })
    verify(item !== null)

    function apply(present, onBattery, charging, pct) {
      let d = Warning.describe(present, onBattery, charging, pct, true, true)
      item.visible = d.visible
      item.level = d.level
      item.percentText = d.percentText
      item.indicatorColor = d.color || "#30d158"
      item.symbol = d.symbol
      item.chargingSweep = d.sweep
      item.criticalFlash = d.flash
    }

    // Discharging at 4%: red, critical flash, battery symbol
    apply(true, true, false, 0.04)
    verify(item.visible)
    compare(item.indicatorColor.toString(), "#ff4545")
    compare(item.symbol, Warning.GLYPH_BATTERY)
    compare(item.percentText, "4")
    tryVerify(() => item.flashPhase > 0.2, 400)

    // Plugged in & charging at 4%: stays red, switches to plug, stops flash, starts sweep
    apply(true, false, true, 0.04)
    verify(item.visible)
    compare(item.indicatorColor.toString(), "#ff4545")
    compare(item.symbol, Warning.GLYPH_PLUG)
    compare(item.flashPhase, 0)
    tryVerify(() => item.sweepProgress > 0.2, 400)

    // Charging at 50%: amber, continues sweep
    apply(true, false, true, 0.50)
    compare(item.indicatorColor.toString(), "#ffb340")
    compare(item.percentText, "50")

    // AC idle at 80%: green, stops sweep, steady actual level
    apply(true, false, false, 0.80)
    compare(item.indicatorColor.toString(), "#30d158")
    compare(item.percentText, "80")
    compare(item.sweepProgress, 0)
    compare(item.displayLevel, 0.80)

    // Unplugged at 80%: hidden, all idle animations stopped
    apply(true, true, false, 0.80)
    verify(!item.visible)
    compare(item.sweepProgress, 0)
    compare(item.flashPhase, 0)
    compare(item.showSymbol, false)
  }

  function test_center_alternation_and_disable_animations() {
    let item = createTemporaryObject(factory, this, {
      level: 0.12,
      percentText: "12",
      indicatorColor: "#ff4545",
      symbol: Warning.GLYPH_BATTERY,
      alternateInterval: 60,
      transitionDuration: 0,
      animationsEnabled: true
    })
    verify(item !== null)
    compare(item.showSymbol, false)
    tryVerify(() => item.showSymbol === true, 400)
    tryVerify(() => item.showSymbol === false, 400)

    // Disabling animations forces steady numeric percentage and stops alternation.
    item.showSymbol = true
    item.animationsEnabled = false
    compare(item.showSymbol, false)
    wait(140)
    compare(item.showSymbol, false)
  }

  function test_charging_sweep_and_ac_idle_transition() {
    let item = createTemporaryObject(factory, this, {
      level: 0.4,
      percentText: "40",
      indicatorColor: "#ffb340",
      symbol: Warning.GLYPH_PLUG,
      chargingSweep: true,
      sweepPauseDuration: 20,
      sweepDuration: 120,
      alternateInterval: 2000,
      animationsEnabled: true
    })
    verify(item !== null)
    compare(item.displayLevel, 0.4)
    tryVerify(() => item.sweepProgress > 0.25 && item.displayLevel > 0.5, 500)
    // Returns back toward actual charge level after sweeping toward full.
    tryVerify(() => item.sweepProgress > 0.9, 500)
    tryVerify(() => item.sweepProgress < 0.2, 600)

    // Switching to AC-not-charging stops the sweep and restores exact actual level immediately.
    tryVerify(() => item.sweepProgress > 0.1, 500)
    item.chargingSweep = false
    compare(item.sweepProgress, 0)
    compare(item.displayLevel, 0.4)
    wait(120)
    compare(item.sweepProgress, 0)
    compare(item.displayLevel, 0.4)
  }

  function test_critical_flash_and_hidden_stops_animations() {
    let item = createTemporaryObject(factory, this, {
      level: 0.03,
      percentText: "3",
      indicatorColor: "#ff4545",
      symbol: Warning.GLYPH_BATTERY,
      criticalFlash: true,
      flashDuration: 140,
      alternateInterval: 60,
      animationsEnabled: true
    })
    verify(item !== null)
    tryVerify(() => item.flashPhase > 0.2 && item.visualOpacity < 0.9, 400)
    tryVerify(() => item.showSymbol === true, 400)

    // Hiding the idle row (active = false) stops all animations and resets state.
    item.active = false
    compare(item.flashPhase, 0)
    compare(item.showSymbol, false)
    compare(item.visualOpacity, 1)
    wait(150)
    compare(item.flashPhase, 0)
    compare(item.showSymbol, false)

    // Re-activating resumes animations; visible = false also stops and resets them.
    item.active = true
    tryVerify(() => item.flashPhase > 0.2, 400)
    item.visible = false
    compare(item.flashPhase, 0)
    compare(item.showSymbol, false)
    wait(150)
    compare(item.flashPhase, 0)
    compare(item.showSymbol, false)

    // Disabling animations while visible keeps steady numeric percentage and full opacity.
    item.visible = true
    item.chargingSweep = true
    item.sweepPauseDuration = 10
    item.sweepDuration = 80
    item.animationsEnabled = false
    compare(item.flashPhase, 0)
    compare(item.sweepProgress, 0)
    compare(item.showSymbol, false)
    compare(item.displayLevel, 0.03)
    wait(150)
    compare(item.flashPhase, 0)
    compare(item.sweepProgress, 0)
    compare(item.showSymbol, false)
  }
}
