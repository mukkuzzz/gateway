#pragma once

#include <QJsonObject>
#include <QString>
#include <QWidget>

class HmiClient;
class QComboBox;
class QDoubleSpinBox;
class QFrame;
class QLabel;
class QPushButton;
class QTimer;

class RoutePage : public QWidget
{
    Q_OBJECT

public:
    explicit RoutePage(HmiClient *client, QWidget *parent = nullptr);

    void showRoute(const QString &routeId);
    void updateSnapshot(const QJsonObject &snapshot);

signals:
    void backRequested();

private:
    void updateControlChoice();
    void rebuildControls(const QJsonObject &route);
    void applyControl();
    void setMessage(const QString &message, bool error);
    QJsonObject controlForSide(const QString &side) const;

    HmiClient *m_client = nullptr;
    QString m_routeId;
    QJsonObject m_route;
    QString m_controlsSignature;

    QLabel *m_title = nullptr;
    QLabel *m_subtitle = nullptr;
    QLabel *m_status = nullptr;

    QFrame *m_sourceBox = nullptr;
    QFrame *m_destinationBox = nullptr;
    QLabel *m_sourceHead = nullptr;
    QLabel *m_sourceValue = nullptr;
    QLabel *m_sourceFoot = nullptr;
    QLabel *m_destinationHead = nullptr;
    QLabel *m_destinationValue = nullptr;
    QLabel *m_destinationFoot = nullptr;

    QLabel *m_verifyBadge = nullptr;
    QLabel *m_verifyText = nullptr;
    QLabel *m_conversion = nullptr;
    QLabel *m_active = nullptr;

    QComboBox *m_controlCombo = nullptr;
    QDoubleSpinBox *m_spin = nullptr;
    QPushButton *m_apply = nullptr;
    QLabel *m_message = nullptr;
    QTimer *m_messageTimer = nullptr;
};
