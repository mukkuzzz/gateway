# Next Steps

Recommended sequence after audit approval. **No fixes were made during this audit.**
Each step lists a concrete acceptance check that can reuse the existing harnesses in
`audit/harness/`.

---

## Priority 0 — Decide the production contract

Before code changes, agree on:

1. **Failure semantics:** if one protocol is down at startup, should the process
   exit, or run in an explicit degraded state? (Current behaviour reports success —
   B4.)
2. **Recovery ownership:** should the gateway reconnect indefinitely, with what
   backoff and alarm threshold? (B2/B3.)
3. **Data freshness:** what happens to a destination when a write fails — retry,
   hold last value, or mark stale? (B1.)
4. **CAN signal model:** one signal per arbitration ID, or multi-signal frames?
   (B5.)
5. **Datatype scope:** implement wider types or reject them in config? (B7.)

These answers change the fixes, so settle them first.

---

## Priority 1 — Production blockers (High)

### 1.1 Implement reconnection and health monitoring (B2, B3)
- Add a monitor thread that uses `monitoring.health_check_interval_ms` and
  `reconnect_interval_ms`.
- Track per-connection `last_ok`, per-route `last_forward`, and expose status.
- Emit a warning when `stale_after_ms` is exceeded.
- **Acceptance:** Fault tests F2 and F3 must recover automatically after the peer
  restarts, with a bounded reconnect time, and the route must resume without a
  manual `connect()`.

### 1.2 Retry failed destination writes (B1)
- Do not advance the "last forwarded" value until `adapter.write` succeeds.
- Optionally add bounded backoff to avoid hammering a failing destination.
- **Acceptance:** In fault test F1, the destination must converge once the value
  becomes representable **without** requiring a source change; transient failures
  must be retried.

### 1.3 Fail or flag partial startup (B4)
- Make `engine.start()` return a structured result (connections up/down, workers
  started).
- Decide exit vs degraded mode per Priority 0.
- **Acceptance:** Fault test F5 must either exit non-zero or expose an explicit
  degraded status; it must not silently report "running".

### 1.4 Apply logging configuration (B12)
- Build a `RotatingFileHandler` from `logging.file`, `level`, `max_bytes`,
  `backup_count`.
- **Acceptance:** Running the gateway writes to the configured file and rotates at
  the configured size.

---

## Priority 2 — Correctness and validation (Medium)

### 2.1 Fix CAN connection-error handling (B6)
- Treat any `bus.send`/`bus.recv` exception as connection loss; catch `ValueError`
  in addition to `can.CanError`/`OSError`.
- **Acceptance:** CAN audit test `connection marked down after transmission failure`
  passes with `connected=False`.

### 2.2 Resolve CAN single-signal clobbering (B5)
- Either keep a per-ID shadow payload and merge writes, or reject multiple writable
  signals per CAN ID at validation.
- **Acceptance:** Two signals written to offsets 0 and 2 of the same ID persist
  simultaneously; the current clobber test should then assert the merged payload.

### 2.3 Tighten config validation (B7, B8, B9, B10, B11)
- Per-protocol datatype allow-lists.
- Match `signal.length` to datatype or remove it.
- Reject `NaN`/`infinity` via `math.isfinite`.
- Reject non-mapping `connections`/`routes`/`devices` with `ConfigurationError`.
- Detect duplicate destinations.
- **Acceptance:** All six `[FAIL]` config-audit rows become `rejected`; the
  validator audit reports 0 gaps.

### 2.4 Harden bidirectional echo handling (B14) and initial sync (B13)
- Replace the single pending-echo slot with a timestamped queue/set.
- Document or implement initial-value reconciliation.
- **Acceptance:** A rapid bidirectional conflict test does not oscillate or drop the
  final value; startup mismatch behaviour is documented.

---

## Priority 3 — Verification and hardening (Low)

### 3.1 Run a 24-hour soak
- The 30-minute soak passed (see `TEST_RESULTS.md`); extend to 24 h with the same
  sampling.
- **Acceptance:** 0 failed route cycles, stable RSS/fd/thread counts, no error
  events beyond injected faults.

### 3.2 Add regression tests to the unit suite
- Convert the fault scenarios (F1–F5) and the six validation gaps into automated
  tests so they cannot regress.
- Keep mock-based tests, but add real-transport integration tests as a separate
  suite/target.

### 3.3 Test remaining pairings
- Add Modbus → BACnet/IP and BACnet/IP → CAN routes to the integration harness.

### 3.4 Physical hardware validation
- RS-485: termination, cable length, EMI, baud-rate matrix, multi-drop.
- CAN: real controller, bus-off recovery, error frames, termination.
- BACnet: routed network, BBMD, firewall, latency.

### 3.5 Shutdown robustness (B15)
- Join workers with a timeout derived from `request_timeout`, and cancel in-flight
  BACnet futures on stop.

### 3.6 Cleanup
- Remove or mark legacy `config_validator_v01.py`, `point_table.py`, and unused sim
  scripts.

---

## Suggested Order of Work

```text
Priority 0 (contract decisions)
   -> 2.3 validation (cheap, prevents bad configs)
   -> 1.2 write retry
   -> 1.1 reconnection + monitoring
   -> 1.3 partial startup
   -> 1.4 logging
   -> 2.1 CAN error state
   -> 2.2 CAN multi-signal (or document constraint)
   -> 2.4 echo hardening
   -> 3.x soak, regression tests, hardware
```

Rationale: validation and write-retry are small and high-value; reconnection and
monitoring are the biggest operational gap but need the failure-semantics decision;
CAN multi-signal is a design choice that may be resolved by documentation rather than
code.

---

## Definition of Done for a Follow-Up Audit

- [ ] All High and Medium defects resolved or explicitly accepted with rationale.
- [ ] Config-validation audit reports **0 gaps**.
- [ ] Fault tests F1–F5 pass with recovery, not just detection.
- [ ] 24-hour soak: 0 failed cycles, stable resources.
- [ ] Physical Modbus/CAN/BACnet hardware exercised.
- [ ] Remaining two protocol pairings verified end-to-end.
- [ ] Reports re-run and updated with new evidence.
