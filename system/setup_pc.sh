#!/usr/bin/env bash
# =====================================================================
#  Jarvis - podešavanje PC-ja (Ubuntu) za paljenje sa telefona
#   1) Wake-on-LAN (paljenje preko mreže)
#   2) GRUB: posle paljenja uvek podigne Ubuntu (Windows i dalje biraš ručno u meniju)
#   3) Ollama i ydotoold se pale sami
#   4) automatska prijava (inače PC stane na ekranu za lozinku)
#   5) Jarvis se sam pokreće posle prijave
#  Pokretanje:  bash setup_pc.sh      (pre svake izmene te pita)
# =====================================================================
set -u
JARVIS_DIR="$HOME/jarvis"
SCRIPT_NAME="assistant.py"
USER="${USER:-$(id -un)}"

ask() {
    local a
    read -rp "$1 [d/n] " a
    [[ "$a" =~ ^[dDyY] ]]
}

echo
echo "== 1. Wake-on-LAN =="
IFACE=$(ip route show default 2>/dev/null | awk '{for (i = 1; i <= NF; i++) if ($i == "dev") { print $(i + 1); exit }}')
if [ -z "$IFACE" ]; then
    echo "Nema mrežne veze - preskačem."
else
    MAC=$(cat "/sys/class/net/$IFACE/address" 2>/dev/null)
    CON=$(nmcli -g GENERAL.CONNECTION device show "$IFACE" 2>/dev/null)
    echo "Mrežna kartica: $IFACE   MAC: $MAC   veza: ${CON:-?}"
    if [ -d "/sys/class/net/$IFACE/wireless" ]; then
        echo "UPOZORENJE: $IFACE je Wi-Fi. Wake-on-LAN skoro uvek radi samo preko kabla (Ethernet)."
    elif [ -n "$CON" ] && ask "Uključi Wake-on-LAN na vezi '$CON'?"; then
        if sudo nmcli connection modify "$CON" 802-3-ethernet.wake-on-lan magic; then
            echo "OK: Wake-on-LAN uključen."
        fi
    fi
    command -v ethtool >/dev/null 2>&1 || sudo apt install -y ethtool
    echo "Trenutno stanje kartice (treba 'Wake-on: g'; posle restarta sigurno važi):"
    sudo ethtool "$IFACE" 2>/dev/null | grep -i "wake-on" || echo "  (ne mogu da pročitam)"
fi

echo
echo "== 2. Da se posle paljenja podigne Ubuntu =="
grep -E '^GRUB_(DEFAULT|TIMEOUT|TIMEOUT_STYLE|SAVEDEFAULT)=' /etc/default/grub
echo "Prvi unosi u GRUB meniju:"
sudo awk -F"'" '/^menuentry /{ print "  " ++n ". " $2 } n >= 4 { exit }' /boot/grub/grub.cfg 2>/dev/null
if ask "Postavi PRVI unos (Ubuntu) kao podrazumevani, uz 5 s menija za izbor Windows-a?"; then
    sudo cp /etc/default/grub /etc/default/grub.bak-jarvis
    sudo sed -i -E 's/^GRUB_DEFAULT=.*/GRUB_DEFAULT=0/' /etc/default/grub
    sudo sed -i -E 's/^GRUB_SAVEDEFAULT=/#GRUB_SAVEDEFAULT=/' /etc/default/grub
    sudo sed -i -E 's/^GRUB_TIMEOUT=.*/GRUB_TIMEOUT=5/' /etc/default/grub
    if grep -q '^GRUB_TIMEOUT_STYLE=' /etc/default/grub; then
        sudo sed -i -E 's/^GRUB_TIMEOUT_STYLE=.*/GRUB_TIMEOUT_STYLE=menu/' /etc/default/grub
    else
        echo 'GRUB_TIMEOUT_STYLE=menu' | sudo tee -a /etc/default/grub >/dev/null
    fi
    sudo update-grub && echo "OK: Ubuntu je podrazumevani (stara podešavanja: /etc/default/grub.bak-jarvis)."
fi

echo
echo "== 3. Ollama i ydotoold da se pale sami =="
if systemctl cat ollama.service >/dev/null 2>&1; then
    sudo systemctl enable --now ollama && echo "OK: ollama"
else
    echo "Ollama servis ne postoji - instaliraj Ollamu sa ollama.com."
fi
YDOTOOLD=$(command -v ydotoold || true)
if [ -z "$YDOTOOLD" ]; then
    echo "ydotoold nije instaliran:  sudo apt install ydotool"
