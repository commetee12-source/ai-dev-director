#!/bin/zsh
set -e
cd "${0:A:h}"
exec .venv/bin/python scripts/make_mac_app.py "$@"
