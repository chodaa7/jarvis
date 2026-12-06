#!/usr/bin/env python3
"""
Jarvis Wake Relay - radi na starom Android telefonu (Xiaomi) u aplikaciji Termux.

Telefon stoji kod kuće na punjaču i Wi-Fi-ju. Kad na iPhone-u pritisneš "Turn on PC",
iPhone preko Tailscale-a (radi i na mobilnim podacima) javi ovom programu, a on pošalje
Wake-on-LAN "magic packet" PC-ju preko kućne mreže.

Pokretanje (u Termux-u):   python jarvis_wake_relay.py
QR kod za iPhone:          python jarvis_wake_relay.py --qr
"""
import hmac
import json
import os
import re
import secrets
import socket
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("JARVIS_RELAY_PORT", "8766"))
TOKEN_FILE = os.path.expanduser("~/.jarvis_wake_token")
CONFIG_FILE = os.path.expanduser("~/.jarvis_wake_config.json")   # zapamćen MAC / broadcast PC-ja
WOL_PORTS = (9, 7)


def log(msg: str):
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


def load_token() -> str:
    try:
        with open(TOKEN_FILE) as f:
            tok = f.read().strip()
    except OSError:
        tok = ""
    if len(tok) < 16:
        tok = secrets.token_urlsafe(18)
        fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(tok + "\n")
    return tok


def load_config() -> dict:
    try:
        with open(CONFIG_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_config(cfg: dict):
    try:
        with open(CONFIG_FILE, "w") as f:
            json.dump(cfg, f)
    except OSError:
        pass


def clean_mac(mac: str):
    hexs = re.sub(r"[^0-9a-fA-F]", "", mac or "")
    return hexs.lower() if len(hexs) == 12 else None


def magic_packet(mac_hex: str) -> bytes:
    return b"\xff" * 6 + bytes.fromhex(mac_hex) * 16


def local_ip(target: str) -> str:
    """IP adresa ovog telefona na mreži preko koje se ide ka 'target'."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((target, 80))
            return s.getsockname()[0]
    except OSError:
        return ""


def lan_broadcast() -> str:
    ip = local_ip("1.1.1.1")
    if ip and not ip.startswith("100."):   # 100.x je Tailscale, ne kućna mreža
        return ".".join(ip.split(".")[:3] + ["255"])
    return ""


def send_wol(mac_hex: str, broadcast: str = "") -> list:
    pkt = magic_packet(mac_hex)
    targets = []
    for t in (broadcast, lan_broadcast(), "255.255.255.255"):
        if t and t not in targets:
            targets.append(t)
    sent = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for _ in range(3):  # 3 puta, za svaki slučaj
            for t in targets:
                for p in WOL_PORTS:
                    try:
                        s.sendto(pkt, (t, p))
                        if f"{t}:{p}" not in sent:
                            sent.append(f"{t}:{p}")
                    except OSError as e:
                        log(f"  ne mogu na {t}:{p} ({e})")
            time.sleep(0.2)
    return sent


TOKEN = ""


class Handler(BaseHTTPRequestHandler):
    server_version = "JarvisWakeRelay"
    sys_version = ""

    def log_message(self, *args):
        pass

    def _send(self, code: int, obj: dict):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _authed(self) -> bool:
        auth = self.headers.get("Authorization", "")
        tok = auth[7:] if auth.lower().startswith("bearer ") else ""
        return hmac.compare_digest(tok.strip().encode(), TOKEN.encode())

    def do_GET(self):
        if self.path.split("?")[0] == "/ping":
            ok = self._authed()
            return self._send(200 if ok else 401, {"ok": ok, "service": "jarvis-wake-relay"})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path.split("?")[0] != "/wake":
            return self._send(404, {"error": "not found"})
        if not self._authed():
            log(f"Odbijen zahtev sa {self.client_address[0]} (pogrešan token)")
            time.sleep(0.5)
            return self._send(401, {"error": "wrong token"})
        try:
            n = min(int(self.headers.get("Content-Length") or 0), 2048)
            data = json.loads(self.rfile.read(n) or b"{}")
        except (ValueError, TypeError):
            data = {}
        cfg = load_config()
        mac = clean_mac(str(data.get("mac") or "")) or clean_mac(cfg.get("mac", ""))
        broadcast = str(data.get("broadcast") or cfg.get("broadcast") or "")
        if broadcast and not re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", broadcast):
            broadcast = ""
        if not mac:
            return self._send(400, {"error": "PC MAC address is missing"})
        if data.get("mac"):
            save_config({"mac": mac, "broadcast": broadcast})
        sent = send_wol(mac, broadcast)
        log(f"Wake-on-LAN -> {mac} preko {', '.join(sent) or 'NIŠTA'} (zahtev sa {self.client_address[0]})")
        if not sent:
            return self._send(500, {"error": "could not send the wake packet"})
        self._send(200, {"ok": True, "sent": sent})


def print_qr():
    token = load_token()
    ts_ip = local_ip("100.100.100.100")  # Tailscale (MagicDNS) adresa -> vraća naš 100.x IP
    if not ts_ip.startswith("100."):
        print("\nTailscale nije uključen na ovom telefonu. Uključi Tailscale aplikaciju pa pokreni ponovo.\n")
        ts_ip = input("Ili upiši Tailscale IP ovog telefona (100.x.x.x): ").strip()
    url = "jarvis://setup?" + urllib.parse.urlencode({"relay": f"{ts_ip}:{PORT}", "relay_token": token})
    print(f"\nRelay: {ts_ip}:{PORT}\n")
    try:
        import qrcode  # pip install qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.make(fit=True)
        qr.print_ascii(invert=True)
        print("\nSkeniraj kamerom iPhone-a i otvori u Jarvis aplikaciji.\n")
    except ImportError:
        print("(za QR kod:  pip install qrcode)\nOtvori ovaj link na iPhone-u:\n" + url + "\n")


def main():
    global TOKEN
    if "--qr" in sys.argv:
        print_qr()
        return
    TOKEN = load_token()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    srv.daemon_threads = True
    ts_ip = local_ip("100.100.100.100")
    log(f"Jarvis Wake Relay radi na portu {PORT}  (Tailscale: {ts_ip if ts_ip.startswith('100.') else 'NIJE UKLJUČEN'})")
    log(f"Kućna mreža: broadcast {lan_broadcast() or '?'}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        log("Gasim.")


if __name__ == "__main__":
    main()
