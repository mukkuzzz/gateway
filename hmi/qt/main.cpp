#include "main_window.h"
#include "theme.h"

#include <QApplication>
#include <QCommandLineOption>
#include <QCommandLineParser>
#include <QFont>
#include <QPixmap>
#include <QTimer>
#include <QUrl>
#include <cstdio>

int main(int argc, char *argv[])
{
    QApplication app(argc, argv);
    app.setApplicationName(QStringLiteral("gateway-hmi"));
    app.setApplicationDisplayName(QStringLiteral("Gateway HMI"));
    app.setOrganizationName(QStringLiteral("Gateway PoC"));

    QFont font(QStringLiteral("DejaVu Sans"));
    font.setPointSize(9);
    app.setFont(font);
    app.setStyleSheet(Theme::styleSheet());

    QCommandLineParser parser;
    parser.setApplicationDescription(
        QStringLiteral("Touch HMI client for the Gateway service"));
    parser.addHelpOption();
    parser.addVersionOption();

    QCommandLineOption apiOption(
        {QStringLiteral("a"), QStringLiteral("api")},
        QStringLiteral("Gateway HMI service base URL."),
        QStringLiteral("url"),
        QStringLiteral("http://127.0.0.1:8765"));
    parser.addOption(apiOption);

    QCommandLineOption fullScreenOption(
        QStringLiteral("fullscreen"),
        QStringLiteral("Show full screen (intended for the target display)."));
    parser.addOption(fullScreenOption);

    QCommandLineOption screenshotOption(
        QStringLiteral("screenshot"),
        QStringLiteral("Save one window screenshot to a file and exit "
                       "(development aid)."),
        QStringLiteral("file"));
    parser.addOption(screenshotOption);

    QCommandLineOption screenshotDelayOption(
        QStringLiteral("screenshot-delay"),
        QStringLiteral("Delay before the screenshot, in milliseconds."),
        QStringLiteral("ms"),
        QStringLiteral("2500"));
    parser.addOption(screenshotDelayOption);

    QCommandLineOption pageOption(
        QStringLiteral("page"),
        QStringLiteral("Initial page: overview, events, or route."),
        QStringLiteral("name"),
        QStringLiteral("overview"));
    parser.addOption(pageOption);

    QCommandLineOption routeOption(
        QStringLiteral("route"),
        QStringLiteral("Route id for --page route "
                       "(for example r1_bacnet_temp_to_modbus)."),
        QStringLiteral("id"));
    parser.addOption(routeOption);

    parser.process(app);

    QUrl baseUrl(parser.value(apiOption));
    if (!baseUrl.isValid() || baseUrl.scheme().isEmpty()) {
        std::fprintf(stderr, "Invalid service URL: %s\n",
                     qPrintable(parser.value(apiOption)));
        return 2;
    }

    MainWindow window(baseUrl);

    const QString page = parser.value(pageOption);
    if (page == QStringLiteral("events"))
        window.showEvents();
    else if (page == QStringLiteral("route")) {
        QString routeId = parser.value(routeOption);
        if (routeId.isEmpty())
            routeId = QStringLiteral("r1_bacnet_temp_to_modbus");
        window.openRoute(routeId);
    }

    if (parser.isSet(fullScreenOption))
        window.showFullScreen();
    else
        window.show();

    if (parser.isSet(screenshotOption)) {
        const QString path = parser.value(screenshotOption);
        bool ok = false;
        const int delay = parser.value(screenshotDelayOption).toInt(&ok);
        const int waitMs = ok && delay >= 0 ? delay : 2500;

        QTimer::singleShot(waitMs, &app, [&window, path, &app]() {
            const bool saved = window.grab().save(path);
            if (saved)
                std::fprintf(stdout, "Saved screenshot: %s\n",
                             qPrintable(path));
            else
                std::fprintf(stderr, "Could not save screenshot: %s\n",
                             qPrintable(path));
            app.exit(saved ? 0 : 1);
        });
    }

    return app.exec();
}
