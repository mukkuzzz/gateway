# Bugs and Risks

Findings from the independent audit. No production code was changed. Each item
includes severity, location, observed evidence, impact, and a recommended fix for a
later approved change.

Severity scale: **High** (production blocker), **Medium** (functional/reliability
gap), **Low** (hardening).

---

## B1 — Failed destination write is not retried while the source is unchanged

- **Severity:** High
- **Location:** `route_engine.py:293-299` (updates `last_values`) before
  `route_engine.py:319-320` (`adapter.write`)
- **Observed:** Fault test F1 set BACnet AI1 to `20.555` with Modbus HR3 scale 100.
  The scaled value cannot be represented, so the write failed once. Exactly **1**
  write-failure event was recorded and HR3 stayed at `2000`, even after several
  seconds. The destination updated only after AI1 changed to a representable value
  (`20.5` → HR3 `2050`).
- **Impact:** Any transient destination failure (busy device, full queue, brief
  comms error) leaves the destination stale indefinitely as long as the source does
  not change. This is a classic gateway data-freshness bug.
- **Recommendation:** Update `last_values` only after a successful write, or track a
  separate "last successfully forwarded" value and retry until it matches.

---

## B2 — No automatic reconnection after connection loss

- **Severity:** High
- **Location:** `route_engine.py` (no reconnect loop); `monitoring.reconnect_interval_ms`
  is validated but never read. `gateway.py:50-88` has no monitor.
- **Observed:** Fault tests F2 (BACnet simulator stopped) and F3 (Modbus peer and
  `socat` stopped) both marked the connection down and **never** recovered on their
  own. After restarting the peer and waiting, the adapter still reported
  `connected=False` and the route did not resume. A manual
  `adapter.connect(connection)` immediately restored routing.
- **Impact:** A single peer restart or cable glitch requires operator intervention.
  Unattended industrial deployment is not safe.
- **Recommendation:** Add a supervisor/monitor thread using
  `monitoring.reconnect_interval_ms` to call `connect()` on down connections, with
  backoff and logging. Fault tests already provide a ready-made regression scenario.

---

## B3 — Health monitoring and stale-data detection are not implemented

- **Severity:** High
- **Location:** `config_validator.py:531-556` validates `health_check_interval_ms`
  and `stale_after_ms`; no runtime consumer exists.
- **Observed:** No health-check thread, no stale timestamp tracking, no metric or
  status endpoint. The `monitoring` block has no effect beyond validation.
- **Impact:** Silent data staleness is undetectable. A frozen source or a dead peer
  produces no alarm.
- **Recommendation:** Track last-successful-read/write timestamps per route and
  connection; expose status; log or alarm when `stale_after_ms` is exceeded.

---

## B4 — Partial startup reports success

- **Severity:** Medium
- **Location:** `route_engine.py:127-177` (`connect()` return value ignored;
  returns `bool(self.threads)`), `gateway.py:55-62`
- **Observed:** Fault test F5 started the gateway with a non-existent CAN interface
  (`vcan-does-not-exist`). `engine.start()` returned `True`, the gateway logged
  "running", Modbus was connected, and CAN was down. The process continues in a
  partially functional state with no error exit.
- **Impact:** Orchestrators/supervisors believe the gateway is healthy when a
  protocol is dead. Routes on the dead protocol silently never run.
- **Recommendation:** Distinguish "at least one worker" from "all required
  connections up"; return a structured startup result and fail (or enter an explicit
  degraded state) when a configured connection is required but unavailable.

---

## B5 — Multiple CAN signals in one frame clobber each other

- **Severity:** Medium
- **Location:** `adapters/can_adapter.py:355` (`payload = bytearray(payload_length)`)
  and `:366-370` (only the target slice is written)
- **Observed:** CAN audit wrote a signal at byte offset 0 (`0x1111`) then a second
  signal at byte offset 2 on the same arbitration ID. The second frame was
  `0000....` — the first two bytes were zeroed. Test
  `multi-signal frame clobbering confirmed` passed (confirming the defect).
- **Impact:** If two routes target different signals of the same CAN ID, each write
  erases the other. The validator permits this configuration.
