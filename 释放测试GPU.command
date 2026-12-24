#!/bin/zsh
set -eu
cd "${0:A:h}"
if [[ ! -f .runtime/colab-session.json ]]; then
  echo '当前项目没有已登记的 Colab 实例。'
  exit 0
fi
exec .venv/bin/python -Bu colab_deploy.py stop
