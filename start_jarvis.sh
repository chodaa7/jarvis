#!/usr/bin/env bash
cd "$HOME/jarvis" || exit 1
sleep 5
source venv/bin/activate
# izlaz 1 = Python greška (npr. zvuk još nije spreman) -> probaj ponovo; pkill (143) i normalan izlaz ga gase
for _ in {1..20}; do
    python -u assistant.py >> "$HOME/jarvis/jarvis.log" 2>&1
    code=$?
    [ "$code" -eq 1 ] || exit "$code"
    sleep 5
done
exit 1
