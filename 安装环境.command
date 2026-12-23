#!/bin/zsh
set -eu
cd "${0:A:h}"
source ./bootstrap.zsh install
"$FRAME_PYTHON" -B manage.py install "$@"
exec .venv/bin/python -B manage.py models --plan
