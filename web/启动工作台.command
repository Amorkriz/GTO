#!/bin/zsh
set -eu
cd -- "$(dirname "$0")/.."
if [[ ! -x .venv/bin/python ]]; then
  print -u2 '首次运行请按 web/README.md 安装 Python 环境，然后再打开工作台。'
  exit 1
fi
exec .venv/bin/python web/server.py --open
