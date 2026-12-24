#!/bin/zsh
set -eu
cd "${0:A:h}"
if [[ ! -x .venv/bin/python || ! -f .runtime/colab-session.json ]]; then
    print '请先用测试画布在 L4 上部署服务并挂载 Google Drive。此工具不会申请 GPU。'
    exit 1
fi
exec .venv/bin/python -Bu colab_cache.py --sulphur "$@"
