#pragma once

#include <QDir>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QProcess>
#include <QUrl>
#include <QVariantList>
#include <QVariantMap>

#include "dashboardmodel.h"

// Native Qt6 DashboardModel backed directly by Wren via stdio JSON-lines
// (QProcess -> .venv/bin/python tools/qt_bridge.py). Zero HTTP servers.
class WrenModel : public DashboardModel {
    Q_OBJECT
    Q_PROPERTY(QString activeModel READ activeModel NOTIFY stateChanged)
    Q_PROPERTY(QStringList availableModels READ availableModels NOTIFY stateChanged)
    Q_PROPERTY(QString hardwareSummary READ hardwareSummary NOTIFY stateChanged)
    Q_PROPERTY(QVariantList recommendedModels READ recommendedModels NOTIFY stateChanged)
    Q_PROPERTY(QVariantList recommendedVoices READ recommendedVoices NOTIFY stateChanged)
    Q_PROPERTY(QVariantList switchesList READ switchesList NOTIFY stateChanged)
    Q_PROPERTY(QVariantList memoriesList READ memoriesList NOTIFY stateChanged)
    Q_PROPERTY(QVariantList tasksList READ tasksList NOTIFY stateChanged)
    Q_PROPERTY(QVariantList apiProviders READ apiProviders NOTIFY stateChanged)
    Q_PROPERTY(QVariantList vaultNotes READ vaultNotes NOTIFY stateChanged)
    Q_PROPERTY(QString vaultPath READ vaultPath NOTIFY stateChanged)
    Q_PROPERTY(bool micListening READ micListening NOTIFY stateChanged)
    Q_PROPERTY(QString lastReply READ lastReply NOTIFY replyReceived)
    Q_PROPERTY(QVariantList lastChoices READ lastChoices NOTIFY replyReceived)
    Q_PROPERTY(QUrl avatarWelcomeUrl READ avatarWelcomeUrl CONSTANT)
    Q_PROPERTY(QUrl avatarIdleUrl READ avatarIdleUrl CONSTANT)
    Q_PROPERTY(QUrl avatarTalkingUrl READ avatarTalkingUrl CONSTANT)
    Q_PROPERTY(QUrl avatarAlertUrl READ avatarAlertUrl CONSTANT)
    Q_PROPERTY(QUrl avatarSleepUrl READ avatarSleepUrl CONSTANT)
    Q_PROPERTY(QUrl avatarIconUrl READ avatarIconUrl CONSTANT)
    Q_PROPERTY(bool hasAlerts READ hasAlerts NOTIFY stateChanged)
public:
    explicit WrenModel(const QString &wrenRoot, QObject *parent = nullptr)
        : DashboardModel("wren-qt", "wren-qt", 90, parent),
          m_root(wrenRoot) {
        setMark("W");
        setTitle("W R E N");
        setSubtitle("Linux Glass UI / Ollama Heartbeat");
        setHeading("Wren Command Center");
        setTagline("Local AI companion · stdio bridge · UMBRA-style hardware model selector.");
        setFooter("WREN STDIO BRIDGE  /  0.5 Hz");

        startBridge();
        start(2000);
    }

    ~WrenModel() override {
        if (m_proc.state() != QProcess::NotRunning) {
            sendJson(QJsonObject{{"cmd", "quit"}});
            m_proc.waitForFinished(1000);
            m_proc.kill();
        }
    }

