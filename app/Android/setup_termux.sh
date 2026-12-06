#!/data/data/com.termux/files/usr/bin/bash
# Podešava Jarvis Wake Relay na Android telefonu (Termux).
# Pokretanje u Termux-u:  bash setup_termux.sh
set -e
cd "$(dirname "$0")"

echo "== Instaliram Python =="
pkg update -y
pkg install -y python
pip install --quiet qrcode

echo "== Kopiram program =="
cp jarvis_wake_relay.py "$HOME/jarvis_wake_relay.py"

echo "== Automatsko pokretanje posle restarta telefona (treba aplikacija Termux:Boot) =="
mkdir -p "$HOME/.termux/boot"
cat > "$HOME/.termux/boot/jarvis-wake-relay.sh" <<'EOF'
#!/data/data/com.termux/files/usr/bin/bash
termux-wake-lock
sleep 20   # sačekaj Wi-Fi i Tailscale
cd "$HOME"
while true; do
    python "$HOME/jarvis_wake_relay.py" >> "$HOME/jarvis_wake_relay.log" 2>&1
    sleep 5   # ako se ugasi, ponovo ga pokreni
done
EOF
chmod +x "$HOME/.termux/boot/jarvis-wake-relay.sh"

echo
echo "Gotovo. Sledeće:"
echo "  1) Pokreni relay odmah:   bash ~/.termux/boot/jarvis-wake-relay.sh &"
echo "  2) QR kod za iPhone:      python ~/jarvis_wake_relay.py --qr"
echo "  3) Log:                   tail -f ~/jarvis_wake_relay.log"
