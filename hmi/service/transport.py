"""Transport labelling for the Gateway HMI.

All labels are deliberately explicit.  A virtual or simulated transport is
never presented as physical hardware validation.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

DEFAULT_VIRTUAL_CAN_CHANNEL = "gateway-hmi-virtual"

PROTOCOL_LABELS = {
    "modbus_rtu": "Modbus RTU",
    "can": "CAN",
    "bacnet_ip": "BACnet/IP",
}


def can_label(mode: str, channel: str) -> str:
    """Return a truthful display label for a CAN transport mode."""

    if mode == "socketcan":
        if channel.startswith("vcan"):
            return f"SocketCAN/{channel} (real vcan integration)"
        return (
            f"SocketCAN/{channel} "
            "(physical CAN interface; hardware not independently verified)"
        )

    if mode == "virtual":
        return (
            f"python-can virtual/{channel} "
            "(fallback; SocketCAN/vcan NOT tested)"
        )

    return f"unknown CAN transport ({mode}/{channel})"


def can_info(mode: str, channel: str) -> dict:
    """Describe a CAN transport without overstating what was tested."""

    socketcan = mode == "socketcan"
    is_vcan = socketcan and channel.startswith("vcan")
    physical = socketcan and not is_vcan

    return {
        "mode": mode,
        "channel": channel,
        "label": can_label(mode, channel),
        # vcan is a real kernel SocketCAN interface, but it is not hardware.
        "simulated": not physical,
        "physical": physical,
        "socketcan_tested": socketcan,
        "verified": is_vcan,
        "note": (
            "Virtual CAN: not a physical bus."
            if not physical
            else "Physical CAN interface detected; not independently validated by this demo."
        ),
    }


def modbus_info(simulated: bool, port: str) -> dict:
    if simulated:
        return {
            "label": (
                f"Simulated Modbus RTU via socat PTY ({port}) "
                "(no physical PLC)"
            ),
            "simulated": True,
            "physical": False,
            "port": port,
        }

    return {
        "label": f"Modbus RTU {port} (serial transport)",
        "simulated": False,
        "physical": True,
        "port": port,
    }


def bacnet_info(simulated: bool, address: str) -> dict:
    if simulated:
        return {
            "label": f"Simulated BACnet/IP on {address} (loopback UDP)",
            "simulated": True,
            "physical": False,
            "address": address,
        }

    return {
        "label": f"BACnet/IP {address}",
        "simulated": False,
        "physical": True,
        "address": address,
    }


def detect_can_transport(
    requested: str = "auto",
    interface: str = "vcan0",
    virtual_channel: str = DEFAULT_VIRTUAL_CAN_CHANNEL,
) -> dict:
    """Select a CAN transport.

    ``auto`` tries SocketCAN first and falls back to python-can virtual.
    ``socketcan`` requires SocketCAN.  ``virtual`` forces python-can virtual.
    """

    if requested not in ("auto", "socketcan", "virtual"):
        raise ValueError(
            "CAN transport must be auto, socketcan, or virtual"
        )

    if requested == "virtual":
        return can_info("virtual", virtual_channel)

    try:
        import can

        probe = can.Bus(interface="socketcan", channel=interface)
        probe.shutdown()

    except Exception as exc:  # noqa: BLE001 - probe must not be fatal for auto
        if requested == "socketcan":
            raise RuntimeError(
                f"SocketCAN interface {interface!r} is unavailable: {exc}"
            ) from exc

        logger.warning(
            "SocketCAN/%s unavailable, falling back to python-can virtual: %s",
            interface,
            exc,
        )
        return can_info("virtual", virtual_channel)

    return can_info("socketcan", interface)
