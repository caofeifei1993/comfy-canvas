#!/bin/zsh
set -eu
cd "${0:A:h}"
if [[ ! -x .venv/bin/python || ! -f .runtime/colab-session.json ]]; then
    print '请先在本测试画布中连接已部署的 L4。此工具不会创建新实例。'
    exit 1
fi
exec .venv/bin/python -Bu colab_cache.py "$@"