- **Recommendation:** Maintain a per-(connection, CAN ID) shadow payload and merge
  signal writes into it; or explicitly reject multiple writable signals per CAN ID
  in validation. Document the single-signal-per-ID constraint until fixed.

---

## B6 — CAN adapter can remain "connected" after a failed transmission

- **Severity:** Medium
- **Location:** `adapters/can_adapter.py:383-393` (catches only
  `can.CanError`/`OSError`), `:404-411` (`_handle_connection_error`)
- **Observed:** CAN audit shut down the adapter's underlying bus, then wrote. The
  write raised `ValueError: file descriptor cannot be a negative integer (-1)`.
  Because `ValueError` is not caught, `_handle_connection_error` was not called and
  `is_connected("can_bus")` still returned `True`. Test
  `connection marked down after transmission failure` → `connected=True`
  (expected `False`). This was the only adapter-audit failure (33/34).
- **Impact:** A dead bus may be reported healthy, so supervisor logic (once added)
  would not trigger recovery.
- **Recommendation:** Treat any exception from `bus.send`/`bus.recv` as a
  connection-level failure, or validate the bus state. Catch `ValueError` as well as
  `can.CanError`/`OSError`, and mark the connection down before re-raising.

---

## B7 — Validator accepts datatypes the adapters do not implement

- **Severity:** Medium
- **Location:** `config_validator.py:20-28` (`SUPPORTED_DATATYPES` includes
  `uint32`, `int32`, `float`, `real`) vs:
  - `adapters/modbus_adapter.py:27-31` (`uint8`, `uint16`, `int16`)
  - `adapters/can_adapter.py:16-20` (`uint8`, `uint16`, `int16`)
  - `adapters/bacnet_adapter.py:21-26` (`real`, `uint8`, `uint16`, `int16`)
- **Observed:** Config audit cases "Modbus uint32 accepted", "Modbus float
  accepted" were accepted by the validator.
- **Impact:** A config passes startup validation and fails at first route use with
  `NotImplementedError`, potentially mid-production.
- **Recommendation:** Use per-protocol datatype sets in validation and reject
  unsupported combinations at config time. (`int32`/`uint32`/`float` are also
  unsupported for Modbus/CAN; BACnet supports `real` but not `float`/`int32`/`uint32`.)

---

## B8 — CAN `signal.length` is validated but ignored

- **Severity:** Low
- **Location:** `config_validator.py:340-361` vs `adapters/can_adapter.py:176-186`
- **Observed:** Config audit case "CAN signal length inconsistent with datatype"
  was accepted. The adapter derives byte length from `datatype` and never reads
  `signal.length`.
- **Impact:** Misleading configuration; a user can set `length: 4` for a `uint16`
  believing four bytes are used.
- **Recommendation:** Either remove `length` from the schema or require it to match
  the datatype's width and use it in encoding/decoding.

---

## B9 — Validator accepts `NaN` and `infinity`

- **Severity:** Low
- **Location:** `config_validator.py:88-92` (`require_number` checks only
  `type(value) in (int, float)`)
- **Observed:** Config audit cases "NaN scale" and "infinite scale" were accepted.
  Adapters later reject non-finite values (`math.isfinite` checks in all three).
- **Impact:** Config passes validation then fails at runtime; inconsistent failure
  point.
- **Recommendation:** Add `math.isfinite(value)` to `require_number`.

---

## B10 — Non-mapping `routes`/`connections` raise `AttributeError`

