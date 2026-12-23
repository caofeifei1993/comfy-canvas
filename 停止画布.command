#!/bin/zsh
set -eu
cd "${0:A:h}"
source ./bootstrap.zsh
exec "$FRAME_PYTHON" -B server.py --stop