    QString activeModel() const { return m_activeModel; }
    QStringList availableModels() const { return m_models; }
    QString hardwareSummary() const { return m_hardwareSummary; }
    QVariantList recommendedModels() const { return m_recModels; }
    QVariantList recommendedVoices() const { return m_recVoices; }
    QVariantList switchesList() const { return m_switchesList; }
    QVariantList memoriesList() const { return m_memoriesList; }
    QVariantList tasksList() const { return m_tasksList; }
    QVariantList apiProviders() const { return m_apiProviders; }
    QVariantList vaultNotes() const { return m_vaultNotes; }
    QString vaultPath() const { return m_vaultPath; }
    bool micListening() const { return m_micListening; }
    QString lastReply() const { return m_lastReply; }
    QVariantList lastChoices() const { return m_lastChoices; }
    QUrl avatarWelcomeUrl() const { return QUrl::fromLocalFile(QDir(m_root).filePath("ui_qt/assets/avatar_welcome.gif")); }
    QUrl avatarIdleUrl() const { return QUrl::fromLocalFile(QDir(m_root).filePath("ui_qt/assets/avatar_idle.gif")); }
    QUrl avatarTalkingUrl() const { return QUrl::fromLocalFile(QDir(m_root).filePath("ui_qt/assets/avatar_talking.gif")); }
    QUrl avatarAlertUrl() const { return QUrl::fromLocalFile(QDir(m_root).filePath("ui_qt/assets/avatar_alert.gif")); }
    QUrl avatarSleepUrl() const { return QUrl::fromLocalFile(QDir(m_root).filePath("ui_qt/assets/avatar_sleep.gif")); }
    QUrl avatarIconUrl() const { return QUrl::fromLocalFile(QDir(m_root).filePath("ui_qt/assets/wren_icon.png")); }
    bool hasAlerts() const { return m_hasAlerts; }

    Q_INVOKABLE void sendChat(const QString &text) {
        if (text.trimmed().isEmpty()) return;
        m_busy = true;
        sendJson(QJsonObject{{"cmd", "chat"}, {"text", text}});
    }

    Q_INVOKABLE void setModel(const QString &model) {
        sendJson(QJsonObject{{"cmd", "set_model"}, {"model", model}});
    }

    Q_INVOKABLE void setSwitch(const QString &key, bool value) {
        sendJson(QJsonObject{{"cmd", "set_switch"}, {"key", key}, {"value", value}});
    }

    Q_INVOKABLE void setVoice(const QString &voice) {
        sendJson(QJsonObject{{"cmd", "set_voice"}, {"voice", voice}});
    }

    Q_INVOKABLE void addApiKey(const QString &key) {
        if (key.trimmed().isEmpty()) return;
        sendJson(QJsonObject{{"cmd", "add_api_key"}, {"key", key.trimmed()}});
    }

    Q_INVOKABLE void removeApiKey(const QString &provider) {
        sendJson(QJsonObject{{"cmd", "remove_api_key"}, {"provider", provider}});
    }

    Q_INVOKABLE void readVaultNote(const QString &path) {
        sendJson(QJsonObject{{"cmd", "vault_read"}, {"path", path}});
    }

    Q_INVOKABLE void saveVaultNote(const QString &path, const QString &content) {
        sendJson(QJsonObject{{"cmd", "vault_save"}, {"path", path}, {"content", content}});
    }

    Q_INVOKABLE void testVoice(const QString &voice) {
        sendJson(QJsonObject{{"cmd", "test_voice"}, {"voice", voice}});
    }

    Q_INVOKABLE void addMemory(const QString &text) {
        if (text.trimmed().isEmpty()) return;
        sendJson(QJsonObject{{"cmd", "memory_add"}, {"text", text.trimmed()}});
    }

    Q_INVOKABLE void forgetMemory(int id) {
        sendJson(QJsonObject{{"cmd", "memory_forget"}, {"id", id}});
    }

    Q_INVOKABLE void addTask(const QString &text) {
        if (text.trimmed().isEmpty()) return;
        sendJson(QJsonObject{{"cmd", "task_add"}, {"text", text.trimmed()}});
    }

    Q_INVOKABLE void toggleTask(int index, bool done) {
        sendJson(QJsonObject{{"cmd", "task_toggle"}, {"index", index}, {"done", done}});
    }

    Q_INVOKABLE void deleteTask(int index) {
        sendJson(QJsonObject{{"cmd", "task_delete"}, {"index", index}});
    }

    Q_INVOKABLE void clearChat() {
        sendJson(QJsonObject{{"cmd", "clear_chat"}});
    }

    Q_INVOKABLE void startMicListen() {
        if (m_proc.state() == QProcess::NotRunning)
            startBridge();
        sendJson(QJsonObject{{"cmd", "mic_listen"}});
    }