- **Severity:** Low
- **Location:** `config_validator.py:579-600`
- **Observed:** Config audit cases "routes section is a list" and "connections
  section is a list" produced `AttributeError: 'list' object has no attribute
  'items'` instead of a clean `ConfigurationError`.
- **Impact:** Poor operator experience; callers catching `ConfigurationError` miss
  the error.
- **Recommendation:** Validate that each section is a `dict` before iterating.

---

## B11 — Duplicate destination mappings across routes are accepted

- **Severity:** Medium
- **Location:** `config_validator.py` (no uniqueness check across routes)
- **Observed:** Config audit case "duplicate destination mapping across routes" was
  accepted.
- **Impact:** Two routes writing the same register/object/CAN signal race; the
  result is order-dependent. Combined with B5, CAN is especially fragile.
- **Recommendation:** Detect duplicate `(protocol, device, address/object/can_id+
  offset)` destinations and either reject or require an explicit owner/priority.

---

## B12 — Logging configuration is ignored at runtime

- **Severity:** Medium
- **Location:** `gateway.py:14-17` (`logging.basicConfig(level=INFO, ...)` fixed);
  `config.logging.file`, `level`, `max_bytes`, `backup_count` are never applied.
- **Observed:** All audit runs logged to the console regardless of the configured
  file. No rotating file handler is created.
- **Impact:** Production has no persistent or rotated logs, contrary to the config
  and README.
- **Recommendation:** Configure a `RotatingFileHandler` from the validated logging
  section, and set root/module levels from `logging.level`.

---

## B13 — Bidirectional routes suppress the initial value on each side

- **Severity:** Low (design behaviour, document it)
- **Location:** `route_engine.py:281-291`
- **Observed:** For bidirectional routes the first observed value on each side sets
  a baseline and returns without writing the other side. Only subsequent changes are
  forwarded.
- **Impact:** If the two sides differ at startup, the first discrepancy is not
  reconciled until one side changes. This avoids a startup write storm but can leave
  endpoints out of sync.
- **Recommendation:** Document the rule; optionally reconcile initial values with an
  explicit startup policy.

---

## B14 — Single-slot echo suppression can lose an update under rapid bidirectional changes

- **Severity:** Low
- **Location:** `route_engine.py:301-317` and `:331-340`
- **Observed:** `pending_echoes[destination_key]` holds one expected value. If the
  source changes twice before the echo returns, the earlier expectation is
  overwritten. Reasoning from code; not reproduced under load in this audit.
- **Impact:** Possible stale suppression or a brief extra write under fast
  conflicting traffic; covered only lightly by the R5 echo test.
- **Recommendation:** Use a small bounded queue/set of pending echoes with
  timestamps, or compare against last-written values per endpoint.

---

## B15 — Shutdown join timeout may be shorter than an in-flight BACnet call

- **Severity:** Low
- **Location:** `route_engine.py:354-355` (2 s join) vs
  `bacnet_adapter.py:341-344` (read can block for `request_timeout + 2`, default 7 s)
- **Observed:** Fault test F4 stopped in 0.15 s with no surviving threads, but no
  BACnet request was in flight. The default `request_timeout` is 5 s.
- **Impact:** A shutdown during a slow BACnet read can leave a daemon worker running
  briefly past `stop()`; process exit still terminates it.
- **Recommendation:** Join with a timeout derived from the configured request
  timeout, or cancel in-flight futures on stop.

---

## B16 — `monitoring` and `conflict_policy` are declarative only

- **Severity:** Low
- **Location:** `config_validator.py:531-556`, `:493-497`
- **Observed:** `health_check_interval_ms`, `stale_after_ms`, and
  `reconnect_interval_ms` have no consumer. `conflict_policy: last_received_wins`
  is required for bidirectional routes but the engine's behaviour is implicit and
  not configurable.
- **Impact:** Configuration implies capabilities that do not exist.
- **Recommendation:** Implement or remove these settings; make the conflict policy
  an explicit engine parameter.

---

## Environment / Test Limitations (not code defects)

- **Physical media not tested.** Modbus used a `socat` PTY, BACnet used loopback
  UDP, CAN used `vcan0`. Timing, EMI, termination, and real network topology are
  unverified.
- **OS-level CAN link failure not injected.** `ip link set vcan0 down` returned
  `Operation not permitted` and `sudo -n` required a password. CAN failure was
  injected at the bus-object level instead (see B6).
- **24-hour soak not run.** Only a controlled 30-minute soak was executed.

---

## Defect Count

| Severity | Count |
|---|---:|
| High | 3 (B1, B2, B3) |
| Medium | 6 (B4, B5, B6, B7, B11, B12) |
| Low | 7 (B8, B9, B10, B13, B14, B15, B16) |
| **Total** | **16** |
