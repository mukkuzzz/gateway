#!/usr/bin/env bash
#
# Read-only capability probe for the STM32MP135F-DK HMI target.
#
# This script installs nothing, writes no configuration, and changes no
# services.  It only reads system files and runs version/status queries.
#
# Usage on the board:
#   ./hmi/board_probe.sh
#   ./hmi/board_probe.sh 2>&1 | tee /tmp/gateway-hmi-board-probe.txt
#
set -u

section() {
    printf '\n===== %s =====\n' "$1"
}

have() {
    command -v "$1" >/dev/null 2>&1
}

section "Architecture and identity"
uname -a 2>/dev/null || true
printf 'machine: '
uname -m 2>/dev/null || true
printf 'long bit: '
getconf LONG_BIT 2>/dev/null || true
if [ -r /proc/device-tree/model ]; then
    printf 'device tree model: '
    tr -d '\0' < /proc/device-tree/model
    printf '\n'
fi
if [ -r /etc/os-release ]; then
    printf '%s\n' '--- /etc/os-release ---'
    cat /etc/os-release
fi
if [ -r /etc/version ]; then
    printf 'image version: '
    cat /etc/version
fi

section "Python"
if have python3; then
    python3 --version 2>&1 || true
    python3 - <<'PY' 2>&1 || true
import sys

print("executable:", sys.executable)
print("version:", sys.version.replace("\n", " "))
print("prefix:", sys.prefix)
print("maxsize:", getattr(sys, "maxsize", "unknown"))

for name in ("PySide6", "PyQt6", "PyQt5", "PySide2", "shiboken6"):
    try:
        module = __import__(name)
        version = getattr(module, "__version__", "installed")
        print(f"{name}: {version}")
    except Exception as exc:
        print(f"{name}: MISSING ({type(exc).__name__}: {exc})")
PY
else
    echo "python3: MISSING"
fi

section "Qt packages (dpkg)"
if have dpkg-query; then
    dpkg-query -W -f='${Package}\t${Version}\n' 2>/dev/null \
        | grep -Ei 'x-linux-qt|qt6|qt5|qtbase|qtdeclarative|qml|pyside|pyqt|weston|wayland' \
        || true
else
    echo "dpkg-query: MISSING"
fi

section "Qt runtime and development files"
for tool in qmake6 qmake qml6 qmlscene6 moc6 uic6; do
    if have "$tool"; then
        printf '%s: %s\n' "$tool" "$(command -v "$tool")"
    else
        printf '%s: MISSING\n' "$tool"
    fi
done

if have pkg-config; then
    for package in Qt6Core Qt6Widgets Qt6Network Qt6Qml Qt6Quick Qt5Core Qt5Widgets; do
        version="$(pkg-config --modversion "$package" 2>/dev/null || true)"
        if [ -n "$version" ]; then
            printf 'pkg-config %s: %s\n' "$package" "$version"
        else
            printf 'pkg-config %s: MISSING\n' "$package"
        fi
    done
fi

printf '%s\n' '--- Qt core/libraries (first matches) ---'
find /usr/lib /usr/local/lib -maxdepth 4 \( \
    -name 'libQt6Core.so*' -o \
    -name 'libQt6Widgets.so*' -o \
    -name 'libQt6Network.so*' -o \
    -name 'libQt5Core.so*' \
    \) -print 2>/dev/null | head -20

printf '%s\n' '--- Qt QPA platform plugins ---'
find /usr/lib /usr/local/lib -path '*qt6/plugins/platforms/*' -name '*.so' -print 2>/dev/null | head -30
find /usr/lib /usr/local/lib -path '*qt5/plugins/platforms/*' -name '*.so' -print 2>/dev/null | head -30

section "Build tools and cross SDK"
for tool in cmake ninja make g++ gcc pkg-config; do
    if have "$tool"; then
        printf '%s: %s\n' "$tool" "$(command -v "$tool")"
    else
        printf '%s: MISSING\n' "$tool"
    fi
