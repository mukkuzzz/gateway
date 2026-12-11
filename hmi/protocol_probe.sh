#!/usr/bin/env bash
#
# Read-only protocol verification probe (CAN, Modbus RTU serial, BACnet/IP UDP).
#
# This script installs nothing, writes no configuration, and changes no
# services. It only reads system files and runs version/status queries.
#
# Usage on the STM32MP135F-DK (or any Linux host):
#   ./hmi/protocol_probe.sh
#   ./hmi/protocol_probe.sh 2>&1 | tee /tmp/gateway-protocol-probe.txt
#
# Optional overrides:
#   MODBUS_PORTS="/dev/ttySTM0 /dev/ttyS1" ./hmi/protocol_probe.sh
#   CAN_INTERFACES="can0 can1" ./hmi/protocol_probe.sh
#   BACNET_UDP_PORTS="47808 47809 47810" ./hmi/protocol_probe.sh
#
set -u

section() {
  printf '\n===== %s =====\n' "$1"
}

ok() { printf '[OK] %s\n' "$1"; }
warn() { printf '[WARN] %s\n' "$1"; }
fail() { printf '[FAIL] %s\n' "$1"; }
info() { printf '[INFO] %s\n' "$1"; }

have() {
  command -v "$1" >/dev/null 2>&1
}

section "Host (quick context)"
printf 'date: %s\n' "$(date -Iseconds 2>/dev/null || date)"
printf 'hostname: %s\n' "$(hostname 2>/dev/null || echo unknown)"
if [ -r /etc/os-release ]; then
  . /etc/os-release
  printf 'os: %s %s\n' "${PRETTY_NAME:-unknown}" "${VERSION_ID:-}"
fi
uname -a 2>/dev/null || true

section "Python (for gateway deps)"
if have python3; then
  python3 --version 2>&1 || true
  python3 - <<'PY' 2>&1 || true
import sys

print("executable:", sys.executable)
print("version:", sys.version.replace("\n", " "))
mods = [
    ("yaml", "PyYAML"),
    ("serial", "pyserial"),
    ("pymodbus", "pymodbus"),
    ("can", "python-can"),
    ("bacpypes3", "bacpypes3"),
    ("packaging", "packaging"),
    ("typing_extensions", "typing_extensions"),
    ("wrapt", "wrapt"),
]
for mod, name in mods:
    try:
        m = __import__(mod)
        v = getattr(m, "__version__", "installed (no __version__)")
        print(f"{name}: OK ({v})")
    except Exception as exc:
        print(f"{name}: MISSING ({type(exc).__name__}: {exc})")
PY
else
  fail "python3 not found"
fi

section "CAN — kernel modules / net devices"
if have lsmod; then
  printf '%s\n' "--- lsmod | grep can (if any) ---"
  lsmod 2>/dev/null | grep -E '^can|can_' || info "no can* modules listed by lsmod (may be built-in)"
else
  warn "lsmod not available"
fi

if have ip; then
  printf '%s\n' "--- ip -brief link (all) ---"
  ip -brief link show 2>/dev/null || true
  printf '%s\n' "--- CAN/vcan netdevs (details) ---"
  ip -details link show 2>/dev/null | awk '
    /^[0-9]+: / {iface=$2; gsub(/:$/,"",iface); show=0}
    /^[0-9]+: (can|vcan)/ {show=1; print; next}
    show {print}
  ' || true

  # Check each can*/vcan* interface explicitly
  printf '%s\n' "--- Per-interface state ---"
  found_any=0
  while IFS= read -r name; do
    [ -z "$name" ] && continue
    found_any=1
    printf '\n[CAN iface] %s\n' "$name"
    ip -details link show "$name" 2>&1 | sed -n '1,30p' || true
    if have ip && ip link show "$name" >/dev/null 2>&1; then
      oper=$(ip -o link show "$name" 2>/dev/null | sed -n 's/.*state \([A-Z]*\).*/\1/p')
      printf 'operstate: %s\n' "${oper:-unknown}"
      if printf '%s' "$name" | grep -qE '^vcan'; then
        info "$name is a virtual CAN (vcan) interface"
      elif printf '%s' "$name" | grep -qE '^can'; then
        info "$name is a SocketCAN interface (may be physical or controller-attached)"
      fi
    fi
  done < <(ip -o link show 2>/dev/null | awk -F': ' '{print $2}' | grep -E '^(can|vcan)[0-9]*$' || true)

  if [ "$found_any" -eq 0 ]; then
    warn "No can* or vcan* network interfaces found. SocketCAN is not available at the netdev layer."
    info "If your hardware uses a different stack, that is outside this check."
  fi
else
  warn "ip command not found; cannot enumerate netdevs"
fi

if have ip; then
  printf '%s\n' "--- ip -details link show type can (if supported) ---"
  ip -details link show type can 2>&1 | sed -n '1,120p' || true
fi

if [ -d /sys/class/net ]; then
  printf '%s\n' "--- /sys/class/net entries that look like CAN ---"
  for d in /sys/class/net/can* /sys/class/net/vcan*; do
    [ -e "$d" ] || continue
    name=$(basename "$d")
    printf '\n[%s]\n' "$name"
    for f in type operstate mtu address; do
      if [ -r "$d/$f" ]; then
        printf '  %s: %s\n' "$f" "$(cat "$d/$f" 2>/dev/null)"
      fi
    done
    # bitrate/bit-timing often under /sys/class/net/<name>/...
    if [ -d "$d/can" ]; then
      printf '  sysfs can dir: present\n'
      ls "$d/can" 2>&1 | sed -n '1,30p' | sed 's/^/    /'
    fi
  done
