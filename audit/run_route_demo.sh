#!/usr/bin/env bash
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ -x .venv/bin/python ]]; then
    PYTHON=.venv/bin/python
else
    PYTHON=python3
fi

export CAN_TRANSPORT="${CAN_TRANSPORT:-auto}"
"$PYTHON" -B audit/harness/route_integration_audit.py "$@" 2>&1 \
    | tee "$ROOT/audit/evidence/11_routes_console.log"
exit "${PIPESTATUS[0]}"
