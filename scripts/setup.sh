#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
umask 077
command -v uv >/dev/null || { echo "Install uv first"; exit 1; }
if [ ! -e .venv ]; then uv venv --python 3.11 .venv; fi
.venv/bin/python -c 'import sys; assert sys.version_info[:2]==(3,11)'
uv pip sync --python .venv/bin/python requirements.txt
uv pip check --python .venv/bin/python
