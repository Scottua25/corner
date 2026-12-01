import QtQuick
import QtTest
import ".." as Corner

TestCase {
  name: "PowerBolt"
  when: windowShown
  visible: true; width: 100; height: 100
  Component { id: factory; Corner.PowerBolt {} }
  function test_warning_animation_and_transitions() {
    let bolt = createTemporaryObject(factory, this, {powerState: "orange-blink", cycleDuration: 1000})
    verify(bolt !== null)
    verify(bolt.visible)
    tryVerify(() => bolt.phase > 0, 400)
    bolt.powerState = "charging"
    compare(bolt.phase, 0)
    compare(bolt.opacity, 1)
    compare(bolt.color.toString(), "#ffb340")
    bolt.powerState = "orange-red"
    tryVerify(() => bolt.phase > 0, 400)
    bolt.cycleDuration = 0
    compare(bolt.phase, 0)
    wait(100)
    compare(bolt.phase, 0)
    bolt.powerState = "external"
    compare(bolt.color.toString(), "#30d158")
    bolt.powerState = "hidden"
    verify(!bolt.visible)
  }
}
