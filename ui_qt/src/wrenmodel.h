#pragma once

#include <QDir>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QProcess>
#include <QVariantList>
#include <QVariantMap>

#include "dashboardmodel.h"

// Native Qt6 DashboardModel backed directly by Wren via stdio JSON-lines
// (QProcess -> .venv/bin/python tools/qt_bridge.py). Zero HTTP servers.
class WrenModel : public DashboardModel {
    Q_OBJECT
    Q_PROPERTY(QString activeModel READ activeModel NOTIFY stateChanged)
    Q_PROPERTY(QStringList availableModels READ availableModels NOTIFY stateChanged)
    Q_PROPERTY(QString lastReply READ lastReply NOTIFY replyReceived)
public:
    explicit WrenModel(const QString &wrenRoot, QObject *parent = nullptr)
        : DashboardModel("wren-qt", "wren-qt", 90, parent),
          m_root(wrenRoot) {
        setMark("W");
        setTitle("W R E N");
        setSubtitle("Linux Glass UI / Ollama Heartbeat");
        setHeading("Wren Command Center");
        setTagline("Live model heartbeat, forever memory, and switches over local stdio.");
        setFooter("WREN STDIO BRIDGE  /  0.5 Hz");

        addMetric("latency", tr("Model heartbeat"), "ms", "#4fc3ff");
        addMetric("ram", tr("System RAM"), "%", "#2fe0d0");
        addMetric("memories", tr("Forever memory"), "facts", "#6be38b");
        addMetric("models", tr("Ollama models"), "local", "#b18cff");
        addMetric("switches", tr("Active switches"), "on", "#ff9f43");
        addMetric("chat_ms", tr("Last reply"), "ms", "#ff6fae");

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
    QString lastReply() const { return m_lastReply; }

    Q_INVOKABLE void sendChat(const QString &text) {
        if (text.trimmed().isEmpty()) return;
        sendJson(QJsonObject{{"cmd", "chat"}, {"text", text}});
    }

    Q_INVOKABLE void setModel(const QString &model) {
        sendJson(QJsonObject{{"cmd", "set_model"}, {"model", model}});
    }

    Q_INVOKABLE void setSwitch(const QString &key, bool value) {
        sendJson(QJsonObject{{"cmd", "set_switch"}, {"key", key}, {"value", value}});
    }

    void sample() override {
        if (m_proc.state() == QProcess::NotRunning)
            startBridge();
        sendJson(QJsonObject{{"cmd", "heartbeat"}});
    }

signals:
    void stateChanged();
    void replyReceived(const QString &reply);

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
        if (!env.contains("WREN_OLLAMA_MODEL"))
            env.insert("WREN_OLLAMA_MODEL", "gemma4:e4b-it-qat");
        m_proc.setProcessEnvironment(env);
        connect(&m_proc, &QProcess::readyReadStandardOutput, this, &WrenModel::onStdout, Qt::UniqueConnection);
        m_proc.start(py, {script});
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
        if (cmd == "chat") {
            m_lastReply = o.value("reply").toString();
            m_lastChatMs = o.value("latency_ms").toDouble();
            publish("chat_ms", QString::number(m_lastChatMs, 'f', 0), "ms",
                    m_activeModel, m_lastChatMs);
            emit replyReceived(m_lastReply);
            return;
        }
        if (cmd != "heartbeat") return;

        ++m_step;
        const bool ollamaOk = o.value("ollama_ok").toBool();
        const double latency = o.value("ollama_latency_ms").toDouble();
        const double ramPct = o.value("ram_used_pct").toDouble();
        const double ramTotal = o.value("ram_total_gb").toDouble();
        const int memCount = o.value("memory_count").toInt();
        m_activeModel = o.value("active_model").toString();

        m_models.clear();
        for (const QJsonValue &v : o.value("models").toArray())
            m_models.append(v.toString());

        int swOn = 0;
        const QJsonObject sw = o.value("switches").toObject();
        for (auto it = sw.begin(); it != sw.end(); ++it)
            if (it.value().isBool() && it.value().toBool()) ++swOn;

        const double health = ollamaOk ? 100.0 : 25.0;
        m_health.push_back(health);
        m_latHistory.push_back(latency);
        while (m_health.size() > 90) m_health.removeFirst();
        while (m_latHistory.size() > 90) m_latHistory.removeFirst();

        publish("latency", QString::number(latency, 'f', 1), "ms",
                ollamaOk ? m_activeModel : tr("Ollama offline"), latency);
        publish("ram", QString::number(ramPct, 'f', 1), "%",
                tr("%1 GB total").arg(ramTotal, 0, 'f', 1), ramPct);
        publish("memories", QString::number(memCount), "facts",
                tr("self/memories.json"), memCount);
        publish("models", QString::number(m_models.size()), "local",
                m_activeModel.isEmpty() ? tr("no model") : m_activeModel, m_models.size());
        publish("switches", QString::number(swOn), "on",
                tr("self/switches.json"), swOn);
        publish("chat_ms", QString::number(m_lastChatMs, 'f', 0), "ms",
                tr("last reply"), m_lastChatMs);

        const QString state = ollamaOk ? "healthy" : "critical";
        setStrip(QVariantMap{
            {"ready", true},
            {"glyph", "W"},
            {"title", "WREN HEARTBEAT"},
            {"subtitle", m_activeModel.isEmpty() ? tr("No model selected") : m_activeModel},
            {"score", health},
            {"scoreSuffix", "/100"},
            {"state", state},
            {"stateLabel", ollamaOk ? tr("ONLINE") : tr("OFFLINE")},
            {"statusDetail", ollamaOk ? tr("Local Ollama responding · stdio bridge active")
                                      : tr("Ollama not reachable on 127.0.0.1:11434")},
            {"metrics", QVariantList{
                 QVariantMap{{"k", "HEARTBEAT"}, {"v", QString::number(latency, 'f', 1)}, {"u", "ms"}},
                 QVariantMap{{"k", "RAM"}, {"v", QString::number(ramPct, 'f', 0)}, {"u", "%"}},
                 QVariantMap{{"k", "MEMORY"}, {"v", QString::number(memCount)}, {"u", "facts"}},
                 QVariantMap{{"k", "MODELS"}, {"v", QString::number(m_models.size())}, {"u", ""}},
             }},
            {"note", tr("Model: %1 · %2 local models available").arg(m_activeModel).arg(m_models.size())},
            {"noteTone", ollamaOk ? "idle" : "danger"},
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
    QStringList m_models;
    QString m_lastReply;
    double m_lastChatMs = 0.0;
    int m_step = 0;
    QVector<double> m_health;
    QVector<double> m_latHistory;
};
