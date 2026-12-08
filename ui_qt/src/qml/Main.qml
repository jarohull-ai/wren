// ASTRA UI template — the dashboard shell.
//
// Context properties expected from the host app:
//   feed  a DashboardModel subclass (see src/dashboardmodel.h)
//   i18n  a Translator (see src/translator.h)
// Context property `stripModel` is optional: assign any object with the same
// shape if the state strip data lives somewhere else than `feed.strip`.
import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

ApplicationWindow {
    id: win
    width: 1180; height: 850
    minimumWidth: 700; minimumHeight: 540
    visible: true
    title: feed.title + " \u00B7 " + feed.subtitle
    color: "transparent"
    Material.theme: Material.Dark
    Material.accent: feed.accent

    property bool editing: false
    property int revision: 0
    property string clockText: ""
    property color accent: feed.accent
    property real tileHeight: 212

    Connections {
        target: feed
        function onChanged() { win.revision++ }
        function onReplyReceived(reply) {
            chatSending = false
            chatLog.append({ who: "Wren", text: reply })
            chatList.positionViewAtEnd()
        }
    }
    property bool chatSending: false
    ListModel { id: chatLog }
    Timer {
        interval: 1000; running: true; repeat: true; triggeredOnStart: true
        onTriggered: win.clockText = new Date().toLocaleTimeString(Qt.locale(), "HH:mm:ss")
    }
    Shortcut { sequence: "Ctrl+Q"; onActivated: Qt.quit() }

    Rectangle {
        anchors.fill: parent
        radius: 22
        color: Qt.rgba(.018, .035, .055, feed.glass)
        border.color: "#31444d"
        clip: true

        // Two soft light sources and a dot grid: this is the whole "glass" look,
        // and it survives on any wallpaper because it is drawn, not sampled.
        Rectangle {
            x: parent.width * .45; y: -400; width: 850; height: 850; radius: 425; opacity: .10
            gradient: Gradient {
                GradientStop { position: 0; color: win.accent }
                GradientStop { position: 1; color: "transparent" }
            }
        }
        Rectangle {
            x: -300; y: parent.height - 300; width: 750; height: 750; radius: 375; opacity: .08
            gradient: Gradient {
                GradientStop { position: 0; color: "#588bff" }
                GradientStop { position: 1; color: "transparent" }
            }
        }
        Canvas {
            anchors.fill: parent; opacity: .17
            onWidthChanged: requestPaint(); onHeightChanged: requestPaint()
            onPaint: {
                var c = getContext("2d"); c.reset(); c.fillStyle = "#5f8797";
                for (var x = 18; x < width; x += 28)
                    for (var y = 18; y < height; y += 28) c.fillRect(x, y, 1, 1);
            }
        }

        ColumnLayout {
            anchors.fill: parent; anchors.margins: 32; spacing: 18

            RowLayout {
                Layout.fillWidth: true; spacing: 16
                Rectangle {
                    width: 42; height: 42; radius: 12; color: "#163136"; border.color: win.accent
                    Text {
                        anchors.centerIn: parent; text: feed.mark
                        font.pixelSize: 30; font.weight: Font.Light; color: win.accent
                    }
                }
                ColumnLayout {
                    spacing: 2
                    Text { text: feed.title; font.pixelSize: 23; font.weight: Font.DemiBold; color: "#eff9ff" }
                    Text {
                        text: feed.subtitle.toUpperCase()
                        font.pixelSize: 9; font.letterSpacing: 1.6; color: "#7898a5"
                    }
                }
                Item { Layout.fillWidth: true }
                Text {
                    text: win.clockText; color: "#9bb8c2"; font.family: "monospace"
                    font.pixelSize: 15; visible: win.width > 850
                }
                ComboBox {
                    id: modelPicker
                    Layout.preferredWidth: 230
                    model: feed.availableModels
                    currentIndex: Math.max(0, feed.availableModels.indexOf(feed.activeModel))
                    onActivated: feed.setModel(currentText)
                }
                ToolButton {
                    text: "\u2699"; font.pixelSize: 22; onClicked: settingsDrawer.open()
                    ToolTip.text: qsTr("Appearance and settings"); ToolTip.visible: hovered
                }
            }

            Rectangle { Layout.fillWidth: true; height: 1; color: "#25414a" }

            RowLayout {
                Layout.fillWidth: true
                ColumnLayout {
                    spacing: 5
                    Text { text: feed.heading; color: "#e9f4f8"; font.pixelSize: 29; font.weight: Font.Light }
                    Text {
                        text: win.editing
                              ? qsTr("Arrows reorder \u00B7 \u00D7 removes a tile \u00B7 settings add tiles")
                              : feed.tagline
                        color: "#7999a5"; font.pixelSize: 12; wrapMode: Text.WordWrap
                        Layout.maximumWidth: win.width - 150
                    }
                }
                Item { Layout.fillWidth: true }
                Rectangle {
                    implicitWidth: 102; implicitHeight: 28; radius: 14
                    color: "#122d2b"; border.color: "#285a50"; visible: win.width > 950
                    Text {
                        anchors.centerIn: parent
                        text: feed.paused ? qsTr("\u25CF  PAUSED") : qsTr("\u25CF  ONLINE")
                        color: win.accent; font.pixelSize: 10; font.letterSpacing: 1
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                radius: 16
                color: Qt.rgba(.03, .06, .09, Math.min(0.88, feed.glass))
                border.color: "#25414a"

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 16
                    spacing: 12

                    ListView {
                        id: chatList
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        clip: true
                        spacing: 10
                        model: chatLog
                        delegate: Rectangle {
                            id: bubble
                            required property string who
                            required property string text
                            width: chatList.width
                            implicitHeight: msgCol.implicitHeight + 20
                            radius: 12
                            color: who === "Wren" ? Qt.rgba(.06, .14, .18, .75) : Qt.rgba(.10, .14, .22, .65)
                            border.color: who === "Wren" ? "#285a50" : "#31444d"
                            ColumnLayout {
                                id: msgCol
                                anchors.fill: parent
                                anchors.margins: 10
                                spacing: 4
                                RowLayout {
                                    Layout.fillWidth: true
                                    Text {
                                        text: bubble.who
                                        color: bubble.who === "Wren" ? win.accent : "#9bb8c2"
                                        font.pixelSize: 11
                                        font.weight: Font.DemiBold
                                    }
                                    Item { Layout.fillWidth: true }
                                    ToolButton {
                                        text: "\u29C9"
                                        font.pixelSize: 12
                                        implicitWidth: 26; implicitHeight: 24
                                        onClicked: {
                                            msgBody.selectAll()
                                            msgBody.copy()
                                            msgBody.deselect()
                                        }
                                        ToolTip.text: qsTr("Kopiuj"); ToolTip.visible: hovered
                                    }
                                }
                                TextEdit {
                                    id: msgBody
                                    text: bubble.text
                                    readOnly: true
                                    selectByMouse: true
                                    selectByKeyboard: true
                                    color: "#e9f4f8"
                                    selectionColor: "#285a50"
                                    selectedTextColor: "#ffffff"
                                    font.pixelSize: 14
                                    wrapMode: TextEdit.Wrap
                                    Layout.fillWidth: true
                                }
                            }
                        }
                        Text {
                            anchors.centerIn: parent
                            visible: chatLog.count === 0
                            text: qsTr("Napisz do Wren...")
                            color: "#678893"
                            font.pixelSize: 18
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        TextField {
                            id: chatInput
                            Layout.fillWidth: true
                            selectByMouse: true
                            placeholderText: chatSending ? qsTr("Wren myśli...") : qsTr("Wpisz wiadomość...")
                            enabled: !chatSending
                            color: "#eff9ff"
                            font.pixelSize: 14
                            onAccepted: sendBtn.clicked()
                        }
                        Button {
                            id: sendBtn
                            text: chatSending ? "..." : qsTr("Wyślij")
                            highlighted: true
                            enabled: !chatSending && chatInput.text.trim().length > 0
                            onClicked: {
                                var t = chatInput.text.trim()
                                if (!t.length) return
                                chatLog.append({ who: "Ty", text: t })
                                chatList.positionViewAtEnd()
                                chatInput.text = ""
                                chatSending = true
                                feed.sendChat(t)
                            }
                        }
                    }
                }
            }

            StateStrip {
                id: stripPanel
                readonly property bool hasData: feed.strip && Object.keys(feed.strip).length > 0
                Layout.fillWidth: true
                Layout.preferredHeight: hasData ? 136 : 0
                visible: hasData
                glass: feed.glass; accent: win.accent
                s: { win.revision; return feed.strip }
            }

            RowLayout {
                Layout.fillWidth: true
                Text {
                    text: feed.footer; color: "#678893"
                    font.family: "monospace"; font.pixelSize: 10
                }
                Item { Layout.fillWidth: true }
                Text { text: feed.hint; color: "#678893"; font.pixelSize: 10 }
            }
        }
    }

    Drawer {
        id: settingsDrawer
        edge: Qt.RightEdge; width: 330; height: win.height
        background: Rectangle { color: "#101c24"; border.color: "#36515c" }
        ColumnLayout {
            anchors.fill: parent; anchors.margins: 24; spacing: 14
            Text { text: qsTr("Your console"); color: "#e6f7ff"; font.pixelSize: 24 }
            Text { text: qsTr("Visible tiles"); color: win.accent; font.pixelSize: 13 }
            Repeater {
                model: feed.catalog
                CheckBox {
                    required property var modelData
                    text: modelData.label
                    checked: feed.order.indexOf(modelData.id) >= 0
                    onClicked: feed.toggle(modelData.id)
                    Layout.preferredHeight: 32
                }
            }
            Text { text: qsTr("Language"); color: win.accent; font.pixelSize: 13 }
            ComboBox {
                id: langBox
                Layout.fillWidth: true
                readonly property var codes: ["auto", "en", "pl"]
                model: [qsTr("Automatic (Omarchy)"), "English", "Polski"]
                currentIndex: Math.max(0, codes.indexOf(i18n.choice))
                onActivated: i18n.choice = codes[currentIndex]
            }
            Text { text: qsTr("Light colour"); color: win.accent; font.pixelSize: 13 }
            ComboBox {
                Layout.fillWidth: true
                model: ["Omarchy", qsTr("Ice blue"), qsTr("Amber")]
                currentIndex: ["omarchy", "ice", "amber"].indexOf(feed.palette)
                onActivated: feed.palette = ["omarchy", "ice", "amber"][currentIndex]
            }
            Text { text: qsTr("Glass density"); color: win.accent; font.pixelSize: 13 }
            Slider { Layout.fillWidth: true; from: .45; to: .98; value: feed.glass; onMoved: feed.glass = value }
            Text {
                text: qsTr("Transparency is real. Background blur depends on your Hyprland settings.")
                color: "#8eaab5"; font.pixelSize: 12; wrapMode: Text.WordWrap; Layout.fillWidth: true
            }
            Button { text: qsTr("Restore default layout"); onClicked: feed.reset() }
            Item { Layout.fillHeight: true }
            Button { text: qsTr("Close settings"); onClicked: settingsDrawer.close() }
        }
    }

    Popup {
        id: help
        anchors.centerIn: parent; width: 380; modal: true; padding: 24
        ColumnLayout {
            spacing: 12
            Text { text: qsTr("Dashboard controls"); color: "white"; font.pixelSize: 22 }
            Text {
                text: qsTr("E \u2014 reorder and remove tiles\nSpace \u2014 pause readings\nQ \u2014 quit\n\u2699 \u2014 add tiles, change colour, glass and language\n\nLayout and appearance are saved automatically.")
                color: "#b9d0d9"; font.pixelSize: 13
            }
            Button { text: qsTr("Got it"); onClicked: help.close() }
        }
    }
}
