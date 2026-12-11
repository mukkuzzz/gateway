"""Truthful transport descriptions for the Gateway HMI.

The HMI must never present a virtual interface, a simulator or an assumed
connection as real hardware validation.  This module only reads local kernel
and configuration information; it never opens, creates or changes a device.
"""

from __future__ import annotations

import re
import subprocess
import threading
import time
from pathlib import Path

PROTOCOL_LABELS = {
    "modbus_rtu": "Modbus RTU",
    "can": "CAN",
    "bacnet_ip": "BACnet/IP",
}

_CAN_CACHE_SECONDS = 5.0
_CAN_CACHE = {}
_CAN_CACHE_LOCK = threading.Lock()


def _read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return None


def _run_ip_details(interface):
    """Read interface details without changing anything."""

    try:
        result = subprocess.run(
            ["ip", "-details", "link", "show", "dev", interface],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    if result.returncode != 0:
        return None

    return result.stdout


def _parse_can_details(output):
    details = {
        "state": None,
        "can_state": None,
        "bitrate": None,
        "berr_tx": None,
        "berr_rx": None,
    }

    if not output:
        return details

    match = re.search(r"\bstate\s+([A-Z]+)\b", output)
    if match:
        details["state"] = match.group(1)

    match = re.search(r"can\s+state\s+([A-Z-]+)", output)
    if match:
        details["can_state"] = match.group(1)

    match = re.search(r"\bbitrate\s+(\d+)\b", output)
    if match:
        details["bitrate"] = int(match.group(1))

    match = re.search(r"berr-counter\s+tx\s+(\d+)\s+rx\s+(\d+)", output)
    if match:
        details["berr_tx"] = int(match.group(1))
        details["berr_rx"] = int(match.group(2))

    return details


def _read_can_state(interface):
    base = Path("/sys/class/net") / interface
    operstate = _read_text(base / "operstate")
    carrier = _read_text(base / "carrier")
    iface_type = _read_text(base / "type")

    details = _parse_can_details(_run_ip_details(interface))

    state = details["state"] or (
        operstate.upper() if isinstance(operstate, str) else None
    )

    source = "unavailable"
    if details["state"] or details["bitrate"] or details["can_state"]:
        source = "ip -details link show"
    elif operstate:
        source = "sysfs"

    return {
        "interface": interface,
        "present": base.exists(),
        "operstate": operstate,
        "carrier": carrier,
        "type": iface_type,
        "state": state,
        "can_state": details["can_state"],
        "bitrate": details["bitrate"],
        "berr_tx": details["berr_tx"],
        "berr_rx": details["berr_rx"],
        "state_source": source,
    }


def can_state(interface):
    """Return cached, read-only CAN interface state."""

    now = time.monotonic()

    with _CAN_CACHE_LOCK:
        cached = _CAN_CACHE.get(interface)
        if cached is not None:
            stamp, value = cached
            if now - stamp < _CAN_CACHE_SECONDS:
                return dict(value)

    value = _read_can_state(interface)

    with _CAN_CACHE_LOCK:
        _CAN_CACHE[interface] = (now, dict(value))

    return value


def _can_label(state):
    interface = state.get("interface") or "can0"
    parts = [f"SocketCAN/{interface}"]

    reported = state.get("state")
    can_reported = state.get("can_state")

    if reported:
        parts.append(reported)
    if can_reported:
        parts.append(can_reported)
    if state.get("bitrate"):
        parts.append(f"{int(state['bitrate']) // 1000} kbit/s")

    if len(parts) == 1:
        parts.append("interface state unavailable")

    return " ".join(parts)


def can_info(interface):
    """Describe one configured SocketCAN interface without overstating it."""

    state = can_state(interface)
    label = _can_label(state)

    if state.get("present"):
        note = (
            "Interface state was read from the local kernel. "
            "An UP interface does not prove end-to-end CAN communication."
        )
    else:
        note = (
            "The configured interface does not currently exist on this host. "
            "No simulated CAN transport is used."
        )

    return {
        "mode": "socketcan",
        "channel": interface,
        "interface": interface,
        "label": label,
        "simulated": False,
        "physical": bool(state.get("present")),
        "end_to_end_verified": False,
        "state": state.get("state"),
        "can_state": state.get("can_state"),
        "bitrate": state.get("bitrate"),
        "operstate": state.get("operstate"),
        "carrier": state.get("carrier"),
        "note": note,
    }


def modbus_info(port):
    exists = bool(port) and Path(port).exists()

    return {
        "mode": "serial",
        "port": port,
        "label": f"Modbus RTU {port} (serial port)",
        "simulated": False,
        "physical": exists,
        "note": (
            "The serial port exists. A response from the configured slave "
            "device is only proven by successful adapter reads/writes."
            if exists
            else "The configured serial port does not currently exist."
        ),
    }


def bacnet_info(address):
    return {
        "mode": "network",
        "address": address,
        "label": f"BACnet/IP {address}",
        "simulated": False,
        "physical": True,
        "note": (
            "The local BACnet stack state does not prove that the remote "
            "device is reachable."
        ),
    }
