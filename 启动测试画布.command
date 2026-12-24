#!/bin/zsh
set -eu
cd "${0:A:h}"
export FRAME_CANVAS_PORT=8798
export FRAME_STANDALONE=1
export FRAME_TEST_UPGRADE=1
export FRAME_SHARED_DIR="$PWD/.runtime/test-shared"
export FRAME_COMFY_DIR="$PWD/.runtime/ComfyUI"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
if [[ ! -x .venv/bin/python ]] || ! .venv/bin/python -B -c "import PIL,colab_cli,requests" 2>/dev/null; then
    if [[ ! -x .venv/bin/python ]]; then
        uv venv --python 3.13 .venv
    fi
    uv pip install --python .venv/bin/python -r requirements-colab.txt
fi
exec .venv/bin/python -B server.py "${1:---open}"