    void sample() override {
        if (m_busy)
            return;
        if (m_proc.state() == QProcess::NotRunning)
            startBridge();
        sendJson(QJsonObject{{"cmd", "heartbeat"}});
    }

signals:
    void stateChanged();
    void replyReceived(const QString &reply, const QVariantList &choices);
    void historyLoaded(const QVariantList &messages);
    void termStarted(const QString &task);
    void termLine(const QString &line);
    void termFinished();
    void vaultNoteLoaded(const QString &path, const QString &content);
    void sttReceived(const QString &text, bool autoSend);

private:
    void startBridge() {
        const QString py = QDir(m_root).filePath(".venv/bin/python");
        const QString script = QDir(m_root).filePath("tools/qt_bridge.py");
        m_proc.setWorkingDirectory(m_root);
        QProcessEnvironment env = QProcessEnvironment::systemEnvironment();
        env.remove("http_proxy");
        env.remove("https_proxy");
        env.remove("HTTP_PROXY");
        env.remove("HTTPS_PROXY");
        m_proc.setProcessEnvironment(env);
        connect(&m_proc, &QProcess::readyReadStandardOutput, this, &WrenModel::onStdout, Qt::UniqueConnection);
        connect(&m_proc, QOverload<int, QProcess::ExitStatus>::of(&QProcess::finished),
                this, [this](int, QProcess::ExitStatus) {
                    if (m_busy) {
                        m_busy = false;
                        m_lastReply = tr("[Error] Wren bridge exited unexpectedly.");
                        m_lastChoices.clear();
                        emit replyReceived(m_lastReply, m_lastChoices);
                    }
                }, Qt::UniqueConnection);
        m_proc.start(py, {script});
        sendJson(QJsonObject{{"cmd", "get_history"}});
    }

    void sendJson(const QJsonObject &obj) {
        if (m_proc.state() != QProcess::Running) return;
        const QByteArray line = QJsonDocument(obj).toJson(QJsonDocument::Compact) + '\n';
        m_proc.write(line);
    }

    void onStdout() {
        m_buf.append(m_proc.readAllStandardOutput());
        int nl = -1;
        while ((nl = m_buf.indexOf('\n')) != -1) {
            const QByteArray line = m_buf.left(nl).trimmed();
            m_buf.remove(0, nl + 1);
            if (line.isEmpty()) continue;
            const QJsonDocument doc = QJsonDocument::fromJson(line);
            if (!doc.isObject()) continue;
            handleResponse(doc.object());
        }
    }

