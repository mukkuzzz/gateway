#include "route_page.h"

#include "formatting.h"
#include "hmi_client.h"
#include "theme.h"

#include <QComboBox>
#include <QDoubleSpinBox>
#include <QFrame>
#include <QHBoxLayout>
#include <QJsonArray>
#include <QLabel>
#include <QPushButton>
#include <QSignalBlocker>
#include <QTimer>
#include <QVBoxLayout>
#include <algorithm>
#include <cmath>

namespace {

QFrame *makeValueBox(const QString &title,
                     QLabel *&head,
                     QLabel *&value,
                     QLabel *&foot,
                     QWidget *parent)
{
    auto *box = new QFrame(parent);
    box->setObjectName(QStringLiteral("valueBox"));
    box->setFixedHeight(56);

    head = new QLabel(title, box);
    head->setObjectName(QStringLiteral("valueHead"));

    value = new QLabel(QStringLiteral("—"), box);
    value->setObjectName(QStringLiteral("valueBig"));

    foot = new QLabel(box);
    foot->setObjectName(QStringLiteral("tiny"));

    auto *valueRow = new QHBoxLayout;
    valueRow->setContentsMargins(0, 0, 0, 0);
    valueRow->setSpacing(4);
    valueRow->addWidget(value, 1);
    valueRow->addWidget(foot, 0, Qt::AlignBottom);

    auto *layout = new QVBoxLayout(box);
    layout->setContentsMargins(6, 2, 6, 2);
    layout->setSpacing(0);
    layout->addWidget(head);
    layout->addLayout(valueRow);
    layout->addStretch(1);

    return box;
}

QString endpointTitle(const QJsonObject &endpoint, const QString &prefix)
{
    return prefix + QStringLiteral(" · ")
        + endpoint.value(QStringLiteral("protocol_label")).toString();
}

QString valueOrigin(const QJsonObject &route, const QString &side)
{
    const QString origin =
        route.value(side + QStringLiteral("_value_source")).toString();
    if (origin == QStringLiteral("readback"))
        return QStringLiteral(" · readback");
    return QString();
}

} // namespace

