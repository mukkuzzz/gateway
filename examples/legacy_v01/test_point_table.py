
from point_table import create_default_table

table = create_default_table()

print("INITIAL POINT TABLE")
print(table.snapshot())

print("\nUpdating temperature from Modbus...")
table.update("temperature", 32.5, "modbus")

print("Temperature:", table.get("temperature"))

print("\nWriting setpoint from BACnet...")
table.write("setpoint", 30.0, "bacnet")

print("Setpoint:", table.get("setpoint"))

print("\nTesting read-only protection...")
try:
    table.write("temperature", 40.0, "test")
except PermissionError as error:
    print("Correctly rejected:", error)

print("\nFINAL POINT TABLE")
print(table.snapshot())
