#!/bin/zsh
set -eu
cd "${0:A:h}"
export FRAME_STANDALONE=1
source ./bootstrap.zsh
exec "$FRAME_PYTHON" -B server.py --stop