else
    if ! systemctl cat ydotoold.service >/dev/null 2>&1; then
        sudo tee /etc/systemd/system/ydotoold.service >/dev/null <<EOF
[Unit]
Description=ydotool daemon za Jarvisa

[Service]
ExecStart=$YDOTOOLD --socket-path=/tmp/.ydotool_socket --socket-own=$(id -u):$(id -g)
Restart=always

[Install]
WantedBy=multi-user.target
EOF
        sudo systemctl daemon-reload
    fi
    sudo systemctl enable --now ydotoold && echo "OK: ydotoold"
fi

echo
echo "== 4. Automatska prijava =="
echo "Bez nje PC posle paljenja čeka lozinku i Jarvis se ne pokrene."
LOCK_AFTER_START=0
if ask "Uključi automatsku prijavu za korisnika '$USER'?"; then
    CONF=/etc/gdm3/custom.conf
    sudo cp "$CONF" "$CONF.bak-jarvis"
    if grep -qE '^#?[[:space:]]*AutomaticLoginEnable[[:space:]]*=' "$CONF"; then
        sudo sed -i -E 's/^#?[[:space:]]*AutomaticLoginEnable[[:space:]]*=.*/AutomaticLoginEnable=true/' "$CONF"
    else
        sudo sed -i '/^\[daemon\]/a AutomaticLoginEnable=true' "$CONF"
    fi
    if grep -qE '^#?[[:space:]]*AutomaticLogin[[:space:]]*=' "$CONF"; then
        sudo sed -i -E "s/^#?[[:space:]]*AutomaticLogin[[:space:]]*=.*/AutomaticLogin=$USER/" "$CONF"
    else
        sudo sed -i "/^\[daemon\]/a AutomaticLogin=$USER" "$CONF"
    fi
    echo "OK: automatska prijava uključena (staro: $CONF.bak-jarvis)."
    if ask "Odmah zaključaj ekran kad se Jarvis pokrene? (bezbednije; sa telefona otključaš dugmetom 'Unlock')"; then
        LOCK_AFTER_START=1
    fi
fi

echo
echo "== 5. Jarvis se sam pokreće posle prijave =="
mkdir -p "$JARVIS_DIR" "$HOME/.config/autostart"
cat > "$JARVIS_DIR/start_jarvis.sh" <<EOF
#!/usr/bin/env bash
# Pokreće Jarvisa posle prijave (autostart). Log: ~/jarvis/jarvis.log
LOCK_AFTER_START=$LOCK_AFTER_START
cd "\$HOME/jarvis" || exit 1
LOG="\$HOME/jarvis/jarvis.log"
if [ -f "\$LOG" ] && [ "\$(stat -c%s "\$LOG")" -gt 5000000 ]; then mv "\$LOG" "\$LOG.old"; fi
sleep 5   # sačekaj da se zvuk i mreža podignu
if [ "\$LOCK_AFTER_START" = 1 ]; then (sleep 20; loginctl lock-session) & fi
source venv/bin/activate
exec python -u $SCRIPT_NAME >> "\$LOG" 2>&1
EOF
chmod +x "$JARVIS_DIR/start_jarvis.sh"
cat > "$HOME/.config/autostart/jarvis.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Jarvis
Comment=Glasovni asistent
Exec=$JARVIS_DIR/start_jarvis.sh
X-GNOME-Autostart-enabled=true
X-GNOME-Autostart-Delay=3
NoDisplay=true
EOF
echo "OK: Jarvis će se sam pokretati. Log uživo:  tail -f ~/jarvis/jarvis.log"

echo
echo "== Ostalo uradi ručno (jednom) =="
echo " * BIOS/UEFI: uključi 'Wake on LAN' / 'Power On By PCI-E' / 'Resume by PCI-E Device'"
echo "   i ISKLJUČI 'ErP Ready' (ili 'EuP'). Boot redosled: prvo Ubuntu (GRUB), ne Windows Boot Manager."
echo " * Windows (dual boot): isključi 'Fast startup' (Control Panel > Power Options) i u svojstvima"
echo "   mrežne kartice uključi 'Wake on Magic Packet' - inače PC ugašen iz Windows-a ne reaguje."
echo " * Telefon:  u aplikaciji ručno upiši Tailscale IP PC-ja, port 8765 i token (token preko Taildrop-a, bez QR koda)."
echo
echo "Gotovo. Restartuj PC da proveriš da se Jarvis sam pokrene."