RoutePage::RoutePage(HmiClient *client, QWidget *parent)
    : QWidget(parent)
    , m_client(client)
{
    setObjectName(QStringLiteral("page"));

    auto *back = new QPushButton(QStringLiteral("‹ Routes"), this);
    back->setFixedSize(62, 26);
    connect(back, &QPushButton::clicked, this, &RoutePage::backRequested);

    m_title = new QLabel(this);
    m_title->setObjectName(QStringLiteral("routeName"));

    m_subtitle = new QLabel(this);
    m_subtitle->setObjectName(QStringLiteral("routePairing"));

    m_status = new QLabel(this);
    m_status->setObjectName(QStringLiteral("statusBadge"));
    m_status->setAlignment(Qt::AlignCenter);

    auto *titleColumn = new QVBoxLayout;
    titleColumn->setContentsMargins(0, 0, 0, 0);
    titleColumn->setSpacing(0);
    titleColumn->addWidget(m_title);
    titleColumn->addWidget(m_subtitle);

    auto *header = new QHBoxLayout;
    header->setContentsMargins(0, 0, 0, 0);
    header->setSpacing(5);
    header->addWidget(back);
    header->addLayout(titleColumn, 1);
    header->addWidget(m_status, 0, Qt::AlignVCenter);

    auto *values = new QHBoxLayout;
    values->setContentsMargins(0, 0, 0, 0);
    values->setSpacing(4);
    m_sourceBox = makeValueBox(QStringLiteral("SOURCE"),
                               m_sourceHead,
                               m_sourceValue,
                               m_sourceFoot,
                               this);
    m_destinationBox = makeValueBox(QStringLiteral("DESTINATION"),
                                    m_destinationHead,
                                    m_destinationValue,
                                    m_destinationFoot,
                                    this);
    values->addWidget(m_sourceBox, 1);
    values->addWidget(m_destinationBox, 1);

    m_verifyBadge = new QLabel(this);
    m_verifyBadge->setObjectName(QStringLiteral("statusBadge"));
    m_verifyBadge->setAlignment(Qt::AlignCenter);

    m_verifyText = new QLabel(this);
    m_verifyText->setObjectName(QStringLiteral("tiny"));
    m_verifyText->setWordWrap(true);

    auto *verifyRow = new QHBoxLayout;
    verifyRow->setContentsMargins(0, 0, 0, 0);
    verifyRow->setSpacing(5);
    verifyRow->addWidget(m_verifyBadge, 0, Qt::AlignTop);
    verifyRow->addWidget(m_verifyText, 1);

    m_conversion = new QLabel(this);
    m_conversion->setObjectName(QStringLiteral("tiny"));

    m_active = new QLabel(this);
    m_active->setObjectName(QStringLiteral("tiny"));

    m_controlCombo = new QComboBox(this);
    m_controlCombo->setSizeAdjustPolicy(QComboBox::AdjustToMinimumContentsLengthWithIcon);
    m_controlCombo->setMinimumContentsLength(10);

    m_spin = new QDoubleSpinBox(this);
    m_spin->setRange(0, 65535);
    m_spin->setDecimals(2);
    m_spin->setKeyboardTracking(false);
    m_spin->setFixedWidth(92);

    m_apply = new QPushButton(QStringLiteral("Send"), this);
    m_apply->setObjectName(QStringLiteral("primaryButton"));
    m_apply->setFixedSize(52, 28);
    connect(m_apply, &QPushButton::clicked, this, &RoutePage::applyControl);

    auto *controls = new QHBoxLayout;
    controls->setContentsMargins(0, 0, 0, 0);
    controls->setSpacing(4);
    controls->addWidget(m_controlCombo, 1);
    controls->addWidget(m_spin, 0);
    controls->addWidget(m_apply, 0);

    m_message = new QLabel(this);
    m_message->setObjectName(QStringLiteral("hint"));
    m_message->setFixedHeight(12);

    m_messageTimer = new QTimer(this);
    m_messageTimer->setSingleShot(true);
    m_messageTimer->setInterval(6000);
    connect(m_messageTimer, &QTimer::timeout, this, [this]() {
        m_message->clear();
        m_message->setStyleSheet(QString());
    });

    connect(m_controlCombo,
            &QComboBox::currentIndexChanged,
            this,
            &RoutePage::updateControlChoice);

    connect(m_client, &HmiClient::commandSucceeded, this,
            [this](const QString &message) {
                if (isVisible())
                    setMessage(message, false);
            });
    connect(m_client, &HmiClient::commandFailed, this,
            [this](const QString &message) {
                if (isVisible())
                    setMessage(message, true);
            });

    auto *layout = new QVBoxLayout(this);
    layout->setContentsMargins(4, 3, 4, 2);
    layout->setSpacing(3);
    layout->addLayout(header);
    layout->addLayout(values);
    layout->addLayout(verifyRow);
    layout->addWidget(m_conversion);
    layout->addWidget(m_active);
    layout->addLayout(controls);
    layout->addWidget(m_message);
}

void RoutePage::showRoute(const QString &routeId)
{
    m_routeId = routeId;
    m_controlsSignature.clear();
    m_route = {};
    m_message->clear();
    m_message->setStyleSheet(QString());
    m_title->setText(QStringLiteral("Route"));
    m_subtitle->clear();
}

