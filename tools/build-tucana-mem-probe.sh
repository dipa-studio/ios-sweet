#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
OUT=shim/out/tucana-mem-probe \
PROBE_ASM=shim/tucana_mem_probe.S \
PROBE_C=shim/tucana_mem_probe.c \
PROBE_NAME=tucana-mem-probe \
  bash tools/build-tucana-probe.sh
