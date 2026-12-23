#!/usr/bin/env bash
cd "$(dirname "$0")"
exec ./.venv/bin/python -u stark_hud_jarvis.py "$@"
