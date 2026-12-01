
from unittest.mock import Mock

from point_table import create_default_table
from config_validator import load_and_validate_config
from adapters.modbus_adapter import ModbusAdapter


config = load_and_validate_config()
table = create_default_table()

adapter = ModbusAdapter(table, config)

# Simulate a response containing only 2 registers
fake_response = Mock()
fake_response.isError.return_value = True
adapter.client = Mock()
adapter.client.read_holding_registers.return_value = fake_response

# Mark the adapter as connected for this test
adapter.connected = True

print("BEFORE TEST:")
print(table.snapshot())

print("\nINJECTING MALFORMED RESPONSE...")
adapter.poll_once()

print("\nAFTER TEST:")
print(table.snapshot())

adapter.close()
