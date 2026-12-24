#!/bin/zsh
set -eu
# Allow the launcher to finish if its Terminal window is closed during startup.
trap '' HUP
cd "${0:A:h}"
export FRAME_STANDALONE=1
source ./bootstrap.zsh
mode=--open
case "${1:-}" in
  --background) mode=--background ;;
  --open|'') ;;
  *) print -u2 '用法：启动画布.command [--background]' ; exit 2 ;;
esac
if ! "$FRAME_PYTHON" -B -c "from PIL import Image" 2>/dev/null; then
  print '首次打开画布将安装 Pillow 到项目的 .venv，完整生成依赖请双击「安装环境.command」。'
  "$FRAME_PYTHON" -B manage.py install --ui-only
  FRAME_PYTHON="$PWD/.venv/bin/python"
fi
exec "$FRAME_PYTHON" -B server.py "$mode"
