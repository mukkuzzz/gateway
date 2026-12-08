#pragma once

#include <QFrame>
#include <QJsonObject>

class QLabel;

class RouteTile : public QFrame
{
    Q_OBJECT

public:
    explicit RouteTile(QWidget *parent = nullptr);

    void updateRoute(const QJsonObject &route);
    QString routeId() const { return m_routeId; }

signals:
    void activated(const QString &routeId);

protected:
    void mouseReleaseEvent(QMouseEvent *event) override;

private:
    QString m_routeId;
    QLabel *m_name = nullptr;
    QLabel *m_pairing = nullptr;
    QLabel *m_values = nullptr;
    QLabel *m_status = nullptr;
};
