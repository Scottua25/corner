import QtQuick
import qs.Commons as Commons
import "EventUrl.js" as EventUrl

Item {
  id: root
  property color foreground: Commons.Color.foreground
  property string fontFamily: Commons.Style.font.family
  property string notice: ""
  property bool allDay: false
  signal backRequested()
  implicitHeight: contents.implicitHeight

  function begin(day) { titleField.text = ""; dateField.text = day; startField.text = "09:00"; endField.text = "10:00"; locationField.text = ""; descriptionField.text = ""; allDay = false; notice = "" }
  Keys.onEscapePressed: function(event) { event.accepted = true; root.backRequested() }

  component Field: Column {
    id: field
    property string label: ""
    property int maxLength: 200
    property alias text: edit.text
    width: parent.width; spacing: 4
    Text { text: field.label; textFormat: Text.PlainText; color: root.foreground; font.family: root.fontFamily; font.pixelSize: 12 }
    Rectangle { width: parent.width; height: 32; radius: 6; color: Qt.alpha(root.foreground, 0.08); border.width: edit.activeFocus ? 1 : 0; border.color: Commons.Color.accent
      TextInput { id: edit; anchors.fill: parent; anchors.margins: 7; color: root.foreground; font.family: root.fontFamily; font.pixelSize: 12; selectByMouse: true; clip: true; maximumLength: field.maxLength; Accessible.name: field.label }
    }
  }
  component Action: Rectangle {
    id: button
    property string label: ""
    signal clicked()
    implicitWidth: textLabel.implicitWidth + 20; implicitHeight: 32; radius: 8
    color: Qt.alpha(root.foreground, mouse.pressed ? 0.23 : mouse.containsMouse ? 0.16 : 0.08)
    Text { id: textLabel; anchors.centerIn: parent; text: button.label; textFormat: Text.PlainText; color: root.foreground; font.family: root.fontFamily; font.pixelSize: 12 }
    MouseArea { id: mouse; anchors.fill: parent; hoverEnabled: true; onClicked: button.clicked() }
    Accessible.role: Accessible.Button; Accessible.name: label
  }
  Column {
    id: contents; width: parent.width; spacing: 8
    Text { text: "New Google Calendar event"; textFormat: Text.PlainText; color: root.foreground; font.family: root.fontFamily; font.pixelSize: 15; font.bold: true }
    Field { id: titleField; label: "Title" }
    Field { id: dateField; label: "Date (YYYY-MM-DD)"; maxLength: 10 }
    Action { label: root.allDay ? "All day: On" : "All day: Off"; onClicked: root.allDay = !root.allDay }
    Row { width: parent.width; spacing: 8; visible: !root.allDay
      Field { id: startField; width: (parent.width - parent.spacing) / 2; label: "Start (HH:MM)"; maxLength: 5 }
      Field { id: endField; width: (parent.width - parent.spacing) / 2; label: "End (HH:MM)"; maxLength: 5 }
    }
    Field { id: locationField; label: "Location"; maxLength: 500 }
    Column { width: parent.width; spacing: 4
      Text { text: "Description"; textFormat: Text.PlainText; color: root.foreground; font.family: root.fontFamily; font.pixelSize: 12 }
      Rectangle { width: parent.width; height: 72; radius: 6; color: Qt.alpha(root.foreground, 0.08); border.width: descriptionField.activeFocus ? 1 : 0; border.color: Commons.Color.accent; clip: true
        TextEdit { id: descriptionField; anchors.fill: parent; anchors.margins: 7; color: root.foreground; font.family: root.fontFamily; font.pixelSize: 12; textFormat: TextEdit.PlainText; wrapMode: TextEdit.Wrap; selectByMouse: true; Accessible.name: "Description" }
      }
    }
    Text { width: parent.width; visible: root.notice !== ""; text: root.notice; textFormat: Text.PlainText; color: Qt.alpha(root.foreground, 0.7); font.family: root.fontFamily; font.pixelSize: 11; wrapMode: Text.WordWrap }
    Row { spacing: 8
      Action { label: "Back"; onClicked: root.backRequested() }
      Action { label: "Open in Google Calendar"; onClicked: {
        try {
          let url = EventUrl.build({title:titleField.text, date:dateField.text, start:startField.text, end:endField.text, allDay:root.allDay, location:locationField.text, description:descriptionField.text})
          root.notice = Qt.openUrlExternally(url) ? "Opened in your browser. Save the event there; subscription updates may take time." : "Could not open the browser."
        } catch(e) { root.notice = e.message || "Check the event details." }
      } }
    }
  }
}
