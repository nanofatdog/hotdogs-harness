#!/usr/bin/env bash
# hotdogs-harness — easiest way to run.
#
#   ./run.sh              -> start the web UI (binds 0.0.0.0 by default = LAN access)
#   ./run.sh run -q "hi"  -> any hd command passes through (one-shot, REPL, doctor, ...)
#
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
cd "$ROOT"
if [ "$#" -eq 0 ]; then
  exec ./hd web
fi
exec ./hd "$@"
