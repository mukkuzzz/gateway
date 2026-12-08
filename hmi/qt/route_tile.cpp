#include "route_tile.h"

#include "formatting.h"
#include "theme.h"

#include <QGridLayout>
#include <QHBoxLayout>
#include <QLabel>
#include <QMouseEvent>
#include <QVBoxLayout>

RouteTile::RouteTile(QWidget *parent)
    : QFrame(parent)
{
    setObjectName(QStringLiteral("routeTile"));
    setCursor(Qt::PointingHandCursor);
    setFixedHeight(50);
    setSizePolicy(QSizePolicy::Expanding, QSizePolicy::Fixed);

    m_name = new QLabel(this);
    m_name->setObjectName(QStringLiteral("routeName"));

    m_pairing = new QLabel(this);
    m_pairing->setObjectName(QStringLiteral("routePairing"));

    m_status = new QLabel(this);
    m_status->setObjectName(QStringLiteral("statusBadge"));
    m_status->setAlignment(Qt::AlignCenter);

    m_values = new QLabel(this);
    m_values->setObjectName(QStringLiteral("routeValues"));

    auto *top = new QHBoxLayout;
    top->setContentsMargins(0, 0, 0, 0);
    top->setSpacing(5);
    top->addWidget(m_name);
    top->addWidget(m_pairing, 1);
    top->addWidget(m_status, 0, Qt::AlignRight | Qt::AlignVCenter);

    auto *layout = new QVBoxLayout(this);
    layout->setContentsMargins(7, 3, 7, 3);
    layout->setSpacing(1);
    layout->addLayout(top);
    layout->addWidget(m_values);
}

void RouteTile::updateRoute(const QJsonObject &route)
{
    m_routeId = route.value(QStringLiteral("id")).toString();

    m_name->setText(route.value(QStringLiteral("name")).toString());

    QString pairing = route.value(QStringLiteral("active_pairing")).toString();
    if (pairing.isEmpty())
        pairing = route.value(QStringLiteral("pairing")).toString();
    m_pairing->setText(pairing);

    m_values->setText(Format::routeValues(route));

    const QString status = route.value(QStringLiteral("status")).toString();
    m_status->setText(Format::statusText(route));
    Theme::setState(m_status, "state", status);
    Theme::setState(this, "routeStatus", status);

    QString tooltip =
        route.value(QStringLiteral("active_direction_label")).toString();
    if (tooltip.isEmpty())
        tooltip = route.value(QStringLiteral("pairing")).toString();
    setToolTip(tooltip + QStringLiteral("\nTap for route details"));
}

void RouteTile::mouseReleaseEvent(QMouseEvent *event)
{
    if (event->button() == Qt::LeftButton && !m_routeId.isEmpty())
        emit activated(m_routeId);
    QFrame::mouseReleaseEvent(event);
}
