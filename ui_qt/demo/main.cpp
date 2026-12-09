#include <QAction>
#include <QApplication>
#include <QIcon>
#include <QMenu>
#include <QQmlApplicationEngine>
#include <QQmlContext>
#include <QQuickStyle>
#include <QQuickWindow>
#include <QSettings>
#include <QSystemTrayIcon>
#include <QTimer>

#include "dashboardmodel.h"
#include "wrenmodel.h"
#include "translator.h"

// The demo host: create your model, hand it to QML as `feed`, hand the
// translator over as `i18n`, and load Main.qml. That is the whole contract.
int main(int argc, char **argv) {
    QString shot, language;
    for (int i = 1; i < argc; i++) {
        const QString arg = argv[i];
        if (arg == "--screenshot")
            shot = i + 1 < argc ? QString(argv[i + 1]) : QStringLiteral("/tmp/astra-ui.png");
        else if (arg == "--language" && i + 1 < argc)
            language = argv[i + 1];
    }
    if (!shot.isEmpty()) {
        qputenv("QT_QPA_PLATFORM", "offscreen");
        // Sample ten times faster so the screenshot has a full 90-point history.
        qputenv("ASTRA_UI_DEMO_INTERVAL", "100");
    }

    QApplication app(argc, argv);
    app.setApplicationName("astra-ui-template-demo");
    app.setOrganizationName("astra-ui-template-demo");
    app.setDesktopFileName("astra-ui-template-demo");
    QQuickStyle::setStyle("Material");

    // The picker in settings writes here; "auto" follows Omarchy's own language.
    Translator translator;
    {
        QSettings st("astra-ui-template-demo", "astra-ui-template-demo");
        translator.setChoice(st.value("language", "auto").toString());
    }
    QObject::connect(&translator, &Translator::changed, &translator, [&] {
        QSettings st("astra-ui-template-demo", "astra-ui-template-demo");
        st.setValue("language", translator.choice());
    });
    if (!language.isEmpty())   // pin the language for screenshots and tests
        translator.setChoice(language);
    app.installTranslator(&translator);

    const QString wrenRoot = qEnvironmentVariable("WREN_ROOT", QDir::currentPath());
    WrenModel feed(wrenRoot);
    QQmlApplicationEngine engine;
    QObject::connect(&translator, &Translator::changed, &engine, &QQmlEngine::retranslate);
    engine.rootContext()->setContextProperty("feed", &feed);
    engine.rootContext()->setContextProperty("i18n", &translator);
    engine.load(QUrl("qrc:/qml/Main.qml"));
    if (engine.rootObjects().isEmpty())
        return 1;

    auto *mainWin = qobject_cast<QQuickWindow *>(engine.rootObjects().first());
    QSystemTrayIcon *tray = nullptr;
    QMenu *trayMenu = nullptr;
    if (shot.isEmpty() && mainWin && QSystemTrayIcon::isSystemTrayAvailable()) {
        app.setQuitOnLastWindowClosed(false);
        const QString iconPath = QDir(wrenRoot).filePath("ui_qt/assets/wren_launcher.png");
        const QIcon trayIcon(QFileInfo::exists(iconPath)
                                 ? iconPath
                                 : QDir(wrenRoot).filePath("ui_qt/assets/wren_icon.png"));
        if (!trayIcon.isNull())
            app.setWindowIcon(trayIcon);
        tray = new QSystemTrayIcon(trayIcon, &app);
        tray->setToolTip("Wren · Local AI Companion");
        trayMenu = new QMenu();
        auto *toggleAct = trayMenu->addAction("Show / Hide Wren");
        trayMenu->addSeparator();
        auto *quitAct = trayMenu->addAction("Quit Wren");
        auto toggleWin = [mainWin]() {
            if (mainWin->isVisible()) {
                mainWin->hide();
            } else {
                mainWin->show();
                mainWin->raise();
                mainWin->requestActivate();
            }
        };
        QObject::connect(toggleAct, &QAction::triggered, &app, toggleWin);
        QObject::connect(quitAct, &QAction::triggered, &app, &QCoreApplication::quit);
        QObject::connect(tray, &QSystemTrayIcon::activated, &app,
                         [toggleWin](QSystemTrayIcon::ActivationReason reason) {
                             if (reason == QSystemTrayIcon::Trigger
                                 || reason == QSystemTrayIcon::DoubleClick) {
                                 toggleWin();
                             }
                         });
        tray->setContextMenu(trayMenu);
        tray->show();
    }

    if (!shot.isEmpty()) {
        // Give the graphs a few seconds of history so the screenshot is not blank.
        QTimer::singleShot(10000, &app, [&] {
            auto window = qobject_cast<QQuickWindow *>(engine.rootObjects().first());
            const bool ok = window->grabWindow().save(shot);
            app.exit(ok ? 0 : 2);
        });
    }
    return app.exec();
}