void RoutePage::updateSnapshot(const QJsonObject &snapshot)
{
    if (m_routeId.isEmpty())
        return;

    QJsonObject route;
    const QJsonArray routes = snapshot.value(QStringLiteral("routes")).toArray();
    for (const QJsonValue &item : routes) {
        const QJsonObject candidate = item.toObject();
        if (candidate.value(QStringLiteral("id")).toString() == m_routeId) {
            route = candidate;
            break;
        }
    }

    if (route.isEmpty()) {
        m_title->setText(QStringLiteral("Route unavailable"));
        m_subtitle->clear();
        m_status->setText(QStringLiteral("OFFLINE"));
        Theme::setState(m_status, "state", QStringLiteral("failed"));
        m_sourceValue->setText(QStringLiteral("—"));
        m_destinationValue->setText(QStringLiteral("—"));
        m_verifyText->setText(QStringLiteral(
            "This route is not present in the current gateway snapshot."));
        m_controlCombo->setEnabled(false);
        m_spin->setEnabled(false);
        m_apply->setEnabled(false);
        return;
    }

    m_route = route;

    const QString name = route.value(QStringLiteral("name")).toString();
    const QJsonObject source = route.value(QStringLiteral("source")).toObject();
    const QJsonObject destination =
        route.value(QStringLiteral("destination")).toObject();
    const QString direction = route.value(QStringLiteral("direction")).toString();

    m_title->setText(name);

    QString subtitle = route.value(QStringLiteral("pairing")).toString();
    if (direction == QStringLiteral("bidirectional")) {
        const QString active =
            route.value(QStringLiteral("active_pairing")).toString();
        if (!active.isEmpty())
            subtitle = QStringLiteral("%1  ·  active: %2")
                           .arg(subtitle, active);
    }
    m_subtitle->setText(subtitle);

    const QString status = route.value(QStringLiteral("status")).toString();
    m_status->setText(Format::statusText(route));
    Theme::setState(m_status, "state", status);

    m_sourceHead->setText(endpointTitle(source, QStringLiteral("SOURCE")));
    m_sourceValue->setText(
        Format::value(route.value(QStringLiteral("source_value"))));
    m_sourceFoot->setText(
        QStringLiteral("%1 · %2%3")
            .arg(Format::endpointShort(source),
                 Format::clock(
                     route.value(QStringLiteral("source_timestamp")).toString()),
                 valueOrigin(route, QStringLiteral("source"))));
    m_sourceFoot->setToolTip(
        source.value(QStringLiteral("summary")).toString());

    m_destinationHead->setText(
        endpointTitle(destination, QStringLiteral("DESTINATION")));
    m_destinationValue->setText(
        Format::value(route.value(QStringLiteral("destination_value"))));
    m_destinationFoot->setText(
        QStringLiteral("%1 · %2%3")
            .arg(Format::endpointShort(destination),
                 Format::clock(route
                                   .value(QStringLiteral("destination_timestamp"))
                                   .toString()),
                 valueOrigin(route, QStringLiteral("destination"))));
    m_destinationFoot->setToolTip(
        destination.value(QStringLiteral("summary")).toString());

    const QJsonObject readback =
        route.value(QStringLiteral("readback")).toObject();
    const QString readSide =
        readback.value(QStringLiteral("active_side")).toString();
    const bool verified = status == QStringLiteral("verified");
    const bool sourceActive = verified && readSide == QStringLiteral("source");
    const bool destinationActive =
        verified && readSide == QStringLiteral("destination");
    Theme::setState(m_sourceBox, "active",
                    sourceActive ? QStringLiteral("true")
                                 : QStringLiteral("false"));
    Theme::setState(m_destinationBox, "active",
                    destinationActive ? QStringLiteral("true")
                                      : QStringLiteral("false"));

    m_verifyBadge->setText(Format::statusText(route));
    Theme::setState(m_verifyBadge, "state", status);
    m_verifyText->setText(Format::verificationText(route));

    const QJsonObject conversion =
        route.value(QStringLiteral("conversion")).toObject();
    m_conversion->setText(
        QStringLiteral("Scale: %1")
            .arg(conversion.value(QStringLiteral("summary")).toString()));
    m_conversion->setToolTip(conversion.value(QStringLiteral("summary")).toString());

    const QString activeDirection =
        route.value(QStringLiteral("active_direction_label")).toString();
    m_active->setText(QStringLiteral("Active: %1").arg(activeDirection));
    m_active->setToolTip(activeDirection);

    rebuildControls(route);
    updateControlChoice();
}

