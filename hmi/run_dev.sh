#!/usr/bin/env bash
#
# DEPRECATED compatibility wrapper.
#
# The supported one-command entry point is now:
#   cd hmi && ./app.sh
#
# This wrapper exists only so old muscle memory does not start demo mode.
set -euo pipefail

echo "run_dev.sh is deprecated; use 'cd hmi && ./app.sh' instead." >&2
exec "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/app.sh" "$@"
