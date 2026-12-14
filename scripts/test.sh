#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
umask 077
env -i PATH="$PATH" HOME="$PWD/.runtime/test-home" PYTHONPATH="$PWD:$PWD/AP2/code/sdk/python" .venv/bin/python -m pytest -q b2b_poc/tests
node --test b2b_poc/tests/*.mjs
