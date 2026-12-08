#pragma once

#include <QJsonObject>
#include <QMap>
#include <QVector>
#include <QWidget>

class QFrame;
class QGridLayout;
class QLabel;
class RouteTile;

class OverviewPage : public QWidget
{
    Q_OBJECT

public:
    explicit OverviewPage(QWidget *parent = nullptr);

    void updateSnapshot(const QJsonObject &snapshot);
    void setAlert(const QString &message);

signals:
    void routeActivated(const QString &routeId);

private:
    struct Chip {
        QFrame *frame = nullptr;
        QLabel *dot = nullptr;
        QLabel *title = nullptr;
        QLabel *detail = nullptr;
    };

    void buildChips();
    void updateChip(Chip &chip,
                    const QString &connectionLabel,
                    bool connected,
                    const QJsonObject &snapshot,
                    const QString &transportKey,
                    const QString &connectionName);

    QMap<QString, Chip> m_chips;
    QGridLayout *m_grid = nullptr;
    QVector<QString> m_order;
    QMap<QString, RouteTile *> m_tiles;
    QLabel *m_footer = nullptr;
};
