#include "formatting.h"

#include <QDateTime>
#include <QJsonArray>
#include <QLocale>
#include <cmath>

namespace {

QString numberText(double value)
{
    if (!std::isfinite(value))
        return QStringLiteral("—");

    if (std::abs(value - std::llround(value)) < 1e-9)
        return QString::number(static_cast<qint64>(std::llround(value)));

    QString text = QString::number(value, 'f', 4);
    while (text.endsWith(QLatin1Char('0')))
        text.chop(1);
    if (text.endsWith(QLatin1Char('.')))
        text.chop(1);
    return text;
}

QString valueOrDash(const QJsonValue &value)
{
    if (value.isNull() || value.isUndefined())
        return QStringLiteral("—");
    if (value.isBool())
        return value.toBool() ? QStringLiteral("true") : QStringLiteral("false");
    if (value.isDouble())
        return numberText(value.toDouble());
    return value.toVariant().toString();
}

} // namespace

namespace Format {

QString value(const QJsonValue &value)
{
    return valueOrDash(value);
}

QString routeValues(const QJsonObject &route)
{
    const QString direction =
        route.value(QStringLiteral("active_direction")).toString();
    const QJsonValue source = route.value(QStringLiteral("source_value"));
    const QJsonValue destination =
        route.value(QStringLiteral("destination_value"));

    const QJsonValue first =
        direction == QStringLiteral("destination->source") ? destination : source;
    const QJsonValue second =
        direction == QStringLiteral("destination->source") ? source : destination;

    return valueOrDash(first) + QStringLiteral("  →  ") + valueOrDash(second);
}

QString statusText(const QJsonObject &route)
{
    const QString status = route.value(QStringLiteral("status")).toString();
    const QString verification =
        route.value(QStringLiteral("verification")).toString();

    if (status == QStringLiteral("verified"))
        return QStringLiteral("VERIFIED");
    if (status == QStringLiteral("forwarded")) {
        if (verification == QStringLiteral("pending"))
            return QStringLiteral("PENDING");
        return QStringLiteral("UNVERIFIED");
    }
    if (status == QStringLiteral("mismatch"))
        return QStringLiteral("MISMATCH");
    if (status == QStringLiteral("failed"))
        return QStringLiteral("FAILED");
    if (status == QStringLiteral("observed"))
        return QStringLiteral("OBSERVED");
    if (status == QStringLiteral("idle"))
        return QStringLiteral("IDLE");
    return status.toUpper();
}

QString verificationText(const QJsonObject &route)
{
    const QString verification =
        route.value(QStringLiteral("verification")).toString();
    const QJsonObject readback = route.value(QStringLiteral("readback")).toObject();

    QString text;
    if (verification == QStringLiteral("verified")) {
        text = QStringLiteral(
            "Independent destination readback matched the forwarded value.");
    } else if (verification == QStringLiteral("pending")) {
        text = QStringLiteral(
            "Forwarded; waiting for an independent destination readback.");
    } else if (verification == QStringLiteral("unavailable")) {
        text = QStringLiteral(
            "Verification UNAVAILABLE: no independent destination readback.");
    } else if (verification == QStringLiteral("mismatch")) {
        text = QStringLiteral(
            "Readback MISMATCH: destination does not match the forwarded value.");
    } else if (verification == QStringLiteral("failed")) {
        text = QStringLiteral("Last write FAILED; destination not updated.");
    } else {
        text = QStringLiteral(
            "No forwarding recorded yet; source observation is not a PASS.");
    }

    if (!readback.isEmpty() && readback.value(QStringLiteral("value")).isDouble()) {
        const QString source =
            readback.value(QStringLiteral("source")).toString();
        text += QStringLiteral(" Readback %1")
                    .arg(numberText(
                        readback.value(QStringLiteral("value")).toDouble()));
        if (!source.isEmpty())
            text += QStringLiteral(" via %1.").arg(source);
    }

    const int attempts = route.value(QStringLiteral("attempts")).toInt();
    if (attempts > 0) {
        const int successes =
            route.value(QStringLiteral("successes")).toInt();
        const int failures = route.value(QStringLiteral("failures")).toInt();
        text += QStringLiteral(" Attempts %1 (ok %2, failed %3).")
                    .arg(attempts)
                    .arg(successes)
                    .arg(failures);

        const QJsonObject attempted =
            route.value(QStringLiteral("attempted")).toObject();
        const QString stamp =
            attempted.value(QStringLiteral("timestamp")).toString();
        if (!stamp.isEmpty()) {
            const bool ok =
                attempted.value(QStringLiteral("success")).toBool();
            text += QStringLiteral(" Last attempt %1: %2.")
                        .arg(Format::clock(stamp),
                             ok ? QStringLiteral("write ok")
                                : QStringLiteral("write failed"));
        }
    }

    const QString lastError = route.value(QStringLiteral("last_error")).toString();
    if (!lastError.isEmpty())
        text += QStringLiteral(" Error: %1").arg(lastError);

    return text;
}

QString clock(const QString &isoTimestamp)
{
    if (isoTimestamp.isEmpty())
        return QStringLiteral("—");

    const QDateTime moment =
        QDateTime::fromString(isoTimestamp, Qt::ISODateWithMs);
    if (!moment.isValid())
        return isoTimestamp;

    return moment.toLocalTime().toString(QStringLiteral("HH:mm:ss"));
}

QString endpointShort(const QJsonObject &endpoint)
{
    const QString protocol =
        endpoint.value(QStringLiteral("protocol")).toString();

    if (protocol == QStringLiteral("modbus_rtu")) {
        const QJsonObject detail =
            endpoint.value(QStringLiteral("endpoint")).toObject();
        const QString type =
            detail.value(QStringLiteral("register_type")).toString();
        const QString prefix =
            type == QStringLiteral("input_register")
                ? QStringLiteral("IR")
                : QStringLiteral("HR");
        return prefix
            + QString::number(detail.value(QStringLiteral("address")).toInt());
    }

    if (protocol == QStringLiteral("bacnet_ip")) {
        const QJsonObject detail =
            endpoint.value(QStringLiteral("endpoint")).toObject();
        return detail.value(QStringLiteral("object_type")).toString()
            + QLatin1Char(' ')
            + QString::number(
                detail.value(QStringLiteral("object_instance")).toInt());
    }

    if (protocol == QStringLiteral("can")) {
        const QJsonObject detail =
            endpoint.value(QStringLiteral("endpoint")).toObject();
        return QStringLiteral("0x%1").arg(
            detail.value(QStringLiteral("can_id")).toInt(),
            0,
            16);
    }

    return endpoint.value(QStringLiteral("summary")).toString();
}

QString transportShort(const QJsonObject &snapshot, const QString &key)
{
    const QJsonObject transport =
        snapshot.value(QStringLiteral("transport")).toObject();
    const QJsonObject item = transport.value(key).toObject();

    if (key == QStringLiteral("can")) {
        const QString channel = item.value(QStringLiteral("channel")).toString();
        if (!channel.isEmpty())
            return QStringLiteral("SocketCAN/%1").arg(channel);
        return QStringLiteral("CAN not configured");
    }

    if (key == QStringLiteral("modbus")) {
        const QString port = item.value(QStringLiteral("port")).toString();
        if (!port.isEmpty())
            return port;
        return QStringLiteral("Modbus not configured");
    }

    if (key == QStringLiteral("bacnet")) {
        const QString address =
            item.value(QStringLiteral("address")).toString();
        if (!address.isEmpty())
            return address;
        return QStringLiteral("BACnet not configured");
    }

    return QString();
}

QString transportTooltip(const QJsonObject &snapshot, const QString &key)
{
    const QJsonObject transport =
        snapshot.value(QStringLiteral("transport")).toObject();
    const QJsonObject item = transport.value(key).toObject();
    QString label = item.value(QStringLiteral("label")).toString();
    if (label.isEmpty())
        label = transportShort(snapshot, key);
    const QString note = item.value(QStringLiteral("note")).toString();
    if (!note.isEmpty())
        label += QStringLiteral("\n") + note;
    return label;
}

QString controlLabel(const QJsonObject &control)
{
    return control.value(QStringLiteral("label")).toString();
}

} // namespace Format
