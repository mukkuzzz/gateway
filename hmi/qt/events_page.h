#pragma once

#include <QJsonArray>
#include <QJsonObject>
#include <QWidget>

class QLabel;
class QListWidget;

class EventsPage : public QWidget
{
    Q_OBJECT

public:
    explicit EventsPage(QWidget *parent = nullptr);

    void updateSnapshot(const QJsonObject &snapshot);

private:
    void rebuild(const QJsonArray &events);

    QLabel *m_count = nullptr;
    QListWidget *m_list = nullptr;
    qint64 m_newestSequence = -1;
    int m_lastSize = -1;
};
