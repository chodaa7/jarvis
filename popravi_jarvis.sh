#!/usr/bin/env bash
# Prečica Ctrl+Win+J: digne zvuk ako je pao i ponovo pokrene Jarvisa.
exec 9>"${XDG_RUNTIME_DIR:-/tmp}/popravi_jarvis.lock"
flock -n 9 || exit 0  # već se popravlja (dupli pritisak)
notify-send "Jarvis" "Popravljam, sačekaj oko 15 sekundi..."

audio=(pipewire.service wireplumber.service pipewire-pulse.service)
systemctl --user reset-failed "${audio[@]}" filter-chain.service 2>/dev/null
systemctl --user start "${audio[@]}"
timeout 5 pactl info >/dev/null 2>&1 || systemctl --user restart "${audio[@]}"
systemctl --user start filter-chain.service 2>/dev/null  # bas filter ostane ugašen kad PipeWire padne

pkill -f "[p]ython -u assistant.py"
for _ in {1..10}; do pgrep -f "[p]ython -u assistant.py" >/dev/null || break; sleep 0.3; done
pkill -9 -f "[p]ython -u assistant.py"  # zaglavljen

start=$(stat -c %s "$HOME/jarvis/jarvis.log" 2>/dev/null || echo 0)
# systemd-run: bez tuđeg AppArmor profila, inače Spotify odbija komande
systemd-run --user --collect "$HOME/jarvis/start_jarvis.sh" 9>&-
for _ in {1..60}; do
    if tail -c "+$((start + 1))" "$HOME/jarvis/jarvis.log" | grep -aq "Sistem spreman"; then
        notify-send "Jarvis" "Radi."
        exit 0
    fi
    sleep 1
done
notify-send -u critical "Jarvis" "Nije se pokrenuo. Pogledaj jarvis.log"
exit 1
