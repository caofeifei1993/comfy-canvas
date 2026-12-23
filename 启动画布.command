#!/bin/zsh
set -eu
# Allow the launcher to finish if its Terminal window is closed during startup.
trap '' HUP
cd "${0:A:h}"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
mode=--open
case "${1:-}" in
  --background) mode=--background ;;
  --open|'') ;;
  *) print -u2 '用法：启动画布.command [--background]' ; exit 2 ;;
esac
exec "$HOME/ComfyUI-Installs/ComfyUI/standalone-env/bin/python" -B server.py "$mode"
