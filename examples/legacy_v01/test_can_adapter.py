import logging

from point_table import create_default_table
from config_validator import load_and_validate_config
from adapters.can_adapter import CANAdapter


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)


def main():
    config = load_and_validate_config()
    table = create_default_table(config)

    adapter = CANAdapter(table, config)

    try:
        adapter.connect()

        while True:
            adapter.poll_once(timeout=1.0)

            print("\nCAN POINT TABLE")
            print(table.snapshot())

    except KeyboardInterrupt:
        print("\nStopping CAN adapter")

    finally:
        adapter.close()


if __name__ == "__main__":
    main()
