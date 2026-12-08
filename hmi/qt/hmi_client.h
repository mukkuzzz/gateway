#pragma once

#include <QJsonObject>
#include <QNetworkAccessManager>
#include <QObject>
#include <QTimer>
#include <QUrl>

class QNetworkReply;

class HmiClient : public QObject
{
    Q_OBJECT

public:
    explicit HmiClient(const QUrl &baseUrl, QObject *parent = nullptr);

    QUrl baseUrl() const { return m_baseUrl; }
    void setBaseUrl(const QUrl &baseUrl);
    void refreshNow();

    void requestStart();
    void requestStop();
    void requestSource(const QString &routeId,
                       const QString &side,
                       double value);

signals:
    void snapshotReceived(const QJsonObject &snapshot);
    void connectionProblem(const QString &message);
    void commandSucceeded(const QString &message);
    void commandFailed(const QString &message);

private:
    QUrl url(const QString &path) const;
    void poll();
    void handleSnapshot(QNetworkReply *reply);
    void handleCommand(QNetworkReply *reply, const QString &successMessage);
    void post(const QString &path,
              const QJsonObject &body,
              const QString &successMessage);

    QUrl m_baseUrl;
    QNetworkAccessManager m_network;
    QTimer m_pollTimer;
    bool m_pollInFlight = false;
};
