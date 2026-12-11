#include "events_page.h"

#include "formatting.h"

#include <QColor>
#include <QFont>
#include <QHBoxLayout>
#include <QJsonArray>
#include <QLabel>
#include <QListWidget>
#include <QListWidgetItem>
#include <QScrollBar>
#include <QVBoxLayout>

EventsPage::EventsPage(QWidget *parent)
    : QWidget(parent)
{
    setObjectName(QStringLiteral("page"));

    auto *title = new QLabel(QStringLiteral("Recent events"), this);
    title->setObjectName(QStringLiteral("sectionTitle"));

    auto *hint = new QLabel(QStringLiteral("newest first"), this);
    hint->setObjectName(QStringLiteral("tiny"));

    m_count = new QLabel(QStringLiteral("0"), this);
    m_count->setObjectName(QStringLiteral("tiny"));

    auto *header = new QHBoxLayout;
    header->setContentsMargins(0, 0, 0, 0);
    header->setSpacing(6);
    header->addWidget(title);
    header->addWidget(hint);
    header->addStretch(1);
    header->addWidget(m_count);

    m_list = new QListWidget(this);
    m_list->setWordWrap(true);
    m_list->setSelectionMode(QAbstractItemView::NoSelection);
    m_list->setFocusPolicy(Qt::NoFocus);
    m_list->setVerticalScrollMode(QAbstractItemView::ScrollPerPixel);
    m_list->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    m_list->setSpacing(0);

    auto *layout = new QVBoxLayout(this);
    layout->setContentsMargins(4, 3, 4, 2);
    layout->setSpacing(2);
    layout->addLayout(header);
    layout->addWidget(m_list, 1);
}

void EventsPage::updateSnapshot(const QJsonObject &snapshot)
{
    const QJsonArray events = snapshot.value(QStringLiteral("events")).toArray();

    qint64 newest = -1;
    if (!events.isEmpty()) {
        const QJsonObject first = events.first().toObject();
        newest = static_cast<qint64>(
            first.value(QStringLiteral("seq")).toDouble(-1));
    }

    if (newest == m_newestSequence && events.size() == m_lastSize)
        return;

    m_newestSequence = newest;
    m_lastSize = events.size();
    rebuild(events);
}

void EventsPage::rebuild(const QJsonArray &events)
{
    const int scroll = m_list->verticalScrollBar()->value();

    m_list->clear();
    m_count->setText(QStringLiteral("%1 shown").arg(events.size()));

    if (events.isEmpty()) {
        auto *item = new QListWidgetItem(
            QStringLiteral("No events yet. Start the gateway to see real "
                           "forwarding and verification events."));
        item->setForeground(QColor(QStringLiteral("#8b98a7")));
        m_list->addItem(item);
        return;
    }

    for (const QJsonValue &value : events) {
        const QJsonObject event = value.toObject();

        const QString clock = event.value(QStringLiteral("clock")).toString();
        const QString category =
            event.value(QStringLiteral("category")).toString().toUpper();
        const QString message = event.value(QStringLiteral("message")).toString();

        const QString text = QStringLiteral("%1  [%2]  %3")
                                 .arg(clock, category, message);

        auto *item = new QListWidgetItem(text);
        const QString level = event.value(QStringLiteral("level")).toString();

        if (level == QStringLiteral("success"))
            item->setForeground(QColor(QStringLiteral("#7ee787")));
        else if (level == QStringLiteral("error"))
            item->setForeground(QColor(QStringLiteral("#ff7b72")));
        else if (level == QStringLiteral("warning"))
            item->setForeground(QColor(QStringLiteral("#e3b341")));
        else
            item->setForeground(QColor(QStringLiteral("#c9d1d9")));

        QString tooltip = event.value(QStringLiteral("timestamp")).toString();
        const QString detail = event.value(QStringLiteral("detail")).toString();
        if (!detail.isEmpty())
            tooltip += QStringLiteral("\n") + detail;
        item->setToolTip(tooltip);

        QFont font = m_list->font();
        font.setPointSizeF(8.0);
        item->setFont(font);

        m_list->addItem(item);
    }

    m_list->verticalScrollBar()->setValue(scroll);
}