fi

printf '%s\n' "--- Optional CAN tools (candump/cansend/ip link) ---"
for t in candump cansend cangen ip; do
  if have "$t"; then
    printf '  %s: %s\n' "$t" "$(command -v "$t")"
  else
    printf '  %s: not installed\n' "$t"
  fi
done

section "Modbus RTU — serial devices (candidates)"
if [ -n "${MODBUS_PORTS:-}" ]; then
  info "Using MODBUS_PORTS override: $MODBUS_PORTS"
  CANDIDATES="$MODBUS_PORTS"
else
  # Common names on STM32/OpenSTLinux/embedded Linux
  CANDIDATES=""
  for p in /dev/ttySTM* /dev/ttyS* /dev/ttyAMA* /dev/ttyUSB* /dev/ttyACM*; do
    [ -e "$p" ] || continue
    CANDIDATES="$CANDIDATES $p"
  done
fi

if [ -z "${CANDIDATES## }" ] && [ -z "$CANDIDATES" ]; then
  warn "No candidate serial devices found under common paths (/dev/ttySTM*, /dev/ttyS*, ...)"
else
  printf '%s\n' "--- Candidate devices ---"
  for p in $CANDIDATES; do
    if [ ! -e "$p" ]; then
      printf '[MISSING] %s\n' "$p"
      continue
    fi
    printf '\n[DEV] %s\n' "$p"
    ls -l "$p" 2>&1 || true
    if [ -r "$p" ] || [ -w "$p" ]; then
      ok "$p is accessible (read and/or write) by this user"
    else
      warn "$p exists but is not readable/writable by current user (check group: dialout/uucp or udev rules)"
    fi
    # Try to show parent/driver hints without changing anything
    if [ -L "$p" ]; then
      printf '  realpath: %s\n' "$(readlink -f "$p" 2>&1 || true)"
    fi
  done
fi

printf '%s\n' "--- Serial-related kernel hints (dmesg tail, if readable) ---"
if [ -r /var/log/kern.log ]; then
  grep -iE 'ttySTM|ttyS|serial|pl011|stm32.*uart|uart' /var/log/kern.log 2>/dev/null | tail -25 || true
elif have dmesg; then
  dmesg 2>&1 | grep -iE 'ttySTM|ttyS|serial|pl011|stm32.*uart|uart' | tail -25 || true
else
  info "Cannot read dmesg/kern.log (permissions). Try: sudo dmesg | grep -i tty"
fi

printf '%s\n' "--- stty availability (optional) ---"
if have stty; then
  ok "stty present: $(command -v stty)"
else
  info "stty not installed (optional)"
fi

section "BACnet/IP — UDP listeners and network"
if have ss; then
  printf '%s\n' "--- UDP sockets (ss -lunp) ---"
  ss -lunp 2>&1 | sed -n '1,120p' || true
  printf '%s\n' "--- UDP ports commonly used by this project/demo ---"
  ss -lunup 2>&1 | grep -E ':(4780[89]|47810|4790[89]|47910|47808|47809|47810)\b' || info "No listeners on 47808/47809/47810/47908/47909/47910 (normal if gateway/HMI not running)"
else
  warn "ss not found; trying netstat"
  if have netstat; then
    netstat -lunp 2>&1 | sed -n '1,120p' || true
  else
    warn "netstat not found"
  fi
fi

if have ip; then
  printf '%s\n' "--- IPv4 addresses ---"
  ip -4 addr show 2>&1 | sed -n '1,80p' || true
fi

printf '%s\n' "--- Default route ---"
if have ip; then
  ip route show default 2>&1 | sed -n '1,20p' || true
else
  info "ip not available"
fi

printf '%s\n' "--- Optional: bacnet tools (not required) ---"
for t in bacwi bacrp; do
  if have "$t"; then
    printf '  %s: %s\n' "$t" "$(command -v "$t")"
  else
    printf '  %s: not installed\n' "$t"
  fi
done

printf '%s\n' "--- Loopback check (127.0.0.1 UDP reachable in general) ---"
python3 - <<'PY' 2>&1 || true
import socket
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.bind(("127.0.0.1", 0))
port = s.getsockname()[1]
print(f"OK: bound ephemeral UDP on 127.0.0.1:{port}")
s.close()
PY

section "Quick gateway/HMI process hints"
if have ps; then
  printf '%s\n' "--- Matching processes (gateway.py, hmi.service, gateway-hmi) ---"
  ps -ef 2>/dev/null | grep -E '[g]ateway\.py|[h]mi\.service|[g]ateway-hmi|[s]ocat.*gateway-hmi' || info "None found"
fi

section "Summary reminders (read-only)"
cat <<'EOF'
- CAN: "interface exists and is UP" is not the same as "CAN bus traffic works". Use candump on a known-bus test if tools are installed.
- Modbus RTU: device node + permissions are required; actual wiring/baud/slave must match your config.
- BACnet/IP: listens depend on the app. This checks UDP sockets and basic networking only.
- No changes were made by this script.
EOF
