"""Route metadata derived from the real gateway configuration.

This module never performs routing or conversion.  It only describes the
configured endpoints so the HMI can display them next to values produced by
the real RouteEngine and adapters.
"""

from __future__ import annotations

from copy import deepcopy

from .transport import PROTOCOL_LABELS

DEMO_ROUTE_ORDER = [
    "r1_bacnet_temp_to_modbus",
    "r6_modbus_to_bacnet",
    "r2_modbus_pressure_to_can",
    "r5_bidirectional_modbus_can",
    "r3_can_speed_to_bacnet",
    "r7_bacnet_to_can",
]

DEMO_ROUTE_NAMES = {
    "r1_bacnet_temp_to_modbus": "R1",
    "r6_modbus_to_bacnet": "R6",
    "r2_modbus_pressure_to_can": "R2",
    "r5_bidirectional_modbus_can": "R5",
    "r3_can_speed_to_bacnet": "R3",
    "r7_bacnet_to_can": "R7",
}

DEMO_ROUTE_PAIRINGS = {
    "r1_bacnet_temp_to_modbus": "BACnet → Modbus",
    "r6_modbus_to_bacnet": "Modbus → BACnet",
    "r2_modbus_pressure_to_can": "Modbus → CAN",
    "r5_bidirectional_modbus_can": "CAN ↔ Modbus",
    "r3_can_speed_to_bacnet": "CAN → BACnet",
    "r7_bacnet_to_can": "BACnet → CAN",
}

_MODBUS_RANGES = {
    "uint8": (0, 255),
    "uint16": (0, 65535),
    "int16": (-32768, 32767),
}

_CAN_RANGES = {
    "uint8": (0, 255),
    "uint16": (0, 65535),
    "int16": (-32768, 32767),
}


def _endpoint_numbers(endpoint):
    """Return (datatype, scale, offset) for Modbus/BACnet or CAN signal."""

    signal = endpoint.get("signal")

    if isinstance(signal, dict):
        return (
            signal.get("datatype"),
            signal.get("scale", 1),
            signal.get("offset", 0),
        )

    return (
        endpoint.get("datatype"),
        endpoint.get("scale", 1),
        endpoint.get("offset", 0),
    )


def _short_number(value):
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _conversion_expression(datatype, scale, offset):
    expression = f"{datatype} ×{_short_number(scale)}"
    if offset:
        expression += f" offset {offset}"
    return expression


def _control_range(datatype, scale, offset):
    if datatype in _MODBUS_RANGES:
        raw_min, raw_max = _MODBUS_RANGES[datatype]
    else:
        raw_min, raw_max = 0, 65535

    if not isinstance(scale, (int, float)) or scale == 0:
        return {"min": None, "max": None, "step": None}

    low = raw_min / scale + offset
    high = raw_max / scale + offset

    if low > high:
        low, high = high, low

    step = round(1 / abs(scale), 6)

    return {"min": low, "max": high, "step": step}


def _control_for(side, route_id, endpoint, protocol, demo):
    """Build source-injection metadata for a writable endpoint."""

    if protocol == "modbus_rtu":
        if endpoint.get("register_type") != "holding_register":
            return None

        datatype = endpoint.get("datatype", "uint16")
        scale = endpoint.get("scale", 1)
        offset = endpoint.get("offset", 0)
        limits = _control_range(datatype, scale, offset)

        return {
            "side": side,
            "label": f"Modbus HR{endpoint.get('address')}",
            "kind": "modbus_write",
            "route_id": route_id,
            "address": endpoint.get("address"),
            "datatype": datatype,
            "scale": scale,
            "offset": offset,
            **limits,
        }

    if protocol == "bacnet_ip":
        object_type = endpoint.get("object_type")
        instance = endpoint.get("object_instance")

        if object_type == "analog-value":
            return {
                "side": side,
                "label": f"BACnet AV{instance}",
                "kind": "bacnet_write",
                "route_id": route_id,
                "object_type": object_type,
                "instance": instance,
                "min": -1000,
                "max": 10000,
                "step": 0.25,
            }

        if demo and object_type == "analog-input":
            # A real BACnet analog-input is read-only.  In the demo the
            # controlled simulator exposes a sensor setter; label it truthfully.
            return {
                "side": side,
                "label": f"Simulated BACnet AI{instance}",
                "kind": "simulator_analog_input",
                "route_id": route_id,
                "object_type": object_type,
                "instance": instance,
                "min": -1000,
                "max": 10000,
                "step": 0.25,
            }

        return None

    if protocol == "can":
        signal = endpoint.get("signal") or {}
        datatype = signal.get("datatype", "uint16")
        scale = signal.get("scale", 1)
        offset = signal.get("offset", 0)
        limits = _control_range(datatype, scale, offset)

        return {
            "side": side,
            "label": f"CAN 0x{int(endpoint.get('can_id', 0)):X}",
            "kind": "can_frame",
            "route_id": route_id,
            "can_id": endpoint.get("can_id"),
            "can_id_hex": f"0x{int(endpoint.get('can_id', 0)):X}",
            "datatype": datatype,
            "scale": scale,
            "offset": offset,
            **limits,
        }

    return None


