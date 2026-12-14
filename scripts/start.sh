#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
umask 077
mkdir -p .runtime/home
exec env -i PATH="$PATH" HOME="$PWD/.runtime/home" PYTHONPATH="$PWD:$PWD/AP2/code/sdk/python" "$PWD/.venv/bin/python" "$PWD/scripts/launch.py"
