#!/usr/bin/env bash
# 一键启动前后端（Windows Git Bash / macOS / Linux 通用）
set -e
cd "$(dirname "$0")"

if [ -x ".venv/Scripts/python.exe" ]; then
  exec .venv/Scripts/python.exe start.py "$@"
elif [ -x ".venv/bin/python" ]; then
  exec .venv/bin/python start.py "$@"
else
  exec python start.py "$@"
fi
