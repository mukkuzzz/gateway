#include "main_window.h"

#include "events_page.h"
#include "hmi_client.h"
#include "overview_page.h"
#include "route_page.h"
#include "theme.h"

#include <QFrame>
#include <QHBoxLayout>
#include <QJsonArray>
#include <QLabel>
#include <QPushButton>
#include <QStackedWidget>
#include <QVBoxLayout>
#include <QWidget>

MainWindow::MainWindow(const QUrl &apiBase, QWidget *parent)
    : QMainWindow(parent)
{
    setWindowTitle(QStringLiteral("Gateway HMI"));
    resize(480, 272);
    setMinimumSize(480, 272);

    m_client = new HmiClient(apiBase, this);

    buildInterface();

    connect(m_client, &HmiClient::snapshotReceived,
            this, &MainWindow::onSnapshot);
    connect(m_client, &HmiClient::connectionProblem,
            this, &MainWindow::onConnectionProblem);

    connect(m_startButton, &QPushButton::clicked,
            m_client, &HmiClient::requestStart);
    connect(m_stopButton, &QPushButton::clicked,
            m_client, &HmiClient::requestStop);
    connect(m_overviewButton, &QPushButton::clicked,
            this, &MainWindow::showOverview);
    connect(m_eventsButton, &QPushButton::clicked,
            this, &MainWindow::showEvents);
    connect(m_overview, &OverviewPage::routeActivated,
            this, &MainWindow::openRoute);
    connect(m_route, &RoutePage::backRequested,
            this, &MainWindow::showOverview);

    m_client->refreshNow();
}

void MainWindow::buildInterface()
{
    auto *central = new QWidget(this);
    central->setObjectName(QStringLiteral("page"));

    auto *topBar = new QFrame(central);
    topBar->setObjectName(QStringLiteral("topBar"));
    topBar->setFixedHeight(34);

    auto *title = new QLabel(QStringLiteral("Gateway HMI"), topBar);
    title->setObjectName(QStringLiteral("appTitle"));

    m_gatewayBadge = new QLabel(QStringLiteral("OFFLINE"), topBar);
    m_gatewayBadge->setObjectName(QStringLiteral("gatewayBadge"));
    m_gatewayBadge->setAlignment(Qt::AlignCenter);
    m_gatewayBadge->setProperty("state", QStringLiteral("offline"));

    m_linkBadge = new QLabel(QStringLiteral("NO LINK"), topBar);
    m_linkBadge->setObjectName(QStringLiteral("linkBadge"));
    m_linkBadge->setAlignment(Qt::AlignCenter);
    m_linkBadge->setProperty("state", QStringLiteral("offline"));

    m_startButton = new QPushButton(QStringLiteral("Start"), topBar);
    m_startButton->setObjectName(QStringLiteral("primaryButton"));
    m_startButton->setFixedHeight(28);
    m_startButton->setMinimumWidth(82);

    m_stopButton = new QPushButton(QStringLiteral("Stop"), topBar);
    m_stopButton->setObjectName(QStringLiteral("dangerButton"));
    m_stopButton->setFixedHeight(28);
    m_stopButton->setMinimumWidth(54);
    m_stopButton->setEnabled(false);

    auto *topLayout = new QHBoxLayout(topBar);
    topLayout->setContentsMargins(6, 2, 6, 2);
    topLayout->setSpacing(5);
    topLayout->addWidget(title);
    topLayout->addWidget(m_gatewayBadge);
    topLayout->addWidget(m_linkBadge);
    topLayout->addStretch(1);
    topLayout->addWidget(m_startButton);
    topLayout->addWidget(m_stopButton);

    m_overview = new OverviewPage(central);
    m_events = new EventsPage(central);
    m_route = new RoutePage(m_client, central);

    m_stack = new QStackedWidget(central);
    m_stack->setObjectName(QStringLiteral("page"));
    m_stack->addWidget(m_overview);
    m_stack->addWidget(m_events);
    m_stack->addWidget(m_route);

    auto *navBar = new QFrame(central);
    navBar->setObjectName(QStringLiteral("navBar"));
    navBar->setFixedHeight(30);

    m_overviewButton = new QPushButton(QStringLiteral("Routes"), navBar);
    m_overviewButton->setObjectName(QStringLiteral("navButton"));
    m_overviewButton->setCheckable(true);
    m_overviewButton->setChecked(true);

    m_eventsButton = new QPushButton(QStringLiteral("Events"), navBar);
    m_eventsButton->setObjectName(QStringLiteral("navButton"));
    m_eventsButton->setCheckable(true);

    m_modeBadge = new QLabel(navBar);
    m_modeBadge->setObjectName(QStringLiteral("tiny"));

    auto *navLayout = new QHBoxLayout(navBar);
    navLayout->setContentsMargins(4, 0, 6, 0);
    navLayout->setSpacing(0);
    navLayout->addWidget(m_overviewButton);
    navLayout->addWidget(m_eventsButton);
    navLayout->addStretch(1);
    navLayout->addWidget(m_modeBadge);

    auto *layout = new QVBoxLayout(central);
    layout->setContentsMargins(0, 0, 0, 0);
    layout->setSpacing(0);
    layout->addWidget(topBar);
    layout->addWidget(m_stack, 1);
    layout->addWidget(navBar);

    setCentralWidget(central);
}

