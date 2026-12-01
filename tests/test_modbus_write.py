
from point_table import create_default_table
from config_validator import load_and_validate_config
from adapters.modbus_adapter import ModbusAdapter

config = load_and_validate_config()
table = create_default_table()
adapter = ModbusAdapter(table, config)

try:
    adapter.connect()

    print("\n--- Testing writable point ---")
    result = adapter.write_point("setpoint", 30.0)
    print("Write result:", result)

    print("\n--- Testing read-only protection ---")
    try:
        adapter.write_point("temperature", 35.0)
    except PermissionError as error:
        print("Correctly rejected:", error)

    print("\n--- Testing invalid register value ---")
    try:
        adapter.write_point("setpoint", 700.0)
    except ValueError as error:
        print("Correctly rejected:", error)

finally:
    adapter.close()
