# ASTRA UI template - demo application.
QT += core gui widgets qml quick quickcontrols2
CONFIG += c++17 release
TARGET = wren-qt

INCLUDEPATH += src demo

SOURCES += \
    demo/main.cpp \
    src/dashboardmodel.cpp \
    src/translator.cpp

HEADERS += \
    src/dashboardmodel.h \
    src/translator.h \
    src/wrenmodel.h

RESOURCES += src/resources.qrc
