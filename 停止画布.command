#!/bin/zsh
set -eu
cd "${0:A:h}"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
exec "$HOME/ComfyUI-Installs/ComfyUI/standalone-env/bin/python" -B server.py --stop
