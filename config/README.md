# Gateway configuration files

## Authoritative

| File | Status | Used by |
| --- | --- | --- |
| `gateway.yaml` | **AUTHORITATIVE** | `gateway.py` (default) and `hmi/app.sh` / HMI service (explicit path) |

`config/gateway.yaml` is the single source of truth for the Gateway and for the
HMI. The HMI entry point validates it and passes its absolute path to the HMI
service; the service passes the same path to the production `Gateway` class.
There is no discovery and no fallback.

## Deprecated / non-production

These files exist for historical audit/test use. They are **DEPRECATED** for
production and are never loaded by `gateway.py` or by the HMI.

| File | Status | Notes |
| --- | --- | --- |
| `gateway.test.yaml` | DEPRECATED | Test copy that uses `vcan0`. The live HMI rejects `vcan`, so this file must not be used. |
| `gateway.integration.yaml` | DEPRECATED | Audit loopback/PTY fixture used by the audit harness, not a real deployment config. |
| `points.yaml` | DEPRECATED | Legacy v0.1 point schema used by `point_table.py` / `config_validator_v01.py`, not by the current Gateway. |

Do not point the HMI at these files. Do not delete them without approval.
