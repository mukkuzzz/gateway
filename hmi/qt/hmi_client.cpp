#include "hmi_client.h"

#include <QJsonDocument>
#include <QJsonParseError>
#include <QNetworkReply>
#include <QNetworkRequest>

namespace {

QString replyError(QNetworkReply *reply, const QByteArray &body)
{
    QJsonParseError parseError{};
    const QJsonDocument document = QJsonDocument::fromJson(body, &parseError);

    if (parseError.error == QJsonParseError::NoError && document.isObject()) {
        const QString message =
            document.object().value(QStringLiteral("error")).toString();
        if (!message.isEmpty())
            return message;
    }

    if (!body.isEmpty() && body.size() < 300)
        return QString::fromUtf8(body).trimmed();

    return reply->errorString();
}

} // namespace

HmiClient::HmiClient(const QUrl &baseUrl, QObject *parent)
    : QObject(parent)
    , m_baseUrl(baseUrl)
{
    m_pollTimer.setInterval(500);
    m_pollTimer.setTimerType(Qt::CoarseTimer);
    connect(&m_pollTimer, &QTimer::timeout, this, &HmiClient::poll);
    m_pollTimer.start();
    poll();
}

void HmiClient::setBaseUrl(const QUrl &baseUrl)
{
    m_baseUrl = baseUrl;
    poll();
}

QUrl HmiClient::url(const QString &path) const
{
    QUrl target = m_baseUrl;
    target.setPath(path);
    return target;
}

void HmiClient::refreshNow()
{
    poll();
}

void HmiClient::poll()
{
    if (m_pollInFlight)
        return;

    m_pollInFlight = true;

    QNetworkRequest request(url(QStringLiteral("/api/snapshot")));
    request.setRawHeader("Accept", "application/json");
    request.setTransferTimeout(4000);
    request.setAttribute(QNetworkRequest::CacheLoadControlAttribute,
                         QNetworkRequest::AlwaysNetwork);

    QUrl target = request.url();
    target.setQuery(QStringLiteral("events=60"));
    request.setUrl(target);

    QNetworkReply *reply = m_network.get(request);
    connect(reply, &QNetworkReply::finished, this, [this, reply]() {
        m_pollInFlight = false;
        handleSnapshot(reply);
    });
}

void HmiClient::handleSnapshot(QNetworkReply *reply)
{
    reply->deleteLater();

    const QByteArray body = reply->readAll();

    if (reply->error() != QNetworkReply::NoError) {
        emit connectionProblem(replyError(reply, body));
        return;
    }

    QJsonParseError parseError{};
    const QJsonDocument document = QJsonDocument::fromJson(body, &parseError);

    if (parseError.error != QJsonParseError::NoError || !document.isObject()) {
        emit connectionProblem(QStringLiteral("Invalid JSON from service"));
        return;
    }

    emit snapshotReceived(document.object());
}

void HmiClient::post(const QString &path,
                     const QJsonObject &body,
                     const QString &successMessage)
{
    QNetworkRequest request(url(path));
    request.setHeader(QNetworkRequest::ContentTypeHeader,
                      QStringLiteral("application/json"));
    request.setTransferTimeout(30000);

    const QByteArray payload =
        QJsonDocument(body).toJson(QJsonDocument::Compact);

    QNetworkReply *reply = m_network.post(request, payload);
    connect(reply, &QNetworkReply::finished, this, [this, reply, successMessage]() {
        handleCommand(reply, successMessage);
    });
}

void HmiClient::handleCommand(QNetworkReply *reply,
                              const QString &successMessage)
{
    reply->deleteLater();

    const QByteArray body = reply->readAll();

    if (reply->error() != QNetworkReply::NoError) {
        emit commandFailed(replyError(reply, body));
        return;
    }

    emit commandSucceeded(successMessage);
    poll();
}

void HmiClient::requestStart()
{
    post(QStringLiteral("/api/runtime/start"),
         {},
         QStringLiteral("Gateway start requested"));
}

void HmiClient::requestStop()
{
    post(QStringLiteral("/api/runtime/stop"),
         {},
         QStringLiteral("Gateway stop requested"));
}

void HmiClient::requestSource(const QString &routeId,
                              const QString &side,
                              double value)
{
    QJsonObject body;
    body.insert(QStringLiteral("route_id"), routeId);
    body.insert(QStringLiteral("side"), side);
    body.insert(QStringLiteral("value"), value);

    post(QStringLiteral("/api/source"),
         body,
         QStringLiteral("Source command accepted; waiting for the gateway "
                        "to observe and forward it"));
}
