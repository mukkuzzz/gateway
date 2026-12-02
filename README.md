
# Multi-Protocol Industrial Gateway

A multi-protocol industrial gateway designed to enable communication between devices using **Modbus RTU, CAN, and BACnet/IP**.

The gateway receives data from one protocol, interprets it, and transfers it to another protocol through configurable routes. The goal is to simplify integration between industrial devices that use different communication standards.

## Project Overview

Industrial automation systems often contain devices from different manufacturers that communicate using different protocols. These devices cannot always exchange information directly.

This project aims to provide a common gateway that supports:

- Communication with Modbus RTU devices.
- Communication with CAN-based devices.
- Communication with BACnet/IP devices.
- Configurable data routing between protocols.
- Bidirectional data exchange.
- Protocol configuration and address mapping.
- Communication error handling and status monitoring.
- Communication logging.

## Architecture

The gateway uses a route-based architecture consisting of three main concepts.

### 1. Connections

Define the physical or network interfaces used by the gateway.

Examples:
- Modbus RTU serial connection.
- CAN interface.
- BACnet/IP network interface.

### 2. Devices

Represent individual devices connected through those interfaces.

Examples:
- PLC connected through Modbus RTU.
- Motor controller connected through CAN.
- Building controller connected through BACnet/IP.

### 3. Routes

Define how data moves between devices.

Each route specifies:
- Source device and protocol address.
- Destination device and protocol address.
- Data type and conversion parameters.
- Communication direction.

The gateway processes routed data using the following flow:

```text
RECEIVE
   |
   v
DECODE
   |
   v
CONVERT
   |
   v
ENCODE
   |
   v
TRANSMIT
```

## Project Structure

```text
gateway/
│
├── adapters/
│   ├── __init__.py
│   ├── modbus_adapter.py
│   ├── can_adapter.py
│   └── bacnet_adapter.py
│
├── config/
│   └── gateway.yaml
│
├── sim/
│   ├── modbus_slave.py
│   ├── can_node.py
│   ├── bacnet_device.py
│   └── send_can_command.py
│
├── tests/
│
├── gateway.py
├── config_validator.py
├── config_validator_v01.py
├── point_table.py
├── requirements.txt
└── README.md
```

## Configuration

The gateway uses YAML for configuration.

The main configuration file is:

```text
config/gateway.yaml
```

It contains five sections:

| Section | Purpose |
|---|---|
| `connections` | Physical and network interfaces |
| `devices` | Devices connected to each interface |
| `routes` | Data exchange relationships |
| `logging` | Communication log settings |
| `monitoring` | Health checks and communication timeouts |

Example route:

```yaml
routes:
  motor_speed:
    direction: bidirectional

    source:
      device: plc
      register_type: holding_register
      address: 100
      datatype: uint16

    destination:
      device: motor_controller
      can_id: 0x200
      frame_format: standard
      payload_length: 8
```

The complete configuration is maintained in `config/gateway.yaml`.

## Supported Protocols

| Protocol | Purpose | Interface |
|---|---|---|
| Modbus RTU | Industrial device communication | Serial |
| CAN | Controller and embedded device communication | CAN bus |
| BACnet/IP | Building automation communication | Ethernet/IP |

## Data Routing

The gateway is designed to support:

- Modbus RTU → CAN
- CAN → Modbus RTU
- Modbus RTU → BACnet/IP
- BACnet/IP → Modbus RTU
- CAN → BACnet/IP
- BACnet/IP → CAN

Routes can be configured as one-way or bidirectional, depending on the capabilities and permissions of the connected devices.

## Development Environment

The current development prototype uses Python.

### Requirements

- Python 3.10 or newer
- Linux environment
- Serial interface for Modbus RTU
- CAN interface or virtual CAN interface
- Network interface for BACnet/IP

### Installation

Clone the repository and enter the project directory:

```bash
git clone <repository-url>
cd gateway
```

Create a virtual environment:

```bash
python -m venv .venv
```

Activate it:

```bash
source .venv/bin/activate
```

Install dependencies:

```bash
pip install -r requirements.txt
```

## Running the Gateway

Once the configuration and runtime implementation are ready:

```bash
python gateway.py
```

The gateway loads its YAML configuration, initializes the configured connections, and starts processing the configured routes.

## Simulation and Testing

The project includes simulators for development and integration testing.

| Simulator | File |
|---|---|
| Modbus simulator | `sim/modbus_slave.py` |
| CAN simulator | `sim/can_node.py` |
| BACnet simulator | `sim/bacnet_device.py` |

These simulators allow protocol communication to be tested without requiring all physical industrial devices.

## Reliability and Monitoring

The gateway is intended to provide:

- Connection status monitoring.
- Communication error detection.
- Timeout handling.
- Reconnection handling.
- Stale communication detection.
- Communication logs.
- Data-transfer accuracy and response-time evaluation.

## Development Status

### v0.1 — Initial Prototype

- Basic Modbus, CAN, and BACnet communication.
- Protocol adapters.
- Initial point-table architecture.
- Protocol read/write testing.
- Simulator-based integration testing.
- Modbus disconnection and recovery testing.

### v0.2 — Route-Based Architecture

Current development direction:

- YAML-based connection configuration.
- Device definitions.
- Explicit source-to-destination routes.
- One-way and bidirectional routing.
- Protocol-specific endpoint configuration.
- Route validation and runtime implementation.

**Note:** v0.2 is under development. The configuration schema and runtime components must be completed and validated before the new route-based gateway is considered operational.

## Future Work

- Complete route configuration validation.
- Implement the route engine.
- Adapt protocol adapters to the route architecture.
- Implement bidirectional data exchange and loop prevention.
- Improve error handling and communication recovery.
- Measure response time, reliability, and data-transfer accuracy.
- Port the gateway architecture to an STM32-based embedded platform.

## Project Goal

To develop a reliable multi-protocol industrial gateway that enables data exchange between Modbus RTU, CAN, and BACnet/IP devices through configurable routes, providing a foundation for interoperability between heterogeneous industrial automation systems.
