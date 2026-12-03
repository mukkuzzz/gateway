
from pymodbus.client import ModbusTcpClient

HOST = "127.0.0.1"
PORT = 5020
DEVICE_ID = 1

client = ModbusTcpClient(HOST, port=PORT)

try:
    if not client.connect():
        raise ConnectionError("Could not connect to Modbus simulator")

    print("Connected to Modbus simulator!")

    # Read four holding registers
    result = client.read_holding_registers(
        address=0,
        count=4,
        device_id=DEVICE_ID,
    )

    if result.isError():
        print("Holding register read failed:", result)
    else:
        values = result.registers

        print("\nHolding Registers:")
        print(f"HR0 Temperature: {values[0] / 100:.2f} °C")
        print(f"HR1 Pressure:    {values[1] / 100:.2f} kPa")
        print(f"HR2 Motor Speed: {values[2]} RPM")
        print(f"HR3 Setpoint:    {values[3] / 100:.2f} °C")

        # Test writing to HR3 (Setpoint)
    print("\nTesting Modbus write...")

    write_result = client.write_register(
        address=3,
        value=3000,
        device_id=DEVICE_ID,
    )

    if write_result.isError():
        print("Write failed:", write_result)
    else:
        print("Successfully wrote 3000 to HR3")

        read_back = client.read_holding_registers(
            address=3,
            count=1,
            device_id=DEVICE_ID,
        )

        if read_back.isError():
            print("Read-back failed:", read_back)
        else:
            print(f"HR3 Setpoint: {read_back.registers[0] / 100:.2f} °C")
    print("\nTesting read-only protection...")

    result = client.write_register(
        address=0,
        value=9999,
        device_id=DEVICE_ID,
    )

    if result.isError():
        print("PASS: HR0 rejected write")
    else:
        print("FAIL: HR0 accepted write")

    # Read two coils
    result = client.read_coils(
        address=0,
        count=2,
        device_id=DEVICE_ID,
    )

    if result.isError():
        print("\nCoil read failed:", result)
    else:
        print("\nCoils:")
        print(f"C0 Alarm:  {'ON' if result.bits[0] else 'OFF'}")
        print(f"C1 Online: {'ON' if result.bits[1] else 'OFF'}")

finally:
    client.close()
    print("\nConnection closed.")
