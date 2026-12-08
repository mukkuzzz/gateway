#pragma once

#include <QJsonObject>
#include <QMainWindow>
#include <QUrl>

class EventsPage;
class HmiClient;
class OverviewPage;
class QLabel;
class QPushButton;
class QStackedWidget;
class RoutePage;

class MainWindow : public QMainWindow
{
    Q_OBJECT

public:
    explicit MainWindow(const QUrl &apiBase, QWidget *parent = nullptr);

public slots:
    void showOverview();
    void showEvents();
    void openRoute(const QString &routeId);

private:
    void buildInterface();
    void onSnapshot(const QJsonObject &snapshot);
    void onConnectionProblem(const QString &message);
    void updateGatewayStatus(const QJsonObject &snapshot);

    HmiClient *m_client = nullptr;
    QStackedWidget *m_stack = nullptr;
    OverviewPage *m_overview = nullptr;
    EventsPage *m_events = nullptr;
    RoutePage *m_route = nullptr;

    QLabel *m_gatewayBadge = nullptr;
    QLabel *m_linkBadge = nullptr;
    QLabel *m_modeBadge = nullptr;
    QPushButton *m_startButton = nullptr;
    QPushButton *m_stopButton = nullptr;
    QPushButton *m_overviewButton = nullptr;
    QPushButton *m_eventsButton = nullptr;

    QJsonObject m_snapshot;
    bool m_haveSnapshot = false;
};