    void handleResponse(const QJsonObject &o) {
        const QString cmd = o.value("cmd").toString();
        if (cmd == "term_start") {
            emit termStarted(o.value("task").toString());
            return;
        }
        if (cmd == "term_line") {
            emit termLine(o.value("line").toString());
            return;
        }
        if (cmd == "term_done") {
            emit termFinished();
            return;
        }
        if (cmd == "history") {
            emit historyLoaded(o.value("messages").toArray().toVariantList());
            return;
        }
        if (cmd == "vault_read") {
            emit vaultNoteLoaded(o.value("path").toString(), o.value("content").toString());
            return;
        }
        if (cmd == "stt_state") {
            m_micListening = o.value("listening").toBool();
            emit stateChanged();
            return;
        }
        if (cmd == "stt_result") {
            const QString t = o.value("text").toString().trimmed();
            if (!t.isEmpty())
                emit sttReceived(t, o.value("auto_send").toBool(true));
            return;
        }
        if (cmd == "chat") {
            m_busy = false;
            QString reply = o.value("reply").toString();
            if (!o.value("ok").toBool() || reply.isEmpty()) {
                const QString err = o.value("error").toString();
                if (!err.isEmpty())
                    reply = tr("[Error] %1").arg(err);
                else if (reply.isEmpty())
                    reply = tr("[Error] Empty response from Wren.");
            }
            m_lastReply = reply;
            m_lastChoices.clear();
            for (const QJsonValue &cv : o.value("choices").toArray()) {
                const QJsonObject co = cv.toObject();
                if (!co.isEmpty())
                    m_lastChoices.append(QVariantMap{{"label", co.value("label").toString()},
                                                      {"text", co.value("text").toString()}});
            }
            m_lastChatMs = o.value("latency_ms").toDouble();
            emit replyReceived(m_lastReply, m_lastChoices);
            return;
        }
        if (cmd != "heartbeat") return;

        ++m_step;
        const bool ollamaOk = o.value("ollama_ok").toBool();
        const double latency = o.value("ollama_latency_ms").toDouble();
        const double ramPct = o.value("ram_used_pct").toDouble();
        const double ramTotal = o.value("ram_total_gb").toDouble();
        const double cpuPct = o.value("cpu_pct").toDouble();
        const double diskPct = o.value("disk_used_pct").toDouble();
        const int batPct = o.value("battery_pct").toInt(-1);
        QStringList alerts;
        for (const QJsonValue &av : o.value("alerts").toArray())
            alerts.append(av.toString());
        const int cores = o.value("cpu_cores").toInt();
        const QString gpu = o.value("gpu").toString();
        const int memCount = o.value("memory_count").toInt();
        m_activeModel = o.value("active_model").toString();
        m_hardwareSummary = QString("%1 GB RAM · %2 CPU · %3")
                                .arg(ramTotal, 0, 'f', 1)
                                .arg(cores)
                                .arg(gpu);

        m_models.clear();
        for (const QJsonValue &v : o.value("models").toArray())
            m_models.append(v.toString());

        m_recModels = o.value("recommended_models").toArray().toVariantList();
        m_recVoices = o.value("recommended_voices").toArray().toVariantList();
        m_memoriesList = o.value("memories").toArray().toVariantList();
        m_tasksList = o.value("tasks").toArray().toVariantList();
        m_apiProviders = o.value("api_providers").toArray().toVariantList();
        m_vaultNotes = o.value("vault_notes").toArray().toVariantList();
        m_vaultPath = o.value("vault_path").toString();

        m_switchesList.clear();
        const QJsonObject sw = o.value("switches").toObject();
        const QList<QPair<QString, QString>> orderedSwitches = {
            {"master", tr("Master switch (tools & brain)")},
            {"tools", tr("Tools enabled")},
            {"goose_hands", tr("Goose hands (terminal agent · /do)")},
            {"browser_web", tr("Browser & Web (/web · Playwright)")},
            {"app_control", tr("App & Mouse control (/gui · Hyprland)")},
            {"working_memory", tr("Working memory & Active Plan")},
            {"subagent_worker", tr("Local Subagent (micro-swarm · /worker)")},
            {"autonomous_loop", tr("Autonomous loop (mini-AGI · safe)")},
            {"email_read_jaro", tr("Email · Jaro inbox (read-only)")},
            {"email_read_wren", tr("Email · Wren inbox (read)")},
            {"email_send_wren", tr("Email · Wren send (SMTP · /mail send)")},
            {"github_access", tr("GitHub CLI (/gh · read-only)")},
            {"gdrive_access", tr("Google Drive (/drive · ~/GoogleDrive)")},
            {"memory_write", tr("Memory write")},
            {"memory_recall", tr("Memory recall")},
            {"voice", tr("Voice (TTS / STT)")},
            {"duplex_listening", tr("Duplex listening")},
            {"handsfree", tr("Hands-free mode")},
            {"screen", tr("Screen vision (OCR)")},
            {"camera", tr("Camera vision")},
            {"look_and_talk", tr("Look and talk")},
            {"network", tr("Network access")},
        };
        for (const auto &pair : orderedSwitches) {
            const bool val = sw.contains(pair.first) ? sw.value(pair.first).toBool() : false;
            m_switchesList.push_back(QVariantMap{
                {"key", pair.first},
                {"label", pair.second},
                {"value", val},
            });
        }

        const bool hasAlerts = !alerts.isEmpty();
        m_hasAlerts = hasAlerts || !ollamaOk;
        const double health = !ollamaOk ? 25.0 : (hasAlerts ? 72.0 : 100.0);
        m_health.push_back(health);
        m_latHistory.push_back(latency);
        while (m_health.size() > 90) m_health.removeFirst();
        while (m_latHistory.size() > 90) m_latHistory.removeFirst();

        const QString state = !ollamaOk ? "critical" : (hasAlerts ? "degraded" : "healthy");
        QVariantList stripMetrics = {
            QVariantMap{{"k", "CPU"}, {"v", QString::number(cpuPct, 'f', 0)}, {"u", "%"}},
            QVariantMap{{"k", "RAM"}, {"v", QString::number(ramPct, 'f', 0)}, {"u", "%"}},
            QVariantMap{{"k", "DISK"}, {"v", QString::number(diskPct, 'f', 0)}, {"u", "%"}},
            QVariantMap{{"k", "HEARTBEAT"}, {"v", QString::number(latency, 'f', 1)}, {"u", "ms"}},
            batPct >= 0
                ? QVariantMap{{"k", "BATTERY"}, {"v", QString::number(batPct)}, {"u", "%"}}
                : QVariantMap{{"k", "MEMORY"}, {"v", QString::number(memCount)}, {"u", "facts"}},
        };
        setStrip(QVariantMap{
            {"ready", true},
            {"glyph", "W"},
            {"title", "WREN HEARTBEAT"},
            {"subtitle", m_activeModel.isEmpty() ? tr("No model selected") : m_activeModel},
            {"score", health},
            {"scoreSuffix", "/100"},
            {"state", state},
            {"stateLabel", !ollamaOk ? tr("OFFLINE") : (hasAlerts ? tr("WATCH") : tr("ONLINE"))},
            {"statusDetail", !ollamaOk ? tr("Ollama not reachable on 127.0.0.1:11434")
                             : hasAlerts ? alerts.join(" · ")
                             : tr("Local Ollama responding · Wren monitoring live heartbeat")},
            {"metrics", stripMetrics},
            {"note", hasAlerts
                         ? tr("ALERT: %1").arg(alerts.join(" · "))
                         : tr("Model: %1 · %2 local models · %3").arg(m_activeModel).arg(m_models.size()).arg(m_hardwareSummary)},
            {"noteTone", !ollamaOk ? "danger" : (hasAlerts ? "warning" : "idle")},
            {"series", varianted(m_health)},
            {"seriesMax", 100},
            {"seriesColor", "#6be38b"},
            {"seriesLabel", tr("HEARTBEAT")},
            {"overlay", varianted(m_latHistory)},
            {"overlayCeiling", 50},
            {"overlayUnit", "ms"},
            {"overlayColor", "#4fc3ff"},
            {"overlayLabel", tr("LATENCY")},
            {"window", tr("3 min")},
            {"footer", QVariantList{
                 QVariantMap{{"k", tr("BACKEND ollama")}, {"tip", tr("Localhost Ollama")}},
                 QVariantMap{{"k", tr("BEAT #%1").arg(m_step)}, {"tip", tr("Heartbeat counter")}},
             }},
        });
        emit stateChanged();
    }

    static QVariantList varianted(const QVector<double> &v) {
        QVariantList out;
        out.reserve(v.size());
        for (double x : v) out.push_back(x);
        return out;
    }

    QString m_root;
    QProcess m_proc;
    QByteArray m_buf;
    QString m_activeModel;
    QString m_hardwareSummary;
    QStringList m_models;
    QVariantList m_recModels;
    QVariantList m_recVoices;
    QVariantList m_switchesList;
    QVariantList m_memoriesList;
    QVariantList m_tasksList;
    QVariantList m_apiProviders;
    QVariantList m_vaultNotes;
    QString m_vaultPath;
    bool m_micListening = false;
    QString m_lastReply;
    QVariantList m_lastChoices;
    double m_lastChatMs = 0.0;
    bool m_busy = false;
    bool m_hasAlerts = false;
    int m_step = 0;
    QVector<double> m_health;
    QVector<double> m_latHistory;
};