void MainWindow::onSnapshot(const QJsonObject &snapshot)
{
    m_snapshot = snapshot;
    m_haveSnapshot = true;

    m_linkBadge->setText(QStringLiteral("LINK"));
    Theme::setState(m_linkBadge, "state", QStringLiteral("online"));
    m_linkBadge->setToolTip(
        QStringLiteral("Connected to %1").arg(m_client->baseUrl().toString()));

    updateGatewayStatus(snapshot);

    m_overview->updateSnapshot(snapshot);
    m_events->updateSnapshot(snapshot);

    if (m_stack->currentWidget() == m_route)
        m_route->updateSnapshot(snapshot);

    const QJsonObject gateway =
        snapshot.value(QStringLiteral("gateway")).toObject();
    const QString state = gateway.value(QStringLiteral("state")).toString();
    const QString error = gateway.value(QStringLiteral("error")).toString();
    const QString warning =
        gateway.value(QStringLiteral("warning")).toString();

    if (state == QStringLiteral("error") && !error.isEmpty())
        m_overview->setAlert(QStringLiteral("Gateway error: %1").arg(error));
    else if (state == QStringLiteral("running") && !warning.isEmpty())
        m_overview->setAlert(QStringLiteral("Gateway warning: %1").arg(warning));
    else
        m_overview->setAlert(QString());
}

void MainWindow::updateGatewayStatus(const QJsonObject &snapshot)
{
    const QJsonObject gateway =
        snapshot.value(QStringLiteral("gateway")).toObject();
    const QJsonObject service =
        snapshot.value(QStringLiteral("service")).toObject();
    const QJsonObject controls =
        snapshot.value(QStringLiteral("controls")).toObject();

    const QString state = gateway.value(QStringLiteral("state")).toString();
    const QString error = gateway.value(QStringLiteral("error")).toString();

    QString badge = state.toUpper();
    if (badge.isEmpty())
        badge = QStringLiteral("UNKNOWN");
    if (state == QStringLiteral("running")) {
        const int workers = gateway.value(QStringLiteral("workers")).toInt();
        badge = QStringLiteral("RUNNING %1").arg(workers);
    }

    m_gatewayBadge->setText(badge);
    Theme::setState(m_gatewayBadge, "state", state);
    m_gatewayBadge->setToolTip(
        error.isEmpty() ? QStringLiteral("Gateway state: %1").arg(state)
                        : QStringLiteral("Gateway state: %1\n%2").arg(state, error));

    const QString mode = service.value(QStringLiteral("mode")).toString();
    const QJsonObject config =
        snapshot.value(QStringLiteral("config")).toObject();
    const QString configName =
        config.value(QStringLiteral("name")).toString();
    const QString configPath =
        config.value(QStringLiteral("path")).toString();

    if (!configName.isEmpty()) {
        m_modeBadge->setText(QStringLiteral("cfg: %1").arg(configName));
        m_modeBadge->setToolTip(configPath);
    } else {
        m_modeBadge->setText(mode.toUpper());
        m_modeBadge->setToolTip(QStringLiteral("Active configuration"));
    }

    m_startButton->setText(QStringLiteral("Start"));
    m_startButton->setEnabled(
        controls.value(QStringLiteral("start")).toBool());
    m_stopButton->setEnabled(
        controls.value(QStringLiteral("stop")).toBool());
}

void MainWindow::onConnectionProblem(const QString &message)
{
    m_linkBadge->setText(QStringLiteral("NO LINK"));
    Theme::setState(m_linkBadge, "state", QStringLiteral("offline"));
    m_linkBadge->setToolTip(message);

    m_gatewayBadge->setText(QStringLiteral("NO SERVICE"));
    Theme::setState(m_gatewayBadge, "state", QStringLiteral("offline"));
    m_gatewayBadge->setToolTip(message);

    m_startButton->setEnabled(false);
    m_stopButton->setEnabled(false);

    m_overview->setAlert(
        QStringLiteral("Service offline: %1").arg(message));
}

void MainWindow::showOverview()
{
    m_stack->setCurrentWidget(m_overview);
    m_overviewButton->setChecked(true);
    m_eventsButton->setChecked(false);
}

void MainWindow::showEvents()
{
    m_stack->setCurrentWidget(m_events);
    m_overviewButton->setChecked(false);
    m_eventsButton->setChecked(true);
}

void MainWindow::openRoute(const QString &routeId)
{
    m_route->showRoute(routeId);
    if (m_haveSnapshot)
        m_route->updateSnapshot(m_snapshot);

    m_stack->setCurrentWidget(m_route);
    m_overviewButton->setChecked(true);
    m_eventsButton->setChecked(false);
}