void RoutePage::rebuildControls(const QJsonObject &route)
{
    const QJsonArray controls = route.value(QStringLiteral("controls")).toArray();

    QString signature;
    for (const QJsonValue &item : controls) {
        const QJsonObject control = item.toObject();
        signature += control.value(QStringLiteral("side")).toString()
            + QLatin1Char('|')
            + control.value(QStringLiteral("label")).toString()
            + QLatin1Char('|')
            + QString::number(
                control.value(QStringLiteral("min")).toDouble(-1e9))
            + QLatin1Char('|')
            + QString::number(
                control.value(QStringLiteral("max")).toDouble(1e9))
            + QLatin1Char('|')
            + QString::number(
                control.value(QStringLiteral("step")).toDouble(0.25))
            + QLatin1Char(';');
    }

    if (signature == m_controlsSignature)
        return;

    m_controlsSignature = signature;

    const QString previous =
        m_controlCombo->currentData().toString();

    const QSignalBlocker blocker(m_controlCombo);
    m_controlCombo->clear();

    for (const QJsonValue &item : controls) {
        const QJsonObject control = item.toObject();
        const QString side = control.value(QStringLiteral("side")).toString();
        const QString label = Format::controlLabel(control);
        m_controlCombo->addItem(label, side);

        const QString kind = control.value(QStringLiteral("kind")).toString();
        QString tooltip;
        if (kind == QStringLiteral("modbus_write"))
            tooltip = QStringLiteral(
                "Writes the Modbus holding register through the production "
                "ModbusAdapter, then waits for an independent readback.");
        else if (kind == QStringLiteral("simulator_analog_input"))
            tooltip = QStringLiteral(
                "Sets the controlled BACnet simulator's analog-input sensor. "
                "The gateway reads the new value over BACnet/IP.");
        else if (kind == QStringLiteral("bacnet_write"))
            tooltip = QStringLiteral(
                "Writes a BACnet analog-value through an independent BACnet "
                "client, then waits for independent readback.");
        else if (kind == QStringLiteral("can_frame"))
            tooltip = QStringLiteral(
                "Transmits a CAN frame from an independent CAN peer; the "
                "gateway receives it over the configured CAN transport.");
        m_controlCombo->setItemData(
            m_controlCombo->count() - 1, tooltip, Qt::ToolTipRole);
    }

    if (m_controlCombo->count() == 0) {
        m_controlCombo->addItem(QStringLiteral("No demo source control"));
        m_controlCombo->setEnabled(false);
        m_spin->setEnabled(false);
        m_apply->setEnabled(false);
        return;
    }

    m_controlCombo->setEnabled(true);
    m_spin->setEnabled(true);
    m_apply->setEnabled(true);

    if (!previous.isEmpty()) {
        const int index = m_controlCombo->findData(previous);
        if (index >= 0)
            m_controlCombo->setCurrentIndex(index);
    }
}

void RoutePage::updateControlChoice()
{
    if (m_route.isEmpty())
        return;

    const QString side = m_controlCombo->currentData().toString();
    const QJsonObject control = controlForSide(side);

    if (control.isEmpty()) {
        m_spin->setEnabled(false);
        m_apply->setEnabled(false);
        return;
    }

    m_spin->setEnabled(true);
    m_apply->setEnabled(true);

    double minimum = control.value(QStringLiteral("min")).toDouble(-1e9);
    double maximum = control.value(QStringLiteral("max")).toDouble(1e9);
    double step = control.value(QStringLiteral("step")).toDouble(0.25);

    if (!std::isfinite(minimum))
        minimum = -1e9;
    if (!std::isfinite(maximum))
        maximum = 1e9;
    if (!(step > 0.0))
        step = 0.25;

    int decimals = 0;
    if (step < 0.01)
        decimals = 3;
    else if (step < 0.1)
        decimals = 2;
    else if (step < 1.0)
        decimals = 1;

    if (minimum > maximum)
        std::swap(minimum, maximum);

    m_spin->setDecimals(decimals);
    m_spin->setRange(minimum, maximum);
    m_spin->setSingleStep(step);

    if (!m_spin->hasFocus()) {
        const QString valueKey = side == QStringLiteral("destination")
            ? QStringLiteral("destination_value")
            : QStringLiteral("source_value");
        const QJsonValue current = m_route.value(valueKey);
        if (current.isDouble())
            m_spin->setValue(current.toDouble());
    }

    QString tooltip = m_controlCombo->currentData(Qt::ToolTipRole).toString();
    m_spin->setToolTip(tooltip);
    m_apply->setToolTip(tooltip);
}

QJsonObject RoutePage::controlForSide(const QString &side) const
{
    const QJsonArray controls = m_route.value(QStringLiteral("controls")).toArray();
    for (const QJsonValue &item : controls) {
        const QJsonObject control = item.toObject();
        if (control.value(QStringLiteral("side")).toString() == side)
            return control;
    }
    return {};
}

void RoutePage::applyControl()
{
    const QString side = m_controlCombo->currentData().toString();
    if (m_routeId.isEmpty() || side.isEmpty() || !m_spin->isEnabled())
        return;

    m_client->requestSource(m_routeId, side, m_spin->value());
    setMessage(QStringLiteral("Command sent; waiting for gateway observation "
                              "and independent readback."),
               false);
}

void RoutePage::setMessage(const QString &message, bool error)
{
    m_message->setText(message);
    m_message->setStyleSheet(
        error ? QStringLiteral("color:#ff7b72;") : QStringLiteral("color:#7ee787;"));
    m_messageTimer->start();
}
