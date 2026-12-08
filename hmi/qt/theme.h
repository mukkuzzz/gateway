#pragma once

#include <QString>

class QWidget;

namespace Theme {

QString styleSheet();
void repolish(QWidget *widget);

// Sets a dynamic property and re-applies the style sheet so property
// selectors such as [state="verified"] take effect immediately.
void setState(QWidget *widget, const char *name, const QString &value);
void clearState(QWidget *widget, const char *name);

} // namespace Theme
