#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
if [[ ! -s .runtime/launcher.pid ]]; then echo "No active launcher"; exit 0; fi
pid=$(cat .runtime/launcher.pid)
[[ "$pid" =~ ^[1-9][0-9]*$ ]] || exit 1
[[ "$(ps -ww -p "$pid" -o command=)" == *" $PWD/scripts/launch.py" ]] || { echo "Unverified process. No signal sent."; exit 1; }
kill -TERM "$pid"
