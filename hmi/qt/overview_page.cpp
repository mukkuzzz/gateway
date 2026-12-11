#include "overview_page.h"

#include "formatting.h"
#include "route_tile.h"
#include "theme.h"

#include <QFrame>
#include <QGridLayout>
#include <QHBoxLayout>
#include <QJsonArray>
#include <QLabel>
#include <QVBoxLayout>

namespace {

const char *const kTransportKeys[] = {"modbus", "can", "bacnet"};
const char *const kProtocols[] = {"modbus_rtu", "can", "bacnet_ip"};

QJsonObject findConnection(const QJsonObject &snapshot, const QString &protocol)
{
    const QJsonArray connections =
        snapshot.value(QStringLiteral("connections")).toArray();

    for (const QJsonValue &item : connections) {
        const QJsonObject connection = item.toObject();
        if (connection.value(QStringLiteral("protocol")).toString() == protocol)
            return connection;
    }
    return {};
}

} // namespace

OverviewPage::OverviewPage(QWidget *parent)
    : QWidget(parent)
{
    setObjectName(QStringLiteral("page"));

    m_footer = new QLabel(this);
    m_footer->setObjectName(QStringLiteral("hint"));
    m_footer->setFixedHeight(13);
    m_footer->setText(QStringLiteral(
        "Tap a route to inspect values, verification and write results."));

    auto *chips = new QHBoxLayout;
    chips->setContentsMargins(0, 0, 0, 0);
    chips->setSpacing(4);

    buildChips();
    for (const auto &chip : m_chips)
        chips->addWidget(chip.frame, 1);

    m_grid = new QGridLayout;
    m_grid->setContentsMargins(0, 0, 0, 0);
    m_grid->setHorizontalSpacing(4);
    m_grid->setVerticalSpacing(2);

    auto *layout = new QVBoxLayout(this);
    layout->setContentsMargins(4, 3, 4, 2);
    layout->setSpacing(2);
    layout->addLayout(chips);
    layout->addLayout(m_grid, 1);
    layout->addWidget(m_footer);
}

void OverviewPage::buildChips()
{
    const QString titles[] = {QStringLiteral("Modbus RTU"),
                              QStringLiteral("CAN"),
                              QStringLiteral("BACnet/IP")};

    for (int i = 0; i < 3; ++i) {
        const QString key = QString::fromLatin1(kTransportKeys[i]);

        Chip chip;
        chip.frame = new QFrame(this);
        chip.frame->setObjectName(QStringLiteral("connectionChip"));
        chip.frame->setFixedHeight(30);

        chip.dot = new QLabel(QStringLiteral("●"), chip.frame);
        chip.dot->setObjectName(QStringLiteral("connDot"));
        chip.dot->setFixedWidth(10);

        chip.title = new QLabel(titles[i], chip.frame);
        chip.title->setObjectName(QStringLiteral("connTitle"));

        chip.detail = new QLabel(QStringLiteral("…"), chip.frame);
        chip.detail->setObjectName(QStringLiteral("connDetail"));

        auto *text = new QVBoxLayout;
        text->setContentsMargins(0, 0, 0, 0);
        text->setSpacing(0);
        text->addWidget(chip.title);
        text->addWidget(chip.detail);

        auto *row = new QHBoxLayout(chip.frame);
        row->setContentsMargins(6, 1, 6, 1);
        row->setSpacing(3);
        row->addWidget(chip.dot, 0, Qt::AlignVCenter);
        row->addLayout(text, 1);

        m_chips.insert(key, chip);
    }
}

void OverviewPage::updateChip(Chip &chip,
                              const QString &connectionLabel,
                              bool connected,
                              const QJsonObject &snapshot,
                              const QString &transportKey,
                              const QString &connectionName)
{
    Q_UNUSED(connectionLabel);

    chip.detail->setText(Format::transportShort(snapshot, transportKey));
    Theme::setState(chip.dot, "connected",
                    connected ? QStringLiteral("true") : QStringLiteral("false"));
    Theme::setState(chip.frame, "connected",
                    connected ? QStringLiteral("true") : QStringLiteral("false"));

    QString tooltip = Format::transportTooltip(snapshot, transportKey);
    tooltip += QStringLiteral("\nConnection %1: %2")
                   .arg(connectionName.isEmpty() ? QStringLiteral("—")
                                                 : connectionName)
                   .arg(connected ? QStringLiteral("connected")
                                  : QStringLiteral("NOT connected"));
    chip.frame->setToolTip(tooltip);
}

void OverviewPage::updateSnapshot(const QJsonObject &snapshot)
{
    const QJsonArray connections =
        snapshot.value(QStringLiteral("connections")).toArray();

    for (int i = 0; i < 3; ++i) {
        const QString key = QString::fromLatin1(kTransportKeys[i]);
        const QString protocol = QString::fromLatin1(kProtocols[i]);
        const QJsonObject connection = findConnection(snapshot, protocol);

        const bool connected =
            connection.value(QStringLiteral("connected")).toBool();
        const QString label =
            connection.value(QStringLiteral("label")).toString();
        const QString name =
            connection.value(QStringLiteral("name")).toString();

        auto it = m_chips.find(key);
        if (it != m_chips.end())
            updateChip(*it, label, connected, snapshot, key, name);
    }

    const QJsonArray routes = snapshot.value(QStringLiteral("routes")).toArray();
    int index = 0;

    for (const QJsonValue &item : routes) {
        const QJsonObject route = item.toObject();
        const QString id = route.value(QStringLiteral("id")).toString();

        RouteTile *tile = m_tiles.value(id, nullptr);
        if (tile == nullptr) {
            tile = new RouteTile(this);
            connect(tile, &RouteTile::activated,
                    this, &OverviewPage::routeActivated);
            m_tiles.insert(id, tile);
            m_order.append(id);
            m_grid->addWidget(tile, index / 2, index % 2);
        }

        tile->updateRoute(route);
        ++index;
    }
}

void OverviewPage::setAlert(const QString &message)
{
    if (message.isEmpty()) {
        m_footer->setText(QStringLiteral(
            "Tap a route to inspect values, verification and write results."));
        m_footer->setStyleSheet(QString());
        return;
    }

    m_footer->setText(message);
    m_footer->setStyleSheet(QStringLiteral("color:#ff7b72;"));
}
