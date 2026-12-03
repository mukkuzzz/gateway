
from copy import deepcopy

from config_validator import (
    load_and_validate_config,
    validate_config,
    ConfigurationError,
)


original = load_and_validate_config()


def test_invalid(name, modify):
    config = deepcopy(original)
    modify(config)

    try:
        validate_config(config)
        print(f"FAIL: {name} was accepted")

    except ConfigurationError as error:
        print(f"PASS: {name} rejected")
        print(f"      Reason: {error}")


# 1. Unsupported CAN encoding
test_invalid(
    "Unsupported CAN encoding",
    lambda c: c["points"]["temperature"]["can"].update(
        encoding="uint16_le"
    ),
)

# 2. Duplicate CAN ID
test_invalid(
    "Duplicate CAN ID",
    lambda c: c["points"]["pressure"]["can"].update(
        id=0x100
    ),
)

# 3. Invalid CAN ID
test_invalid(
    "Invalid CAN ID",
    lambda c: c["points"]["temperature"]["can"].update(
        id=0x800
    ),
)

# 4. Zero scaling factor
test_invalid(
    "Zero CAN scale",
    lambda c: c["points"]["temperature"]["can"].update(
        scale=0
    ),
)

# 5. Duplicate Modbus address
test_invalid(
    "Duplicate Modbus address",
    lambda c: c["points"]["pressure"]["modbus"].update(
        address=0
    ),
)
