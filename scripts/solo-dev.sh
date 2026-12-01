#!/usr/bin/env bash
set -euo pipefail

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
cd "$ROOT"

uv_install() {
  if [ -d /opt/wheelhouse ]; then
    uv pip install --python .venv/bin/python --no-index --find-links /opt/wheelhouse "$@" 2>/dev/null       || uv pip install --python .venv/bin/python --find-links /opt/wheelhouse "$@"
  else
    uv pip install --python .venv/bin/python "$@"
  fi
}

if [ -f requirements.txt ] || [ -f pyproject.toml ]; then
  if [ ! -x .venv/bin/python ] || ! .venv/bin/python -c 'import sys' >/dev/null 2>&1; then
    rm -rf .venv
    if command -v uv >/dev/null 2>&1; then
      uv venv --clear --python 3.12 .venv 2>/dev/null || uv venv --clear .venv
    elif command -v python3.12 >/dev/null 2>&1; then
      python3.12 -m venv --clear .venv
    else
      curl -LsSf https://astral.sh/uv/install.sh | sh
      export PATH="$HOME/.local/bin:$PATH"
      uv venv --clear --python 3.12 .venv 2>/dev/null || uv venv --clear .venv
    fi
    if command -v uv >/dev/null 2>&1; then
      if [ -f requirements.txt ]; then
        uv_install -r requirements.txt
        if [ -f pyproject.toml ] && grep -q '^\[build-system\]' pyproject.toml; then
          uv_install --no-deps -e . || true
        fi
      elif [ -f pyproject.toml ] && grep -q '^\[build-system\]' pyproject.toml; then
        uv_install -e .
      fi
    else
      .venv/bin/python -m pip install --upgrade pip
      if [ -f requirements.txt ]; then
        .venv/bin/python -m pip install -r requirements.txt
        if [ -f pyproject.toml ] && grep -q '^\[build-system\]' pyproject.toml; then
          .venv/bin/python -m pip install --no-deps -e . || true
        fi
      elif [ -f pyproject.toml ] && grep -q '^\[build-system\]' pyproject.toml; then
        .venv/bin/python -m pip install -e .
      fi
    fi
  fi
  printf '本地 Python 环境已就绪：%s\n' "$ROOT/.venv"
fi

if [ -f package.json ] && [ ! -d node_modules ]; then
  if [ -f package-lock.json ]; then
    npm ci
  else
    npm install
  fi
fi
