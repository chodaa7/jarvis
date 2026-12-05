#!/usr/bin/env bash
cd "$HOME/jarvis" || exit 1
sleep 5
source venv/bin/activate
exec python -u assistant.py >> "$HOME/jarvis/jarvis.log" 2>&1
