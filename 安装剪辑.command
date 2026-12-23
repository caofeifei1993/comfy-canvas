#!/bin/zsh
set -eu
cd "${0:A:h}"
source ./bootstrap.zsh
if ! command -v npm >/dev/null || ! command -v node >/dev/null; then
  if command -v brew >/dev/null; then
    brew install node
  else
    print -u2 '请先从 https://nodejs.org 安装 Node.js 22.12 或更高版本，然后重新打开本文件。'
    exit 1
  fi
fi
exec "$FRAME_PYTHON" -B opencut/build.py
