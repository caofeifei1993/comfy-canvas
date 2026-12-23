# All callers cd to the checkout before sourcing this file.
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
unset PYTHONHOME PYTHONPATH
export PYTHONNOUSERSITE=1
frame_python() {
  local candidate
  for candidate in "$PWD/.venv/bin/python" "$HOME/ComfyUI-Installs/ComfyUI/standalone-env/bin/python" \
    python3.13 python3.12 python3.11 python3; do
    if command -v "$candidate" >/dev/null && "$candidate" -B -c \
      'import sys; sys.exit(not ((3, 11) <= sys.version_info[:2] <= (3, 13)))' 2>/dev/null; then
      FRAME_PYTHON="$candidate"
      return 0
    fi
  done
  if command -v uv >/dev/null; then
    FRAME_PYTHON="$(uv python find --no-python-downloads 3.13 2>/dev/null)" && return 0
  fi
  return 1
}
if ! frame_python; then
  if [[ "${1:-}" == install ]] && command -v brew >/dev/null; then
    brew install python@3.13
  elif [[ "${1:-}" == install ]] && command -v uv >/dev/null; then
    uv python install 3.13
  fi
  if ! frame_python; then
    print -u2 '需要 Python 3.11–3.13。请从 python.org 安装 3.13，或安装 Homebrew 后双击「安装环境.command」。'
    exit 1
  fi
fi