done

for tool in \
    arm-openstlinux_weston-linux-gnueabi-g++ \
    arm-openstlinux_weston-linux-gnueabi-cmake \
    arm-ostl-linux-gnueabi-g++ \
    arm-none-linux-gnueabihf-g++ \
    arm-linux-gnueabihf-g++
do
    if have "$tool"; then
        printf 'cross compiler %s: %s\n' "$tool" "$(command -v "$tool")"
    fi
done

for variable in OECORE_SDK_VERSION SDKTARGETSYSROOT STAGING_DIR_TARGET CC CXX; do
    value="${!variable:-}"
    printf 'env %s: %s\n' "$variable" "${value:-<unset>}"
done

if [ -n "${SDKTARGETSYSROOT:-}" ] && [ -d "${SDKTARGETSYSROOT}" ]; then
    find "${SDKTARGETSYSROOT}" -maxdepth 5 -name 'Qt6Config.cmake' -print 2>/dev/null | head -10
fi

section "Weston and Wayland session"
printf 'WAYLAND_DISPLAY: %s\n' "${WAYLAND_DISPLAY:-<unset>}"
printf 'XDG_RUNTIME_DIR: %s\n' "${XDG_RUNTIME_DIR:-<unset>}"
printf 'DISPLAY: %s\n' "${DISPLAY:-<unset>}"

if have systemctl; then
    systemctl status weston-graphical-session.service --no-pager 2>&1 | head -30 || true
    systemctl status weston.service --no-pager 2>&1 | head -30 || true
fi

printf '%s\n' '--- weston processes ---'
ps -ef 2>/dev/null | grep -i '[w]eston' | head -10 || true

if [ -n "${XDG_RUNTIME_DIR:-}" ]; then
    printf '%s\n' '--- Wayland sockets ---'
    ls -l "${XDG_RUNTIME_DIR}"/wayland-* 2>/dev/null || true
fi

if have weston-info; then
    printf '%s\n' '--- weston-info ---'
    weston-info 2>&1 | head -40 || true
fi

section "Display, GPU and touch input"
if [ -r /sys/class/graphics/fb0/virtual_size ]; then
    printf 'fb0 virtual_size: '
    cat /sys/class/graphics/fb0/virtual_size
fi
ls -l /dev/fb* 2>/dev/null || true
ls -l /dev/dri 2>/dev/null || true
ls -l /dev/input/event* 2>/dev/null || true

if [ -r /proc/bus/input/devices ]; then
    printf '%s\n' '--- input devices ---'
    grep -E '^(N:|H:|B:)' /proc/bus/input/devices 2>/dev/null | head -60 || true
fi

if have libinput; then
    printf '%s\n' '--- libinput list-devices (read-only) ---'
    libinput list-devices 2>&1 | head -60 || true
fi

section "Memory, CPU and storage"
free -m 2>/dev/null || cat /proc/meminfo
printf 'nproc: '
nproc 2>/dev/null || true
printf 'loadavg: '
cat /proc/loadavg 2>/dev/null || true
df -h / 2>/dev/null || true

section "Network interfaces"
if have ip; then
    ip -brief link show 2>/dev/null || true
    ip -details link show 2>/dev/null | grep -A3 -E '^[0-9]+: (can|vcan)' || true
fi

section "Service/process ownership check"
printf '%s\n' '--- gateway/hmi processes ---'
ps -ef 2>/dev/null | grep -E '[g]ateway.py|[h]mi.service|[g]ateway-hmi' || true
printf '%s\n' '--- listeners on BACnet demo/private ports ---'
if have ss; then
    ss -lunp 2>/dev/null | grep -E ':(4780[89]|47810|4790[89]|47910)\b' || true
fi

section "Probe complete"
cat <<'EOF'
No packages were installed, no boot configuration was changed, and no
services were started or stopped.

Record this output with the HMI deployment notes.  A capability is only
"verified" when the corresponding line above shows real evidence.
EOF
