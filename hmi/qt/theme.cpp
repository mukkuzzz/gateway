#include "theme.h"

#include <QStyle>
#include <QVariant>
#include <QWidget>

namespace Theme {

QString styleSheet()
{
    return QStringLiteral(R"QSS(
QMainWindow, QWidget#page { background: #0f141a; }
QWidget { color: #e6edf3; }

QFrame#topBar { background: #161d26; border-bottom: 1px solid #2a3645; }
QFrame#navBar { background: #161d26; border-top: 1px solid #2a3645; }

QLabel#appTitle { font-size: 12pt; font-weight: 700; letter-spacing: 0.5px; }
QLabel#muted { color: #8b98a7; font-size: 8pt; }
QLabel#tiny { color: #8b98a7; font-size: 7.5pt; }
QLabel#routeName { font-size: 10pt; font-weight: 700; }
QLabel#routePairing { color: #9fb0c3; font-size: 8pt; }
QLabel#routeValues { font-size: 10pt; font-weight: 600; }
QLabel#valueBig { font-size: 16pt; font-weight: 700; }
QLabel#valueHead { color: #9fb0c3; font-size: 7.5pt; }
QLabel#sectionTitle { font-size: 9pt; font-weight: 700; }
QLabel#alert { color: #ff7b72; font-size: 7.5pt; }
QLabel#hint { color: #8b98a7; font-size: 7.5pt; }
QLabel#successText { color: #7ee787; font-size: 7.5pt; }

QLabel#gatewayBadge {
    padding: 2px 8px; border-radius: 4px; border: 1px solid #6e7681;
    color: #c9d1d9; font-size: 8pt; font-weight: 700;
}
QLabel#gatewayBadge[state="running"] {
    background: #10331e; border-color: #2ea043; color: #7ee787;
}
QLabel#gatewayBadge[state="starting"], QLabel#gatewayBadge[state="stopping"] {
    background: #3a2d0b; border-color: #d29922; color: #e3b341;
}
QLabel#gatewayBadge[state="error"], QLabel#gatewayBadge[state="offline"] {
    background: #3d1518; border-color: #f85149; color: #ff7b72;
}
QLabel#gatewayBadge[state="stopped"] {
    background: #1c232c; border-color: #4a5563; color: #9aa7b5;
}

QLabel#linkBadge {
    padding: 1px 6px; border-radius: 4px; font-size: 7pt; font-weight: 700;
    background: #10331e; color: #7ee787; border: 1px solid #2ea043;
}
QLabel#linkBadge[state="offline"] {
    background: #3d1518; color: #ff7b72; border-color: #f85149;
}

QPushButton {
    background: #212b36; border: 1px solid #3b4a5a; border-radius: 5px;
    padding: 4px 10px; color: #e6edf3; font-size: 9pt;
}
QPushButton:hover { background: #2b3745; }
QPushButton:pressed { background: #1b232c; }
QPushButton:disabled { color: #5c6773; border-color: #2a3645; background: #141a21; }

QPushButton#primaryButton {
    background: #1f6feb; border-color: #1f6feb; font-weight: 700;
}
QPushButton#primaryButton:hover { background: #2f81f7; }
QPushButton#dangerButton {
    background: #4d1b1f; border-color: #8b2c2c; font-weight: 700;
}
QPushButton#dangerButton:hover { background: #612125; }

QPushButton#navButton {
    border: none; background: transparent; color: #9aa7b5; font-size: 9pt;
    padding: 3px 10px;
}
QPushButton#navButton:checked { color: #58a6ff; font-weight: 700; }

QLabel#statusBadge {
    border-radius: 3px; padding: 1px 6px; font-size: 7pt; font-weight: 700;
    background: #21262d; color: #9aa7b5;
}
QLabel#statusBadge[state="verified"] { background: #10331e; color: #7ee787; }
QLabel#statusBadge[state="forwarded"] { background: #3a2d0b; color: #e3b341; }
QLabel#statusBadge[state="observed"] { background: #102a43; color: #79c0ff; }
QLabel#statusBadge[state="mismatch"],
QLabel#statusBadge[state="failed"] { background: #3d1518; color: #ff7b72; }
QLabel#statusBadge[state="idle"] { background: #1c232c; color: #8b98a7; }

QFrame#routeTile {
    background: #161d26; border: 1px solid #2a3645; border-radius: 6px;
}
QFrame#routeTile[routeStatus="verified"] { border-color: #2ea043; }
QFrame#routeTile[routeStatus="forwarded"] { border-color: #d29922; }
QFrame#routeTile[routeStatus="observed"] { border-color: #3b82f6; }
QFrame#routeTile[routeStatus="mismatch"],
QFrame#routeTile[routeStatus="failed"] { border-color: #f85149; }

QFrame#connectionChip {
    background: #161d26; border: 1px solid #2a3645; border-radius: 5px;
}
QFrame#connectionChip[connected="false"] { border-color: #8b2c2c; }
QLabel#connTitle { font-size: 8pt; font-weight: 700; }
QLabel#connDetail { color: #9fb0c3; font-size: 7pt; }
QLabel#connDot { font-size: 8pt; color: #6e7681; }
QLabel#connDot[connected="true"] { color: #2ea043; }
QLabel#connDot[connected="false"] { color: #f85149; }

QFrame#valueBox {
    background: #161d26; border: 1px solid #2a3645; border-radius: 6px;
}
QFrame#valueBox[active="true"] { border-color: #2ea043; }

QComboBox, QDoubleSpinBox {
    background: #0f141a; border: 1px solid #3b4a5a; border-radius: 5px;
    padding: 2px 6px; min-height: 26px; font-size: 8pt;
}
QComboBox QAbstractItemView {
    background: #161d26; border: 1px solid #3b4a5a; selection-background-color: #1f6feb;
}
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button { width: 18px; }

QListWidget { background: #0f141a; border: none; outline: none; }
QListWidget::item { padding: 4px 6px; border-bottom: 1px solid #1d2631; }
QListWidget::item:selected { background: transparent; }

QScrollBar:vertical { background: #0f141a; width: 8px; margin: 0; }
QScrollBar::handle:vertical { background: #3b4a5a; border-radius: 4px; min-height: 24px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
)QSS");
}

void repolish(QWidget *widget)
{
    if (widget == nullptr)
        return;
    widget->style()->unpolish(widget);
    widget->style()->polish(widget);
    widget->update();
}

void setState(QWidget *widget, const char *name, const QString &value)
{
    if (widget == nullptr)
        return;
    widget->setProperty(name, value);
    repolish(widget);
}

void clearState(QWidget *widget, const char *name)
{
    if (widget == nullptr)
        return;
    widget->setProperty(name, QVariant());
    repolish(widget);
}

} // namespace Theme
