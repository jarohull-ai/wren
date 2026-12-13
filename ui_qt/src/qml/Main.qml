import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

ApplicationWindow {
    id: win
    width: 1180; height: 850
    minimumWidth: 740; minimumHeight: 560
    visible: true
    title: feed.title + " \u00B7 " + feed.subtitle
    color: "transparent"
    Material.theme: Material.Dark
    Material.accent: feed.accent

    property int revision: 0
    property int activeTab: 0
    property string clockText: ""
    property color accent: feed.accent
    property bool chatSending: false
    property bool termOpen: false
    property string termTask: ""
    property string termBuffer: ""

    ListModel { id: chatLog }

    Timer {
        id: termAutoClose
        interval: 2500
        repeat: false
        onTriggered: win.termOpen = false
    }

    Connections {
        target: feed
        function onChanged() { win.revision++ }
        function onHistoryLoaded(messages) {
            if (chatLog.count > 0 || !messages) return
            for (var i = 0; i < messages.length; ++i) {
                var m = messages[i]
                if (m && m.who && m.text)
                    chatLog.append({ who: String(m.who), text: String(m.text), choices: [] })
            }
            if (chatLog.count > 0)
                chatList.positionViewAtEnd()
        }
        function onReplyReceived(reply, choices) {
            chatSending = false
            chatLog.append({ who: "Wren", text: reply, choices: choices || [] })
            chatList.positionViewAtEnd()
        }
        function onTermStarted(task) {
            termAutoClose.stop()
            win.termTask = task
            win.termBuffer = "\u25B6 " + task + "\n"
            win.termOpen = true
        }
        function onTermLine(line) {
            win.termBuffer += line + "\n"
            termFlick.contentY = Math.max(0, termOut.contentHeight - termFlick.height)
        }
        function onTermFinished() {
            win.termBuffer += "\n[Done — closing panel...]\n"
            termAutoClose.restart()
        }
        function onVaultNoteLoaded(path, content) {
            vaultTitleInput.text = path
            vaultEditor.text = content
        }
        function onSttReceived(text, autoSend) {
            if (!text || !text.trim().length) return
            if (autoSend && !chatSending) {
                chatLog.append({ who: "You", text: text.trim(), choices: [] })
                chatList.positionViewAtEnd()
                chatSending = true
                feed.sendChat(text.trim())
            } else {
                chatInput.text = (chatInput.text.length ? chatInput.text + " " : "") + text.trim()
            }
        }
    }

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
            anchors.fill: parent; anchors.margins: 28; spacing: 14

            // Top bar
            RowLayout {
                Layout.fillWidth: true; spacing: 14
                Image {
                    Layout.preferredWidth: 50
                    Layout.preferredHeight: 50
                    source: feed.avatarIconUrl
                    fillMode: Image.PreserveAspectFit
                    smooth: true
                }
                ColumnLayout {
                    spacing: 1
                    Text { text: feed.title; font.pixelSize: 21; font.weight: Font.DemiBold; color: "#eff9ff" }
                    Text {
                        text: feed.subtitle.toUpperCase()
                        font.pixelSize: 9; font.letterSpacing: 1.5; color: "#7898a5"
                    }
                }

                // Clean tab navigation
                RowLayout {
                    Layout.leftMargin: 18; spacing: 6
                    Repeater {
                        model: [qsTr("Chat"), qsTr("Models & Voice"), qsTr("Switches"), qsTr("Memory"), qsTr("Tasks"), qsTr("Vault")]
                        Button {
                            required property string modelData
                            required property int index
                            text: modelData
                            flat: win.activeTab !== index
                            highlighted: win.activeTab === index
                            onClicked: win.activeTab = index
                        }
                    }
                }

                Item { Layout.fillWidth: true }
                Text {
                    text: win.clockText; color: "#9bb8c2"; font.family: "monospace"
                    font.pixelSize: 14; visible: win.width > 980
                }
                ToolButton {
                    text: "?"; font.pixelSize: 19; font.weight: Font.DemiBold
                    onClicked: helpPopup.open()
                    ToolTip.text: qsTr("Commands & Help"); ToolTip.visible: hovered
                }
                ToolButton {
                    text: "\u2699"; font.pixelSize: 21; onClicked: settingsDrawer.open()
                    ToolTip.text: qsTr("Appearance and settings"); ToolTip.visible: hovered
                }
            }

            Rectangle { Layout.fillWidth: true; height: 1; color: "#25414a" }

            // Main glass workspace
            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                radius: 16
                color: Qt.rgba(.03, .06, .09, Math.min(0.88, feed.glass))
                border.color: "#25414a"
                clip: true

                StackLayout {
                    anchors.fill: parent
                    anchors.margins: 16
                    currentIndex: win.activeTab

                    // TAB 0: CHAT + LIVE GLASS AVATAR
                    RowLayout {
                        spacing: 16

                        // Left glass avatar panel (5 states: WELCOME full-body on start -> WORKING / ALERT / SLEEP / IDLE)
                        Rectangle {
                            id: avatarCard
                            property bool welcomed: false
                            property bool sleeping: false
                            readonly property string avatarState:
                                chatSending ? "working"
                                : (feed.hasAlerts ? "alert"
                                : (!welcomed ? "welcome"
                                : (sleeping ? "sleep" : "idle")))

                            Timer {
                                id: sleepTimer
                                interval: 180000 // 3 min inactivity -> standby sleep
                                running: !chatSending && avatarCard.welcomed && !avatarCard.sleeping
                                repeat: false
                                onTriggered: avatarCard.sleeping = true
                            }

                            Connections {
                                target: win
                                function onChatSendingChanged() {
                                    if (win.chatSending) {
                                        avatarCard.welcomed = true
                                        avatarCard.sleeping = false
                                        sleepTimer.stop()
                                    } else {
                                        sleepTimer.restart()
                                    }
                                }
                            }

                            Layout.preferredWidth: 260
                            Layout.fillHeight: true
                            radius: 14
                            color: "#050c12"
                            border.color: avatarState === "alert" ? "#ff9f43"
                                          : (avatarState === "working" ? win.accent
                                          : (avatarState === "sleep" ? "#1d3540" : "#25414a"))
                            clip: true

                            AnimatedImage {
                                anchors.fill: parent
                                source: avatarCard.avatarState === "working" ? feed.avatarTalkingUrl
                                        : (avatarCard.avatarState === "alert" ? feed.avatarAlertUrl
                                        : (avatarCard.avatarState === "welcome" ? feed.avatarWelcomeUrl
                                        : (avatarCard.avatarState === "sleep" ? feed.avatarSleepUrl
                                        : feed.avatarIdleUrl)))
                                fillMode: Image.PreserveAspectCrop
                                playing: true
                                cache: true
                            }

                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    if (!avatarCard.welcomed) {
                                        avatarCard.welcomed = true
                                    } else {
                                        avatarCard.sleeping = !avatarCard.sleeping
                                    }
                                    if (!avatarCard.sleeping) sleepTimer.restart()
                                }
                            }

                            Rectangle {
                                anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
                                height: 34
                                color: Qt.rgba(.02, .05, .08, .78)
                                Text {
                                    anchors.centerIn: parent
                                    text: avatarCard.avatarState === "working" ? qsTr("WREN · WORKING...")
                                          : (avatarCard.avatarState === "alert" ? qsTr("WREN · ALERT")
                                          : (avatarCard.avatarState === "welcome" ? qsTr("WREN · READY")
                                          : (avatarCard.avatarState === "sleep" ? qsTr("WREN · STANDBY")
                                          : qsTr("WREN · ONLINE"))))
                                    color: avatarCard.avatarState === "alert" ? "#ff9f43"
                                           : (avatarCard.avatarState === "working" ? win.accent
                                           : (avatarCard.avatarState === "sleep" ? "#678893" : "#9bb8c2"))
                                    font.pixelSize: 11; font.letterSpacing: 1.2; font.weight: Font.DemiBold
                                }
                            }
                        }

                        ColumnLayout {
                            Layout.fillWidth: true
                            Layout.fillHeight: true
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
                                required property var choices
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
                                            font.pixelSize: 11; font.weight: Font.DemiBold
                                        }
                                        Item { Layout.fillWidth: true }
                                        ToolButton {
                                            text: "\u29C9"; font.pixelSize: 12
                                            implicitWidth: 26; implicitHeight: 24
                                            onClicked: {
                                                msgBody.selectAll(); msgBody.copy(); msgBody.deselect()
                                            }
                                            ToolTip.text: qsTr("Copy"); ToolTip.visible: hovered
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
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        visible: bubble.choices && bubble.choices.length > 0
                                        Repeater {
                                            model: bubble.choices || []
                                            delegate: Button {
                                                required property var modelData
                                                text: modelData.label || modelData.text
                                                onClicked: {
                                                    var t = modelData.text
                                                    if (!t || win.chatSending) return
                                                    chatLog.append({ who: "You", text: t, choices: [] })
                                                    chatList.positionViewAtEnd()
                                                    win.chatSending = true
                                                    feed.sendChat(t)
                                                }
                                            }
                                        }
                                        Item { Layout.fillWidth: true }
                                    }
                                }
                            }
                            Text {
                                anchors.centerIn: parent
                                visible: chatLog.count === 0
                                text: qsTr("Say hello to Wren...")
                                color: "#678893"; font.pixelSize: 18
                            }
                        }

                        RowLayout {
                            Layout.fillWidth: true; spacing: 10
                            ScrollView {
                                Layout.fillWidth: true
                                Layout.preferredHeight: Math.min(120, Math.max(56, chatInput.contentHeight + 24))
                                clip: true
                                TextArea {
                                    id: chatInput
                                    width: parent.width
                                    selectByMouse: true
                                    wrapMode: TextArea.Wrap
                                    topPadding: 10
                                    bottomPadding: 10
                                    placeholderText: chatSending ? qsTr("Wren is thinking...") : qsTr("Type a message (Enter sends, Shift+Enter new line)...")
                                    enabled: !chatSending
                                    color: "#eff9ff"; font.pixelSize: 14
                                    Keys.onReturnPressed: function(event) {
                                        if (event.modifiers & Qt.ShiftModifier) {
                                            event.accepted = false
                                        } else {
                                            event.accepted = true
                                            sendBtn.clicked()
                                        }
                                    }
                                }
                            }
                            ToolButton {
                                id: screenBtn
                                text: "\uD83D\uDC41"
                                font.pixelSize: 16
                                enabled: !chatSending
                                onClicked: {
                                    var q = chatInput.text.trim()
                                    var cmd = q.length ? ("/screen " + q) : "/screen"
                                    chatLog.append({ who: "You", text: cmd, choices: [] })
                                    chatList.positionViewAtEnd()
                                    chatInput.text = ""
                                    chatSending = true
                                    feed.sendChat(cmd)
                                }
                                ToolTip.text: qsTr("Capture & analyze screen (grim + OCR)"); ToolTip.visible: hovered
                            }
                            ToolButton {
                                id: micBtn
                                text: feed.micListening ? "\uD83D\uDD34" : "\uD83C\uDFA4"
                                font.pixelSize: 16
                                enabled: !chatSending && !feed.micListening
                                onClicked: feed.startMicListen()
                                ToolTip.text: feed.micListening ? qsTr("Listening...") : qsTr("Speak (offline Vosk STT)"); ToolTip.visible: hovered
                            }
                            Button {
                                id: sendBtn
                                text: chatSending ? "..." : qsTr("Send")
                                highlighted: true
                                enabled: !chatSending && chatInput.text.trim().length > 0
                                onClicked: {
                                    var t = chatInput.text.trim()
                                    if (!t.length) return
                                    chatLog.append({ who: "You", text: t, choices: [] })
                                    chatList.positionViewAtEnd()
                                    chatInput.text = ""
                                    chatSending = true
                                    feed.sendChat(t)
                                }
                            }
                            ToolButton {
                                text: "\u232B"
                                font.pixelSize: 16
                                enabled: !chatSending && chatLog.count > 0
                                onClicked: {
                                    chatLog.clear()
                                    feed.clearChat()
                                }
                                ToolTip.text: qsTr("Clear chat (keeps memories)"); ToolTip.visible: hovered
                            }
                        }
                        }

                        // Right slide-out live terminal panel (auto-opens on /do, auto-closes when done)
                        Rectangle {
                            Layout.preferredWidth: 410
                            Layout.fillHeight: true
                            visible: win.termOpen
                            radius: 14
                            color: Qt.rgba(.03, .07, .10, feed.glass * 0.55)
                            border.color: win.accent
                            clip: true

                            ColumnLayout {
                                anchors.fill: parent
                                anchors.margins: 12
                                spacing: 8
                                RowLayout {
                                    Layout.fillWidth: true
                                    Text {
                                        text: qsTr("WREN · LIVE TERMINAL")
                                        color: win.accent
                                        font.pixelSize: 11; font.letterSpacing: 1.3; font.weight: Font.DemiBold
                                    }
                                    Item { Layout.fillWidth: true }
                                    ToolButton {
                                        text: "\u29C9"; font.pixelSize: 13
                                        implicitWidth: 26; implicitHeight: 24
                                        ToolTip.visible: hovered; ToolTip.text: qsTr("Copy terminal output")
                                        onClicked: {
                                            termOut.selectAll()
                                            termOut.copy()
                                            termOut.deselect()
                                        }
                                    }
                                    ToolButton {
                                        text: "\u00D7"; font.pixelSize: 16
                                        implicitWidth: 26; implicitHeight: 24
                                        onClicked: win.termOpen = false
                                    }
                                }
                                Rectangle { Layout.fillWidth: true; height: 1; color: "#25414a" }
                                Flickable {
                                    id: termFlick
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true
                                    contentWidth: width
                                    contentHeight: termOut.contentHeight
                                    clip: true
                                    TextEdit {
                                        id: termOut
                                        width: termFlick.width
                                        text: win.termBuffer
                                        readOnly: true
                                        selectByMouse: true
                                        wrapMode: TextEdit.Wrap
                                        color: "#b8e9f5"
                                        font.family: "monospace"
                                        font.pixelSize: 11
                                    }
                                }
                            }
                        }
                    }

                    // TAB 1: MODELS & VOICE (UMBRA / Hermes style)
                    ScrollView {
                        clip: true
                        contentWidth: availableWidth
                        ColumnLayout {
                            width: parent.width
                            spacing: 14

                            Rectangle {
                                Layout.fillWidth: true
                                implicitHeight: 46
                                radius: 10
                                color: "#12262c"; border.color: "#285a50"
                                RowLayout {
                                    anchors.fill: parent; anchors.margins: 12
                                    Text {
                                        text: qsTr("Hardware: ") + feed.hardwareSummary
                                        color: "#e6f7ff"; font.pixelSize: 13; font.weight: Font.Medium
                                    }
                                    Item { Layout.fillWidth: true }
                                    Text {
                                        text: qsTr("Active: ") + (feed.activeModel || "-")
                                        color: win.accent; font.pixelSize: 12; font.family: "monospace"
                                    }
                                }
                            }

                            Text { text: qsTr("Language Models (LLM · matched to your hardware)"); color: win.accent; font.pixelSize: 14; font.weight: Font.DemiBold }

                            // Auto-detect Cloud API Key bar (stored locally in self/api_keys.json, chmod 600)
                            Rectangle {
                                Layout.fillWidth: true
                                implicitHeight: apiCol.implicitHeight + 20
                                radius: 10
                                color: Qt.rgba(.04, .09, .13, .75)
                                border.color: "#25414a"
                                ColumnLayout {
                                    id: apiCol
                                    anchors.fill: parent; anchors.margins: 10; spacing: 8
                                    RowLayout {
                                        Layout.fillWidth: true; spacing: 8
                                        TextField {
                                            id: apiKeyInput
                                            Layout.fillWidth: true
                                            echoMode: TextInput.Password
                                            selectByMouse: true
                                            placeholderText: qsTr("Paste API key (auto-detects Gemini, Claude, OpenAI, OpenRouter, Groq, xAI)...")
                                            color: "#eff9ff"; font.pixelSize: 12
                                            onAccepted: addKeyBtn.clicked()
                                        }
                                        Button {
                                            id: addKeyBtn
                                            text: qsTr("+ Add Key")
                                            highlighted: true
                                            enabled: apiKeyInput.text.trim().length > 6
                                            onClicked: {
                                                feed.addApiKey(apiKeyInput.text)
                                                apiKeyInput.text = ""
                                            }
                                        }
                                    }
                                    RowLayout {
                                        Layout.fillWidth: true; spacing: 8
                                        visible: feed.apiProviders.length > 0
                                        Repeater {
                                            model: feed.apiProviders
                                            Rectangle {
                                                required property var modelData
                                                implicitHeight: 28
                                                implicitWidth: chipRow.implicitWidth + 14
                                                radius: 14
                                                color: "#122d2b"; border.color: "#285a50"
                                                RowLayout {
                                                    id: chipRow
                                                    anchors.centerIn: parent; spacing: 6
                                                    Text { text: modelData.label + " (" + modelData.masked + ")"; color: "#e6f7ff"; font.pixelSize: 11 }
                                                    ToolButton {
                                                        text: "\u00D7"; font.pixelSize: 13
                                                        implicitWidth: 20; implicitHeight: 20
                                                        onClicked: feed.removeApiKey(modelData.provider)
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                            Repeater {
                                model: feed.recommendedModels
                                Rectangle {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    implicitHeight: 58
                                    radius: 10
                                    color: modelData.active ? Qt.rgba(.08, .22, .24, .85) : Qt.rgba(.05, .10, .14, .7)
                                    border.color: modelData.active ? win.accent : "#25414a"
                                    RowLayout {
                                        anchors.fill: parent; anchors.margins: 12; spacing: 12
                                        ColumnLayout {
                                            spacing: 2
                                            Text { text: modelData.label + "  (" + modelData.id + ")"; color: "#eff9ff"; font.pixelSize: 13; font.weight: Font.DemiBold }
                                            Text { text: modelData.role + " · " + modelData.lang + " · ~" + modelData.ram_gb + " GB RAM"; color: "#8eaab5"; font.pixelSize: 11 }
                                        }
                                        Item { Layout.fillWidth: true }
                                        Rectangle {
                                            implicitWidth: 74; implicitHeight: 24; radius: 12
                                            color: modelData.fit === "PERFECT" ? "#153d2e" : "#2e2b15"
                                            border.color: modelData.fit === "PERFECT" ? "#6be38b" : "#ff9f43"
                                            Text { anchors.centerIn: parent; text: modelData.fit; color: "#eff9ff"; font.pixelSize: 10; font.weight: Font.DemiBold }
                                        }
                                        Button {
                                            text: modelData.active ? qsTr("Active") : (modelData.installed ? qsTr("Use") : qsTr("Not in Ollama"))
                                            enabled: modelData.installed && !modelData.active
                                            highlighted: modelData.active
                                            onClicked: feed.setModel(modelData.id)
                                        }
                                    }
                                }
                            }

                            Text { text: qsTr("TTS Voices (Edge Neural / Piper Offline)"); color: win.accent; font.pixelSize: 14; font.weight: Font.DemiBold; Layout.topMargin: 8 }
                            Repeater {
                                model: feed.recommendedVoices
                                Rectangle {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    implicitHeight: 56
                                    radius: 10
                                    color: modelData.active ? Qt.rgba(.08, .22, .24, .85) : Qt.rgba(.05, .10, .14, .7)
                                    border.color: modelData.active ? win.accent : "#25414a"
                                    RowLayout {
                                        anchors.fill: parent; anchors.margins: 12; spacing: 10
                                        ColumnLayout {
                                            spacing: 2
                                            Text { text: modelData.label; color: "#eff9ff"; font.pixelSize: 13; font.weight: Font.DemiBold }
                                            Text { text: modelData.role + " · " + modelData.lang + " · " + modelData.engine; color: "#8eaab5"; font.pixelSize: 11 }
                                        }
                                        Item { Layout.fillWidth: true }
                                        Button {
                                            text: qsTr("Preview")
                                            flat: true
                                            enabled: modelData.installed
                                            onClicked: feed.testVoice(modelData.id)
                                        }
                                        Button {
                                            text: modelData.active ? qsTr("Active") : (modelData.installed ? qsTr("Use") : qsTr("Missing file"))
                                            enabled: modelData.installed && !modelData.active
                                            highlighted: modelData.active
                                            onClicked: feed.setVoice(modelData.id)
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // TAB 2: SWITCHES
                    ScrollView {
                        clip: true
                        contentWidth: availableWidth
                        ColumnLayout {
                            width: parent.width
                            spacing: 8
                            Text { text: qsTr("Wren Permissions & Switches (self/switches.json)"); color: win.accent; font.pixelSize: 14; font.weight: Font.DemiBold }
                            Repeater {
                                model: feed.switchesList
                                Rectangle {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    implicitHeight: 48
                                    radius: 10
                                    color: Qt.rgba(.05, .10, .14, .7)
                                    border.color: "#25414a"
                                    RowLayout {
                                        anchors.fill: parent; anchors.leftMargin: 14; anchors.rightMargin: 14
                                        Text { text: modelData.label; color: "#eff9ff"; font.pixelSize: 13 }
                                        Item { Layout.fillWidth: true }
                                        Text { text: modelData.key; color: "#678893"; font.family: "monospace"; font.pixelSize: 11 }
                                        Switch {
                                            checked: modelData.value
                                            onToggled: feed.setSwitch(modelData.key, checked)
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // TAB 3: MEMORY (search, add, forget)
                    ColumnLayout {
                        spacing: 10
                        Text { text: qsTr("Wren Forever Memory (self/memories.json)"); color: win.accent; font.pixelSize: 14; font.weight: Font.DemiBold }
                        RowLayout {
                            Layout.fillWidth: true; spacing: 8
                            TextField {
                                id: memSearch
                                Layout.fillWidth: true
                                selectByMouse: true
                                placeholderText: qsTr("Search memories...")
                                color: "#eff9ff"; font.pixelSize: 13
                            }
                            TextField {
                                id: memNew
                                Layout.fillWidth: true
                                selectByMouse: true
                                placeholderText: qsTr("Add a new fact to memory...")
                                color: "#eff9ff"; font.pixelSize: 13
                                onAccepted: addMemBtn.clicked()
                            }
                            Button {
                                id: addMemBtn
                                text: qsTr("+ Add")
                                highlighted: true
                                enabled: memNew.text.trim().length > 0
                                onClicked: {
                                    feed.addMemory(memNew.text)
                                    memNew.text = ""
                                }
                            }
                        }
                        ScrollView {
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            clip: true
                            contentWidth: availableWidth
                            ColumnLayout {
                                width: parent.width
                                spacing: 8
                                Repeater {
                                    model: feed.memoriesList
                                    Rectangle {
                                        required property var modelData
                                        readonly property string q: memSearch.text.trim().toLowerCase()
                                        visible: q.length === 0 || String(modelData.text).toLowerCase().indexOf(q) >= 0
                                        Layout.fillWidth: true
                                        implicitHeight: memRow.implicitHeight + 16
                                        radius: 10
                                        color: Qt.rgba(.05, .10, .14, .7)
                                        border.color: "#25414a"
                                        RowLayout {
                                            id: memRow
                                            anchors.fill: parent; anchors.margins: 8; spacing: 10
                                            Text {
                                                Layout.fillWidth: true
                                                text: "#" + modelData.id + "  " + modelData.text
                                                color: "#e9f4f8"; font.pixelSize: 13; wrapMode: Text.WordWrap
                                            }
                                            ToolButton {
                                                text: "\u00D7"; font.pixelSize: 16
                                                implicitWidth: 28; implicitHeight: 28
                                                onClicked: feed.forgetMemory(modelData.id)
                                                ToolTip.text: qsTr("Forget"); ToolTip.visible: hovered
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // TAB 4: TASKS (self/tasks.md via native tools/tasks.py)
                    ColumnLayout {
                        spacing: 10
                        Text { text: qsTr("Wren Tasks (self/tasks.md)"); color: win.accent; font.pixelSize: 14; font.weight: Font.DemiBold }
                        RowLayout {
                            Layout.fillWidth: true; spacing: 8
                            TextField {
                                id: taskNew
                                Layout.fillWidth: true
                                selectByMouse: true
                                placeholderText: qsTr("Add a new task...")
                                color: "#eff9ff"; font.pixelSize: 13
                                onAccepted: addTaskBtn.clicked()
                            }
                            Button {
                                id: addTaskBtn
                                text: qsTr("+ Add")
                                highlighted: true
                                enabled: taskNew.text.trim().length > 0
                                onClicked: {
                                    feed.addTask(taskNew.text)
                                    taskNew.text = ""
                                }
                            }
                        }
                        ScrollView {
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            clip: true
                            contentWidth: availableWidth
                            ColumnLayout {
                                width: parent.width
                                spacing: 8
                                Repeater {
                                    model: feed.tasksList
                                    Rectangle {
                                        required property var modelData
                                        readonly property bool isDone: modelData.status === "done"
                                        Layout.fillWidth: true
                                        implicitHeight: taskRow.implicitHeight + 16
                                        radius: 10
                                        color: isDone ? Qt.rgba(.04, .09, .10, .55) : Qt.rgba(.05, .10, .14, .75)
                                        border.color: isDone ? "#203a40" : "#25414a"
                                        RowLayout {
                                            id: taskRow
                                            anchors.fill: parent; anchors.margins: 8; spacing: 10
                                            CheckBox {
                                                checked: isDone
                                                onToggled: feed.toggleTask(modelData.index, checked)
                                            }
                                            ColumnLayout {
                                                Layout.fillWidth: true
                                                spacing: 2
                                                Text {
                                                    Layout.fillWidth: true
                                                    text: modelData.text
                                                    color: isDone ? "#6f8c96" : "#e9f4f8"
                                                    font.pixelSize: 13
                                                    font.strikeout: isDone
                                                    wrapMode: Text.WordWrap
                                                }
                                                Text {
                                                    visible: Boolean(modelData.date) || Boolean(modelData.note)
                                                    text: (modelData.date ? modelData.date + "  " : "") + (modelData.note || "")
                                                    color: "#678893"; font.pixelSize: 11
                                                }
                                            }
                                            ToolButton {
                                                text: "\u00D7"; font.pixelSize: 16
                                                implicitWidth: 28; implicitHeight: 28
                                                onClicked: feed.deleteTask(modelData.index)
                                                ToolTip.text: qsTr("Delete task"); ToolTip.visible: hovered
                                            }
                                        }
                                    }
                                }
                                Text {
                                    visible: !feed.tasksList || feed.tasksList.length === 0
                                    text: qsTr("No tasks yet. Add one above.")
                                    color: "#678893"; font.pixelSize: 13
                                    Layout.topMargin: 12
                                }
                            }
                        }
                    }
                    // TAB 5: VAULT (Obsidian-compatible .md notes, zero Electron)
                    RowLayout {
                        spacing: 14
                        ColumnLayout {
                            Layout.preferredWidth: 250
                            Layout.fillHeight: true
                            spacing: 8
                            Text { text: qsTr("Obsidian Vault (.md)"); color: win.accent; font.pixelSize: 14; font.weight: Font.DemiBold }
                            TextField {
                                id: vaultSearch
                                Layout.fillWidth: true
                                selectByMouse: true
                                placeholderText: qsTr("Filter notes...")
                                color: "#eff9ff"; font.pixelSize: 12
                            }
                            ScrollView {
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                clip: true
                                contentWidth: availableWidth
                                ColumnLayout {
                                    width: parent.width
                                    spacing: 6
                                    Repeater {
                                        model: feed.vaultNotes
                                        Rectangle {
                                            required property var modelData
                                            readonly property string q: vaultSearch.text.trim().toLowerCase()
                                            visible: q.length === 0 || String(modelData.path).toLowerCase().indexOf(q) >= 0
                                            Layout.fillWidth: true
                                            implicitHeight: 36
                                            radius: 8
                                            color: vaultTitleInput.text === modelData.path ? Qt.rgba(.08, .22, .24, .85) : Qt.rgba(.05, .10, .14, .7)
                                            border.color: vaultTitleInput.text === modelData.path ? win.accent : "#25414a"
                                            Text {
                                                anchors.verticalCenter: parent.verticalCenter
                                                anchors.left: parent.left; anchors.right: parent.right
                                                anchors.margins: 10
                                                text: modelData.name
                                                elide: Text.ElideRight
                                                color: "#e9f4f8"; font.pixelSize: 12
                                            }
                                            MouseArea {
                                                anchors.fill: parent
                                                cursorShape: Qt.PointingHandCursor
                                                onClicked: feed.readVaultNote(modelData.path)
                                            }
                                        }
                                    }
                                }
                            }
                        }

                        ColumnLayout {
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            spacing: 8
                            RowLayout {
                                Layout.fillWidth: true; spacing: 8
                                TextField {
                                    id: vaultTitleInput
                                    Layout.fillWidth: true
                                    selectByMouse: true
                                    placeholderText: qsTr("Note filename (e.g. ideas.md)...")
                                    color: "#eff9ff"; font.pixelSize: 13
                                }
                                Button {
                                    text: qsTr("Save")
                                    highlighted: true
                                    enabled: vaultTitleInput.text.trim().length > 0
                                    onClicked: feed.saveVaultNote(vaultTitleInput.text, vaultEditor.text)
                                }
                            }
                            ScrollView {
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                clip: true
                                TextArea {
                                    id: vaultEditor
                                    width: parent.width
                                    selectByMouse: true
                                    wrapMode: TextArea.Wrap
                                    placeholderText: qsTr("Select a note on the left or type a new filename above and click Save...")
                                    color: "#e9f4f8"; font.family: "monospace"; font.pixelSize: 13
                                }
                            }
                        }
                    }
                }
            }

            // Bottom unified heartbeat StateStrip
            StateStrip {
                id: stripPanel
                readonly property bool hasData: feed.strip && Object.keys(feed.strip).length > 0
                Layout.fillWidth: true
                Layout.preferredHeight: hasData ? 132 : 0
                visible: hasData
                glass: feed.glass; accent: win.accent
                s: { win.revision; return feed.strip }
            }
        }
    }

    Drawer {
        id: settingsDrawer
        edge: Qt.RightEdge; width: 320; height: win.height
        background: Rectangle { color: "#101c24"; border.color: "#36515c" }
        ColumnLayout {
            anchors.fill: parent; anchors.margins: 24; spacing: 14
            Text { text: qsTr("Appearance settings"); color: "#e6f7ff"; font.pixelSize: 22 }
            Text { text: qsTr("Language"); color: win.accent; font.pixelSize: 13 }
            ComboBox {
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
            Item { Layout.fillHeight: true }
            Button { text: qsTr("Close"); onClicked: settingsDrawer.close() }
        }
    }

    Popup {
        id: helpPopup
        anchors.centerIn: parent
        width: 520
        modal: true
        padding: 22
        background: Rectangle {
            radius: 16
            color: "#0b161d"
            border.color: win.accent
        }
        ColumnLayout {
            anchors.fill: parent
            spacing: 10
            RowLayout {
                Layout.fillWidth: true
                Text { text: qsTr("Wren Commands & Shortcuts"); color: "#eff9ff"; font.pixelSize: 18; font.weight: Font.DemiBold }
                Item { Layout.fillWidth: true }
                ToolButton { text: "\u00D7"; font.pixelSize: 18; onClicked: helpPopup.close() }
            }
            Text {
                text: qsTr("Click any command to insert it into the chat box:")
                color: "#8eaab5"; font.pixelSize: 12
            }
            Repeater {
                model: [
                    { cmd: "/do check disk usage with df -h", desc: "Run a Linux terminal task via Goose (needs Goose hands ON)" },
                    { cmd: "/do git status && git log -5 --oneline", desc: "Inspect git repo status and recent commits" },
                    { cmd: "Remember that ", desc: "Save a permanent fact to Forever Memory" },
                    { cmd: "Forget ", desc: "Remove a topic from Forever Memory" },
                    { cmd: "Calculate 24 * 60 * 7", desc: "Exact deterministic math (no hallucination)" },
                    { cmd: "What time is it and how is my system doing?", desc: "Read live WREN HEARTBEAT (CPU, RAM, disk, time)" }
                ]
                Rectangle {
                    required property var modelData
                    Layout.fillWidth: true
                    implicitHeight: cmdRow.implicitHeight + 14
                    radius: 10
                    color: cmdMouse.containsMouse ? Qt.rgba(.08, .22, .24, .85) : Qt.rgba(.04, .09, .13, .8)
                    border.color: cmdMouse.containsMouse ? win.accent : "#25414a"
                    ColumnLayout {
                        id: cmdRow
                        anchors.fill: parent; anchors.margins: 8; spacing: 2
                        Text { text: modelData.cmd; color: win.accent; font.family: "monospace"; font.pixelSize: 12; font.weight: Font.DemiBold }
                        Text { text: modelData.desc; color: "#b9d0d9"; font.pixelSize: 11; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                    }
                    MouseArea {
                        id: cmdMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            win.activeTab = 0
                            chatInput.text = modelData.cmd
                            chatInput.forceActiveFocus()
                            chatInput.cursorPosition = chatInput.text.length
                            helpPopup.close()
                        }
                    }
                }
            }
            Rectangle { Layout.fillWidth: true; height: 1; color: "#25414a"; Layout.topMargin: 4 }
            Text {
                text: qsTr("Enter: send  ·  Shift+Enter: new line  ·  Click avatar: Standby/Online  ·  Ctrl+Q: quit")
                color: "#7898a5"; font.pixelSize: 11; wrapMode: Text.WordWrap; Layout.fillWidth: true
            }
        }
    }
}
