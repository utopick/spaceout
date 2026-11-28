#!/bin/zsh
# Double-click to open Space Out. Close this window to stop it.
cd "$(dirname "$0")"
PY=$(command -v python3 || echo /opt/homebrew/bin/python3)
exec "$PY" server.py
