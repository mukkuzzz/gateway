#pragma once

#include <QJsonObject>
#include <QJsonValue>
#include <QString>

namespace Format {

QString value(const QJsonValue &value);
QString routeValues(const QJsonObject &route);
QString statusText(const QJsonObject &route);
QString verificationText(const QJsonObject &route);
QString clock(const QString &isoTimestamp);
QString endpointShort(const QJsonObject &endpoint);
QString transportShort(const QJsonObject &snapshot, const QString &key);
QString transportTooltip(const QJsonObject &snapshot, const QString &key);
QString controlLabel(const QJsonObject &control);

} // namespace Format