def _endpoint_summary(protocol, endpoint):
    if protocol == "modbus_rtu":
        register = endpoint.get("register_type", "register")
        short = {
            "holding_register": "HR",
            "input_register": "IR",
        }.get(register, register)
        return f"{short}{endpoint.get('address')}"

    if protocol == "bacnet_ip":
        return (
            f"{endpoint.get('object_type')} "
            f"{endpoint.get('object_instance')} "
            f"({endpoint.get('property')})"
        )

    if protocol == "can":
        signal = endpoint.get("signal") or {}
        return (
            f"CAN 0x{int(endpoint.get('can_id', 0)):X} "
            f"({endpoint.get('frame_format', 'standard')}, "
            f"{signal.get('datatype')}, byte {signal.get('byte_offset', 0)})"
        )

    return str(endpoint)


def _writable(protocol, endpoint):
    if protocol == "modbus_rtu":
        return endpoint.get("register_type") == "holding_register"

    if protocol == "bacnet_ip":
        return endpoint.get("object_type") == "analog-value"

    if protocol == "can":
        return True

    return False


def build_endpoint_definition(config, endpoint, side, route_id, demo=False):
    """Describe one configured endpoint without interpreting its value."""

    device_name = endpoint.get("device")
    device = config["devices"][device_name]
    connection_name = device["connection"]
    connection = config["connections"][connection_name]
    protocol = connection["protocol"]

    datatype, scale, offset = _endpoint_numbers(endpoint)

    definition = {
        "side": side,
        "protocol": protocol,
        "protocol_label": PROTOCOL_LABELS.get(protocol, protocol),
        "device": device_name,
        "connection": connection_name,
        "summary": _endpoint_summary(protocol, endpoint),
        "datatype": datatype,
        "scale": scale,
        "offset": offset,
        "writable": _writable(protocol, endpoint),
        "endpoint": deepcopy(endpoint),
    }

    control = _control_for(side, route_id, endpoint, protocol, demo)
    if control is not None:
        definition["control"] = control

    return definition


def build_route_definitions(config, route_order=None, demo=False):
    """Build ordered route definitions from a validated gateway config."""

    if route_order is None:
        route_order = list(config.get("routes", {}).keys())

    definitions = []
    routes = config["routes"]

    for route_id in route_order:
        if route_id not in routes:
            raise KeyError(f"Configured route is missing: {route_id}")

        route = routes[route_id]
        source = build_endpoint_definition(
            config,
            route["source"],
            "source",
            route_id,
            demo=demo,
        )
        destination = build_endpoint_definition(
            config,
            route["destination"],
            "destination",
            route_id,
            demo=demo,
        )

        direction = route.get("direction", "one_way")
        separator = "↔" if direction == "bidirectional" else "→"

        source_datatype, source_scale, source_offset = _endpoint_numbers(
            route["source"]
        )
        dest_datatype, dest_scale, dest_offset = _endpoint_numbers(
            route["destination"]
        )

        # Only a real source may be driven by the demo.  A one-way route has
        # exactly one source, so offering its destination as a "source"
        # control would be misleading.
        if direction != "bidirectional":
            destination.pop("control", None)

        controls = []
        if "control" in source:
            controls.append(source.pop("control"))
        if "control" in destination:
            controls.append(destination.pop("control"))

        pairing = DEMO_ROUTE_PAIRINGS.get(
            route_id,
            f"{source['protocol_label']} {separator} "
            f"{destination['protocol_label']}",
        )

        definitions.append(
            {
                "id": route_id,
                "name": DEMO_ROUTE_NAMES.get(route_id, route_id),
                "pairing": pairing,
                "direction": direction,
                "source": source,
                "destination": destination,
                "conversion": {
                    "source": _conversion_expression(
                        source_datatype,
                        source_scale,
                        source_offset,
                    ),
                    "destination": _conversion_expression(
                        dest_datatype,
                        dest_scale,
                        dest_offset,
                    ),
                    "summary": (
                        f"{_conversion_expression(source_datatype, source_scale, source_offset)}"
                        f" → "
                        f"{_conversion_expression(dest_datatype, dest_scale, dest_offset)}"
                    ),
                },
                "controls": controls,
            }
        )

    return definitions


def route_lookup(definitions):
    return {definition["id"]: definition for definition in definitions}
