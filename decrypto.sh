#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ ! -x .venv/bin/python ]]; then
  printf '%s\n' 'Install first: uv venv --python 3.11 .venv && uv pip sync requirements-api.lock' >&2
  exit 1
fi
exec .venv/bin/python local.py "$@"
