#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
JARVIS - lokalni glasovni asistent (Linux / GNOME / Wayland)

Šta je novo u odnosu na prethodnu verziju:
  * mikrofon stalno otvoren + "pre-roll" (ne seče prvu reč), adaptivni prag šuma
  * small.en model, bez temperature-fallback-a, filter za halucinacije, auto-gain
  * Piper TTS se pušta dok se generiše (nema čekanja na .wav), bez shell-a (sigurnije)
  * Ollama model se zagreva na startu i ostaje u memoriji
  * LANČANE komande: "focus brave start playback fullscreen", "pause spotify and open viber"
  * open/focus/close BILO KOJE instalirane aplikacije (Viber, Steam, Settings...) preko .desktop fajlova
  * minimize / maximize / show desktop, fullscreen (video ili prozor), exit fullscreen
  * tabovi za Firefox i Brave: new/next/previous tab, tab 3, reopen tab, reload, back/forward
  * volume 50 percent, seek (forward 30 seconds), tajmer, podsetnik, vreme/datum,
    screenshot, zaključavanje ekrana, "stop listening" / wake word
"""

import av

_orig_av_open = av.open


def _patched_av_open(*args, **kwargs):
    kwargs.pop("metadata_errors", None)
    return _orig_av_open(*args, **kwargs)


av.open = _patched_av_open

import base64
import fcntl
import sys
import hmac
import ipaddress
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import difflib
import ast
import functools
import math
import socket
import unicodedata
from concurrent.futures import ThreadPoolExecutor
import glob
import json
import os
import queue
import re
import shlex
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Optional

import numpy as np
import sounddevice as sd
from faster_whisper import WhisperModel

DEVNULL = subprocess.DEVNULL

# =====================================================================
# KONFIGURACIJA
# =====================================================================
BASE_DIR = os.path.expanduser("~/jarvis")
PIPER_BIN = os.path.join(BASE_DIR, "piper/piper")
PIPER_MODEL = os.path.join(BASE_DIR, "piper/en_US-lessac-medium.onnx")
CACHE_FILE = os.path.join(BASE_DIR, "tracks_cache.json")
OUT_WAV = "/tmp/jarvis_out.wav"
YDOTOOL_SOCKET = "/tmp/.ydotool_socket"

# --- Prepoznavanje govora ---
# "small.en" je precizniji od "small" za engleski, a iste brzine.
# Brže (malo slabije): "distil-small.en" ili "base.en". Preciznije (sporije): "medium.en".
STT_MODEL = "small.en"
STT_DEVICE = "cpu"          # "cuda" ako imaš NVIDIA GPU + CUDA
STT_COMPUTE = "int8"        # na GPU: "float16"
STT_THREADS = 8
STT_BEAM = 3                # 1 = najbrže, 3 = tačnije prepoznavanje (malo sporije), 5 = najtačnije

SAMPLE_RATE = 16000
CHUNK_SEC = 0.03            # veličina jednog audio komada
SILENCE_DURATION = 0.55     # koliko tišine = kraj rečenice (manje = brže, ali može da preseče spore rečenice)
EARLY_STT_SEC = 0.2         # posle ovoliko tišine Whisper već kreće, dok još čekamo da li je rečenica gotova
PRE_ROLL_SEC = 0.35         # koliko zvuka PRE početka govora čuvamo (da ne seče prvu reč)
MAX_UTTERANCE_SEC = 12
MIN_SPEECH_SEC = 0.2        # kraće od ovoga = klik/šum, ignoriši
MIN_NOISE_FLOOR = 0.012
MIC_STALL_SEC = 3.0         # ako mikrofon ovoliko ne pošalje zvuk -> stream je pukao, otvori ga ponovo

# --- LLM (Ollama) ---
OLLAMA_URL = "http://localhost:11434"
LLM_MODEL = "jarvis-ai3"     # Qwen3 8B iz Modelfile.ai3 (rezerva: "jarvis-ai2" = Qwen2.5 7B iz Modelfile)
LLM_KEEP_ALIVE = "10m"      # posle ovoliko bez AI pitanja model oslobađa ~5 GB grafičke; povratak traje ~3.5 s
LLM_HISTORY = 3              # malo istorije = manje "papagajisanja" prethodnih odgovora
LLM_OPTIONS: dict = {}       # parametri su u Modelfile-u (temperature 0, num_ctx 2048)
LLM_FILLER_SEC = 1.8         # ako LLM radi duže od ovoga, Jarvis kaže kratko "One moment" (0 = isključeno)
LLM_FILLERS = ("One moment.", "Working on it.", "Let me check.")

# --- Spotify Web API (opciono, ali MNOGO preciznije puštanje pesama) ---
# Napravi app na https://developer.spotify.com/dashboard i upiši ključeve ovde,
# ili ih stavi u ~/jarvis/spotify.json kao {"client_id": "...", "client_secret": "..."}
SPOTIFY_CLIENT_ID = os.environ.get("SPOTIFY_CLIENT_ID", "")
SPOTIFY_CLIENT_SECRET = os.environ.get("SPOTIFY_CLIENT_SECRET", "")

# Izvođači i pesme koje Whisper često pogrešno čuje -> ispravljamo ih "fuzzy" poređenjem. Dopiši svoje.
KNOWN_MUSIC = [
    "Maya Berovic", "Jala Brat", "Buba Corelli", "Hurricane", "Nikolija", "Rasta", "Devito", "Relja",
    "Voyage", "Nucci", "Teodora", "Senidah", "Coby", "Avmedov",
    "Legalna", "Futura", "Poljupci u zoru", "Foliro", "Mahala", "Furia", "Bericet",
]

# --- Ponašanje ---
DEFAULT_BROWSER = "firefox"
WAKE_WORD_REQUIRED = False  # True = reaguje samo na "Jarvis, ..." (+ FOLLOWUP_SEC posle komande)
LLM_NEEDS_WAKE = True       # rečenice koje parser ne razume idu AI-u samo uz "Jarvis" (ili FOLLOWUP_SEC posle komande)
WAKE_WHEN_MEDIA = True      # dok nešto svira (Spotify, YouTube...) traži "Jarvis, ..." da video ne izdaje komande
WAKE_WORDS = ("jarvis", "jarves", "jervis", "jarvus", "jarviss")
FOLLOWUP_SEC = 10
ALLOW_LLM_BASH = True       # BASH: komande iz LLM-a (opasne su blokirane)

WHISPER_PROMPT = (  # kratko = brže (Whisper prihvata najviše ~220 tokena)
    "Jarvis, open Spotify, focus Brave, minimize Firefox, fullscreen, open Viber, open file main.c in code, "
    "run 6.c, play the third video, next video, pause playback, resume playback, skip 10 minutes, "
    "open Gmail on Firefox, switch to speakers. "
    "Play Legalna by Maya Berovic on Spotify. Jala Brat, Buba Corelli, Coby, Hurricane, Poljupci u zoru, "
    "Foliro, Avmedov, Mahala, Furia, Bericet, Nikolija, Rasta, Devito, Relja, Voyage, Nucci, Teodora, "
    "Senidah, Futura, Pezzy, BigPuffer."
)

# =====================================================================
# STANJE
# =====================================================================
last_paused_player: Optional[str] = None
last_yt_query = ""
is_speaking = False
mute_until = 0.0
sleeping = False
history: list = []
stt_model = None


# =====================================================================
# POMOĆNE FUNKCIJE
# =====================================================================
def run(cmd, timeout=5, **kw):
    """Pokreni komandu (lista) i vrati CompletedProcess, ili None ako ne postoji/pukne."""
    try:
        return subprocess.run(cmd, text=True, capture_output=True, timeout=timeout, **kw)
    except Exception:
        return None


def spawn(cmd) -> bool:
    """Pokreni proces u pozadini (odvojen od Jarvisa)."""
    try:
        args = ["/bin/sh", "-c", cmd] if isinstance(cmd, str) else list(cmd)
        # svoj scope: inače systemd pri restartu Jarvisa ugasi i sve aplikacije koje je on otvorio
        if shutil.which("systemd-run") and shutil.which(args[0]):
            args = ["systemd-run", "--user", "--scope", "--collect", "--quiet", "--"] + args
        subprocess.Popen(args, stdout=DEVNULL, stderr=DEVNULL, start_new_session=True)
        return True
    except Exception as e:
        print(f" [SPAWN ERR]: {e}")
        return False


@functools.lru_cache(maxsize=64)
def flatpak_installed(app_id: str) -> bool:
    if not shutil.which("flatpak"):
        return False
    r = run(["flatpak", "info", app_id], timeout=4)
    return bool(r and r.returncode == 0)


def is_running(proc_pattern: str) -> bool:
    r = run(["pgrep", "-if", proc_pattern])
    return bool(r and r.returncode == 0)


def notify(title: str, body: str = ""):
    if shutil.which("notify-send"):
        spawn(["notify-send", "-a", "Jarvis", title, body])


# =====================================================================
# TASTATURA (ydotool)
# =====================================================================
KEYCODES = {
    "esc": 1, "backspace": 14, "tab": 15, "enter": 28, "space": 57,
    "ctrl": 29, "shift": 42, "alt": 56, "super": 125,
    "w": 17, "r": 19, "t": 20, "d": 32, "f": 33, "h": 35, "k": 37, "l": 38, "m": 50,
    "f4": 62, "f5": 63, "f11": 87,
    "up": 103, "pageup": 104, "left": 105, "right": 106, "down": 108, "pagedown": 109,
    "print": 99,
}
for _i in range(1, 10):
    KEYCODES[str(_i)] = _i + 1
KEYCODES["0"] = 11
for _ch, _code in zip("qwertyuiop", range(16, 26)):
    KEYCODES[_ch] = _code
for _ch, _code in zip("asdfghjkl", range(30, 39)):
    KEYCODES[_ch] = _code
for _ch, _code in zip("zxcvbnm", range(44, 51)):
    KEYCODES[_ch] = _code
for _i in range(1, 11):
    KEYCODES[f"f{_i}"] = 58 + _i
KEYCODES.update({"f11": 87, "f12": 88, "minus": 12, "equal": 13, "home": 102, "end": 107,
                 "insert": 110, "delete": 111, "capslock": 58, "comma": 51, "period": 52, "slash": 53,
                 "semicolon": 39, "apostrophe": 40, "grave": 41, "backslash": 43})


YDOTOOL_FIX = ("sudo setsid ydotoold --socket-path=/tmp/.ydotool_socket --socket-own=$(id -u):$(id -g) "
               ">/dev/null 2>&1 </dev/null &")
_ydotool_warned = [False]


def ydotool_socket() -> str:
    """Nađe gde ydotoold stvarno sluša (posle restarta zna da bude na drugom mestu)."""
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    for c in (os.environ.get("YDOTOOL_SOCKET"), YDOTOOL_SOCKET, os.path.join(runtime, ".ydotool_socket")):
        if c and os.path.exists(c):
            return c
    return YDOTOOL_SOCKET


def _ydotool(args: list) -> bool:
    env = dict(os.environ, YDOTOOL_SOCKET=ydotool_socket())
    try:
        r = subprocess.run(["ydotool", *args], env=env, capture_output=True, text=True, timeout=5)
    except (FileNotFoundError, subprocess.TimeoutExpired) as e:
        err = str(e)
    else:
        err = (r.stderr or "").strip()
        if r.returncode == 0 and not re.search(r"failed|cannot|could not|not running|permission denied", err, re.I):
            return True
    print(f" [YDOTOOL NE RADI]: {err[:160] or 'nepoznata greška'}")
    print(f"   Popravka: {YDOTOOL_FIX}")
    if not _ydotool_warned[0]:
        _ydotool_warned[0] = True
        speak("Keyboard control is not working. Check ydotool.")
    return False


# GNOME prečice koje Jarvis koristi -> ista radnja u Hyprland-u (tamo su ti tasteri vezani za druge stvari)
HYPR_KEYS = {
    "super+shift+left": "movewindow mon:l", "super+shift+right": "movewindow mon:r",
    "super+left": "movewindow l", "super+right": "movewindow r",
    "super+pagedown": "workspace +1", "super+pageup": "workspace -1",
    "super+shift+pagedown": "movetoworkspace +1", "super+shift+pageup": "movetoworkspace -1",
    "super+up": "fullscreen 1 set", "super+down": "fullscreen 1 unset",
    "super+h": "movetoworkspacesilent special:minimized", "alt+f4": "killactive",
    "alt+tab": "focuscurrentorlast", "super": "exec wofi --show drun",
}


def press(combo: str) -> bool:
    """press('ctrl+shift+t') -> pritisne i pusti kombinaciju."""
    if combo.lower() in HYPR_KEYS and hypr():
        return hypr_dispatch(HYPR_KEYS[combo.lower()]) is not None
    codes = [KEYCODES[k] for k in combo.lower().split("+")]
    seq = [f"{c}:1" for c in codes] + [f"{c}:0" for c in reversed(codes)]
    return _ydotool(["key", *seq])


# =====================================================================
# APLIKACIJE
# =====================================================================
APPS = {
    "spotify":  {"names": ["spotify"], "proc": "spotify", "launch": ["spotify"],
                 "flatpak": "com.spotify.Client", "win": ["spotify"]},
    "firefox":  {"names": ["firefox", "mozilla"], "proc": "firefox", "launch": ["firefox"],
                 "flatpak": "org.mozilla.firefox", "win": ["firefox", "navigator"]},
    "brave":    {"names": ["brave"], "proc": "brave", "launch": ["brave-browser", "brave"],
                 "flatpak": "com.brave.Browser", "win": ["brave"]},
    "code":     {"names": ["code", "vs code", "vscode"], "proc": r"/code( |$)|vscode|code-oss",
                 "launch": ["code"], "flatpak": "com.visualstudio.code", "win": ["code"]},
    "discord":  {"names": ["discord"], "proc": "discord", "launch": ["discord"],
                 "flatpak": "com.discordapp.Discord", "win": ["discord"]},
    "files":    {"names": ["files", "file manager", "nautilus", "file explorer", "explorer"], "proc": "nautilus", "launch": ["nautilus"],
                 "win": ["nautilus"]},
    "terminal": {"names": ["terminal", "console"], "proc": "ptyxis", "launch": ["ptyxis", "kgx", "gnome-terminal"],
                 "win": ["ptyxis", "kgx", "gnome-terminal", "terminal"]},
    "viber":    {"names": ["viber"], "proc": "viber", "launch": ["viber", "/opt/viber/Viber"],
                 "flatpak": "com.viber.Viber", "win": ["viber"]},
}
BROWSERS = ("firefox", "brave")

# Rustify (nezavisni Spotify klijent): ako je instaliran, sve komande za "spotify" idu njemu
RUSTIFY = shutil.which("Rustify") is not None
if RUSTIFY:
    APPS["spotify"] = {"names": ["spotify", "rustify"], "proc": r"(^|/)rustify( |$)", "launch": ["Rustify"], "win": ["rustify"]}
MUSIC_PLAYER = "rustify" if RUSTIFY else "spotify"  # ime na MPRIS-u
RUSTIFY_PREFS = os.path.expanduser("~/.local/share/rustify/prefs.json")

WEBSITES = {
    "youtube": "https://www.youtube.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "google": "https://www.google.com",
    "google maps": "https://maps.google.com",
    "maps": "https://maps.google.com",
    "chatgpt": "https://chatgpt.com",
    "chat gpt": "https://chatgpt.com",
    "netflix": "https://www.netflix.com",
    "instagram": "https://www.instagram.com",
    "facebook": "https://www.facebook.com",
    "youtube music": "https://music.youtube.com",
    "whatsapp": "https://web.whatsapp.com", "whats app": "https://web.whatsapp.com",
    "claude": "https://claude.ai", "reddit": "https://www.reddit.com", "twitter": "https://x.com",
    "x": "https://x.com", "twitch": "https://www.twitch.tv", "tiktok": "https://www.tiktok.com",
    "linkedin": "https://www.linkedin.com", "wikipedia": "https://en.wikipedia.org",
    "google translate": "https://translate.google.com", "translate": "https://translate.google.com",
    "google drive": "https://drive.google.com", "drive": "https://drive.google.com",
    "google calendar": "https://calendar.google.com", "calendar": "https://calendar.google.com",
    "outlook": "https://outlook.live.com", "soundcloud": "https://soundcloud.com",
    "stack overflow": "https://stackoverflow.com", "stackoverflow": "https://stackoverflow.com",
    "amazon": "https://www.amazon.com", "ebay": "https://www.ebay.com", "pinterest": "https://www.pinterest.com",
    "google docs": "https://docs.google.com", "kick": "https://kick.com", "steam store": "https://store.steampowered.com",
}

DESKTOP_DIRS = [
    "~/.local/share/applications",
    "~/.local/share/flatpak/exports/share/applications",
    "/var/lib/flatpak/exports/share/applications",
    "/var/lib/snapd/desktop/applications",
    "/usr/local/share/applications",
    "/usr/share/applications",
]
_desktop_index = None
_desktop_lock = threading.Lock()


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", s.lower())).strip()


def _parse_desktop(path: str) -> Optional[dict]:
    info, in_main = {}, False
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if line.startswith("["):
                    in_main = line == "[Desktop Entry]"
                    continue
                if in_main and "=" in line:
                    k, v = line.split("=", 1)
                    info.setdefault(k.strip(), v.strip())
    except Exception:
        return None
    return info


def desktop_index() -> list:
    """Svi .desktop fajlovi (instalirane aplikacije). Pravi se jednom."""
    global _desktop_index
    with _desktop_lock:
        if _desktop_index is not None:
            return _desktop_index
        seen, entries = set(), []
        for d in DESKTOP_DIRS:
            for path in sorted(glob.glob(os.path.join(os.path.expanduser(d), "*.desktop"))):
                did = os.path.basename(path)[:-8]
                if did in seen:
                    continue
                seen.add(did)
                info = _parse_desktop(path)
                if not info or info.get("Type", "Application") != "Application":
                    continue
                if info.get("NoDisplay", "").lower() == "true" or info.get("Hidden", "").lower() == "true":
                    continue
                name = info.get("Name", did)
                entries.append({
                    "id": did, "path": path, "name": name, "name_norm": _norm(name),
                    "exec": info.get("Exec", ""), "wmclass": info.get("StartupWMClass", "").lower(),
                })
        _desktop_index = entries
        return entries


def desktop_lookup(name: str) -> Optional[dict]:
    n = _norm(name)
    if len(n) < 2:
        return None
    idx = desktop_index()
    for e in idx:
        did = e["id"].lower()
        if e["name_norm"] == n or did == n or did.split(".")[-1] == n:
            return e
    if len(n) >= 3:  # "notepad" -> "Notepad++", "steam" -> "Steam"
        for e in idx:
            if e["name_norm"].startswith(n + " "):
                return e
    if len(n) >= 5:  # reč u sredini imena samo za duže reči ("web" više ne otvara "Brave Web Browser")
        pat = re.compile(rf"\b{re.escape(n)}\b")
        for e in idx:
            if pat.search(e["name_norm"]):
                return e
    return None


def resolve_app(name: Optional[str]) -> Optional[str]:
    """'viber' / 'brave browser' / 'steam' -> ključ u APPS (nepoznate app se dodaju iz .desktop)."""
    if not name:
        return None
    n = _norm(name)
    n = re.sub(r"^(?:the|my)\s+", "", n)
    n = re.sub(r"\s+(?:app|application|window|browser|program)$", "", n).strip()
    if not n:
        return None
    for key, a in APPS.items():
        if n == key or n in a["names"]:
            return key
    e = desktop_lookup(n)
    if e:
        if n not in APPS:
            win = [k for k in (e["wmclass"], e["id"].lower().split(".")[-1], n) if k]
            APPS[n] = {"names": [n], "proc": None, "launch": [], "desktop": e["id"], "win": win, "dynamic": True}
        return n
    return None


def app_in_text(s: str) -> Optional[str]:
    """Prva poznata aplikacija pomenuta u rečenici."""
    for key, a in APPS.items():
        for nm in [key] + a["names"]:
            if re.search(rf"\b{re.escape(nm)}\b", s):
                return key
    return None


def launch_desktop(e: dict) -> bool:
    if shutil.which("gtk-launch"):
        return spawn(["gtk-launch", e["id"]])  # ne čekamo (snap/wine app su znale da blokiraju 6s)
    if shutil.which("gio"):
        r = run(["gio", "launch", e["path"]], timeout=6)
        if r and r.returncode == 0:
            return True
    try:
        tokens = [t for t in shlex.split(e["exec"]) if not re.fullmatch(r"%[a-zA-Z]", t)]
    except ValueError:
        tokens = []
    return bool(tokens) and spawn(tokens)


def launch_app(key: str) -> bool:
    a = APPS.get(key)
    if not a:
        return False
    for c in a.get("launch", []):
        if (os.path.isabs(c) and os.access(c, os.X_OK)) or shutil.which(c):
            print(f" [POKREĆEM APP]: {c}")
            return spawn([c])
    if a.get("flatpak") and flatpak_installed(a["flatpak"]):
        print(f" [POKREĆEM FLATPAK]: {a['flatpak']}")
        return spawn(["flatpak", "run", a["flatpak"]])
    e = None
    if a.get("desktop"):
        e = next((x for x in desktop_index() if x["id"] == a["desktop"]), None)
    e = e or desktop_lookup(key)
    if e:
        print(f" [POKREĆEM .desktop]: {e['id']}")
        return launch_desktop(e)
    print(f" [NEMA APP]: {key}")
    return False


def browser_cmd(browser: str) -> Optional[list]:
    a = APPS.get(browser, {})
    for c in a.get("launch", []):
        if shutil.which(c):
            return [c]
    if a.get("flatpak") and flatpak_installed(a["flatpak"]):
        return ["flatpak", "run", a["flatpak"]]
    return None


def open_url(url: str, browser: Optional[str] = None, mode: Optional[str] = None):
    """mode: None/'tab' = novi tab, 'window' = novi prozor, 'private' = privatni prozor"""
    b = browser if browser in BROWSERS else DEFAULT_BROWSER
    cmd = browser_cmd(b)
    if not cmd:
        cmd = ["xdg-open"]
        mode = None
    flag = {
        ("firefox", "tab"): "--new-tab", ("firefox", "window"): "--new-window",
        ("firefox", "private"): "--private-window",
        ("brave", "window"): "--new-window", ("brave", "private"): "--incognito",
    }.get((b, mode))
    full = cmd + ([flag] if flag else []) + ([url] if url else [])
    print(f" [OTVARAM URL -> {b}{' ' + mode if mode else ''}]: {url or '(prazno)'}")
    spawn(full)


def parse_browser_suffix(text: str):
    """'gmail on firefox in a new tab' -> ('gmail', 'firefox', 'tab')"""
    browser = mode = None
    t = text.strip()
    while True:
        m = re.search(r"\s+(?:on|in|with|using)\s+(?:the\s+)?(firefox|brave)$", t)
        if m:
            browser, t = m.group(1), t[:m.start()]
            continue
        m = re.search(r"\s+(?:on|in|into)\s+(?:a\s+|the\s+)?(?:new|next|another|other|second)\s+tab$", t)
        if m:
            mode, t = mode or "tab", t[:m.start()]
            continue
        m = re.search(r"\s+(?:on|in)\s+(?:a\s+|the\s+)?new\s+window$", t)
        if m:
            mode, t = "window", t[:m.start()]
            continue
        m = re.search(r"\s+(?:on|in)\s+(?:a\s+|the\s+)?(?:private|incognito)(?:\s+(?:window|tab|mode))?$", t)
        if m:
            mode, t = "private", t[:m.start()]
            continue
        break
    return t.strip(), browser, mode


TLDS = {"com", "org", "net", "rs", "io", "dev", "app", "ai", "gov", "edu", "me", "co", "tv", "gg", "uk", "de",
        "eu", "info", "xyz", "ba", "hr", "ru", "fr", "it", "es", "us", "ca", "be", "nl", "ch", "at", "se", "no",
        "pl", "cz", "sk", "hu", "ro", "bg", "gr", "tr", "in", "jp", "cn", "si", "mk", "al", "cc", "to", "fm", "ly"}


def website_for(name: str) -> Optional[str]:
    n = name.strip()
    if n in WEBSITES:
        return WEBSITES[n]
    m = re.fullmatch(r"(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.([a-z]{2,6})(?:/\S*)?", n)
    if m and m.group(1) in TLDS:
        return "https://" + n
    return None


# =====================================================================
# PROZORI (GNOME ekstenzija "Window Calls")
# =====================================================================
_WC = ["--dest", "org.gnome.Shell", "--object-path", "/org/gnome/Shell/Extensions/Windows"]
_WC_IFACE = "org.gnome.Shell.Extensions.Windows"


_hypr_on: list = []


def hypr() -> bool:
    """Hyprland sesija? (jednom proveri; stari HYPRLAND_INSTANCE_SIGNATURE iz systemd env-a ne sme da prevari)"""
    if not _hypr_on:
        r = run(["hyprctl", "-j", "activeworkspace"], timeout=2) if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") else None
        _hypr_on.append(bool(r and r.returncode == 0 and r.stdout.lstrip().startswith("{")))
    return _hypr_on[0]


def hypr_dispatch(*cmds: str):
    """hyprctl --batch; vraća CompletedProcess samo ako je svaka komanda prošla ('ok')."""
    r = run(["hyprctl", "--batch", " ; ".join("dispatch " + c for c in cmds)], timeout=2)
    return r if (r and r.returncode == 0 and r.stdout.split() and all(x == "ok" for x in r.stdout.split())) else None


def _hypr_json(what: str):
    r = run(["hyprctl", "-j", what], timeout=2)
    try:
        return json.loads(r.stdout) if r and r.returncode == 0 else None
    except Exception:
        return None


def _hypr_windows() -> Optional[list]:
    """hyprctl clients u istom obliku kao Window Calls List (id, wm_class, title, focus...)."""
    clients, mons = _hypr_json("clients"), _hypr_json("monitors")
    if clients is None:
        return None
    active = {m["activeWorkspace"]["id"] for m in mons or []}
    return [{"id": c["address"], "wm_class": c.get("class", ""), "wm_class_instance": c.get("initialClass", ""),
             "title": c.get("title", ""), "focus": c.get("focusHistoryID") == 0, "window_type": 0,
             "in_current_workspace": c["workspace"]["id"] in active, "workspace": c["workspace"].get("name", "")}
            for c in clients if c.get("mapped")]


def _hypr_wc(method: str, wid: str, *_):
    a = f"address:{wid}"
    if method == "Activate":
        w = next((w for w in _hypr_windows() or [] if w["id"] == wid), None)
        if w and w["workspace"].startswith("special:"):  # minimizovan -> vrati ga na trenutni radni prostor
            ws = (_hypr_json("activeworkspace") or {}).get("id", 1)
            return hypr_dispatch(f"movetoworkspacesilent {ws},{a}", f"focuswindow {a}")
        return hypr_dispatch(f"focuswindow {a}")
    if method == "Minimize":  # isto kao Super+N u keybinds.conf
        return hypr_dispatch(f"movetoworkspacesilent special:minimized,{a}")
    if method == "Close":
        return hypr_dispatch(f"closewindow {a}")
    if method in ("Maximize", "Unmaximize"):
        return hypr_dispatch(f"focuswindow {a}", f"fullscreen 1 {'set' if method == 'Maximize' else 'unset'}")
    return None


def _wc(method: str, *args):
    if hypr():
        return _hypr_wc(method, *args)
    r = run(["gdbus", "call", "--session", *_WC, "--method", f"{_WC_IFACE}.{method}", *map(str, args)], timeout=2)
    return r if (r and r.returncode == 0) else None


def list_windows() -> Optional[list]:
    """Lista prozora, ili None ako ekstenzija ne radi."""
    if hypr():
        return _hypr_windows()
    r = _wc("List")
    if not r:
        return None
    m = re.match(r"^\('(.*)',\)$", r.stdout.strip(), re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(re.sub(r"\\(['\\])", r"\1", m.group(1)))
    except Exception:
        return None


def _wm(w: dict) -> str:
    wm = f"{w.get('wm_class') or ''} {w.get('wm_class_instance') or ''}".lower()
    return wm if wm.strip() else str(w.get("title") or "").lower()  # Rustify nema klasu, samo naslov


def find_windows(key: str, wins: Optional[list] = None) -> Optional[list]:
    wins = list_windows() if wins is None else wins
    if wins is None:
        return None
    kws = APPS.get(key, {}).get("win", [key])
    found = [w for w in wins if any(k in _wm(w) for k in kws)]
    if not found and APPS.get(key, {}).get("dynamic"):
        found = [w for w in wins if any(k in str(w.get("title", "")).lower() for k in kws)]
    return found


def focused_window(wins: Optional[list] = None) -> Optional[dict]:
    wins = list_windows() if wins is None else wins
    return next((w for w in (wins or []) if w.get("focus")), None)


def app_from_window(w: Optional[dict]) -> Optional[str]:
    if not w:
        return None
    for key, a in APPS.items():
        if not a.get("dynamic") and any(k in _wm(w) for k in a["win"]):
            return key
    return None


def focus_window(name: str) -> bool:
    """Fokusira prozor aplikacije; ako ne postoji – pokreće je."""
    key = resolve_app(name) or name
    if key not in APPS:
        print(f" [NEPOZNATA APP]: {name}")
        return False
    wins = find_windows(key)
    if wins:
        _wc("Activate", wins[0]["id"])
        print(f" [FOKUS -> {wins[0].get('wm_class')}]: ID {wins[0]['id']}")
        return True
    if wins is None:  # ekstenzija ne radi -> stara logika
        proc = APPS[key].get("proc")
        if proc and is_running(proc):
            return True
    return launch_app(key)


def _normal_windows(wins: list) -> list:
    return [w for w in wins
            if w.get("window_type", 0) == 0 and w.get("in_current_workspace", True)]


def minimize(target: Optional[str] = None) -> str:
    """target: None = aktivni prozor, 'all' = svi, ili ime aplikacije."""
    wins = list_windows()
    if wins is None:
        press("super+d" if target == "all" else "super+h")
        return "Minimized"
    if target == "all":
        targets = _normal_windows(wins)
    elif target:
        targets = find_windows(target, wins) or []
    else:
        fw = focused_window(wins)
        targets = [fw] if fw else []
    if not targets:
        if not target:
            press("super+h")
            return "Minimized"
        return f"No {target} window"
    for w in targets:
        if not _wc("Minimize", w["id"]):
            _wc("Activate", w["id"])
            time.sleep(0.15)
            press("super+h")
    return "Minimized everything" if target == "all" else f"Minimized {target or 'window'}"


def maximize(target: Optional[str] = None, undo: bool = False) -> str:
    method, fallback = ("Unmaximize", "super+down") if undo else ("Maximize", "super+up")
    wins = list_windows()
    w = None
    if wins is not None:
        if target:
            found = find_windows(target, wins) or []
            w = found[0] if found else None
            if w is None:
                focus_window(target)
                time.sleep(1.0)
                found = find_windows(target) or []
                w = found[0] if found else None
        else:
            w = focused_window(wins)
    if w and _wc(method, w["id"]):
        if target:
            _wc("Activate", w["id"])
        return f"{'Restored' if undo else 'Maximized'} {target or 'window'}"
    if target:
        focus_window(target)
        time.sleep(0.3)
    press(fallback)
    return "Restored" if undo else "Maximized"


def close_window(target: Optional[str] = None) -> str:
    if not target:
        press("alt+f4")
        return "Closed window"
    for w in find_windows(target) or []:
        if not (_wc("Close", w["id"]) or _wc("Close", w["id"], "false")):
            _wc("Activate", w["id"])
            time.sleep(0.15)
            press("alt+f4")
    return f"Closed {target}"


def close_app(name: str) -> str:
    key = resolve_app(name) or name.lower().strip()
    a = APPS.get(key)
    print(f" [ZATVARAM]: {key}")
    if a and a.get("proc") and not a.get("dynamic"):
        run(["pkill", "-if", a["proc"]])
        return f"Closed {key}"
    if a:
        return close_window(key)
    return f"I don't know {name}"


def fullscreen(app: Optional[str] = None, mode: str = "auto") -> str:
    """mode: auto (video u browseru ako svira, inače F11) | window (F11) | exit"""
    if app:
        focus_window(app)
        time.sleep(0.35)
    else:
        app = app_from_window(focused_window())
    has_media = app in BROWSERS and any(
        get_player_status(p) in ("playing", "paused") for p in get_matched_players(app))
    if mode == "exit":
        press("esc" if has_media else "f11")
        return "Exited fullscreen"
    if mode == "auto" and has_media:
        press("f")  # YouTube / većina video plejera
        return "Video fullscreen"
    press("f11")
    return "Fullscreen"


# =====================================================================
# BROWSER TABOVI (Firefox i Brave koriste iste prečice na Linuxu)
# =====================================================================
def pick_browser(hint: Optional[str]) -> str:
    if hint in BROWSERS:
        return hint
    k = app_from_window(focused_window())
    return k if k in BROWSERS else DEFAULT_BROWSER


def browser_keys(hint: Optional[str], *combos: str, label: str = "") -> None:
    b = pick_browser(hint)
    focus_window(b)
    time.sleep(0.25)
    for i, c in enumerate(combos):
        if i:
            time.sleep(0.15)
        press(c)
    print(f" [{b.upper()} -> {label}]: {' -> '.join(combos)}")


# =====================================================================
# AUDIO IZLAZ (nepromenjeno)
# =====================================================================
def streams_to_move(pactl_json: str) -> list:
    """ID-jevi zvukova aplikacija. Preskace izlaz filtera "Zvucnici + Subwoofer": on mora ostati na
    zvucnoj karti, inace posle "switch to headphones" i zvucnici+sub sviraju na slusalicama."""
    try:
        inputs = json.loads(pactl_json or "[]")
    except ValueError:
        return []
    return [str(i["index"]) for i in inputs
            if i.get("properties", {}).get("node.name") != "subwoofer_output"]


def switch_audio_output(device_type: str) -> str:
    try:
        res = subprocess.run(["pactl", "list", "sinks"], text=True, capture_output=True)
        blocks = res.stdout.split("Sink #")
        chosen_sink = None

        for b in blocks[1:]:
            name_m = re.search(r"Name:\s*(\S+)", b)
            desc_m = re.search(r"Description:\s*(.+)", b)
            port_m = re.search(r"Active Port:\s*(.+)", b)
            if not name_m:
                continue
            sink_name = name_m.group(1).strip()
            full_info = f"{sink_name} {desc_m.group(1) if desc_m else ''} {port_m.group(1) if port_m else ''}".lower()

            if device_type == "speakers":
                if sink_name == "subwoofer_sink":  # zvucnici + sub (filter u ~/.config/pipewire): uvek prvi izbor
                    chosen_sink = sink_name
                    break
                if any(k in full_info for k in ("lineout", "line out", "analog-stereo", "starship", "built-in")):
                    if "hdmi" not in full_info and "logitech" not in full_info and "bluez" not in full_info:
                        chosen_sink = sink_name
                        break
            elif device_type == "headphones":
                if any(k in full_info for k in ("logitech", "headset", "headphone", "bluez", "airpods", "usb")):
                    chosen_sink = sink_name
                    break

        if not chosen_sink:
            short_res = subprocess.run(["pactl", "list", "short", "sinks"], text=True, capture_output=True)
            for line in short_res.stdout.splitlines():
                parts = line.split()
                if len(parts) >= 2:
                    s_name = parts[1]
                    if device_type == "speakers" and "analog-stereo" in s_name and "hdmi" not in s_name:
                        chosen_sink = s_name
                        break
                    if device_type == "headphones" and ("usb" in s_name.lower() or "bluez" in s_name.lower()):
                        chosen_sink = s_name
                        break

        if chosen_sink:
            subprocess.run(["pactl", "set-default-sink", chosen_sink], stdout=DEVNULL, stderr=DEVNULL)
            if device_type == "speakers":
                subprocess.run(["pactl", "set-sink-port", chosen_sink, "analog-output-lineout"], stdout=DEVNULL, stderr=DEVNULL)
            for sid in streams_to_move(subprocess.run(["pactl", "--format=json", "list", "sink-inputs"],
                                                       text=True, capture_output=True).stdout):
                subprocess.run(["pactl", "move-sink-input", sid, chosen_sink], stdout=DEVNULL, stderr=DEVNULL)
            print(f" [AUDIO IZLAZ -> {device_type.upper()}]: {chosen_sink}")
            return f"Switched audio to {device_type}"
    except Exception as e:
        print(f" [AUDIO ERR]: {e}")

    return "Could not find audio device"


def set_volume(arg: str) -> None:
    print(f" [JAČINA]: {arg}")
    run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", arg])


# =====================================================================
# MEDIJI
# =====================================================================
def player_cmd(player: str, act: str):
    """playerctl komanda. Rustify posle pokretanja ima status Stopped i tada ignoriše Play, radi samo PlayPause."""
    if act == "play" and player == "rustify":
        if get_player_status(player) == "playing":
            return
        act = "play-pause"
    run(["playerctl", "-p", player, act])


def start_music_app() -> bool:
    """Pokreni Spotify/Rustify ako ne radi i sačekaj da se javi na MPRIS-u."""
    if not is_running(APPS["spotify"]["proc"]):
        launch_app("spotify")
    return wait_music_app()


def wait_music_app() -> bool:
    for _ in range(100):
        # Rustify se javi odmah, ali pesmu učita malo kasnije
        if MUSIC_PLAYER in get_matched_players("spotify"):
            r = run(["playerctl", "-p", MUSIC_PLAYER, "metadata", "mpris:trackid"])
            if r and r.returncode == 0 and r.stdout.strip():
                return True
        time.sleep(0.1)
    return False


def control_spotify(action: str):
    global last_paused_player
    act = action.lower()
    if act not in ("play", "next", "previous"):
        act = "pause"
        last_paused_player = MUSIC_PLAYER
    elif act == "play":
        start_music_app()
    player_cmd(MUSIC_PLAYER, act)


def rustify_play(track_id: str) -> bool:
    """Rustify nema OpenUri, ali pri pokretanju vraća poslednju pesmu iz prefs.json. Zato upišemo pesmu i
    ponovo ga otvorimo (oko 1 s), na istom radnom prostoru.
    shortcut: gubi se red pesama; kad Rustify dobije MPRIS OpenUri, koristi njega."""
    win = (find_windows("spotify") or [{}])[0]
    run(["pkill", "-x", "Rustify"])
    for _ in range(60):
        if not is_running(APPS["spotify"]["proc"]):
            break
        time.sleep(0.05)
    else:
        print(" [RUSTIFY]: neće da se ugasi")
        return False
    try:
        with open(RUSTIFY_PREFS) as f:
            prefs = json.load(f)
        prefs.update(last_track_uri=f"spotify:track:{track_id}", last_context_uri="", last_context_label="Jarvis",
                     last_position_ms=0)
        with open(RUSTIFY_PREFS + ".jarvis", "w") as f:
            json.dump(prefs, f)
        os.replace(RUSTIFY_PREFS + ".jarvis", RUSTIFY_PREFS)
    except (OSError, ValueError) as e:
        print(f" [RUSTIFY PREFS ERR]: {e}")
        launch_app("spotify")
        return False
    if not (hypr() and win and hypr_dispatch(f"exec [workspace {win['workspace']} silent] Rustify")):
        launch_app("spotify")
    if not wait_music_app():
        return False
    player_cmd("rustify", "play")
    return True


def search_music_app(q: str) -> Optional[str]:
    """Otvori pretragu u Spotify-ju/Rustify-ju."""
    if not RUSTIFY:
        spotify_open_uri("spotify:search:" + urllib.parse.quote(q))
        return None
    if _remote_typing_blocked():  # Rustify pretraga ide preko tastature
        return "Searching in Rustify doesn't work from the phone."
    start_music_app()
    focus_window("spotify")
    time.sleep(0.4)
    if app_from_window(focused_window()) != "spotify":  # ne kucaj u tuđi prozor
        return "I couldn't open the Rustify window"
    press("ctrl+k")
    time.sleep(0.2)
    press("ctrl+a")
    type_text(q)
    press("enter")
    return None


def spotify_open_uri(uri: str):
    run(["dbus-send", "--print-reply", "--dest=org.mpris.MediaPlayer2.spotify", "/org/mpris/MediaPlayer2",
         "org.mpris.MediaPlayer2.Player.OpenUri", f"string:{uri}"])


def get_matched_players(target: str) -> list:
    res = run(["playerctl", "-l"])
    players = [p.strip() for p in (res.stdout if res else "").splitlines() if p.strip()]
    t = (target or "any").lower()
    if t == "spotify":
        return [p for p in players if MUSIC_PLAYER in p.lower()]
    if t in ("firefox", "youtube"):
        return [p for p in players if "firefox" in p.lower() or "mozilla" in p.lower()]
    if t == "brave":
        return [p for p in players if "brave" in p.lower() or "chromium" in p.lower()]
    return players


def get_player_status(player: str) -> str:
    res = run(["playerctl", "-p", player, "status"])
    return res.stdout.strip().lower() if res else ""


def control_media(target: str, action: str):
    global last_paused_player
    t = (target or "any").lower()
    act = {"stop": "pause", "resume": "play"}.get(action.lower(), action.lower())

    if t == "spotify":
        control_spotify(act)
        return

    matched = get_matched_players(t)
    if not matched:
        if t in BROWSERS and act in ("play", "pause"):
            # Browser još nije prijavio plejer (npr. YouTube nije ni krenuo) -> 'k' = play/pause na YouTube-u
            focus_window(t)
            time.sleep(0.3)
            press("k")
            return
        run(["playerctl", act])
        return

    if act == "pause":
        playing = [p for p in matched if get_player_status(p) == "playing"]
        chosen = playing[0] if playing else matched[0]
        last_paused_player = chosen
        print(f" [ZAPAMĆEN PAUZIRANI]: {chosen}")
        for p in (playing if playing else [chosen]):
            run(["playerctl", "-p", p, "pause"])
        return

    if act == "play":
        paused = [p for p in matched if get_player_status(p) == "paused"]
        if last_paused_player and last_paused_player in matched:
            chosen = last_paused_player
        elif paused:
            chosen = paused[-1]
        else:
            chosen = matched[-1]
        print(f" [NASTAVLJAM]: {chosen}")
        player_cmd(chosen, "play")
        return

    target_p = last_paused_player if (last_paused_player and last_paused_player in matched) else matched[-1]
    run(["playerctl", "-p", target_p, act])


def seek_media(target: str, pos_str: str):
    match = re.match(r"^([+-]?)(\d+(?:\.\d+)?)$", pos_str.strip())
    if not match:
        return
    sign, val = match.group(1), float(match.group(2))

    matched = get_matched_players(target)
    if matched:
        playing = [p for p in matched if get_player_status(p) == "playing"]
        if playing:
            players_to_use = playing
        elif last_paused_player and last_paused_player in matched:
            players_to_use = [last_paused_player]
        else:
            players_to_use = [matched[-1]]
    else:
        players_to_use = [None]

    for p in players_to_use:
        base_cmd = ["playerctl", "-p", p] if p else ["playerctl"]
        if sign in ("+", "-"):
            cur_res = run(base_cmd + ["position"])
            try:
                cur_pos = float(cur_res.stdout.strip())
            except (ValueError, AttributeError):
                cur_pos = 0.0
            new_pos = max(0.0, cur_pos + val if sign == "+" else cur_pos - val)
        else:
            new_pos = max(0.0, val)
        run(base_cmd + ["position", f"{new_pos:.1f}"])


_CYR = dict(zip("абвгдђежзијклмнопрстћуфхцчшыэйъь",
                ["a", "b", "v", "g", "d", "dj", "e", "z", "z", "i", "j", "k", "l", "m", "n", "o", "p", "r", "s", "t",
                 "c", "u", "f", "h", "c", "c", "s", "y", "e", "j", "", ""]))
_CYR.update({"љ": "lj", "њ": "nj", "џ": "dz", "щ": "sc", "ю": "ju", "я": "ja", "ё": "e"})


def _normalize_title(s: str) -> str:
    s = "".join(_CYR.get(ch, ch) for ch in s.lower()).replace("đ", "dj")
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", "", s)).strip()


def _load_cache() -> dict:
    try:
        with open(CACHE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def fuzzy_music(phrase: str) -> str:
    """'mahaberovic' -> 'maya berovic', 'your legalna' -> 'legalna' (samo ako je dovoljno slično)."""
    p = _normalize_title(phrase)
    if not p:
        return phrase
    cands = {re.sub(r"\s+", "", _normalize_title(x)): x.lower() for x in KNOWN_MUSIC}
    words = p.split()
    tries = [("".join(words), 0.75)]
    if len(words) > 1:
        tries.append(("".join(words[1:]), 0.85))  # "your legalna", "the foliro"
    for key, cutoff in tries:
        if len(key) <= 5:
            cutoff = max(cutoff, 0.9)
        m = difflib.get_close_matches(key, cands.keys(), n=1, cutoff=cutoff)
        if m:
            if cands[m[0]] != p:
                print(f" [ISPRAVKA]: '{phrase}' -> '{cands[m[0]]}'")
            return cands[m[0]]
    return phrase


_sp_token = {"tok": None, "exp": 0.0}


def _spotify_creds():
    cid, sec = SPOTIFY_CLIENT_ID, SPOTIFY_CLIENT_SECRET
    if not (cid and sec):
        try:
            with open(os.path.join(BASE_DIR, "spotify.json")) as f:
                d = json.load(f)
            cid, sec = d.get("client_id", ""), d.get("client_secret", "")
        except Exception:
            pass
    return cid, sec


def _spotify_token() -> Optional[str]:
    if _sp_token["tok"] and time.time() < _sp_token["exp"] - 60:
        return _sp_token["tok"]
    cid, sec = _spotify_creds()
    if not (cid and sec):
        return None
    try:
        auth = base64.b64encode(f"{cid}:{sec}".encode()).decode()
        req = urllib.request.Request(
            "https://accounts.spotify.com/api/token", data=b"grant_type=client_credentials",
            headers={"Authorization": f"Basic {auth}", "Content-Type": "application/x-www-form-urlencoded"})
        with urllib.request.urlopen(req, timeout=4) as r:
            d = json.loads(r.read().decode())
        _sp_token["tok"], _sp_token["exp"] = d["access_token"], time.time() + float(d.get("expires_in", 3600))
        return _sp_token["tok"]
    except Exception as e:
        print(f" [SPOTIFY API TOKEN ERR]: {e}")
        return None


def _best_track(items: list, song: str, artist: str) -> dict:
    ns, na = _normalize_title(song), _normalize_title(artist)

    def score(it):
        name = _normalize_title(it.get("name", ""))
        arts = " ".join(_normalize_title(a.get("name", "")) for a in it.get("artists", []))
        sc = 10 if name == ns else (6 if ns and ns in name else 0)
        sc += 5 if na and na in arts else 0
        sc -= 3 if ("remix" in name and "remix" not in ns) else 0
        sc -= 3 if ("acoustic" in name and "acoustic" not in ns) else 0
        return sc + it.get("popularity", 0) / 100
    return max(items, key=score)


def rustify_search(song: str, artist: str) -> Optional[str]:
    """Spotify pretraga preko rustify-cli (koristi prijavu iz Rustify-ja; Jarvis ne vidi token)."""
    if not (RUSTIFY and shutil.which("rustify-cli")):
        return None
    variables = {"searchTerm": f"{song} {artist}".strip(), "offset": 0, "limit": 10, "numberOfTopResults": 5}
    variables.update(dict.fromkeys(("includeAudiobooks", "includeArtistHasConcertsField", "includePreReleases",
                                    "includeAlbumPreReleases", "includeAuthors", "includeEpisodeContentRatingsV2"), False))
    r = run(["rustify-cli", "query", "searchDesktop", json.dumps(variables)], timeout=6)
    try:
        items = [{"id": d["uri"].split(":")[-1], "name": d["name"],
                  "artists": [a["profile"] for a in d["artists"]["items"]]}
                 for d in (i["item"]["data"] for i in json.loads(r.stdout)["data"]["searchV2"]["tracksV2"]["items"])
                 if str(d.get("uri", "")).startswith("spotify:track:")]
    except (AttributeError, KeyError, TypeError, ValueError):
        print(" [RUSTIFY PRETRAGA]: nije uspela, tražim na drugi način")
        return None
    if not items:
        return None
    best = _best_track(items, song, artist)
    print(f" [RUSTIFY PRETRAGA]: {best['name']} - {', '.join(a['name'] for a in best['artists'])}")
    return best["id"]


def spotify_api_search(song: str, artist: str) -> Optional[str]:
    tok = _spotify_token()
    if not tok:
        return None
    queries = [f"track:{song} artist:{artist}", f"{song} {artist}"] if artist else [song]
    for q in queries:
        try:
            url = "https://api.spotify.com/v1/search?" + urllib.parse.urlencode({"q": q, "type": "track", "limit": 8})
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {tok}"})
            with urllib.request.urlopen(req, timeout=4) as r:
                items = json.loads(r.read().decode()).get("tracks", {}).get("items", [])
        except Exception as e:
            print(f" [SPOTIFY API ERR]: {e}")
            return None
        if not items:
            continue
        best = _best_track(items, song, artist)
        print(f" [SPOTIFY API]: {best.get('name')} - {', '.join(a['name'] for a in best.get('artists', []))}")
        return best["id"]
    return None


def _get_json(url: str, timeout: float = 5):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Jarvis/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", errors="ignore"))


_BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:131.0) Gecko/20100101 Firefox/131.0",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}
_TRACK_RE = re.compile(r"open\.spotify\.com(?:/intl-[a-z]+)?/track/([a-zA-Z0-9]{22})")


def _get_text(url: str, timeout: float = 5) -> str:
    req = urllib.request.Request(url, headers=_BROWSER_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return urllib.parse.unquote(r.read().decode("utf-8", errors="ignore"))


def _spotify_from_songlink(deezer_id) -> Optional[str]:
    """song.link stranica (ne API - API sad traži ključ) sadrži Spotify link za istu pesmu."""
    for url in (f"https://song.link/d/{deezer_id}",
                f"https://song.link/https://www.deezer.com/track/{deezer_id}"):
        try:
            m = _TRACK_RE.search(_get_text(url, timeout=6))
            print(f" [SONG.LINK]: {'nađeno' if m else 'nema Spotify linka'}")
            if m:
                return m.group(1)
        except Exception as e:
            print(f" [SONG.LINK ERR]: {e}")
    return None


def _spotify_from_search_engines(song: str, artist: str) -> Optional[str]:
    """Traži open.spotify.com/track link preko pretraživača koji ne traže JS."""
    q = f'site:open.spotify.com/track "{song}" {artist}'.strip()
    qq = urllib.parse.quote_plus(q)
    sources = [
        f"https://www.mojeek.com/search?q={qq}",
        f"https://www.startpage.com/sp/search?query={qq}",
        f"https://search.brave.com/search?q={qq}",
        f"https://www.bing.com/search?q={qq}&setlang=en",
        f"https://html.duckduckgo.com/html/?q={qq}",
    ]
    ns, na = _normalize_title(song), _normalize_title(artist)
    for url in sources:
        src = urllib.parse.urlparse(url).netloc
        try:
            html = _get_text(url)
        except Exception as e:
            print(f" [TRAŽIM {src}]: greška {e}")
            continue
        ids = list(dict.fromkeys(_TRACK_RE.findall(html)))
        print(f" [TRAŽIM {src}]: {len(ids)} linkova")
        if not ids:
            continue
        # izaberi link čiji okolni tekst sadrži naziv pesme (i izvođača)
        best, best_sc = ids[0], -1
        for tid in ids:
            i = html.find(tid)
            ctx = _normalize_title(re.sub(r"<[^>]+>", " ", html[max(0, i - 600): i + 600]))
            sc = (10 if ns and ns in ctx else 0) + (5 if na and na in ctx else 0)
            sc -= 3 if ("remix" in ctx and "remix" not in ns) else 0
            if sc > best_sc:
                best, best_sc = tid, sc
        if best_sc >= 10:
            return best
    return None


def ddg_spotify_track(song: str, artist: str):
    """Logika iz tvog starog koda: DuckDuckGo HTML + Chrome User-Agent.
    Vraća (track_id, pouzdanost): 2 = pesma+izvođač, 1 = samo pesma, 0 = prvi rezultat."""
    ddg_q = f'site:open.spotify.com/track "{song}" {artist}'.strip()
    url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote_plus(ddg_q)}"
    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                             "Chrome/128.0.0.0 Safari/537.36"}
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=3) as resp:
            html = urllib.parse.unquote(resp.read().decode("utf-8", errors="ignore"))
    except Exception as e:
        print(f" [DDG ERR]: {e}")
        return None, -1
    if "anomaly" in html.lower() or "captcha" in html.lower():
        print(" [DDG]: blokira (bot provera)")
        return None, -1
    results = re.findall(
        r'class="result__a"[^>]*href="[^"]*open\.spotify\.com/track/([a-zA-Z0-9]{22})[^"]*"[^>]*>(.*?)</a>',
        html, re.DOTALL)
    target_song = _normalize_title(song)
    target_artist = _normalize_title(artist)
    best = None
    for tid, raw_title in results:
        title = _normalize_title(re.sub(r"<[^>]+>", "", raw_title))
        if target_song and target_song in title:
            if not target_artist or target_artist in title:
                print(f" [NAĐENO DDG]: {re.sub(r'<[^>]+>', '', raw_title).strip()}")
                return tid, 2
            best = best or tid
    if best:
        return best, 1
    all_ids = re.findall(r"open\.spotify\.com/track/([a-zA-Z0-9]{22})", html)
    if all_ids:
        return all_ids[0], 0
    return None, -1


def deezer_lookup(song: str, artist: str) -> list:
    """Deezer pretraga (bez ključa). Vraća pesme sortirane po sličnosti."""
    ns, na = _normalize_title(song), _normalize_title(artist)
    queries = [f'artist:"{artist}" track:"{song}"', f"{song} {artist}"] if artist else [song]
    items = []
    for q in queries:
        try:
            items = _get_json("https://api.deezer.com/search?" + urllib.parse.urlencode({"q": q, "limit": 10})).get("data", [])
        except Exception as e:
            print(f" [DEEZER ERR]: {e}")
            return []
        if items:
            break
    print(f" [DEEZER]: {len(items)} rezultata")

    def score(it):
        title = _normalize_title(it.get("title", ""))
        art = _normalize_title(it.get("artist", {}).get("name", ""))
        sc = 10 if title == ns else (6 if ns and ns in title else 0)
        sc += 5 if na and (na in art or art in na) else 0
        sc -= 3 if ("remix" in title and "remix" not in ns) else 0
        sc -= 3 if ("acoustic" in title and "acoustic" not in ns) else 0
        sc -= 4 if (re.search(r"\blive\b", title) and "live" not in ns) else 0
        return sc + min(it.get("rank", 0), 1_000_000) / 1_000_000

    return sorted(items, key=score, reverse=True)


def deezer_to_spotify(song: str, artist: str):
    """Vraća (spotify_track_id ili None, tačan_naziv, tačan_izvođač)."""
    items = deezer_lookup(song, artist)
    if not items:
        return None, song, artist
    top = items[0]
    title, art = top.get("title", song), top.get("artist", {}).get("name", artist)
    print(f" [DEEZER NAJBOLJE]: {title} - {art}")
    return None, title, art


def find_spotify_track_id(query: str) -> Optional[str]:
    if "|" in query:
        song_part, artist_part = [p.strip() for p in query.split("|", 1)]
    else:
        song_part, artist_part = query.strip(), ""

    clean_q = f"{song_part} {artist_part}".strip()
    _last_exact[0] = ""
    cache = _load_cache()
    if clean_q.lower() in cache:
        return cache[clean_q.lower()]

    tid = rustify_search(song_part, artist_part)
    if tid:
        return tid

    # DDG (sa onim što si rekao) i Deezer (ispravka naziva) idu ISTOVREMENO
    f_ddg = _pool.submit(ddg_spotify_track, song_part, artist_part)
    f_dz = _pool.submit(deezer_to_spotify, song_part, artist_part)
    tid, conf = f_ddg.result()
    exact_song, exact_artist = song_part, artist_part
    if conf < 2:  # nije sigurno -> sačekaj Deezer i probaj sa tačnim nazivom
        _, exact_song, exact_artist = f_dz.result()
        if _normalize_title(f"{exact_song} {exact_artist}") != _normalize_title(clean_q):
            tid2, conf2 = ddg_spotify_track(exact_song, exact_artist)
            if conf2 > conf:
                tid, conf = tid2, conf2
        if conf == 0:
            print(" [DDG]: naslov se ne poklapa, uzimam prvi rezultat")
    tid = tid or spotify_api_search(exact_song, exact_artist)  # API samo ako postoje ključevi
    if tid:
        print(f" [SPOTIFY ID]: {tid}")
        cache[clean_q.lower()] = tid
        with open(CACHE_FILE, "w") as f:
            json.dump(cache, f)
        return tid
    _last_exact[0] = f"{exact_song} {exact_artist}".strip()
    return None


_last_exact = [""]
_pool = ThreadPoolExecutor(max_workers=4)
_stt_pool = ThreadPoolExecutor(max_workers=1)


def play_spotify_track(query: str) -> Optional[str]:
    if "|" in query:
        song, artist = [p.strip() for p in query.split("|", 1)]
        query = f"{fuzzy_music(song)} | {fuzzy_music(artist)}"
    else:
        query = fuzzy_music(query)
    if not RUSTIFY:  # Rustify se ionako otvara ponovo, sa pesmom
        start_music_app()

    track_id = find_spotify_track_id(query)
    clean_q = " ".join(p.strip() for p in query.split("|") if p.strip())
    if track_id:
        print(f" [SPOTIFY -> DIRECT TRACK]: {track_id} ({MUSIC_PLAYER})")
        if RUSTIFY:
            return None if rustify_play(track_id) else "Sorry, Rustify didn't start the song"
        spotify_open_uri(f"spotify:track:{track_id}")
        return None
    clean_q = _last_exact[0] or clean_q
    print(f" [SPOTIFY -> SEARCH]: {clean_q}")
    return search_music_app(clean_q) or f"Opened {clean_q} in Spotify"


_YT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
    "Cookie": "CONSENT=YES+cb; SOCS=CAI",  # preskače EU stranicu za kolačiće
}


def youtube_results(query: str, newest: bool = False) -> list:
    """Lista (video_id, naslov) sa YouTube pretrage, redom kao na sajtu (bez reklama)."""
    params = {"search_query": query}
    if newest:
        params["sp"] = "CAI%3D"  # sortiraj po datumu
    url = "https://www.youtube.com/results?" + urllib.parse.urlencode(params).replace("CAI%253D", "CAI%3D")
    try:
        req = urllib.request.Request(url, headers=_YT_HEADERS)
        with urllib.request.urlopen(req, timeout=4) as resp:
            if "consent" in resp.geturl():
                print(" [YOUTUBE]: traži pristanak na kolačiće")
            html = resp.read().decode("utf-8", errors="ignore")
    except Exception as e:
        print(f" [YOUTUBE ERR]: {e}")
        return []
    out, seen = [], set()
    for m in re.finditer(r'"videoRenderer":\{"videoId":"([a-zA-Z0-9_-]{11})"', html):
        vid = m.group(1)
        if vid in seen:
            continue
        seen.add(vid)
        t = re.search(r'"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"', html[m.end(): m.end() + 4000])
        title = ""
        if t:
            try:
                title = json.loads(f'"{t.group(1)}"')
            except ValueError:
                title = t.group(1)
        out.append((vid, title))
    if not out:  # fallback: bilo koji videoId
        for vid in re.findall(r'"videoId":"([a-zA-Z0-9_-]{11})"', html):
            if vid not in seen:
                seen.add(vid)
                out.append((vid, ""))
    print(f" [YOUTUBE]: {len(out)} videa za '{query}'")
    return out


def play_youtube_nth(query: str, n: int = 1, browser: Optional[str] = None, mode: Optional[str] = None,
                     newest: bool = False) -> str:
    global last_yt_query
    if not query:
        return "Search for something on YouTube first"
    last_yt_query = query
    res = youtube_results(query, newest)
    if not res:
        open_url("https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query), browser, mode)
        return f"I opened YouTube results for {query}"
    idx = len(res) - 1 if n < 0 else min(n - 1, len(res) - 1)
    vid, title = res[idx]
    print(f" [YOUTUBE #{idx + 1}]: {title}")
    open_url(f"https://www.youtube.com/watch?v={vid}", browser, mode)
    return f"Playing {title}" if title else "Playing video"


def play_youtube_video(query: str, browser: Optional[str] = None):
    return play_youtube_nth(query, 1, browser)


def youtube_search(query: str, browser: Optional[str] = None, mode: Optional[str] = None) -> str:
    global last_yt_query
    last_yt_query = query
    open_url("https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query), browser, mode)
    return f"Searching {query} on YouTube"


def _set_yt_query(q: str):
    global last_yt_query
    last_yt_query = q


# =====================================================================
# OSTALO: tajmer, screenshot, lock
# =====================================================================
_timers: list = []  # [(kraj_unix, poruka, threading.Timer)]


def set_timer(seconds: int, message: str):
    def fire():
        print(f" [TAJMER]: {message}")
        notify("Jarvis", message)
        speak(message)
        _timers[:] = [t for t in _timers if t[2] is not th]

    th = threading.Timer(seconds, fire)
    th.daemon = True
    th.start()
    end = time.time() + seconds
    _timers.append((end, message, th))
    notify("Jarvis tajmer", f"{_human_duration(seconds)} - zvoni u {datetime.fromtimestamp(end):%H:%M:%S}")
    print(f" [TAJMER POSTAVLJEN]: {seconds}s -> zvoni u {datetime.fromtimestamp(end):%H:%M:%S}")


def timers_left() -> str:
    live = sorted(t for t in _timers if t[0] > time.time())
    if not live:
        return "No timers running"
    parts = []
    for end, _, _ in live:
        left = int(end - time.time())
        parts.append(f"{left // 60} minutes {left % 60} seconds" if left >= 60 else f"{left} seconds")
    return "Time left: " + ", and ".join(parts)


def cancel_timers() -> str:
    n = len(_timers)
    for _, _, th in _timers:
        th.cancel()
    _timers.clear()
    return f"Cancelled {n} timer{'s' if n != 1 else ''}" if n else "No timers running"


def take_screenshot() -> str:
    folder = os.path.expanduser("~/Pictures/Screenshots")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"jarvis_{datetime.now():%Y%m%d_%H%M%S}.png")
    if shutil.which("gnome-screenshot"):
        r = run(["gnome-screenshot", "-f", path], timeout=10)
        if r and r.returncode == 0:
            return "Screenshot saved"
    if hypr() and shutil.which("grim"):
        r = run(["grim", path], timeout=10)
        if r and r.returncode == 0:
            return "Screenshot saved"
    press("print")  # GNOME screenshot UI
    return "Screenshot"


def _human_duration(sec: int) -> str:
    """300 -> '5 minutes'"""
    if sec % 3600 == 0:
        n, u = sec // 3600, "hour"
    elif sec % 60 == 0:
        n, u = sec // 60, "minute"
    else:
        n, u = sec, "second"
    return f"{n} {u}{'s' if n != 1 else ''}"


# =====================================================================
# TTS (Piper -> zvučnik, strimovano)
# =====================================================================
_tts_queue: "queue.Queue[str]" = queue.Queue()


@functools.lru_cache(maxsize=1)
def _piper_rate() -> int:
    try:
        with open(PIPER_MODEL + ".json") as f:
            return int(json.load(f)["audio"]["sample_rate"])
    except Exception:
        return 22050


def speak(text: str):
    clean = re.sub(r"[*#`\"_]", "", text or "").strip()
    if clean:
        _tts_queue.put(clean[:600])


def _play_streaming(text: str):
    """Piper piše sirov PCM na stdout, puštamo ga odmah dok se generiše."""
    piper = subprocess.Popen([PIPER_BIN, "--model", PIPER_MODEL, "--output-raw"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=DEVNULL)
    piper.stdin.write((text.replace("\n", " ") + "\n").encode("utf-8"))
    piper.stdin.close()
    pending = b""
    try:
        with sd.RawOutputStream(samplerate=_piper_rate(), channels=1, dtype="int16") as out:
            while True:
                data = piper.stdout.read(4096)
                if not data:
                    break
                data = pending + data
                cut = len(data) - (len(data) % 2)
                pending = data[cut:]
                if cut:
                    out.write(data[:cut])
    finally:
        piper.stdout.close()
        try:
            piper.wait(timeout=5)
        except subprocess.TimeoutExpired:
            piper.kill()


def _play_wav(text: str):
    subprocess.run([PIPER_BIN, "--model", PIPER_MODEL, "--output_file", OUT_WAV],
                   input=text.encode("utf-8"), timeout=30, stdout=DEVNULL, stderr=DEVNULL)
    subprocess.run(["pw-play", OUT_WAV], timeout=60, stdout=DEVNULL, stderr=DEVNULL)


def _tts_worker():
    global is_speaking, mute_until
    use_stream = True
    while True:
        text = _tts_queue.get()
        is_speaking = True
        try:
            if use_stream:
                try:
                    _play_streaming(text)
                except Exception as e:
                    print(f" [TTS stream nije uspeo ({e}) -> prelazim na .wav]")
                    use_stream = False
                    _play_wav(text)
            else:
                _play_wav(text)
        except Exception as e:
            print(f" [TTS ERR]: {e}")
        finally:
            if _tts_queue.empty():
                mute_until = time.time() + 0.3  # da ne čuje odjek svog glasa
                is_speaking = False


# =====================================================================
# MIKROFON (stalno otvoren stream + pre-roll)
# =====================================================================
class Mic:
    def __init__(self):
        self.chunk = int(SAMPLE_RATE * CHUNK_SEC)
        self.q: "queue.Queue[np.ndarray]" = queue.Queue(maxsize=3000)
        self.floor = MIN_NOISE_FLOOR
        self.ambient = MIN_NOISE_FLOOR / 2.5
        self.last_cb = time.time()
        self.failures = 0
        self.stream = self._open_retry()

    def _open_retry(self, tries: int = 30):
        """Pri paljenju PC-ja PipeWire ume da padne i ustane. Dok ga nema, PortAudio ne vidi mikrofon,
        pa ga posle čekanja inicijalizujemo ponovo da bi opet pročitao uređaje."""
        for i in range(tries):
            try:
                return self._open()
            except sd.PortAudioError as e:
                if i == tries - 1:
                    raise
                print(f" [MIKROFON]: nije dostupan ({e}), pokušavam ponovo za 2 s...", flush=True)
                time.sleep(2)
                self._reinit()

    @staticmethod
    def _reinit():
        """PortAudio ponovo čita uređaje. Dok zvučni server ne radi, oba poziva pucaju; sledeći pokušaj ih ponavlja."""
        for step in (sd._terminate, sd._initialize):
            try:
                step()
            except sd.PortAudioError:
                pass

    def _open(self):
        return sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                              blocksize=self.chunk, callback=self._cb)

    def _cb(self, indata, frames, time_info, status):
        self.last_cb = time.time()  # znak da je stream živ (i dok Jarvis priča)
        if is_speaking or time.time() < mute_until:
            return  # dok Jarvis priča, ne slušamo sami sebe
        try:
            self.q.put_nowait(indata[:, 0].copy())
        except queue.Full:
            pass

    def start(self):
        self.stream.start()
        self.last_cb = time.time()

    def healthy(self) -> bool:
        try:
            active = self.stream.active
        except Exception:
            active = False
        return active and time.time() - self.last_cb < MIC_STALL_SEC

    def reopen(self):
        """Stream je pukao (ALSA xrun, mikrofon izvučen...) -> zatvori i otvori ponovo."""
        print(" [MIKROFON]: stream ne radi, ponovo ga otvaram...", flush=True)
        try:
            self.stream.abort()
        except Exception:
            pass
        try:
            self.stream.close()
        except Exception:
            pass
        try:  # "default" uređaj je PipeWire, on sam prati izvučen/ubačen mikrofon
            self.stream = self._open()
            self.start()
            self.failures = 0
            print(" [MIKROFON]: ponovo radi.", flush=True)
        except Exception as e:
            self.failures += 1
            self.last_cb = time.time()  # sledeći pokušaj tek posle MIC_STALL_SEC
            print(f" [MIKROFON]: otvaranje nije uspelo ({e}), pokušaj #{self.failures}", flush=True)
            time.sleep(min(10, self.failures))
            self._reinit()  # ako je PipeWire pao usred rada, stara veza je mrtva

    def calibrate(self, seconds: float = 0.6):
        need = max(1, int(seconds / CHUNK_SEC))
        chunks = []
        while len(chunks) < need:
            chunks.append(self.q.get(timeout=3))
        rms = float(np.sqrt(np.mean(np.concatenate(chunks) ** 2)))
        self.ambient = rms
        self.floor = max(MIN_NOISE_FLOOR, rms * 2.5)
        return self.floor

    def record_utterance(self) -> Optional[np.ndarray]:
        pre = deque(maxlen=max(1, int(PRE_ROLL_SEC / CHUNK_SEC)))
        buf, speaking, silence, voiced = [], False, 0, 0
        self.early = job = None  # early = prepoznavanje započeto u tišini; važi samo ako posle nje nema više govora
        max_sil = int(SILENCE_DURATION / CHUNK_SEC)
        early_sil = int(EARLY_STT_SEC / CHUNK_SEC)
        max_len = int(MAX_UTTERANCE_SEC / CHUNK_SEC)

        while True:
            try:
                c = self.q.get(timeout=0.3)
            except queue.Empty:
                if not self.healthy():
                    self.reopen()
                    return None
                if speaking:  # Jarvis je počeo da priča usred snimanja
                    break
                continue
            rms = float(np.sqrt(np.mean(c ** 2)))

            if not speaking:
                if rms > self.floor:
                    speaking = True
                    buf = list(pre) + [c]
                    voiced, silence = 1, 0
                    print("Slušam...", end="\r", flush=True)
                else:
                    pre.append(c)
                    # adaptivni prag (ako se promeni buka u sobi)
                    self.ambient = 0.98 * self.ambient + 0.02 * rms
                    self.floor = min(0.2, max(MIN_NOISE_FLOOR, self.ambient * 2.5))
            else:
                buf.append(c)
                if rms > self.floor * 0.7:  # histereza - tiši krajevi reči se ne seku
                    voiced += 1
                    silence = 0
                    self.early = None
                else:
                    silence += 1
                    # dok stari posao radi ne pravimo novi, da se ne gomilaju kod sporog govora
                    if (silence == early_sil and voiced * CHUNK_SEC >= MIN_SPEECH_SEC
                            and (job is None or job.done())):
                        self.early = job = _stt_pool.submit(transcribe, np.concatenate(buf).astype(np.float32))
                if silence >= max_sil or len(buf) >= max_len:
                    break

        if voiced * CHUNK_SEC < MIN_SPEECH_SEC:
            return None
        return np.concatenate(buf).astype(np.float32)


def _stt_prompt() -> tuple:
    """Prompt + hotwords: tvoje komande i fraze koje često koristiš -> Whisper ih lakše čuje."""
    try:
        trig = list(_custom)[:25]
        seen = [k for k, v in list(_learned.items())[-15:] if not v.get("alias")]
    except NameError:
        trig, seen = [], []
    extra = ", ".join(trig + seen)
    prompt = WHISPER_PROMPT + (" " + extra + "." if extra else "")
    return prompt[-900:], (", ".join(trig) or None)


_hotwords_ok = [True]


def transcribe(audio: np.ndarray) -> str:
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    if 0 < peak < 0.5:
        audio = audio * min(10.0, 0.5 / peak)  # tih mikrofon -> pojačaj
    prompt, hot = _stt_prompt()
    kw = dict(language="en", initial_prompt=prompt, beam_size=STT_BEAM, temperature=0.0,
              condition_on_previous_text=False, without_timestamps=True, vad_filter=True,
              vad_parameters={"min_silence_duration_ms": 400})
    if hot and _hotwords_ok[0]:
        kw["hotwords"] = hot
    try:
        segments, _ = stt_model.transcribe(audio, **kw)
    except TypeError:                      # starija faster-whisper verzija nema "hotwords"
        _hotwords_ok[0] = False
        kw.pop("hotwords", None)
        segments, _ = stt_model.transcribe(audio, **kw)
    parts = []
    for s in segments:
        # Whisper sam kaže da tu verovatno nema govora / da nije siguran -> izmišljen tekst iz šuma
        # ime "Jarvis" Whisper čuje sa lp oko -1.1 (kratka reč), pa ga stroži prag ne sme da baci
        wake = has_wake_word(s.text) and s.no_speech_prob <= 0.8
        # kratka komanda ("pause" -> "puzzle") je takođe nesigurna; ako je parser zna, nije izmišljena iz šuma
        unsure = s.avg_logprob < -1.0 and s.avg_logprob >= -1.6 and s.no_speech_prob <= 0.5 and s.compression_ratio <= 2.4
        if unsure and _is_command(s.text):
            wake = True
        if not wake and (s.no_speech_prob > 0.8 or (s.no_speech_prob > 0.5 and s.avg_logprob < -0.6)
                or s.avg_logprob < -1.0 or s.compression_ratio > 2.4):
            # u log, da se vidi ako filter proguta pravu komandu (pa da se pragovi podese)
            print(f" [odbačeno (Whisper nesiguran: nsp={s.no_speech_prob:.2f} lp={s.avg_logprob:.2f} "
                  f"cr={s.compression_ratio:.1f})]: {s.text.strip()}", flush=True)
            continue
        parts.append(s.text)
    text = " ".join(parts).strip()
    why = _hallucination(text)
    if why:
        print(f" [odbačeno ({why})]: {text}", flush=True)
        return ""
    return text


_FILLERS = {"uh", "um", "umm", "uhm", "ugh", "hmm", "hm", "mm", "mmm", "ah", "oh", "eh", "er", "huh",
            "you", "bye", "thanks", "thank you", "thank you for watching"}


def _is_command(text: str) -> bool:
    """Da li brzi parser zna ovu rečenicu (ništa ne izvršava)."""
    try:
        _plan_ctx["site"] = None
        return _plan_all(split_commands(normalize(text))) is not None
    except Exception:
        return False


def _hallucination(text: str) -> str:
    """Opšta provera teksta koji Whisper izmisli iz šuma: ponavljanja i sami uzvici."""
    low = text.lower()
    words = re.findall(r"[a-z0-9.']+", low)
    if not words:
        return ""
    if re.sub(r"[^a-z' ]", "", low).strip() in _FILLERS:
        return "uzvik"
    # ista reč/fraza ponovljena više puta: "0.3, 0.3, 0.3", "yes yes yes yes"
    if len(words) >= 4 and len(set(words)) / len(words) <= 0.4:
        return "ponavljanje"
    phrases = [p.strip() for p in re.split(r"[,.!?;]+", low) if p.strip()]
    if len(phrases) >= 3 and len(set(phrases)) == 1:
        return "ponavljanje"
    return ""


# =====================================================================
# FAJLOVI, FOLDERI, POKRETANJE KODA
# =====================================================================
FILE_EXTS = {
    "c", "h", "cpp", "hpp", "cc", "py", "java", "js", "ts", "html", "css", "json", "txt", "md", "sh", "pdf",
    "doc", "docx", "odt", "xls", "xlsx", "ods", "ppt", "pptx", "csv", "png", "jpg", "jpeg", "gif", "svg", "webp",
    "mp3", "mp4", "mkv", "wav", "zip", "rs", "go", "php", "sql", "xml", "yml", "yaml", "ini", "cfg", "conf",
    "log", "ipynb", "cs", "kt", "asm", "s",
}
SKIP_DIRS = {"venv", ".venv", "node_modules", "__pycache__", "site-packages", "snap", "dist-packages"}
_last_path = [""]  # poslednji otvoren/napravljen fajl ("open it in code")
_last_dir = [""]   # poslednji folder otvoren u Files (tu se prvo traži sledeći folder)
_last_failed = {"name": None, "kind": None, "app": None}  # za "it's in the usb"

_FOLDERS = {
    "downloads": ("DOWNLOAD", "~/Downloads"), "download": ("DOWNLOAD", "~/Downloads"),
    "documents": ("DOCUMENTS", "~/Documents"), "document": ("DOCUMENTS", "~/Documents"),
    "pictures": ("PICTURES", "~/Pictures"), "photos": ("PICTURES", "~/Pictures"), "images": ("PICTURES", "~/Pictures"),
    "music": ("MUSIC", "~/Music"), "videos": ("VIDEOS", "~/Videos"), "video": ("VIDEOS", "~/Videos"),
    "desktop": ("DESKTOP", "~/Desktop"), "screenshots": (None, "~/Pictures/Screenshots"),
}


_USB_WORDS = r"usb(?:\s+(?:drive|stick|disk|flash))?|flash(?:\s+drive)?|external\s+(?:drive|disk|ssd)|pen ?drive|stick"


def usb_mounts() -> list:
    """[(naziv, putanja)] za USB / spoljne diskove koji su montirani."""
    out = []
    r = run(["lsblk", "-J", "-o", "NAME,LABEL,MOUNTPOINT,TRAN,HOTPLUG,RM"])
    try:
        devs = json.loads(r.stdout)["blockdevices"] if r and r.stdout else []
    except (ValueError, KeyError):
        devs = []

    def yes(v):
        return v in (True, 1, "1", "true")

    def walk(d, removable):
        rem = removable or d.get("tran") == "usb" or yes(d.get("hotplug")) or yes(d.get("rm"))
        mp = d.get("mountpoint")
        if rem and mp and mp != "/" and not mp.startswith(("/boot", "/snap", "[")):
            out.append((d.get("label") or os.path.basename(mp), mp))
        for c in d.get("children") or []:
            walk(c, rem)
    for d in devs:
        walk(d, False)
    if not out:
        user = os.environ.get("USER") or os.path.basename(os.path.expanduser("~"))
        for base in (f"/media/{user}", f"/run/media/{user}"):
            for e in sorted(glob.glob(os.path.join(base, "*"))):
                if os.path.ismount(e):
                    out.append((os.path.basename(e), e))
    return out


def folder_path(name: str) -> Optional[str]:
    n = re.sub(r"^(?:the|my)\s+|\s+(?:folder|directory)$", "", name.lower().strip())
    if re.fullmatch(_USB_WORDS, n):
        m = usb_mounts()
        print(f" [USB]: {m if m else 'nijedan nije povezan'}")
        return m[0][1] if m else None
    if n in ("home", "home folder"):
        return os.path.expanduser("~")
    if re.fullmatch(_WAKE_RE, n):  # Whisper: "jarves folder", "jervis folder"
        return BASE_DIR
    if n not in _FOLDERS:
        return None
    xdg, fallback = _FOLDERS[n]
    if xdg and shutil.which("xdg-user-dir"):
        r = run(["xdg-user-dir", xdg])
        p = r.stdout.strip() if r and r.returncode == 0 else ""
        if p and p != os.path.expanduser("~") and os.path.isdir(p):
            return p
    return os.path.expanduser(fallback)


def spoken_filename(name: str) -> str:
    """'six dot c' -> '6.c', 'main underscore test dot py' -> 'main_test.py'"""
    n = words_to_digits(name.lower().strip())
    n = re.sub(r"\s*\b(?:dot|point)\b\s*", ".", n)
    n = re.sub(r"\s*\bunderscore\b\s*", "_", n)
    n = re.sub(r"\s*\b(?:dash|hyphen)\b\s*", "-", n)
    n = re.sub(r"\s*\.\s*", ".", n)
    return n.strip(" .")


def looks_like_file(name: str) -> bool:
    m = re.search(r"\.([a-z0-9]{1,5})$", name.lower())
    return bool(m and m.group(1) in FILE_EXTS)


def find_path(name: str, want_dir: bool = False, timeout: float = 3.0) -> Optional[str]:
    """Traži fajl/folder po imenu u home folderu (locate ako postoji, inače pretraga diska)."""
    name = name.strip().lower()
    if not name:
        return None
    home = os.path.expanduser("~")
    has_ext = "." in name

    def score(base: str) -> int:
        b = base.lower()
        if b == name:
            return 3
        if not has_ext and os.path.splitext(b)[0] == name:
            return 2
        if len(name) >= 4 and name in b:
            return 1
        return 0

    def allowed(rel: str) -> bool:
        return not any(p.startswith(".") or p in SKIP_DIRS for p in rel.split(os.sep) if p)

    cands = []
    loc = shutil.which("plocate") or shutil.which("locate")
    if loc:
        r = run([loc, "-i", "-b", "-l", "300", name], timeout=3)
        for p in (r.stdout.splitlines() if r else []):
            if p.startswith(home) and allowed(p[len(home):]) and score(os.path.basename(p)) \
                    and os.path.exists(p) and os.path.isdir(p) == want_dir:
                cands.append(p)
    if not cands:  # locate baza zna da kasni (novi fajlovi) -> ručna pretraga
        t_end = time.time() + timeout
        for root, dirs, files in os.walk(home):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS]
            for e in (dirs if want_dir else files):
                if score(e):
                    cands.append(os.path.join(root, e))
            if time.time() > t_end or len(cands) >= 30:
                break
    if not cands:
        return None

    def key(p):
        try:
            mt = os.path.getmtime(p)
        except OSError:
            mt = 0
        return score(os.path.basename(p)), mt

    return max(cands, key=key)


_KIND_EXTS = {
    "video": {"mp4", "mkv", "webm", "avi", "mov"}, "movie": {"mp4", "mkv", "webm", "avi", "mov"},
    "song": {"mp3", "wav", "flac", "ogg", "m4a"}, "music": {"mp3", "wav", "flac", "ogg", "m4a"},
    "picture": {"png", "jpg", "jpeg", "gif", "webp"}, "photo": {"png", "jpg", "jpeg", "gif", "webp"},
    "image": {"png", "jpg", "jpeg", "gif", "webp"}, "pdf": {"pdf"},
    "document": {"pdf", "doc", "docx", "odt", "txt"},
}
_STOP_TOKENS = {"and", "the", "feat", "ft", "official", "video", "audio", "lyrics", "hd", "4k"}


def _ftokens(s: str) -> list:
    s = _normalize_title(re.sub(r"[&_\-.()\[\]]", " ", s))
    return [w for w in s.split() if w not in _STOP_TOKENS]


def fuzzy_find_file(query: str, exts=None, root: Optional[str] = None, timeout: float = 3.0,
                    loose: bool = False) -> Optional[str]:
    """Nađe fajl i kad kažeš samo deo imena: 'jala brat buba coreli' -> 'Jala Brat & Buba Corelli & Coby - X.mp4'"""
    qt = _ftokens(query)
    if not qt:
        return None
    exts = {e.lower() for e in exts} if exts else None
    best = (0.0, 0.0, None)
    t_end = time.time() + timeout
    for dirpath, dirs, files in os.walk(root or os.path.expanduser("~")):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS]
        for f in files:
            stem, e = os.path.splitext(f)
            if exts and e[1:].lower() not in exts:
                continue
            ft = _ftokens(stem)
            if not ft:
                continue
            hits = sum(1 for w in qt if w in ft or difflib.get_close_matches(w, ft, n=1, cutoff=0.8))
            sc = hits / len(qt)
            if sc >= 0.6:
                sc += 0.1 * min(1.0, hits / len(ft))
            else:  # reči se ne poklapaju -> uporedi ceo naziv kao jedan string ("boyjaislikka" ~ "bojeislike")
                jr = difflib.SequenceMatcher(None, "".join(qt), "".join(ft)).ratio()
                need = 0.5 if loose else (0.6 if exts else 0.75)
                sc = jr if jr >= need else 0
                if not sc:
                    continue
            path = os.path.join(dirpath, f)
            try:
                mt = os.path.getmtime(path)
            except OSError:
                mt = 0.0
            if (sc, mt) > best[:2]:
                best = (sc, mt, path)
        if time.time() > t_end:
            break
    if best[2]:
        print(f" [NAĐEN FAJL ({best[0]:.2f})]: {best[2]}")
    return best[2]


def fuzzy_find_dir(query: str, root: Optional[str] = None, timeout: float = 3.0, loose: bool = False) -> Optional[str]:
    """loose=True kad tražiš u poznatom folderu (npr. u onom koji si upravo otvorio) -> prihvata i slabija poklapanja."""
    qt = _ftokens(query)
    if not qt:
        return None
    jq = "".join(qt)
    best = (0.0, 0, None)
    t_end = time.time() + timeout
    for dirpath, dirs, _files in os.walk(root or os.path.expanduser("~")):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS]
        depth = dirpath.count(os.sep)
        for d in dirs:
            ft = _ftokens(d)
            if not ft:
                continue
            if ft == qt or "".join(ft) == jq:
                sc = 2.0
            else:
                exact = sum(1 for w in qt if w in ft)
                hits = sum(1 for w in qt if w in ft or difflib.get_close_matches(w, ft, n=1, cutoff=0.8))
                tok = hits / len(qt)
                jr = difflib.SequenceMatcher(None, jq, "".join(ft)).ratio()
                if loose:
                    sc = max(tok if (tok >= 0.5 and exact) else 0, jr if jr >= 0.5 else 0)
                else:
                    sc = max(tok if tok >= 0.6 else 0, jr if jr >= 0.75 else 0)
            if sc and (sc, -depth) > best[:2]:
                best = (sc, -depth, os.path.join(dirpath, d))
        if time.time() > t_end:
            break
    if best[2]:
        print(f" [NAĐEN FOLDER ({best[0]:.2f})]: {best[2]}")
    return best[2]


def _win_title(w: dict) -> str:
    t = w.get("title")
    if t is None:
        r = _wc("GetTitle", w["id"])
        m = re.match(r"^\('(.*)',\)$", r.stdout.strip()) if r else None
        t = m.group(1) if m else ""
    return str(t)


def _files_windows_matching(what: str) -> list:
    """Files (Nautilus) prozori čiji naslov (= ime foldera) liči na 'what'."""
    wins = find_windows("files") or []
    if re.fullmatch(r"all|everything|every", what or ""):
        return wins
    if re.fullmatch(_USB_WORDS, what or ""):
        names = {"usb"}
        for lbl, mp in usb_mounts():  # naziv USB-a + imena foldera na njemu (do 3 nivoa)
            names.add(_normalize_title(lbl))
            base_depth = mp.rstrip("/").count(os.sep)
            for dp, ds, _f in os.walk(mp):
                ds[:] = [d for d in ds if not d.startswith(".")]
                names.update(_normalize_title(d) for d in ds)
                if dp.count(os.sep) - base_depth >= 2 or len(names) > 500:
                    ds[:] = []
        return [w for w in wins if _normalize_title(_win_title(w)) in names]
    q = "".join(_ftokens(what))
    out = []
    for w in wins:
        t = "".join(_ftokens(_win_title(w)))
        if q and t and (q == t or difflib.SequenceMatcher(None, q, t).ratio() >= 0.75):
            out.append(w)
    return out


def close_folder_windows(what: str) -> str:
    wins = _files_windows_matching(what)
    if not wins:
        return f"No {what} folder is open"
    for w in wins:
        if not (_wc("Close", w["id"]) or _wc("Close", w["id"], "false")):
            _wc("Activate", w["id"])
            time.sleep(0.15)
            press("ctrl+w")
    return f"Closed {len(wins)} folder{'s' if len(wins) > 1 else ''}"


def eject_usb() -> str:
    mounts = usb_mounts()
    if not mounts:
        return "No USB drive is connected"
    label, mp = mounts[0]
    for w in _files_windows_matching("usb"):  # zatvori Files prozore na USB-u
        _wc("Close", w["id"])
    if _last_dir[0].startswith(mp):
        _last_dir[0] = ""
    r = run(["gio", "mount", "-e", mp], timeout=15)
    if r and r.returncode == 0:
        return f"{label} is safe to remove"
    print(f" [EJECT ERR]: {(r.stderr if r else '').strip()}")
    return f"I couldn't eject {label}, something is still using it"


def _dir_candidates(name: str, root: Optional[str] = None):
    """Mogući folderi redom: zadati -> iznad trenutnog -> u trenutnom -> home -> USB."""
    if root:
        p = fuzzy_find_dir(name, root, loose=True)
        if p:
            yield p
        return
    last = _last_dir[0]
    if last and os.path.isdir(last):
        q = "".join(_ftokens(name))
        anc = last
        while anc not in ("/", "") and anc != os.path.dirname(anc):  # npr. "web" kad si u web/vezba za kon
            if "".join(_ftokens(os.path.basename(anc))) == q:
                yield anc
                break
            anc = os.path.dirname(anc)
        p = fuzzy_find_dir(name, last, timeout=1.5, loose=True)
        if p:
            yield p
    p = fuzzy_find_dir(name)
    if p:
        yield p
    for _label, mp in usb_mounts():
        p = fuzzy_find_dir(name, mp, timeout=2.0)
        if p:
            yield p


def find_dir_anywhere(name: str, root: Optional[str] = None) -> Optional[str]:
    return next(_dir_candidates(name, root), None)


def find_dir_in_parent(name: str, parent: str, root: Optional[str] = None) -> Optional[str]:
    """'vezba za kon' u 'web' folderu: probaj u svakom 'web' folderu koji postoji."""
    seen = set()
    for par in _dir_candidates(parent, root):
        if par in seen:
            continue
        seen.add(par)
        p = fuzzy_find_dir(name, par, timeout=1.5, loose=True)
        if p:
            return p
        if len(seen) >= 4:
            break
    return None


_EXT_RE = "|".join(sorted(FILE_EXTS | {"mkv", "webm", "avi", "mov", "flac", "ogg", "m4a"}, key=len, reverse=True))
_FOLDER_RE = r"downloads?|documents?|desktop|pictures|photos|music|videos?|home|jarvis|screenshots|" + _USB_WORDS


def find_file_anywhere(stem: str, exts=None, root: Optional[str] = None, exact: Optional[str] = None) -> Optional[str]:
    """Redosled: zadati folder -> folder koji si poslednji otvorio -> tačno ime (locate) -> home -> USB."""
    if root:
        return fuzzy_find_file(stem, exts, root, loose=True)
    last = _last_dir[0]
    if last and os.path.isdir(last):
        p = fuzzy_find_file(stem, exts, last, timeout=1.5, loose=True)
        if p:
            return p
    if exact:
        p = find_path(exact)
        if p:
            return p
    p = fuzzy_find_file(stem, exts)
    if p:
        return p
    for _label, mp in usb_mounts():
        p = fuzzy_find_file(stem, exts, mp, timeout=2.0)
        if p:
            return p
    return None


def plan_file_spoken(n: str) -> Optional["Action"]:
    """'start jala brat and buba coreli mp4 file in downloads', 'open 6.c in code', 'start viberzakon.html',
    'open video jala brat', 'play X mp3 from music', 'open zebra.epig' (nepoznata ekstenzija -> traži po imenu)"""
    t = re.sub(r"\bm\s*p\s*([34])\b", r"mp\1", n)
    t = re.sub(r"\bp\s*d\s*f\b", "pdf", t)
    m = re.fullmatch(
        r"(open|start|play|run|launch|show|watch|edit|compile|execute)\s+(?:the\s+|my\s+)?"
        r"(?:(file|video|movie|song|music|picture|photo|image|document|pdf)\s+)?(.+?)"
        rf"(?:(?:\s+(?:dot\s+)?|\.)({_EXT_RE}))?(?:\s+(?:file|video|song|track|document|picture|photo))?"
        rf"(?:\s+(?:in|from|on|inside)\s+(?:the\s+|my\s+)?({_FOLDER_RE})(?:\s+(?:folder|drive))?)?"
        r"(?:\s+(?:in|with|using)\s+(code|vs code|editor|files|firefox|brave))?", t)
    if not m:
        return None
    verb, kind, name, ext, folder, app = m.groups()
    name = name.strip()
    if name in ("it", "that", "this", "this file", "the file"):
        return None  # "open it in code" -> rešava se ispod
    unknown_ext = None
    if not ext:
        mm = re.fullmatch(r"(.+?)\.([a-z0-9]{2,5})", name)
        if mm and mm.group(2) not in TLDS:  # "zebra.epig" -> traži "zebra" sa bilo kojom ekstenzijom
            name, unknown_ext = mm.group(1), mm.group(2)
    if not (ext or kind or folder or unknown_ext):
        return None
    stem = spoken_filename(name)
    exts = {ext} if ext else _KIND_EXTS.get(kind or "")
    exact = f"{stem}.{ext}" if ext else None

    def _go(stem=stem, exts=exts, exact=exact, folder=folder, verb=verb, app=app):
        root = None
        if folder:
            root = folder_path(folder)
            if not root:
                return f"I can't find the {folder}"
        p = find_file_anywhere(stem, exts, root, exact)
        if not p:
            return f"I couldn't find {stem}" + (f".{list(exts)[0]}" if exts and len(exts) == 1 else "")
        runnable = os.path.splitext(p)[1].lower() in RUNNERS
        if verb in ("run", "compile", "execute", "start") and runnable and not app:
            return run_file(p)
        return open_path(p, app)
    return Action("", _go, "code" if app and "code" in app else None)


def _match_in_dir(name: str, d: str):
    """'open web' / 'open vespa' kad si u folderu -> folder/fajl odmah unutra koji liči na to ime."""
    q = "".join(_ftokens(name))
    if not q or not d or not os.path.isdir(d):
        return None
    try:
        entries = os.listdir(d)
    except OSError:
        return None
    scored = []
    for e in entries:
        if e.startswith("."):
            continue
        is_dir = os.path.isdir(os.path.join(d, e))
        t = "".join(_ftokens(e if is_dir else os.path.splitext(e)[0]))
        if not t:
            continue
        r = 2.0 if t == q else difflib.SequenceMatcher(None, q, t).ratio()
        scored.append((r + (0.01 if is_dir else 0), os.path.join(d, e), t))  # folder ima prednost kad je isto
    if not scored:
        return None
    scored.sort(reverse=True)
    best = scored[0]
    second = next((x[0] for x in scored[1:] if x[2] != best[2]), 0.0)  # "vezba" i "vezba.html" su isto ime
    if best[0] >= 0.6 or (best[0] >= 0.5 and best[0] - second >= 0.08):
        return best[1]
    return None


def _desktop_for(key: str) -> Optional[dict]:
    a = APPS.get(key, {})
    if a.get("desktop"):
        e = next((x for x in desktop_index() if x["id"] == a["desktop"]), None)
        if e:
            return e
    return desktop_lookup(key)


def open_path(path: str, app: Optional[str] = None) -> str:
    _last_path[0] = path
    if os.path.isdir(path):
        _last_dir[0] = path
    name = os.path.basename(path.rstrip("/")) or path
    name = "".join(_CYR.get(c.lower(), c) if c.lower() in _CYR else c for c in name)  # ćirilica -> latinica za glas
    if os.path.isfile(path) and len(name) > 20:  # kraće za izgovor: bez ekstenzije i zagrada
        name = re.sub(r"\s*[(\[].*?[)\]]", "", os.path.splitext(name)[0]).strip() or name
        name = name if len(name) <= 40 else name[:40].rsplit(" ", 1)[0]
    a = (app or "").lower().strip()
    print(f" [OTVARAM]: {path}" + (f" u {a}" if a else ""))
    if a in ("code", "vs code", "vscode", "visual studio code", "editor"):
        if shutil.which("code"):
            spawn(["code", path])
        elif flatpak_installed("com.visualstudio.code"):
            spawn(["flatpak", "run", "com.visualstudio.code", path])
        else:
            spawn(["xdg-open", path])
        return f"Opening {name} in code"
    if a in ("files", "file manager", "nautilus", "folder", "file explorer"):
        spawn(["nautilus", "--select", path] if os.path.isfile(path) else ["nautilus", path])
        return f"Showing {name}"
    if a:
        key = resolve_app(a)
        if key in BROWSERS:
            cmd = browser_cmd(key)
            if cmd:
                spawn(cmd + [path])
                return f"Opening {name} in {key}"
        e = _desktop_for(key) if key else None
        if e and shutil.which("gtk-launch"):
            spawn(["gtk-launch", e["id"], path])
            return f"Opening {name} in {key}"
    spawn(["xdg-open", path])
    return f"Opening {name}"


RUNNERS = {
    ".c": "gcc {f} -o /tmp/jarvis_run -lm && /tmp/jarvis_run",
    ".cpp": "g++ {f} -o /tmp/jarvis_run && /tmp/jarvis_run",
    ".cc": "g++ {f} -o /tmp/jarvis_run && /tmp/jarvis_run",
    ".py": "python3 {f}",
    ".sh": "bash {f}",
    ".js": "node {f}",
    ".java": "java {f}",
    ".rs": "rustc {f} -o /tmp/jarvis_run && /tmp/jarvis_run",
    ".go": "go run {f}",
    ".php": "php {f}",
}


def open_terminal(where: Optional[str], cmd: Optional[str]) -> str:
    """'open a terminal [in X folder] [and run Y]' -> ptyxis (ili drugi terminal) u tom folderu."""
    path = os.path.expanduser("~")
    if where:
        path = folder_path(where) or find_dir_anywhere(re.sub(r"^(?:the|my)\s+|\s+(?:folder|directory)$", "", where))
        if not path:
            return f"I couldn't find the {where} folder"
    if cmd:
        prog = cmd.split()[0]
        if not shutil.which(prog) or not bash_allowed(cmd)[0]:  # glas može doći i iz zvučnika (video)
            return f"I won't run {prog} in a terminal"
        run_in_terminal(cmd, path)
        return f"Running {prog}"
    if shutil.which("ptyxis"):
        spawn(["ptyxis", "--new-window", "--working-directory", path])
    elif shutil.which("gnome-terminal"):
        spawn(["gnome-terminal", f"--working-directory={path}"])
    else:
        spawn(["x-terminal-emulator"])
    return "Opening a terminal"


def run_in_terminal(cmd: str, cwd: str) -> bool:
    script = f"cd {shlex.quote(cwd)} && {cmd}; echo; read -n1 -r -p 'Pritisni bilo koji taster za izlaz...'"
    if shutil.which("ptyxis"):
        return spawn(["ptyxis", "--new-window", "-x", f"bash -c {shlex.quote(script)}"])
    if shutil.which("gnome-terminal"):
        return spawn(["gnome-terminal", "--", "bash", "-c", script])
    if shutil.which("kgx"):
        return spawn(["kgx", "-e", f"bash -c {shlex.quote(script)}"])
    return spawn(["x-terminal-emulator", "-e", "bash", "-c", script])


def run_file(path: str) -> str:
    _last_path[0] = path
    ext = os.path.splitext(path)[1].lower()
    tpl = RUNNERS.get(ext)
    if not tpl:
        return f"I don't know how to run {ext or 'that'} files"
    cmd = tpl.format(f=shlex.quote(os.path.basename(path)))
    print(f" [POKREĆEM KOD]: {cmd}  (u {os.path.dirname(path)})")
    run_in_terminal(cmd, os.path.dirname(path))
    return f"Running {os.path.basename(path)}"


def create_item(name: str, where: Optional[str], is_dir: bool) -> str:
    base = folder_path(where or "desktop") or os.path.expanduser("~")
    path = os.path.join(base, name)
    if os.path.exists(path):
        _last_path[0] = path
        return f"{name} already exists"
    try:
        if is_dir:
            os.makedirs(path)
        else:
            open(path, "a").close()
    except OSError as e:
        print(f" [GREŠKA]: {e}")
        return f"I couldn't create {name}"
    _last_path[0] = path
    print(f" [NAPRAVLJENO]: {path}")
    return f"Created {name} in {where or 'desktop'}"


def open_last_download() -> str:
    d = folder_path("downloads")
    try:
        files = [os.path.join(d, f) for f in os.listdir(d)
                 if not f.startswith(".") and not f.endswith((".part", ".crdownload"))]
    except OSError:
        files = []
    if not files:
        return "Downloads folder is empty"
    return open_path(max(files, key=os.path.getmtime))


# =====================================================================
# SISTEM: temperatura, CPU, RAM, disk, IP
# =====================================================================
def _read(path: str) -> Optional[str]:
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


def _hwmon_temp(names) -> Optional[float]:
    for d in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        if _read(os.path.join(d, "name")) in names:
            v = _read(os.path.join(d, "temp1_input"))
            if v and v.lstrip("-").isdigit():
                return int(v) / 1000
    return None


def cpu_temp() -> str:
    t = _hwmon_temp(("k10temp", "zenpower", "coretemp"))
    return f"CPU is at {t:.0f} degrees" if t is not None else "I can't read the CPU temperature"


def gpu_temp() -> str:
    t = _hwmon_temp(("amdgpu", "nouveau", "radeon"))
    if t is None and shutil.which("nvidia-smi"):
        r = run(["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader"])
        if r and r.stdout.strip().isdigit():
            t = float(r.stdout.strip())
    return f"GPU is at {t:.0f} degrees" if t is not None else "I can't read the GPU temperature"


def _cpu_times():
    vals = [int(x) for x in (_read("/proc/stat") or "cpu 0 0 0 0").splitlines()[0].split()[1:]]
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    return idle, sum(vals)


def cpu_usage() -> str:
    i1, t1 = _cpu_times()
    time.sleep(0.3)
    i2, t2 = _cpu_times()
    usage = 100 * (1 - (i2 - i1) / max(1, t2 - t1))
    return f"CPU usage is {usage:.0f} percent"


def ram_usage() -> str:
    info = {}
    for line in (_read("/proc/meminfo") or "").splitlines():
        k, _, v = line.partition(":")
        info[k] = int(v.split()[0]) if v.split() else 0
    total, avail = info.get("MemTotal", 0), info.get("MemAvailable", 0)
    if not total:
        return "I can't read memory usage"
    used = (total - avail) / 1048576
    return f"Using {used:.1f} of {total / 1048576:.0f} gigabytes of RAM"


def disk_space() -> str:
    u = shutil.disk_usage(os.path.expanduser("~"))
    return f"{u.free / 1e9:.0f} gigabytes free out of {u.total / 1e9:.0f}"


def local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
            sk.connect(("1.1.1.1", 80))
            ip = sk.getsockname()[0]
        return f"Your local IP is {ip.replace('.', ' dot ')}"
    except OSError:
        return "I'm not connected to a network"


def uptime() -> str:
    sec = int(float((_read("/proc/uptime") or "0").split()[0]))
    h, m = sec // 3600, (sec % 3600) // 60
    return f"Up for {h} hours and {m} minutes" if h else f"Up for {m} minutes"


def system_status() -> str:
    return f"{cpu_usage()}. {cpu_temp()}. {ram_usage()}."


# =====================================================================
# VREME (wttr.in), PREVOD, CLIPBOARD, BELEŠKE, KALKULATOR
# =====================================================================
WEATHER_CITY = "Belgrade"


def weather(city: Optional[str] = None) -> str:
    c = (city or WEATHER_CITY).strip()
    url = f"https://wttr.in/{urllib.parse.quote(c)}?format=%C,+%t,+feels+like+%f&m"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "curl/8.5"})
        with urllib.request.urlopen(req, timeout=5) as r:
            txt = r.read().decode("utf-8", errors="ignore").strip()
    except Exception as e:
        print(f" [VREME ERR]: {e}")
        return "I can't get the weather right now"
    if not txt or "unknown location" in txt.lower() or len(txt) > 120:
        return f"I don't know the weather for {c}"
    txt = re.sub(r"\+?(-?\d+)\s*°C", r"\1 degrees", txt)
    return f"In {c.title()}: {txt}"


LANGS = {"serbian": "sr", "english": "en", "german": "de", "french": "fr", "spanish": "es", "italian": "it",
         "russian": "ru", "croatian": "hr", "bosnian": "bs", "greek": "el", "turkish": "tr", "hungarian": "hu",
         "japanese": "ja", "chinese": "zh-CN", "portuguese": "pt", "dutch": "nl", "polish": "pl"}


def translate(text: str, lang: str) -> str:
    code = LANGS.get(lang, "sr")
    open_url("https://translate.google.com/?" + urllib.parse.urlencode({"sl": "auto", "tl": code, "text": text, "op": "translate"}))
    return f"Translating to {lang}"


def clipboard_text() -> str:
    r = run(["wl-paste", "--no-newline"]) if shutil.which("wl-paste") else None
    return r.stdout if (r and r.returncode == 0) else ""


def copy_to_clipboard(text: str) -> str:
    if not shutil.which("wl-copy"):
        return "Install wl-clipboard first"
    try:
        subprocess.run(["wl-copy"], input=text.encode("utf-8"), timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return "I couldn't copy that"
    print(f" [CLIPBOARD]: {text[:60]}")
    return "Copied to the PC clipboard"


def read_clipboard() -> str:
    if not shutil.which("wl-paste"):
        return "Install wl-clipboard first"
    t = clipboard_text().strip()
    return f"Clipboard says: {t[:250]}" if t else "Clipboard is empty"


NOTES_FILE = os.path.join(BASE_DIR, "notes.txt")


def add_note(text: str) -> str:
    os.makedirs(BASE_DIR, exist_ok=True)
    with open(NOTES_FILE, "a", encoding="utf-8") as f:
        f.write(f"[{datetime.now():%Y-%m-%d %H:%M}] {text.strip()}\n")
    print(f" [BELEŠKA]: {text}")
    return "Noted"


def read_notes(n: int = 3) -> str:
    lines = [l for l in (_read(NOTES_FILE) or "").splitlines() if l.strip()]
    if not lines:
        return "You have no notes"
    last = [re.sub(r"^\[[^\]]+\]\s*", "", l) for l in lines[-n:]]
    return "Your last notes: " + ". ".join(last)


def _remote_typing_blocked() -> bool:
    return bool(getattr(_req_ctx, "remote", False)) and not REMOTE_ALLOW_TYPING


def type_text(text: str) -> str:
    if _remote_typing_blocked():
        print(f" [BLOKIRANO SA TELEFONA - kucanje]: {text[:60]}")
        return "Typing from the phone is turned off on the PC."
    if _ydotool(["type", "--key-delay", "3", "--", text]):
        print(f" [KUCAM]: {text}")
    return ""


_MATH_WORDS = [
    (r"\bto the power of\b", "**"), (r"\bsquared\b", "**2"), (r"\bcubed\b", "**3"),
    (r"\bmultiplied by\b|\btimes\b|\bx\b", "*"), (r"\bdivided by\b|\bover\b", "/"),
    (r"\bplus\b|\band\b", "+"), (r"\bminus\b", "-"), (r"\bmod(?:ulo)?\b", "%"),
]
_MATH_NODES = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Add, ast.Sub, ast.Mult,
               ast.Div, ast.Pow, ast.USub, ast.UAdd, ast.Mod, ast.FloorDiv)


def _safe_eval(expr: str) -> Optional[float]:
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        return None
    for node in ast.walk(tree):
        if not isinstance(node, _MATH_NODES):
            return None
        if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float)):
            return None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):
            if not (isinstance(node.right, ast.Constant) and abs(node.right.value) <= 100):
                return None
    try:
        return eval(compile(tree, "<math>", "eval"), {"__builtins__": {}}, {})
    except (ZeroDivisionError, OverflowError, ValueError):
        return None


def try_math(s: str) -> Optional[str]:
    m = re.match(r"^(?:what is|whats|calculate|compute|how much is)\s+(.+?)\??$", s)
    if not m:
        return None
    e = words_to_digits(m.group(1)).replace(",", " ")
    sq = re.fullmatch(r"(?:the\s+)?square root of\s+(\d+(?:\.\d+)?)", e)
    if sq:
        val = math.sqrt(float(sq.group(1)))
    else:
        pc = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:%|percent)\s+of\s+(\d+(?:\.\d+)?)", e)
        if pc:
            e = f"{pc.group(1)}/100*{pc.group(2)}"
        for p, r in _MATH_WORDS:
            e = re.sub(p, r, e)
        e = re.sub(r"\s+", "", e)
        if not re.fullmatch(r"[\d.+\-*/%()]+", e) or not re.search(r"\d\)?[+\-*/%]", e):
            return None
        val = _safe_eval(e)
        if val is None:
            return None
    if isinstance(val, float):
        val = int(val) if val.is_integer() else round(val, 4)
    return f"That's {val}"


# =====================================================================
# MEDIJI: šta svira, shuffle, repeat
# =====================================================================
def now_playing() -> str:
    players = get_matched_players("any")
    playing = [p for p in players if get_player_status(p) == "playing"] or players
    for p in playing:
        r = run(["playerctl", "-p", p, "metadata", "--format", "{{artist}} - {{title}}"])
        txt = r.stdout.strip() if r else ""
        if txt.strip(" -"):
            return f"This is {txt.strip(' -')}"
    return "Nothing is playing"


def set_shuffle(target: str, mode: str) -> str:
    p = (get_matched_players(target) or [None])[0]
    run((["playerctl", "-p", p] if p else ["playerctl"]) + ["shuffle", mode])
    return f"Shuffle {mode.lower()}"


def set_repeat(target: str, mode: str) -> str:
    p = (get_matched_players(target) or [None])[0]
    run((["playerctl", "-p", p] if p else ["playerctl"]) + ["loop", mode])
    return {"Track": "Repeating this song", "Playlist": "Repeating playlist", "None": "Repeat off"}[mode]


# =====================================================================
# GNOME PODEŠAVANJA, PROZORI NA MONITORIMA, PREČICE
# =====================================================================
SETTINGS_PANELS = {
    "wifi": "wifi", "wi-fi": "wifi", "wi fi": "wifi", "internet": "wifi", "bluetooth": "bluetooth",
    "sound": "sound", "audio": "sound", "display": "display", "displays": "display", "monitor": "display",
    "screen": "display", "power": "power", "battery": "power", "network": "network", "background": "background",
    "wallpaper": "background", "notifications": "notifications", "notification": "notifications",
    "keyboard": "keyboard", "mouse": "mouse", "touchpad": "mouse", "printers": "printers", "printer": "printers",
    "privacy": "privacy", "apps": "applications", "applications": "applications", "users": "system",
    "date": "system", "time": "system", "appearance": "ubuntu", "dock": "ubuntu", "system": "system",
}


def open_settings(panel: str) -> str:
    p = SETTINGS_PANELS.get(panel, panel)
    # van GNOME-a gnome-control-center neće da se pokrene bez ovoga
    spawn(f"XDG_CURRENT_DESKTOP=GNOME gnome-control-center {shlex.quote(p)}" if hypr() else ["gnome-control-center", p])
    return f"Opening {panel} settings"


def _gset(schema: str, key: str, value: str):
    run(["gsettings", "set", schema, key, value])


def dark_mode(on: bool) -> str:
    _gset("org.gnome.desktop.interface", "color-scheme", "prefer-dark" if on else "default")
    r = run(["gsettings", "get", "org.gnome.desktop.interface", "gtk-theme"])
    theme = r.stdout.strip().strip("'") if r else ""
    if theme.startswith("Yaru"):
        base = re.sub(r"-dark$", "", theme)
        _gset("org.gnome.desktop.interface", "gtk-theme", f"{base}-dark" if on else base)
    return "Dark mode on" if on else "Light mode on"


def night_light(on: bool) -> str:
    if hypr():  # nema GNOME settings daemon-a -> Hyprland screen shader (topli tonovi)
        shader = os.path.join(os.path.dirname(os.path.abspath(__file__)), "nightlight.glsl")
        run(["hyprctl", "keyword", "decoration:screen_shader", shader if on else "[[EMPTY]]"])
        return f"Night light {'on' if on else 'off'}"
    _gset("org.gnome.settings-daemon.plugins.color", "night-light-enabled", "true" if on else "false")
    return f"Night light {'on' if on else 'off'}"


def _bt_powered() -> Optional[bool]:
    r = run(["bluetoothctl", "show"], timeout=4)
    if not r or r.returncode != 0:
        return None
    m = re.search(r"Powered:\s*(yes|no)", r.stdout)
    return (m.group(1) == "yes") if m else None


def bluetooth(on: Optional[bool]) -> str:
    """on=True/False, None = prebaci. rfkill (kao GNOME prekidač) + bluetoothctl, bez sudo."""
    if on is None:
        cur = _bt_powered()
        on = not cur if cur is not None else True
    if on:
        run(["rfkill", "unblock", "bluetooth"])
        for _ in range(6):  # adapteru treba trenutak posle unblock-a
            r = run(["bluetoothctl", "power", "on"], timeout=4)
            if r and r.returncode == 0 and _bt_powered():
                return "Bluetooth on"
            time.sleep(0.3)
        return "Sorry, I couldn't turn Bluetooth on"
    run(["bluetoothctl", "power", "off"], timeout=4)
    r = run(["rfkill", "block", "bluetooth"])
    return "Bluetooth off" if r and r.returncode == 0 else "Sorry, I couldn't turn Bluetooth off"


PREKIDAC_URL = "http://127.0.0.1:8780/cmd/"  # prekidac.service (Claude Code/arduino): BLE -> BT05 -> Arduino -> servo
PREKIDAC_TOKEN_FILE = os.path.expanduser("~/.config/prekidac_token")  # pravi ga prekidac servis (chmod 600)


def room_light(on: bool) -> str:
    """Svetlo u sobi preko prekidac servisa. Ide kroz servis (ne direktno), jer on drži jedinu BLE vezu i lock."""
    try:
        with open(PREKIDAC_TOKEN_FILE) as f:
            tok = f.read().strip()
        req = urllib.request.Request(PREKIDAC_URL + ("1" if on else "2"), method="POST", headers={"X-Token": tok})
        with urllib.request.urlopen(req, timeout=45):
            return "Light on" if on else "Light off"
    except Exception as e:
        print(f" [svetlo] greška: {getattr(e, 'read', lambda: b'')().decode(errors='ignore') or e}", flush=True)
        return "Sorry, the light switch didn't respond"


_ddc_displays: list = []


def _ddc_list() -> list:
    """Monitori koji podržavaju DDC/CI (osvetljenje se menja u samom monitoru). Keš posle prvog puta."""
    if not _ddc_displays:
        r = run(["ddcutil", "detect", "--brief"], timeout=20)
        if r and r.returncode == 0:
            _ddc_displays.extend(re.findall(r"^Display\s+(\d+)", r.stdout, re.M))
    return _ddc_displays


def brightness(mode: str, val: int = 15) -> str:
    """mode: 'set' (val = 0-100), 'up' / 'down' (val = korak). Spoljni monitor preko ddcutil-a (DDC/CI)."""
    if not shutil.which("ddcutil"):
        return "Brightness needs ddcutil. Install it first."
    displays = _ddc_list()
    if not displays:
        return "Sorry, your monitor doesn't allow brightness control"
    val = max(0, min(100, int(val)))
    args = ["setvcp", "10", str(val)] if mode == "set" else ["setvcp", "10", "+" if mode == "up" else "-", str(val)]
    for d in displays:  # svaki monitor posebno, u pozadini (ddcutil je spor ~0.3 s)
        spawn(["ddcutil", "--display", d, "--noverify"] + args)
    if mode == "set":
        return f"Brightness {val} percent"
    return "Brighter" if mode == "up" else "Darker"


def do_not_disturb(on: bool) -> str:
    if hypr() and shutil.which("swaync-client"):  # u Hyprland-u obaveštenja prikazuje swaync, ne GNOME
        run(["swaync-client", "-dn" if on else "-df"])
        return f"Do not disturb {'on' if on else 'off'}"
    _gset("org.gnome.desktop.notifications", "show-banners", "false" if on else "true")
    return f"Do not disturb {'on' if on else 'off'}"


def window_keys(app: Optional[str], combo: str, label: str) -> str:
    if app:
        focus_window(app)
        time.sleep(0.35)
    return label if press(combo) else "Keyboard control is not working"


_KEY_ALIASES = {
    "control": "ctrl", "ctl": "ctrl", "windows": "super", "win": "super", "meta": "super", "command": "super",
    "escape": "esc", "return": "enter", "del": "delete", "spacebar": "space", "print screen": "print",
    "page up": "pageup", "page down": "pagedown", "arrow up": "up", "arrow down": "down",
    "arrow left": "left", "arrow right": "right", "minus": "minus", "equals": "equal",
}


def parse_combo(text: str) -> Optional[str]:
    t = " " + text.lower().replace("+", " ").replace(" plus ", " ") + " "
    for k, v in sorted(_KEY_ALIASES.items(), key=lambda kv: -len(kv[0])):
        t = t.replace(f" {k} ", f" {v} ")
    toks = [x for x in t.split() if x not in ("and", "the", "key", "button")]
    if not toks or any(x not in KEYCODES for x in toks):
        return None
    return "+".join(toks)


# =====================================================================
# NAPAJANJE (uz potvrdu "yes")
# =====================================================================
_pending = {"fn": None, "desc": "", "until": 0.0}
_shutdown_timer = [None]


def ask_confirm(desc: str, fn: Callable[[], Optional[str]]) -> str:
    _pending.update(fn=fn, desc=desc, until=time.time() + 15)
    return f"Are you sure you want to {desc}? Say yes to confirm."


def schedule_shutdown(minutes: int) -> str:
    if _shutdown_timer[0]:
        _shutdown_timer[0].cancel()
    th = threading.Timer(minutes * 60, lambda: run(["systemctl", "poweroff"]))
    th.daemon = True
    th.start()
    _shutdown_timer[0] = th
    notify("Jarvis", f"Računar se gasi za {minutes} min (reci 'cancel shutdown')")
    return f"Shutting down in {minutes} minutes"


def cancel_shutdown() -> str:
    if _shutdown_timer[0]:
        _shutdown_timer[0].cancel()
        _shutdown_timer[0] = None
        return "Shutdown cancelled"
    return "No shutdown is scheduled"


HELP_TEXT = ("I can open, close, focus, minimize and maximize apps, open and run files, control music and videos, "
             "browser tabs, volume, timers, notes, weather, system info, screenshots, dark mode and much more.")


_LIGHT_WORDS = {"light", "lights", "lamp", "turn", "switch", "put", "the", "my", "room", "please", "on", "off",
                "kill", "now", "jarvis"}
_BT_WORDS = {"bluetooth", "turn", "switch", "toggle", "put", "the", "my", "please", "on", "off", "enable", "disable",
             "activate", "deactivate", "start", "kill", "now", "jarvis"}


def plan_extra(s: str, n: str, ctx: Optional[str]) -> Optional["Action"]:
    """Nove komande. s = normalizovan tekst, n = isti tekst sa brojevima umesto reči."""
    # --- Kucanje u lančanoj komandi ("open firefox and type hello") ---
    m = re.fullmatch(r"type\s+(?:out\s+)?(.+)", s)
    if m:
        txt = m.group(1)
        return Action("", lambda txt=txt: type_text(txt))

    # --- Pomoć ---
    if re.fullmatch(r"(?:what can you do|help|what are your commands|show commands)", s):
        return Action(HELP_TEXT)

    # --- Kalkulator ---
    r = try_math(s)
    if r:
        return Action(r)

    # --- Vreme napolju ---
    m = re.search(r"\bweather\b(?:\s+like)?(?:\s+(?:in|for)\s+([a-z ]+?))?(?:\s+(?:like|outside|today|now|right now))*$", s)
    if m or re.search(r"\bhow (?:cold|hot|warm) is it\b|\bis it (?:cold|raining)\b", s):
        city = m.group(1) if m else None
        return Action("", lambda city=city: weather(city))

    # --- Sistem info ---
    if re.search(r"\b(?:cpu|processor)\b.*\b(?:temp|temperature|hot)\b|\bhow hot is (?:the\s+)?(?:cpu|processor|pc|computer)\b", s):
        return Action("", cpu_temp)
    if re.search(r"\b(?:gpu|graphics card|graphics)\b.*\b(?:temp|temperature|hot)\b", s):
        return Action("", gpu_temp)
    if re.search(r"\b(?:cpu|processor)\s+(?:usage|load)\b|\bhow busy is the (?:cpu|computer)\b", s):
        return Action("", cpu_usage)
    if re.search(r"\b(?:ram|memory)\s+(?:usage|used)\b|\bhow much (?:ram|memory)\b", s):
        return Action("", ram_usage)
    if re.search(r"\b(?:disk|storage)\s+(?:space|usage|left)\b|\bhow much (?:space|storage)\b|\bfree space\b", s):
        return Action("", disk_space)
    if re.search(r"\b(?:my\s+)?ip address\b|\bwhats my ip\b|\bwhat is my ip\b", s):
        return Action("", local_ip)
    if re.search(r"\buptime\b|\bhow long (?:has|have) (?:the\s+)?(?:pc|computer|you) been (?:on|running)\b", s):
        return Action("", uptime)
    if re.fullmatch(r"(?:system|computer|pc) (?:status|info|report)|how is (?:the|my) (?:pc|computer) doing", s):
        return Action("", system_status)

    # --- Šta svira ---
    if re.search(r"\bwhat\s*(?:s|is)?\s+(?:this\s+)?(?:song|track)\b|\bwhat song is (?:this|playing)\b|"
                 r"\bwhos? (?:sings|singing) (?:this|it)\b|\bwhats playing\b|\bwhat is playing\b", s):
        return Action("", now_playing)
    m = re.fullmatch(r"(?:turn\s+)?shuffle(?:\s+(on|off))?(?:\s+(?:on\s+)?(spotify|firefox|brave))?", s)
    if m:
        tgt = m.group(2) or media_target(s, ctx)
        mode = {"on": "On", "off": "Off"}.get(m.group(1) or "", "Toggle")
        return Action("", lambda tgt=tgt, mode=mode: set_shuffle(tgt, mode))
    m = re.fullmatch(r"(?:turn\s+)?(?:repeat|loop)(?:\s+(?:this\s+)?(song|track|playlist|on|off))?(?:\s+(?:on\s+)?spotify)?", s)
    if m:
        mode = {"off": "None", "playlist": "Playlist"}.get(m.group(1) or "", "Track")
        return Action("", lambda mode=mode: set_repeat(media_target(s, ctx), mode))

    # --- Prevod ---
    m = re.match(r"^translate\s+(.+?)\s+(?:to|into|in)\s+(" + "|".join(LANGS) + r")$", s)
    if m:
        txt, lang = m.group(1), m.group(2)
        if txt in ("clipboard", "the clipboard", "this", "that"):
            return Action("", lambda lang=lang: translate(clipboard_text(), lang))
        return Action("", lambda txt=txt, lang=lang: translate(txt, lang))

    # --- Clipboard ---
    if re.search(r"\b(?:read|whats in|what is in)\s+(?:my\s+|the\s+)?clipboard\b", s):
        return Action("", read_clipboard)
    if re.search(r"\b(?:search|google)\s+(?:the\s+|my\s+)?clipboard\b", s):
        return Action("Searching", lambda: open_url("https://www.google.com/search?q=" + urllib.parse.quote_plus(clipboard_text())))

    # --- Beleške ---
    if re.search(r"\b(?:read|what are)\s+(?:my\s+)?notes\b", s):
        return Action("", read_notes)
    if re.search(r"\bopen\s+(?:my\s+)?notes\b", s):
        return Action("Opening notes", lambda: open_path(NOTES_FILE) if os.path.exists(NOTES_FILE) else "You have no notes")

    # --- Napajanje (sve traži potvrdu) ---
    m = re.fullmatch(r"(?:shut ?down|power off|turn off)(?:\s+(?:the\s+)?(?:computer|pc|system))?\s+in\s+(\d+)\s*(?:minutes?|mins?)", n)
    if m:
        mins = int(m.group(1))
        return Action("", lambda mins=mins: ask_confirm(f"shut down in {mins} minutes", lambda: schedule_shutdown(mins)))
    if re.fullmatch(r"cancel (?:the\s+)?shut ?down", s):
        return Action("", cancel_shutdown)
    if re.fullmatch(r"(?:shut ?down|power off)(?:\s+(?:the\s+)?(?:computer|pc|system))?|turn off (?:the\s+)?(?:computer|pc|system)", s):
        return Action("", lambda: ask_confirm("shut down the computer", lambda: run(["systemctl", "poweroff"]) and None))
    if re.fullmatch(r"(?:restart|reboot)(?:\s+(?:the\s+)?(?:computer|pc|system))?", s):
        return Action("", lambda: ask_confirm("restart the computer", lambda: run(["systemctl", "reboot"]) and None))
    if re.fullmatch(r"(?:suspend|sleep|hibernate)\s+(?:the\s+)?(?:computer|pc|system)|suspend", s):
        return Action("", lambda: ask_confirm("suspend the computer", lambda: run(["systemctl", "suspend"]) and None))
    if re.fullmatch(r"(?:log ?out|sign out)", s):
        return Action("", lambda: ask_confirm("log out", lambda: (hypr_dispatch("exit") if hypr() else run(["gnome-session-quit", "--logout", "--no-prompt"])) and None))
    if re.fullmatch(r"empty (?:the\s+)?(?:trash|recycle bin)", s):
        return Action("", lambda: ask_confirm("empty the trash", lambda: run(["gio", "trash", "--empty"]) and "Trash emptied"))

    # --- Podešavanja ---
    m = (re.fullmatch(r"(?:open\s+)?(?:the\s+)?([a-z -]+?)\s+settings", s)
         or re.fullmatch(r"(?:open\s+)?settings\s+(?:for\s+)?([a-z -]+)", s))
    if m and m.group(1).strip() in SETTINGS_PANELS:
        panel = m.group(1).strip()
        return Action("", lambda panel=panel: open_settings(panel))
    off = bool(re.search(r"\b(?:off|disable|deactivate|stop)\b", s))
    if re.search(r"\b(?:dark mode|dark theme)\b", s):
        return Action("", lambda off=off: dark_mode(not off))
    if re.search(r"\b(?:light mode|light theme)\b", s):
        return Action("", lambda off=off: dark_mode(off))
    if re.search(r"\bnight (?:light|mode)\b", s):
        return Action("", lambda off=off: night_light(not off))

    # --- Bluetooth: samo kad je cela rečenica "uključi/isključi bluetooth" (ne "connect bluetooth headphones") ---
    words = set(s.split())
    if "bluetooth" in words and words <= _BT_WORDS:
        want = (False if words & {"off", "disable", "deactivate", "kill"} else
                True if words & {"on", "enable", "activate", "start"} else None)
        if want is not None or words & {"toggle", "switch"}:
            return Action("", lambda want=want: bluetooth(want))

    # --- Svetlo u sobi (BT05 prekidač): samo "upali/ugasi svetlo", ne "light mode" ni "night light" ---
    if words & {"light", "lights", "lamp"} and words <= _LIGHT_WORDS and words & {"on", "off", "kill"}:
        return Action("", lambda on="on" in words: room_light(on))

    # --- Osvetljenje monitora ---
    if re.search(r"\bbrightness\b", s) or (re.search(r"\b(?:screen|monitor|display|it)\b", s)
                                           and re.search(r"\b(?:darker|brighter|dimmer|dim|brighten)\b", s)):
        m = re.search(r"\b(?:max(?:imum)?|full)\b", s)
        if m:
            return Action("", lambda: brightness("set", 100))
        m = re.search(r"\b(?:min(?:imum)?|lowest)\b", s)
        if m:
            return Action("", lambda: brightness("set", 10))
        num = re.search(r"\b(\d{1,3})\b", n)
        down = re.search(r"\b(?:down|lower|decrease|reduce|darker|dimmer|dim|less)\b", s)
        up = re.search(r"\b(?:up|raise|increase|higher|brighter|brighten|more)\b", s)
        # sa smerom je broj korak ("down 10", "down by 10"), osim "up TO 80" / "at 80" = tačna vrednost
        if (up or down) and not re.search(r"\b(?:to|at)\s+\d", n):
            k = int(num.group(1)) if num else 15
            return Action("", lambda k=k, d=bool(down): brightness("down" if d else "up", k))
        if num:
            v = int(num.group(1))
            return Action("", lambda v=v: brightness("set", v))
    if re.search(r"\bdo not disturb\b|\bdont disturb\b", s):
        return Action("", lambda off=off: do_not_disturb(not off))

    # --- Prozori: monitori, snap, radni prostori ---
    m = re.fullmatch(r"move\s+(.+?)\s+to\s+(?:the\s+)?(left|right|other|second|first|next|main|primary)\s*(?:monitor|screen|display)?", s)
    if m:
        tgt = _rest_app(m.group(1))
        if tgt is False or tgt == "all":
            return None
        d = "left" if m.group(2) in ("left", "first", "main", "primary") else "right"
        return Action("", lambda tgt=tgt, d=d: window_keys(tgt, f"super+shift+{d}", f"Moved to the {d} monitor"), tgt)
    m = re.fullmatch(r"(?:move\s+)?(.+?)\s+(?:to\s+(?:the\s+)?)?(left|right)(?:\s+(?:monitor|screen|display))?", s)
    if m and resolve_app(m.group(1)) and not re.search(r"\b(?:snap|half|side)\b", s):
        tgt, d = resolve_app(m.group(1)), m.group(2)
        return Action("", lambda tgt=tgt, d=d: window_keys(tgt, f"super+shift+{d}", f"Moved to the {d} monitor"), tgt)
    m = re.fullmatch(r"(?:snap|put|move)\s+(.+?)\s+(?:to\s+(?:the\s+)?)?(left|right)(?:\s+(?:side|half))?", s)
    if m:
        tgt = _rest_app(m.group(1))
        if tgt is False or tgt == "all":
            return None
        d = m.group(2)
        return Action("", lambda tgt=tgt, d=d: window_keys(tgt, f"super+{d}", f"Snapped {d}"), tgt)
    if re.fullmatch(r"(?:next|right) workspace|switch workspace|go to (?:the\s+)?next workspace", s):
        return Action("", lambda: window_keys(None, "super+pagedown", "Next workspace"))
    if re.fullmatch(r"(?:previous|left|last) workspace|go to (?:the\s+)?previous workspace", s):
        return Action("", lambda: window_keys(None, "super+pageup", "Previous workspace"))
    m = re.fullmatch(r"move\s+(.+?)\s+to\s+(?:the\s+)?(next|previous)\s+workspace", s)
    if m:
        tgt = _rest_app(m.group(1))
        if tgt is False or tgt == "all":
            return None
        combo = "super+shift+pagedown" if m.group(2) == "next" else "super+shift+pageup"
        return Action("", lambda tgt=tgt, combo=combo: window_keys(tgt, combo, "Moved"), tgt)

    # --- Prečice ---
    shortcuts = {
        r"copy(?: that| this| it)?": ("ctrl+c", "Copied"), r"paste(?: that| this| it)?": ("ctrl+v", ""),
        r"cut(?: that| this| it)?": ("ctrl+x", ""), r"undo(?: that| this| it)?": ("ctrl+z", ""),
        r"redo(?: that| this| it)?": ("ctrl+shift+z", ""), r"select all": ("ctrl+a", ""),
        r"save(?: it| this| that| the file| file)?": ("ctrl+s", "Saved"), r"zoom in": ("ctrl+equal", ""),
        r"zoom out": ("ctrl+minus", ""), r"reset zoom|normal zoom": ("ctrl+0", ""),
        r"find(?: on page)?|search (?:this|the) page": ("ctrl+f", ""), r"print(?: this| page)?": ("ctrl+p", ""),
        r"switch (?:window|windows|app|apps)": ("alt+tab", ""), r"show (?:all\s+)?(?:apps|applications|windows|overview)|overview": ("super", ""),
    }
    for pat, (combo, rep) in shortcuts.items():
        if re.fullmatch(pat, s):
            return Action(rep, lambda combo=combo: press(combo))
    m = re.fullmatch(r"(?:press|hit|push)\s+(.+?)(?:\s+(\d+)\s+times)?", n)
    if m:
        combo = parse_combo(m.group(1))
        if not combo:
            return None
        k = max(1, min(20, int(m.group(2) or 1)))

        def _press(combo=combo, k=k):
            if _remote_typing_blocked():
                print(f" [BLOKIRANO SA TELEFONA - taster]: {combo}")
                return "Key presses from the phone are turned off on the PC."
            for _ in range(k):
                press(combo)
                time.sleep(0.05)
        return Action("", _press)

    # --- USB ---
    m = re.fullmatch(rf"(?:open|show|go to)\s+(?:the\s+|my\s+)?(?:{_USB_WORDS})(?:\s+(?:folder|drive))?(?:\s+(?:in|with)\s+(code|files))?", s)
    if m:
        app = m.group(1) or "files"

        def _usb(app=app):
            p = folder_path("usb")
            return open_path(p, app) if p else "No USB drive is connected"
        return Action("", _usb)

    # --- "It's in the USB" / "look in downloads" -> ponovi poslednju neuspelu pretragu tamo ---
    m = re.fullmatch(rf"(?:(?:its|it is|it should be|look|try|check|search)\s+)?(?:in|on|inside)\s+(?:the\s+|my\s+)?({_FOLDER_RE})"
                     r"(?:\s+(?:folder|drive))?", s)
    if m and _last_failed["name"]:
        where = m.group(1)
        name, app = _last_failed["name"], _last_failed["app"] or "files"

        def _retry(name=name, where=where, app=app):
            root = folder_path(where)
            if not root:
                return f"I can't find the {where}"
            p = fuzzy_find_dir(name, root, loose=True)
            if p:
                _last_failed["name"] = None
                return open_path(p, app)
            return f"{name} is not in the {where} either"
        return Action("", _retry)

    # --- Folder po imenu: "open web folder", "open web folder on usb drive", "open vezba za kon folder in web folder" ---
    m = re.fullmatch(rf"(?:open|show|go to)\s+(?:the\s+|my\s+)?(?:(?:folder|directory)\s+(.+?)|(.+?)\s+(?:folder|directory))"
                     rf"(?:\s+(?:on|in|from|inside)\s+(?:the\s+|my\s+)?(?:({_FOLDER_RE})(?:\s+(?:folder|drive))?|(.+?)\s+(?:folder|directory)))?"
                     r"(?:\s+(?:in|with)\s+(code|files))?", s)
    if m and not folder_path(m.group(1) or m.group(2) or ""):
        name, where, parent, app = (m.group(1) or m.group(2)), m.group(3), m.group(4), (m.group(5) or "files")

        def _dir(name=name, where=where, parent=parent, app=app):
            root = None
            if where:
                root = folder_path(where)
                if not root:
                    return f"I can't find the {where}"
            if parent:  # "in web folder" -> traži u svakom "web" folderu
                p = find_dir_in_parent(name, parent, root)
            else:
                p = find_dir_anywhere(name, root)
            if p:
                _last_failed["name"] = None
                return open_path(p, app)
            _last_failed.update(name=name, app=app)
            return f"I couldn't find the {name} folder"
        return Action("", _dir, "code" if app == "code" else None)

    # --- Zatvori folder / USB prozor ("close usb", "close web folder", "close all folders") ---
    m = re.fullmatch(r"close\s+(?:the\s+|my\s+)?(.+?)(?:\s+(?:folder|folders|directory|window))?", s)
    if m:
        what = m.group(1).strip()
        is_folder_cmd = bool(re.search(r"\b(?:folder|folders|directory)\b", s)) or re.fullmatch(_USB_WORDS, what)
        if is_folder_cmd or (resolve_app(what) is None and _files_windows_matching(what)):
            return Action("", lambda what=what: close_folder_windows(what))

    # --- Izbaci USB bezbedno ---
    if re.fullmatch(rf"(?:eject|unmount|safely remove|remove)\s+(?:the\s+|my\s+)?(?:{_USB_WORDS})", s):
        return Action("", eject_usb)

    # --- Folderi ---
    m = re.fullmatch(r"(?:open|show|go to)\s+(?:the\s+|my\s+)?(downloads?|documents?|pictures|photos|images|music|videos?|desktop|"
                     r"screenshots|home|jarvis)(?:\s+(?:folder|directory))?(?:\s+(?:in|with)\s+(code|files))?", s)
    if m:
        path = folder_path(m.group(1))
        app = m.group(2) or "files"
        return Action("", lambda path=path, app=app: open_path(path, app))
    if re.search(r"\bopen\s+(?:the\s+|my\s+)?(?:last|latest|newest|recent)\s+download(?:ed\s+file)?\b", s):
        return Action("", open_last_download)

    # --- Napravi fajl/folder ---
    m = re.fullmatch(r"(?:create|make)\s+(?:a\s+)?(?:new\s+)?(file|folder|directory)\s+(?:called\s+|named\s+)?(.+?)"
                     r"(?:\s+(?:in|on)\s+(?:the\s+|my\s+)?(desktop|documents|downloads|home|pictures|music|videos|jarvis))?", n)
    if m:
        is_dir = m.group(1) != "file"
        name = spoken_filename(m.group(2))
        where = m.group(3)
        return Action("", lambda name=name, where=where, is_dir=is_dir: create_item(name, where, is_dir))

    # --- Fajl opisan rečima ("start jala brat mp4 file in downloads") ---
    fa = plan_file_spoken(n)
    if fa is not None:
        return fa

    # --- Pokreni/kompajliraj fajl ---
    m = re.fullmatch(r"(?:run|compile|execute|start)\s+(?:the\s+)?(?:file\s+|program\s+|code\s+)?(.+)", n)
    if m:
        raw = m.group(1).strip()
        if raw in ("it", "that", "this", "this file") and _last_path[0]:
            return Action("", lambda: run_file(_last_path[0]))
        name = spoken_filename(raw)
        if looks_like_file(name):
            def _run(name=name):
                p = find_path(name) or fuzzy_find_file(os.path.splitext(name)[0], {os.path.splitext(name)[1][1:]})
                return run_file(p) if p else f"I couldn't find {name}"
            return Action("", _run)

    # --- Otvori fajl / folder / projekat (opciono "in code") ---
    m = re.fullmatch(r"(?:open|show|edit)\s+(?:the\s+|my\s+)?(?:(file|folder|directory|project)\s+)?(.+?)"
                     r"(?:\s+(?:in|with|using)\s+(code|vs code|editor|files|file manager|firefox|brave|[a-z+ ]+?))?", n)
    if m:
        kind, raw, app = m.group(1), m.group(2).strip(), m.group(3)
        if raw in ("it", "that", "this", "this file") and _last_path[0]:
            return Action("", lambda app=app: open_path(_last_path[0], app))
        name = spoken_filename(raw)
        want_dir = kind in ("folder", "directory", "project")
        if kind or looks_like_file(name):
            def _open(name=name, app=app, want_dir=want_dir):
                p = find_path(name, want_dir=want_dir) or (None if want_dir else find_path(name, want_dir=True))
                if not p and not want_dir and looks_like_file(name):
                    p = fuzzy_find_file(os.path.splitext(name)[0], {os.path.splitext(name)[1][1:]})
                return open_path(p, app) if p else f"I couldn't find {name}"
            return Action("", _open, "code" if app and "code" in app else None)

    return None


# =====================================================================
# PARSER KOMANDI (lokalno, bez LLM-a)
# =====================================================================
ASR_FIXES = [
    (r"\bfire\s+fox\b", "firefox"),
    (r"\bspot\s?if(?:y|ie|i)\b|\bspotty\b", "spotify"),
    (r"\br[ua]st(?:y|i)?[\s-]?if\s?(?:y|ie|i)\b|\br[ua]st[iy][\s-]?f(?:y|i|ied?)\b", "spotify"),  # Rustify = Spotify klijent
    (r"\byou\s+tube\b", "youtube"),
    (r"\b(?:viper|vibe?r|wiber|vyber)\b", "viber"),
    (r"\bfull\s*-?\s*screen\b", "fullscreen"),
    (r"\bminimi[sz]e\b|\bminimum\s+ize\b", "minimize"),
    (r"\bmaximi[sz]e\b", "maximize"),
    (r"\bvisual studio code\b|\bvs code\b|\bvscode\b", "code"),
    (r"\bbrave browser\b", "brave"),
    (r"\bline out\b", "lineout"),
    (r"\bhead\s+phones?\b", "headphones"),
    (r"\bspeaker\b", "speakers"),
    (r"\bscreen shot\b", "screenshot"),
    (r"\bnew top\b", "new tab"),
    (r"\bif\s+older\b", "i folder"),                       # "system if older" -> "systemi folder"
    (r"\bplay\s*(?:book|books|backs)\b", "playback"),            # "playbook" / "playbacks" -> "playback"
    (r"^(?:post|puzzle|pose|paws|pulse|pours|boss|pals|polls|pass|pots|those|those are|dose|doors)\s+"
     r"(?:all\s+)?(?:the\s+)?playback$", "pause playback"),       # "Post Playbook", "Puzzle Playbacks"
    (r"^(?:this|the|it is|its|is|re)\s+(?:room|zoom|zoomed|rooms)\b", "resume"),   # "This room playback" = "Resume playback"
    (r"^(?:text|necks|nets|next to)\s+video\b", "next video"),
    (r"^(?:lose|below|blows|clothes|cloth|clues)\s+(?=(?:the\s+)?last\b)", "close "),    # "Lose the last tab"
    (r"\blast\s+(?:photo|photos|for|fore|word|words|forth|full|ford)\s+tabs\b", "last 4 tabs"),
    (r"\blast\s+(?:stop|stab|tap|top|tub)\b", "last tab"),                              # "Close last stop"
    (r"^more\s+(?=.+?\s+(?:to\s+)?(?:the\s+)?(?:left|right)\b)", "move "),            # "More Firefox left"
    (r"^(?:keep|skeep|sweep)\s+(?=(?:\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty)\s+(?:seconds?|minutes?)\b)", "skip "),
    (r"\b(?:noisebed|noise bed|you s b|u s b|usbee|u sb|new usb)\b", "usb"),
    (r"^close\s+you\s*,?\s*(?:its been|its bin|isabel|is b|is be|as b|sb|s b|its b|is bee)$", "close usb"),
    (r"^(?:it is|its|it s|the|is|this|re)\s+zoom\b", "resume"),   # Whisper "Resume" čuje kao "It is Zoom"
    (r"^zoom\s+(?=playback|song|music|spotify|video)", "resume "),
    (r"\bresume\s+(?:sunk|sun|sung)\b", "resume song"),
    (r"\bnot\s*bad\b|\bnote\s*pad\b", "notepad"),
    (r"^(?:clothes|cloth|clothe|clos)\b", "close"),
    (r"^(?:hows|how is|paws|pose|pours|power|pals)\s+(spotify|firefox|brave|youtube)$", r"pause \1"),
    (r"^(?:puzzle|paws|pose|pals|polls)$", "pause"),
]

GARBAGE = {"open", "close", "play", "pause", "you", "the", "thank you", "thanks", "uh", "um",
           "bye", "thanks for watching", "thank you for watching", "okay", "ok"}

PROTECTED = [
    r"^play\s+.+\s+(?:on|in|and|at|from|with)\s+(?:spotify|youtube)$",
    r"^play\s+.+\s+by\s+.+$",
    r"^(?:remind me|set a reminder|translate|type|take a note|make a note|note that)\b",
    r"^(?:what|who|how|why|when|where|is|are|do|does|tell me|explain|say)\b",
]

VERB_SPLIT = re.compile(
    r"(?<!\bexit)(?<!\bleave)(?<!\bclose)(?<!\btoggle)(?<!\bfirst)(?<!\blast)(?<!\bswitch to)"
    r"\s+(?=(?:focus|open|launch|start|close|minimize|maximize|hide|fullscreen|pause|stop|"
    r"resume|play|mute|unmute|switch|exit fullscreen)\b)"
)

UNIT_RE = r"(seconds?|secs?|minutes?|mins?|hours?|hrs?)"
_UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
          "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
          "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
         "eighty": 80, "ninety": 90}


def words_to_digits(t: str) -> str:
    t = re.sub(r"\b(\w+)-(\w+)\b", lambda m: f"{m.group(1)} {m.group(2)}" if m.group(1) in _TENS else m.group(0), t)
    toks, out, i = t.split(), [], 0
    while i < len(toks):
        w = toks[i]
        if w in _TENS:
            v = _TENS[w]
            if i + 1 < len(toks) and toks[i + 1] in _UNITS and 0 < _UNITS[toks[i + 1]] < 10:
                v += _UNITS[toks[i + 1]]
                i += 1
            out.append(str(v))
        elif w in _UNITS:
            out.append(str(_UNITS[w]))
        elif w == "hundred" and out and out[-1].isdigit():
            out[-1] = str(int(out[-1]) * 100)
        elif w in ("a", "an") and i + 1 < len(toks) and re.fullmatch(UNIT_RE, toks[i + 1]):
            out.append("1")
        else:
            out.append(w)
        i += 1
    return " ".join(out)


def unit_seconds(u: Optional[str]) -> int:
    return {"s": 1, "m": 60, "h": 3600}[(u or "s")[0]]


def normalize(raw: str) -> str:
    t = raw.lower().replace("'", "").replace("’", "")
    t = re.sub(r"[^\w\s:%.,-]", " ", t)
    t = re.sub(r"\.(?!\w)", " ", t)           # tačke na kraju rečenice (ali ne github.com)
    t = re.sub(r"\s*,\s*", " , ", t)
    t = re.sub(r"\s+", " ", t).strip(" ,")
    for pat, rep in ASR_FIXES:
        t = re.sub(pat, rep, t)
    t = re.sub(r"\s+", " ", t).strip(" ,")
    return t


def strip_fillers(s: str) -> str:
    s = s.strip(" ,")
    s = re.sub(r"^(?:(?:please|and|then|now|also|ok|okay|hey|can you|could you|would you|jarvis)(?:\s+|$))+", "", s)
    s = re.sub(r"(?:\s+(?:please|now|then|and|go|for me|thanks|thank you))+$", "", s)
    return s.strip(" ,")


def split_commands(t: str) -> list:
    flat = re.sub(r"\s+", " ", t.replace(",", " ")).strip()
    flat_s = strip_fillers(flat)
    if any(re.search(p, flat_s) for p in PROTECTED):
        return [flat_s]
    out = []
    for part in re.split(r"\s*,\s*|\s+(?:and then|after that|and|then)\s+", t):
        part = strip_fillers(part)
        if not part:
            continue
        if re.match(r"(?:search|google|look up)\b", part):
            out.extend(x for x in re.split(r"\s+(?=(?:play|watch|open)\s+(?:the\s+)?(?:\w+)\s+(?:video|result|one)\b)", part) if x)
            continue
        if re.search(PROTECTED[0], part) or re.search(PROTECTED[1], part):
            out.append(part)
            continue
        for q in VERB_SPLIT.split(part):
            q = strip_fillers(q)
            if q:
                out.append(q)
    return out or [flat_s]


@dataclass
class Action:
    reply: str
    fn: Optional[Callable[[], Optional[str]]] = None
    app: Optional[str] = None
    meta: dict = field(default_factory=dict)


_plan_ctx = {"site": None}  # npr. posle "open youtube" -> "search pezzy" traži na YouTube-u


def media_target(s: str, ctx: Optional[str]) -> str:
    for a in ("spotify", "firefox", "youtube", "brave"):
        if re.search(rf"\b{a}\b", s):
            return DEFAULT_BROWSER if a == "youtube" else a
    return ctx if ctx in ("spotify", "firefox", "brave") else "any"


def _browser_hint(s: str, ctx: Optional[str]) -> Optional[str]:
    for b in BROWSERS:
        if re.search(rf"\b{b}\b", s):
            return b
    return ctx if ctx in BROWSERS else None


_SELF_WORDS = r"(?:this|the|current|active|that|it|window|windows|app|application|\s)*"


def _rest_app(rest: str):
    """Ostatak rečenice posle glagola -> (None = aktivni prozor) | 'all' | ključ aplikacije | False (ne znam)."""
    rest = rest.strip()
    if re.fullmatch(_SELF_WORDS, rest):
        return None
    if re.search(r"\b(?:all|everything|every window)\b", rest):
        return "all"
    return resolve_app(rest) or False


ORDINALS = {
    "first": 1, "1st": 1, "1": 1, "top": 1, "second": 2, "2nd": 2, "2": 2, "third": 3, "3rd": 3, "3": 3,
    "fourth": 4, "4th": 4, "4": 4, "fifth": 5, "5th": 5, "5": 5, "sixth": 6, "6th": 6, "6": 6,
    "seventh": 7, "7th": 7, "7": 7, "eighth": 8, "8th": 8, "8": 8, "ninth": 9, "9th": 9, "9": 9,
    "tenth": 10, "10th": 10, "10": 10, "last": -1,
}
_ORD_RE = "|".join(sorted(ORDINALS, key=len, reverse=True))

SEARCH_SITES = {
    "google": "https://www.google.com/search?q={q}",
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search={q}",
    "reddit": "https://www.reddit.com/search/?q={q}",
    "github": "https://github.com/search?q={q}",
    "amazon": "https://www.amazon.com/s?k={q}",
    "ebay": "https://www.ebay.com/sch/i.html?_nkw={q}",
    "images": "https://www.google.com/search?tbm=isch&q={q}",
    "google images": "https://www.google.com/search?tbm=isch&q={q}",
    "maps": "https://www.google.com/maps/search/{q}",
    "google maps": "https://www.google.com/maps/search/{q}",
    "stack overflow": "https://stackoverflow.com/search?q={q}",
    "twitch": "https://www.twitch.tv/search?term={q}",
    "tiktok": "https://www.tiktok.com/search?q={q}",
}
_SITE_RE = "|".join(sorted(list(SEARCH_SITES) + ["spotify"], key=len, reverse=True))


def _browser_from_ctx(browser: Optional[str], ctx: Optional[str]) -> Optional[str]:
    return browser or (ctx if ctx in BROWSERS else None)


def plan_open_site(name: str, ctx: Optional[str]) -> Optional["Action"]:
    """'gmail on firefox', 'youtube in a new tab', 'github.com in brave'"""
    rest, browser, mode = parse_browser_suffix(name)
    url = website_for(rest)
    if not url:
        return None
    browser = _browser_from_ctx(browser, ctx)
    if not browser and not mode and any(e["name_norm"] == _norm(rest) for e in desktop_index()):
        return None  # instalirana aplikacija istog imena ima prednost nad sajtom
    b = browser or DEFAULT_BROWSER
    meta = {}
    if rest in ("youtube",):
        _plan_ctx["site"] = "youtube"
        meta["yt_home"] = True
    else:
        _plan_ctx["site"] = None
    return Action(f"Opening {rest}", lambda url=url, browser=browser, mode=mode: open_url(url, browser, mode), b, meta)


def plan_search(text: str, ctx: Optional[str], force_google: bool = False) -> Optional["Action"]:
    rest, browser, mode = parse_browser_suffix(text)
    browser = _browser_from_ctx(browser, ctx)
    web = re.match(r"(?:the\s+)?(?:web|internet|net)\s+(?:for\s+)?|online\s+(?:for\s+)?", rest)
    if web:  # "search the web for X" = Google, i posle "open youtube"
        rest, force_google = rest[web.end():], True
    m = re.fullmatch(rf"(.+?)\s+(?:on|in|at)\s+({_SITE_RE})", rest)
    m2 = re.fullmatch(rf"({_SITE_RE})\s+(?:for\s+)?(.+)", rest)
    if m:
        q, site = m.group(1), m.group(2)
    elif m2 and not force_google:
        site, q = m2.group(1), m2.group(2)
    else:
        q, site = rest, ("google" if force_google else (_plan_ctx.get("site") or "google"))
    q = q.strip()
    if not q:
        return None
    if site == "spotify":
        return Action(f"Searching {q} on Spotify", lambda q=q: search_music_app(q), "spotify")
    b = browser or DEFAULT_BROWSER
    if site == "youtube":
        _plan_ctx["site"] = "youtube"
        return Action(f"Searching {q} on YouTube", lambda q=q, browser=browser, mode=mode: youtube_search(q, browser, mode),
                      b, {"yt_search": True, "q": q})
    url = SEARCH_SITES.get(site, SEARCH_SITES["google"]).format(q=urllib.parse.quote_plus(q))
    return Action(f"Searching {q}", lambda url=url, browser=browser, mode=mode: open_url(url, browser, mode), b)


def plan_youtube_nth(n: str, ctx: Optional[str]) -> Optional["Action"]:
    """'play the first video', 'play the 3rd video of pezzy', 'play the latest video from bigpuffer'"""
    rest, browser, mode = parse_browser_suffix(n)
    browser = _browser_from_ctx(browser, ctx)
    rest = re.sub(r"\s+(?:on|in)\s+youtube$", "", rest)
    newest = False
    m = re.fullmatch(rf"(?:play|open|watch|click(?: on)?|start|put on)\s+(?:the\s+)?(?:({_ORD_RE})\s+(?:video|result|one|clip)"
                     rf"|(?:video|result)\s+(?:number\s+)?({_ORD_RE}))(?:\s+(?:of|from|by|for|about)\s+(.+))?", rest)
    if m:
        k = ORDINALS[m.group(1) or m.group(2)]
        q = m.group(3)
    else:
        m = re.fullmatch(r"(?:play|open|watch|put on)\s+(?:the\s+)?(?:latest|newest|new|most recent|last uploaded)\s+"
                         r"(?:video|upload|episode)\s+(?:of|from|by)\s+(.+)", rest)
        if not m:
            return None
        k, q, newest = 1, m.group(1), True
    q = q.strip() if q else None

    def _play(q=q, k=k, browser=browser, mode=mode, newest=newest):
        return play_youtube_nth(q or last_yt_query, k, browser, mode, newest)
    label = "latest" if newest else ("last" if k < 0 else f"number {k}")
    return Action(f"Playing video {label}", _play, browser or DEFAULT_BROWSER, {"yt_play": True})


def plan_browser_extra(s: str, ctx: Optional[str]) -> Optional["Action"]:
    """YouTube tasteri i dodatne browser komande."""
    bh = _browser_hint(s, ctx)
    yt_keys = {
        r"next video|skip (?:this\s+)?video": ("shift+n", "Next video"),
        r"previous video": ("shift+p", "Previous video"),
        r"mute (?:the\s+)?(?:video|youtube)|unmute (?:the\s+)?(?:video|youtube)": ("m", ""),
        r"(?:turn\s+)?(?:captions|subtitles|subs)(?:\s+(?:on|off))?": ("c", "Captions"),
        r"theat(?:er|re) mode|cinema mode": ("t", ""),
        r"mini ?player": ("i", ""),
        r"speed (?:it\s+)?up|faster|play faster": ("shift+period", "Faster"),
        r"slow (?:it\s+)?down|slower|play slower": ("shift+comma", "Slower"),
        r"(?:go to\s+)?(?:the\s+)?(?:start|beginning) of (?:the\s+)?video|restart (?:the\s+)?video": ("0", ""),
        r"bookmark (?:this(?: page)?|the page|it)": ("ctrl+d", "Bookmarked"),
        r"(?:show|open) (?:the\s+)?(?:browser\s+)?history": ("ctrl+h", ""),
        r"(?:open\s+)?(?:dev ?tools|developer tools|inspect(?: element)?)": ("f12", ""),
        r"(?:go\s+)?home ?page": ("alt+home", ""),
    }
    for pat, (combo, rep) in yt_keys.items():
        if re.fullmatch(pat + r"(?:\s+(?:on|in)\s+(?:firefox|brave|youtube))?", s):
            return Action(rep, lambda combo=combo, bh=bh: browser_keys(bh, combo, label=combo.upper()), bh)
    if re.fullmatch(r"copy (?:the\s+|this\s+)?(?:link|url|address)(?:\s+(?:of\s+)?(?:this\s+)?page)?", s):
        return Action("Link copied", lambda bh=bh: browser_keys(bh, "ctrl+l", "ctrl+c", "esc", label="KOPIRAN LINK"), bh)
    m = re.fullmatch(r"(?:open\s+)?(?:a\s+)?(?:new\s+)?(private|incognito)\s+(?:window|tab|mode)(?:\s+(?:in|on)\s+(firefox|brave))?", s)
    if m:
        b = m.group(2) or bh
        return Action("Private window", lambda b=b: open_url("", b, "private"), b or DEFAULT_BROWSER)
    m = re.fullmatch(r"(?:open\s+)?(?:a\s+)?new (?:browser\s+)?window(?:\s+(?:in|on)\s+(firefox|brave))?", s)
    if m:
        b = m.group(1) or bh
        return Action("New window", lambda b=b: open_url("", b, "window"), b or DEFAULT_BROWSER)
    return None


def plan_command(s: str, ctx: Optional[str] = None) -> Optional[Action]:
    n = words_to_digits(s)

    # --- Terminal: "open a terminal [in my X folder] [and run Y]", "run Y in a terminal" ---
    m = re.fullmatch(r"(?:open|start|launch)\s+(?:up\s+)?(?:a\s+)?(?:new\s+)?(?:the\s+)?(?:terminal|console)"
                     r"(?:\s+(?:in|at|inside)\s+(.+?))?(?:\s+(?:and\s+)?(?:run|start|launch)\s+(.+))?", s)
    m2 = re.fullmatch(r"(?:run|start|launch)\s+(.+?)\s+in\s+(?:a\s+|the\s+)?(?:new\s+)?(?:terminal|console)"
                      r"(?:\s+(?:in|at)\s+(.+))?", s)
    if m or m2:
        where, cmd = (m.group(1), m.group(2)) if m else (m2.group(2), m2.group(1))
        return Action("", lambda where=where, cmd=cmd: open_terminal(where, cmd), "terminal")

    # --- Pesme ---
    m = (re.match(r"^play\s+(.+?)\s+(?:on|in|and|at|from|with)\s+spotify$", s)
         or re.match(r"^play\s+(.+?\s+by\s+.+?)(?:\s+(?:on|in)\s+spotify)?$", s))
    if m and not re.search(r"\s+(?:on|in|and)\s+youtube$", s):
        rest = m.group(1).strip()
        if " by " in rest:
            song, artist = [x.strip() for x in rest.split(" by ", 1)]
            q, label = f"{song} | {artist}", song
        else:
            q, label = rest, rest
        return Action(f"Playing {fuzzy_music(label)}", lambda q=q: play_spotify_track(q), "spotify")
    yt = plan_youtube_nth(n, ctx)
    if yt is not None:
        return yt
    rest, yt_browser, _ = parse_browser_suffix(s)
    m = (re.match(r"^play\s+(.+?)\s+(?:on|in|and|at|from|with)\s+youtube$", rest)
         or (_plan_ctx.get("site") == "youtube" and re.match(r"^(?:play|put on|watch)\s+(?:a\s+)?(.+)$", rest)))
    if m:  # drugi oblik: "open youtube and play lofi" -> "play lofi" posle "open youtube"
        q, b = m.group(1).strip(), _browser_from_ctx(yt_browser, ctx)
        return Action(f"Playing {q} on YouTube", lambda q=q, b=b: play_youtube_video(q, b), b or DEFAULT_BROWSER)

    # --- Tajmer / podsetnik ---
    m = (re.search(rf"\b(?:timer|alarm|countdown)\b.*?\b(\d+)\s*{UNIT_RE}\b", n)
         or re.search(rf"\b(\d+)\s*{UNIT_RE}\s+(?:timer|alarm|countdown)\b", n)
         or re.search(rf"\bwake me(?:\s+up)?\s+in\s+(\d+)\s*{UNIT_RE}\b", n))
    if m:
        sec = int(m.group(1)) * unit_seconds(m.group(2))
        dur = _human_duration(sec)
        return Action(f"Timer set for {dur}", lambda sec=sec, dur=dur: set_timer(sec, f"Time is up. Your timer for {dur} is done"))
    if re.search(r"\b(?:how much|how long)\b.*\b(?:left|remaining)\b|\btimer status\b|\btime left\b", s):
        return Action("", timers_left)
    if re.search(r"\b(?:cancel|stop|delete|remove)\s+(?:the\s+|all\s+|my\s+)?(?:timers?|alarms?|reminders?)\b", s):
        return Action("", cancel_timers)
    m = re.match(rf"^remind me\s+in\s+(\d+)\s*{UNIT_RE}\s+(?:to\s+)?(.+)$", n)
    if m:
        sec, what = int(m.group(1)) * unit_seconds(m.group(2)), m.group(3)
    else:
        m = re.match(rf"^remind me\s+(?:to\s+)?(.+?)\s+in\s+(\d+)\s*{UNIT_RE}$", n)
        sec, what = (int(m.group(2)) * unit_seconds(m.group(3)), m.group(1)) if m else (None, None)
    if sec:
        return Action(f"I will remind you in {_human_duration(sec)}",
                      lambda sec=sec, what=what: set_timer(sec, f"Reminder: {what}"))

    # --- Pretraga ---
    m = re.match(r"^(?:search|google|look up)\s+(?:for\s+)?(.+)$", s)
    if m:
        a = plan_search(m.group(1), ctx, force_google=s.startswith("google"))
        if a:
            return a

    # --- Vreme / datum ---
    if re.search(r"\bwhat\s*(?:s|is)?\s+(?:the\s+)?time\b|\bwhat time is it\b", s):
        return Action("", lambda: f"It's {datetime.now().strftime('%-I:%M %p')}")
    if re.search(r"\bwhat\s*(?:s|is)?\s+(?:the\s+)?(?:date|day)\b|\bwhat day is (?:it|today)\b", s):
        return Action("", lambda: f"Today is {datetime.now().strftime('%A, %B %-d')}")

    # --- Spavanje / buđenje ---
    if re.fullmatch(r"(?:stop listening|go to sleep|sleep mode|be quiet|stop listening to me|exit listening(?: mode)?|"
                    r"listening mode off|stop listening mode|turn off listening)", s):
        def _sleep():
            global sleeping
            sleeping = True
        return Action(f"Going quiet. Say {WAKE_WORDS[0]} to wake me.", _sleep)
    if re.fullmatch(r"(?:wake up|im back|i am back|are you there)", s):
        return Action("I'm listening")

    # --- Premotavanje ---
    m = re.search(rf"\b(\d+)\s*{UNIT_RE}\s+(forward|ahead|back|backward|backwards)\b", n)
    if m:
        off = int(m.group(1)) * unit_seconds(m.group(2))
        sign = "+" if m.group(3) in ("forward", "ahead") else "-"
        tgt = media_target(s, ctx)
        return Action(f"{'Forward' if sign == '+' else 'Back'} {off} seconds",
                      lambda tgt=tgt, off=off, sign=sign: seek_media(tgt, f"{sign}{off}"))
    m = re.search(rf"\b(?:back|backward|backwards|rewind)\s+(?:by\s+)?(\d+)\s*{UNIT_RE}?", n)
    if m:
        off = int(m.group(1)) * unit_seconds(m.group(2))
        tgt = media_target(s, ctx)
        return Action(f"Back {off} seconds", lambda tgt=tgt, off=off: seek_media(tgt, f"-{off}"))
    m = re.search(rf"\b(?:forward|ahead|skip|jump|seek|fast forward)\s+(?:forward\s+|ahead\s+)?(?:by\s+)?(\d+)\s*{UNIT_RE}?", n)
    if m:
        off = int(m.group(1)) * unit_seconds(m.group(2))
        tgt = media_target(s, ctx)
        return Action(f"Forward {off} seconds", lambda tgt=tgt, off=off: seek_media(tgt, f"+{off}"))
    m = re.search(rf"\b(?:back|backward|backwards|rewind)\s+(?:by\s+)?(\d+)\s*{UNIT_RE}?", n)
    if m:
        off = int(m.group(1)) * unit_seconds(m.group(2))
        tgt = media_target(s, ctx)
        return Action(f"Back {off} seconds", lambda tgt=tgt, off=off: seek_media(tgt, f"-{off}"))

    # --- Tabovi ---
    bh = _browser_hint(s, ctx)
    if re.search(r"(?:focus|go to|switch to|open)\s+(?:on\s+)?(?:the\s+)?first\s+(?:opened\s+|open\s+)?tab", s):
        return Action("Focusing first tab", lambda bh=bh: browser_keys(bh, "alt+1", label="PRVI TAB"), bh)
    if re.search(r"(?:focus|go to|switch to|open)\s+(?:on\s+)?(?:the\s+)?last\s+(?:opened\s+|open\s+)?tab", s):
        return Action("Focusing last tab", lambda bh=bh: browser_keys(bh, "alt+9", label="POSLEDNJI TAB"), bh)
    m = re.search(r"close\s+(?:the\s+)?last\s+(\d+)\s+tabs?", n)
    if m:
        k = max(1, min(10, int(m.group(1))))
        return Action(f"Closing last {k} tabs",
                      lambda bh=bh, k=k: browser_keys(bh, "alt+9", *(["ctrl+w"] * k), label=f"ZATVORENO {k} POSLEDNJIH"), bh)
    m = re.search(r"close\s+(?:these\s+|the\s+)?(\d+)\s+tabs?", n)
    if m:
        k = max(1, min(10, int(m.group(1))))
        return Action(f"Closing {k} tabs", lambda bh=bh, k=k: browser_keys(bh, *(["ctrl+w"] * k), label=f"ZATVORENO {k}"), bh)
    if re.search(r"close\s+(?:the\s+)?last\s+tab", s):
        return Action("Closing last tab", lambda bh=bh: browser_keys(bh, "alt+9", "ctrl+w", label="ZATVOREN POSLEDNJI"), bh)
    if re.search(r"close\s+(?:this\s+|current\s+|that\s+|the\s+)?tab\b", s):
        return Action("Closing tab", lambda bh=bh: browser_keys(bh, "ctrl+w", label="ZATVOREN TAB"), bh)
    if re.search(r"\b(?:reopen|restore|undo close)\s+(?:the\s+)?(?:closed\s+|last\s+)?tab\b", s):
        return Action("Reopening tab", lambda bh=bh: browser_keys(bh, "ctrl+shift+t", label="VRAĆEN TAB"), bh)
    if re.fullmatch(r"(?:open\s+)?(?:a\s+)?new tab(?:\s+(?:in|on)\s+(?:firefox|brave))?", s):
        return Action("New tab", lambda bh=bh: browser_keys(bh, "ctrl+t", label="NOVI TAB"), bh)
    if re.fullmatch(r"(?:go to\s+|switch to\s+)?(?:the\s+)?next tab(?:\s+(?:in|on)\s+(?:firefox|brave))?", s):
        return Action("Next tab", lambda bh=bh: browser_keys(bh, "ctrl+pagedown", label="SLEDEĆI TAB"), bh)
    if re.fullmatch(r"(?:go to\s+|switch to\s+)?(?:the\s+)?(?:previous|prev)\s+tab(?:\s+(?:in|on)\s+(?:firefox|brave))?", s):
        return Action("Previous tab", lambda bh=bh: browser_keys(bh, "ctrl+pageup", label="PRETHODNI TAB"), bh)
    m = re.fullmatch(r"(?:(?:go to|switch to|open|focus(?: on)?)\s+)?(?:the\s+)?tab\s+(?:number\s+)?([1-8])"
                     r"(?:\s+(?:on|in)\s+(?:firefox|brave))?", n)
    if m:
        k = m.group(1)
        return Action(f"Tab {k}", lambda bh=bh, k=k: browser_keys(bh, f"alt+{k}", label=f"TAB {k}"), bh)
    if re.fullmatch(r"(?:reload|refresh)(?:\s+(?:the\s+|this\s+)?(?:page|tab|site))?(?:\s+(?:on|in)\s+\w+)?", s):
        return Action("Reloading", lambda bh=bh: browser_keys(bh, "f5", label="RELOAD"), bh)
    if re.fullmatch(r"(?:go back|previous page|back a page)(?:\s+(?:on|in)\s+\w+)?", s):
        return Action("Going back", lambda bh=bh: browser_keys(bh, "alt+left", label="NAZAD"), bh)
    if re.fullmatch(r"(?:go forward|next page)(?:\s+(?:on|in)\s+\w+)?", s):
        return Action("Going forward", lambda bh=bh: browser_keys(bh, "alt+right", label="NAPRED"), bh)
    if re.fullmatch(r"scroll down|page down", s):
        return Action("", lambda: press("pagedown"))
    if re.fullmatch(r"scroll up|page up", s):
        return Action("", lambda: press("pageup"))

    # --- YouTube tasteri i browser dodaci ---
    be = plan_browser_extra(s, ctx)
    if be is not None:
        return be

    # --- Fullscreen ---
    if re.search(r"\b(?:exit|leave|quit|close|stop)\s+(?:the\s+)?fullscreen\b|\bfullscreen off\b|\bno fullscreen\b", s):
        app = app_in_text(s) or ctx
        return Action("Exiting fullscreen", lambda app=app: fullscreen(app, "exit"), app)
    if re.search(r"\bfullscreen\b", s):
        app = app_in_text(s) or ctx
        mode = "window" if re.search(r"\b(?:window|browser|app)\b", s) else "auto"
        return Action("Fullscreen", lambda app=app, mode=mode: fullscreen(app, mode), app)

    # --- Minimize / maximize ---
    if re.fullmatch(r"show (?:the\s+)?desktop|clear (?:the\s+)?screen|hide everything|minimize everything", s):
        return Action("Showing desktop", lambda: minimize("all"))
    m = re.fullmatch(r"(?:minimize|hide)\s*(.*)", s)
    if m:
        tgt = _rest_app(m.group(1))
        if tgt is False:
            return None
        tgt = tgt if tgt is not None else (ctx if ctx else None)
        return Action("Minimizing", lambda tgt=tgt: minimize(tgt), None)
    m = re.fullmatch(r"maximize\s*(.*)", s)
    if m:
        tgt = _rest_app(m.group(1))
        if tgt is False or tgt == "all":
            return None
        tgt = tgt if tgt is not None else ctx
        return Action("Maximizing", lambda tgt=tgt: maximize(tgt), tgt)
    m = re.fullmatch(r"(?:unmaximize|restore|un maximize)\s*(.*)", s)
    if m:
        tgt = _rest_app(m.group(1))
        if tgt is False or tgt == "all":
            return None
        if tgt:
            return Action(f"Restoring {tgt}", lambda tgt=tgt: focus_window(tgt), tgt)
        return Action("Restoring window", lambda: maximize(None, undo=True))

    # --- Audio izlaz ---
    if (re.search(r"\b(?:switch|change|set|move|put)\b.*\b(?:speakers|lineout)\b", s)
            or re.search(r"\b(?:audio|sound|output|playback)\b.*\b(?:speakers|lineout)\b", s)
            or re.fullmatch(r"(?:to\s+)?(?:the\s+)?(?:speakers|lineout)", s)):
        return Action("", lambda: switch_audio_output("speakers"))
    if (re.search(r"\b(?:switch|change|set|move|put)\b.*\b(?:headphones?|headset|logitech|airpods)\b", s)
            or re.search(r"\b(?:audio|sound|output|playback)\b.*\b(?:headphones?|headset|logitech|airpods)\b", s)
            or re.fullmatch(r"(?:to\s+)?(?:the\s+)?(?:headphones?|headset)", s)):
        return Action("", lambda: switch_audio_output("headphones"))

    # --- Jačina zvuka ---
    if re.fullmatch(r"(?:toggle\s+)?(?:mute|unmute)(?:\s+(?:the\s+)?(?:sound|audio|volume|computer|pc))?", s):
        return Action("Toggled mute", lambda: run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"]))
    if re.search(r"\b(?:volume|audio|sound)\b.*\b(?:max|maximum|full)\b|\b(?:max|maximum|full)\s+(?:volume|audio|sound)\b", s):
        return Action("Volume 100 percent", lambda: set_volume("100%"))
    m = (re.search(r"\b(\d{1,3})\s*(?:%|percent)\s*(?:volume|audio|sound)\b", n)
         or re.search(r"\b(?:volume|audio|sound)\b.*?\b(\d{1,3})\s*(?:%|percent)?$", n))
    if m:
        v = max(0, min(150, int(m.group(1))))
        return Action(f"Volume {v} percent", lambda v=v: set_volume(f"{v}%"))
    m = re.search(r"\bvolume\s+(?:to\s+|at\s+)?(\d{1,3})\b", n) or re.search(r"\bset\s+(?:the\s+)?volume\s+(?:to\s+)?(\d{1,3})", n)
    if m:
        v = max(0, min(150, int(m.group(1))))
        return Action(f"Volume {v} percent", lambda v=v: set_volume(f"{v}%"))
    if re.search(r"\b(?:volume up|turn (?:it\s+)?up|louder|turn up the volume)\b", s):
        return Action("Volume up", lambda: set_volume("+15%"))
    if re.search(r"\b(?:volume down|turn (?:it\s+)?down|quieter|turn down the volume)\b", s):
        return Action("Volume down", lambda: set_volume("-15%"))

    # --- Stop / pauza ---
    if any(w in s.split() for w in ("stop", "pause", "halt")):
        tgt = media_target(s, ctx)
        return Action(f"Paused {tgt}" if tgt != "any" else "Paused",
                      lambda tgt=tgt: control_media(tgt, "pause"), tgt if tgt != "any" else ctx)

    # --- Nastavi ---
    if re.fullmatch(r"(?:resume|continue|play|start|unpause)(?:\s+(?:the\s+)?(?:last\s+)?"
                    r"(?:music|song|video|playback|playing|track))?(?:\s+(?:on\s+|in\s+)?(?:spotify|firefox|youtube|brave))?", s):
        tgt = media_target(s, ctx)
        return Action(f"Resuming {tgt}" if tgt != "any" else "Resuming",
                      lambda tgt=tgt: control_media(tgt, "play"), tgt if tgt != "any" else ctx)

    # --- Sledeća / prethodna ---
    if re.fullmatch(r"(?:next|skip|skip (?:this\s+)?(?:song|track)|next song|next track)(?:\s+(?:on\s+)?(?:spotify|firefox|youtube|brave))?", s):
        tgt = media_target(s, ctx)
        return Action("Next track", lambda tgt=tgt: control_media(tgt, "next"))
    if re.fullmatch(r"(?:previous|prev|previous song|previous track|last song)(?:\s+(?:on\s+)?(?:spotify|firefox|youtube|brave))?", s):
        tgt = media_target(s, ctx)
        return Action("Previous track", lambda tgt=tgt: control_media(tgt, "previous"))

    # --- Sistem ---
    if re.search(r"\b(?:take\s+(?:a\s+)?)?screenshot\b", s):
        return Action("", take_screenshot)
    if re.fullmatch(r"unlock\s+(?:the\s+)?(?:screen|computer|pc)", s):
        return Action("Unlocked", lambda: run(["loginctl", "unlock-session"]))
    if re.fullmatch(r"lock\s+(?:the\s+)?(?:screen|computer|pc)", s):
        return Action("Locking", lambda: run(["loginctl", "lock-session"]))

    # --- Nove komande (fajlovi, sistem, prečice, podešavanja...) ---
    extra = plan_extra(s, n, ctx)
    if extra is not None:
        return extra

    # --- Samo ime aplikacije ("Brave.") -> fokus ---
    for key, a in APPS.items():
        if not a.get("dynamic") and (s == key or s in a["names"]):
            return Action(f"Focusing {key}", lambda key=key: focus_window(key), key)

    # --- Fokus prozora ---
    m = re.fullmatch(r"(?:focus|switch to|bring up|go to|show)\s+(?:on\s+)?(?:the\s+)?(.+)", s)
    if m:
        name = m.group(1)
        key = resolve_app(name)
        if key:
            return Action(f"Focusing {key}", lambda key=key: focus_window(key), key)
        return plan_open_site(name, ctx)

    # --- Otvaranje aplikacije / sajta ---
    m = re.fullmatch(r"(?:open|launch|start|run)\s+(?:up\s+)?(?:the\s+)?(.+)", s)
    if m:
        name = m.group(1).strip()
        if re.fullmatch(r"(?:music|song|video|playback|playing|track)", name):
            return None
        site = plan_open_site(name, ctx)
        if site:
            return site
        key = resolve_app(name)
        if key:
            def _open(key=key):
                return None if focus_window(key) else f"I couldn't find {key}"
            return Action(f"Opening {key}", _open, key)
        here = _match_in_dir(name, _last_dir[0])  # "open web" dok si u USB folderu
        if here:
            return Action("", lambda here=here: open_path(here, "files" if os.path.isdir(here) else None))
        return None

    # --- Zatvaranje ---
    m = re.fullmatch(r"(?:close|quit|exit|kill)\s+(?:the\s+)?(.+)", s)
    if m:
        tgt = _rest_app(m.group(1))
        if tgt is False or tgt == "all":
            return None
        if tgt is None:
            return Action("Closed window", lambda: close_window(None))
        return Action(f"Closed {tgt}", lambda tgt=tgt: close_app(tgt))

    return None


def _plan_all(segs: list) -> Optional[list]:
    """Planira sve delove. Deo koji sam nema smisla ("go", "set video to") spaja sa susednim."""
    actions, texts, ctx, i = [], [], None, 0
    while i < len(segs):
        seg = segs[i]
        a = plan_command(seg, ctx)
        if a is None and i + 1 < len(segs):
            merged = f"{seg} {segs[i + 1]}"
            a = plan_command(merged, ctx)
            if a is not None:
                seg, i = merged, i + 1
        if a is None and actions:
            joiner = " and " if re.match(r"(?:search|google|look up)\b", texts[-1]) else " "
            merged = f"{texts[-1]}{joiner}{seg}"
            prev_ctx = actions[-2].app if len(actions) > 1 else None
            a = plan_command(merged, prev_ctx)
            if a is not None:
                actions.pop()
                texts.pop()
                seg = merged
        if a is None:
            return None
        actions.append(a)
        texts.append(seg)
        ctx = a.app or ctx
        i += 1
    return actions


_executed = [False]  # da li je poslednji poziv nešto stvarno izvršio (za telefon: "Done" umesto "ne razumem")


# =====================================================================
# NAUČENE KOMANDE
#  1) Tvoje komande:  "Jarvis, when I say 'seks', play spotify and open brave"
#     -> sačuva se u ~/jarvis/custom_commands.json, posle kažeš samo "seks"
#  2) Automatsko pamćenje: kad lokalni parser ne razume, a AI uspešno izvrši komandu,
#     Jarvis zapamti šta je AI uradio (~/jarvis/learned_commands.json). Sledeći put
#     ista rečenica radi odmah, bez AI-ja. "That was wrong" briše poslednje naučeno.
# =====================================================================
CUSTOM_FILE = os.path.join(BASE_DIR, "custom_commands.json")
LEARNED_FILE = os.path.join(BASE_DIR, "learned_commands.json")
LEARN_FROM_LLM = True          # False = ne pamti automatski šta je AI uradio
REMOTE_ALLOW_TEACH = False     # telefon sme da POKREĆE tvoje komande, ali ne i da pravi nove
CUSTOM_FUZZY = 0.8             # koliko okidač sme da se razlikuje ("seks" ~ "sex")
_learn_lock = threading.RLock()
_last_learned = {"key": None}
_last_llm = {"actions": [], "reply": "", "blocked": False, "rejected": False}
_macro_depth = [0]


def _load_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_json(path: str, data: dict):
    os.makedirs(BASE_DIR, exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


_custom = _load_json(CUSTOM_FILE)     # {"seks": "play spotify and open brave"}
_learned = _load_json(LEARNED_FILE)   # {"rečenica": {"actions": [...], "reply": "..."}}


def _key(text: str) -> str:
    return strip_fillers(normalize(text).replace(",", " ")).strip()


def _is_remote() -> bool:
    return bool(getattr(_req_ctx, "remote", False))


def _sound(s: str) -> str:
    """Grubi 'zvuk' reči, da Whisper-ove varijante budu iste: seks/sex/secs, jarvis/jarvys, phone/fone."""
    s = s.lower()
    for a, b in (("ks", "x"), ("cks", "x"), ("cs", "x"), ("ck", "k"), ("ph", "f"), ("qu", "kw"), ("z", "s"),
                 ("y", "i"), ("c", "k"), ("w", "v")):
        s = s.replace(a, b)
    s = re.sub(r"(.)\1+", r"\1", s)
    return re.sub(r"[^a-z0-9 ]", "", s)


def find_custom(text: str) -> Optional[str]:
    k = _key(text)
    if not k:
        return None
    with _learn_lock:
        if k in _custom:
            return k
        best, score = None, 0.0
        for trig in _custom:
            if len(trig) < 3 or abs(len(trig) - len(k)) > max(3, len(trig) // 3):
                continue
            r = max(difflib.SequenceMatcher(None, k, trig).ratio(),
                    1.0 if _sound(k) == _sound(trig) else difflib.SequenceMatcher(None, _sound(k), _sound(trig)).ratio() - 0.05)
            if r > score:
                best, score = trig, r
        return best if score >= CUSTOM_FUZZY else None


def _run_one(cmd: str) -> str:
    """Jedna komanda kroz ceo Jarvis: prvo lokalno, pa AI."""
    r = try_local_fast_path(cmd)
    if r is None:
        raw = ask_jarvis_llm(cmd)
        r = process_reply(raw, cmd, allow_bash=not _is_remote()) if raw else "My AI brain is offline."
    return r or ""


def run_custom(trig: str) -> str:
    if _macro_depth[0] >= 3:
        return "That command calls itself, I stopped it."
    with _learn_lock:
        body = _custom.get(trig, "")
    print(f" [TVOJA KOMANDA] '{trig}' -> {body}")
    _macro_depth[0] += 1
    try:
        _executed[0] = True
        r = _run_one(body)
    finally:
        _macro_depth[0] -= 1
    return r if r and r not in ("Done", "Okay") else "Done"


_TEACH_VERBS = {"open", "play", "close", "focus", "launch", "start", "minimize", "maximize", "pause", "resume",
                "mute", "unmute", "set", "turn", "search", "google", "go", "switch", "skip", "volume", "take",
                "show", "lock", "type", "run", "exit", "fullscreen", "next", "previous", "stop", "put", "make",
                "copy", "tell", "say", "move", "hide", "create", "delete", "find", "watch", "listen", "shut",
                "restart", "unlock", "eject", "read", "check", "what", "send", "change", "enable", "disable"}

_TEACH_RE = re.compile(
    r"^\W*(?:(?:hey|ok|okay)\s+)?(?:from now on\s*,?\s*)?(?:when(?:ever)?|if|each time|every time)\s+i\s+(?:say|tell you)\s+(.+)$"
    r"|^\W*(?:remember|learn)\s+(?:that\s+)?(.+?)\s+means\s+(.+)$"
    r"|^\W*(?:create|make|add|save|learn)\s+(?:a\s+)?(?:new\s+)?(?:custom\s+)?command\s+(?:called\s+|named\s+)?(.+)$",
    re.I)


def _plans_ok(text: str) -> bool:
    saved = dict(_plan_ctx)
    try:
        segs = split_commands(normalize(text))
        return bool(segs) and _plan_all(segs) is not None
    except Exception:
        return False
    finally:
        _plan_ctx.update(saved)


def _clean_body(b: str) -> str:
    b = re.sub(r"^\W*(?:then|you\s+(?:should|will|can)?|jarvis|please|i want you to|it should|and)\b[\s,:]*",
               "", b.strip(), flags=re.I)
    return b.strip(" .,!?:\"'“”‘’")


def parse_teach(raw: str) -> Optional[tuple]:
    """Vraća (okidač, komande) ili ('', '') ako je prepoznato 'when I say' ali nije jasno."""
    m = _TEACH_RE.match(raw.strip())
    if not m:
        return None
    if m.group(2):                                          # remember X means Y
        trig, body = m.group(2), m.group(3)
    else:
        rest = (m.group(1) or m.group(4)).strip()
        q = re.match(r"^[\"“'‘](.+?)[\"”'’]\s*[,.:;]?\s*(.+)$", rest)
        if q:                                               # navodnici: when I say "seks" play ...
            trig, body = q.group(1), q.group(2)
        elif re.search(r"[,:;]", rest):                     # zarez: when I say seks, play ...
            trig, body = re.split(r"\s*[,:;]\s*", rest, maxsplit=1)
        else:                                               # bez ičega: traži gde počinje komanda
            words = rest.split()
            cands = [k for k in range(1, min(len(words), 7)) if re.sub(r"\W", "", words[k].lower()) in _TEACH_VERBS
                     or re.sub(r"\W", "", words[k].lower()) in ("you", "then", "do")]
            pick = next((k for k in cands if _plans_ok(_clean_body(" ".join(words[k:])))), cands[0] if cands else None)
            if pick is None:
                return "", ""
            trig, body = " ".join(words[:pick]), " ".join(words[pick:])
    trig = _key(trig.strip(" .,!?:\"'“”‘’"))
    body = _clean_body(body)
    if not trig or not body or len(body) < 3:
        return "", ""
    return trig, body


def teach_custom(trig: str, body: str) -> str:
    if _is_remote() and not REMOTE_ALLOW_TEACH:
        return "Teach me new commands by voice on the PC."
    with _learn_lock:
        _custom[trig] = body
        _save_json(CUSTOM_FILE, _custom)
    local = _plans_ok(body)
    print(f" [NOVA KOMANDA] '{trig}' -> {body}  ({'lokalno' if local else 'preko AI-ja'})")
    return f"Got it. When you say {trig}, I'll {body}."


def forget_custom(name: str) -> str:
    trig = find_custom(name)
    if not trig:
        return f"I don't have a command called {name}."
    if _is_remote() and not REMOTE_ALLOW_TEACH:
        return "Change your commands by voice on the PC."
    with _learn_lock:
        _custom.pop(trig, None)
        _save_json(CUSTOM_FILE, _custom)
    return f"Forgot {trig}."


def list_custom() -> str:
    with _learn_lock:
        names = list(_custom)
    if not names:
        return "You haven't taught me any commands yet. Say: when I say movie time, open netflix."
    return "Your commands: " + ", ".join(names[:12]) + ("" if len(names) <= 12 else f", and {len(names) - 12} more")


AUTO_FIX = True               # pamti: "nije razumeo X" pa odmah "uspelo Y" -> X znači Y
AUTO_FIX_WINDOW = 12          # sekundi između neuspele i ponovljene komande
_last_fail = {"text": "", "at": 0.0}


def note_result(user_text: str, ok: bool, failed: bool):
    """Pozovi posle svake glasovne komande. Ako je prethodna propala, a ova (slična) uspela -> zapamti ispravku."""
    if not AUTO_FIX or _is_remote():
        return
    now = time.time()
    if failed:
        _last_fail.update(text=user_text, at=now)
        return
    prev, at = _last_fail["text"], _last_fail["at"]
    _last_fail.update(text="", at=0.0)
    if not ok or not prev or now - at > AUTO_FIX_WINDOW:
        return
    a, b = _key(prev), _key(user_text)
    if not a or not b or a == b or len(a) < 4 or find_custom(a):
        return
    sim = max(difflib.SequenceMatcher(None, a, b).ratio(), difflib.SequenceMatcher(None, _sound(a), _sound(b)).ratio())
    if sim < 0.45:                         # nije ponavljanje iste komande, nego nešto drugo
        return
    with _learn_lock:
        _learned[a] = {"alias": b, "at": datetime.now().isoformat(timespec="seconds")}
        _save_json(LEARNED_FILE, _learned)
        _last_learned["key"] = a
    print(f" [ISPRAVKA ZAPAMĆENA] '{a}' -> '{b}'")


def find_learned(text: str) -> Optional[dict]:
    with _learn_lock:
        return _learned.get(_key(text))


def replay_learned(text: str, entry: dict) -> str:
    if entry.get("alias"):
        if _macro_depth[0] >= 3:
            return ""
        print(f" [ISPRAVKA] '{_key(text)}' -> '{entry['alias']}'")
        _macro_depth[0] += 1
        try:
            _executed[0] = True
            return _run_one(entry["alias"]) or "Done"
        finally:
            _macro_depth[0] -= 1
    print(f" [NAUČENO] '{_key(text)}' -> {entry.get('actions')}")
    lines = list(entry.get("actions", [])) + ([entry["reply"]] if entry.get("reply") else [])
    _executed[0] = True
    return process_reply("\n".join(lines), "", allow_bash=not _is_remote()) or "Done"


def learn_from_llm(user_text: str):
    """Zapamti šta je AI uradio za ovu rečenicu (samo ako je stvarno nešto izvršio, bez greške)."""
    if not LEARN_FROM_LLM or _is_remote():
        return
    acts = _last_llm["actions"]
    if not acts or _last_llm["blocked"] or _last_llm["rejected"]:
        return
    k = _key(user_text)
    if len(k) < 4 or len(k.split()) > 20:
        return
    with _learn_lock:
        _learned[k] = {"actions": acts, "reply": _last_llm["reply"][:120], "at": datetime.now().isoformat(timespec="seconds")}
        if len(_learned) > 500:
            for old in list(_learned)[:len(_learned) - 500]:
                _learned.pop(old, None)
        _save_json(LEARNED_FILE, _learned)
        _last_learned["key"] = k
    print(f" [ZAPAMTIO] '{k}' -> {acts}")


def forget_last_learned() -> str:
    k = _last_learned["key"]
    if not k:
        return "There is nothing new to forget."
    with _learn_lock:
        _learned.pop(k, None)
        _save_json(LEARNED_FILE, _learned)
    _last_learned["key"] = None
    return "Okay, I won't do that again for that phrase."


def forget_all_learned() -> str:
    with _learn_lock:
        _learned.clear()
        _save_json(LEARNED_FILE, _learned)
    return "I forgot everything I learned automatically. Your own commands are still saved."


def try_learning_commands(raw_clean: str, flat: str) -> Optional[str]:
    """Komande za učenje / pokretanje tvojih komandi. None = nije ovo."""
    s = strip_fillers(flat)
    if re.fullmatch(r"(?:list|show|tell me|what are)\s+(?:all\s+)?(?:my|your|the)?\s*(?:custom\s+|saved\s+)?commands|"
                    r"what commands (?:did i teach you|do you know|have i taught you)|what did i teach you", s):
        return list_custom()
    m = re.fullmatch(r"(?:forget|delete|remove)\s+(?:the\s+|my\s+)?(?:custom\s+)?command\s+(?:called\s+|named\s+)?(.+)", s)
    if m:
        return forget_custom(m.group(1))
    if re.fullmatch(r"(?:that was|thats|that is|you did (?:it|that))\s+wrong|wrong (?:command|action)|"
                    r"dont (?:remember|learn|do) that(?: again)?|forget (?:that|what you just did)|not like that", s):
        return forget_last_learned()
    if re.fullmatch(r"forget (?:everything|all) you learned|(?:clear|reset|delete) (?:all )?learned commands", s):
        if _is_remote():
            return "Do that by voice on the PC."
        return ask_confirm("forget everything you learned automatically", forget_all_learned)
    t = parse_teach(raw_clean)
    if t is not None:
        if not t[0]:
            return "Say it like: when I say movie time, open netflix and set volume to 40."
        _executed[0] = True
        return teach_custom(*t)
    trig = find_custom(flat)
    if trig:
        return run_custom(trig)
    return None


def try_local_fast_path(raw_text: str) -> Optional[str]:
    """Vraća: str = odgovor (izvršeno), "" = ignoriši, None = pošalji LLM-u."""
    if re.search(r"\b(\w+)(?:\s+\1){2,}\b", raw_text.lower()):
        return ""
    t = normalize(raw_text)
    flat = t.replace(",", " ").strip()

    # potvrda za gašenje/restart/... ("yes" / "no")
    if _pending["fn"] and time.time() < _pending["until"]:
        fn = _pending["fn"]
        _pending.update(fn=None, desc="", until=0.0)
        if re.fullmatch(r"(?:yes|yeah|yep|yup|confirm|sure|do it|go ahead|yes do it|yes please|correct)", strip_fillers(flat)):
            r = fn()
            return r if isinstance(r, str) and r else "Okay"
        if re.fullmatch(r"(?:no|nope|cancel|dont|do not|stop|never mind|nevermind)", strip_fillers(flat)):
            return "Cancelled"

    raw_clean = strip_wake_word(raw_text).strip()
    m = re.match(r"^\W*(?:please\s+)?(?:type|write)\s+(?:out\s+)?(.+?)[.!]?$", raw_clean, re.I)
    if m:
        txt = m.group(1)
        _executed[0] = True
        return type_text(txt) or ""
    m = re.match(r"^\W*(?:copy|put|send)\s+(.+?)\s+(?:to|in|into|on)\s+(?:the\s+|my\s+)?(?:pc\s+)?clipboard[.!]?$", raw_clean, re.I)
    if m:
        _executed[0] = True
        return copy_to_clipboard(m.group(1))
    m = re.match(r"^\W*(?:take|make)\s+a\s+note(?:\s+that)?[\s,:]+(.+?)[.!]?$|^\W*note\s+that\s+(.+?)[.!]?$", raw_clean, re.I)
    if m:
        return add_note(m.group(1) or m.group(2))

    learned = try_learning_commands(raw_clean, flat)
    if learned is not None:
        return learned

    if len(flat) < 3 or strip_fillers(flat) in GARBAGE:
        return ""
    if flat.startswith("commands") or "balkan artists" in flat or "focus brave minimize firefox" in flat \
            or "jala brat buba corelli coby" in flat:
        return ""  # Whisper je "izmislio" prompt

    _plan_ctx["site"] = None
    segs = split_commands(t)
    if len(segs) > 1 and any(find_custom(sg) for sg in segs):
        _executed[0] = True
        outs = [run_custom(find_custom(sg)) if find_custom(sg) else _run_one(sg) for sg in segs]
        info = [o for o in outs if o and o not in ("Done", "Okay")]
        return " ".join(info) if info else "Done"
    actions = _plan_all(segs)
    if actions is None:
        whole = plan_command(strip_fillers(flat))  # probaj celu rečenicu kao jednu komandu
        if whole is None:
            entry = find_learned(raw_text)
            if entry:
                return replay_learned(raw_text, entry)  # već naučeno od AI-ja -> odmah
            return None  # nije jasno -> LLM (ništa nije izvršeno)
        actions = [whole]

    # "open youtube and search X and play first video" -> ne otvaraj nepotrebne tabove
    for a, b in zip(actions, actions[1:]):
        if a.meta.get("yt_home") and (b.meta.get("yt_search") or b.meta.get("yt_play")):
            a.fn, a.reply = None, ""
        if a.meta.get("yt_search") and b.meta.get("yt_play"):
            a.fn, a.reply = (lambda q=a.meta["q"]: _set_yt_query(q)), ""

    _executed[0] = True
    replies = []
    for i, a in enumerate(actions):
        if i and (a.fn or actions[i - 1].fn):
            time.sleep(0.4)
        r = a.fn() if a.fn else None
        replies.append(r if isinstance(r, str) and r else a.reply)
    if len(actions) == 1:
        return replies[0]
    info = [r for r in replies if r and r.startswith(("It's", "Today", "I couldn't", "No ", "Could not", "Playing", "That's",
                                                       "Typing from", "Key presses from"))]
    return " ".join(info) if info else "Done"


# =====================================================================
# LLM
# =====================================================================
def ollama_warmup():
    try:
        data = json.dumps({"model": LLM_MODEL, "keep_alive": LLM_KEEP_ALIVE}).encode()
        req = urllib.request.Request(f"{OLLAMA_URL}/api/generate", data=data, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            r.read()
        print(" [LLM zagrejan i u memoriji]")
    except Exception as e:
        print(f" [LLM NE RADI]: {e}")
        print("   Popravka: sudo systemctl start ollama   (ili u drugom terminalu: ollama serve)")


def self_check():
    """Upozori na početku ako nešto od sistema ne radi."""
    sock = ydotool_socket()
    if not shutil.which("ydotool"):
        print(" [UPOZORENJE]: ydotool nije instaliran -> tabovi, fullscreen i pomeranje prozora neće raditi")
    elif not os.path.exists(sock):
        print(f" [UPOZORENJE]: ydotoold ne radi (nema {sock}) -> tasterske komande neće raditi")
        print(f"   Popravka: {YDOTOOL_FIX}")
    elif not os.access(sock, os.W_OK):
        print(f" [UPOZORENJE]: nemaš dozvolu za {sock} -> pokreni ydotoold sa --socket-own=$(id -u):$(id -g)")


def ask_jarvis_llm(user_text: str) -> str:
    global history
    history.append({"role": "user", "content": user_text})
    history = history[-LLM_HISTORY:]
    payload = {"model": LLM_MODEL, "messages": history, "stream": False, "think": False,  # Qwen3: bez "razmišljanja" (sporo)
               "keep_alive": LLM_KEEP_ALIVE, "options": LLM_OPTIONS}
    req = urllib.request.Request(f"{OLLAMA_URL}/api/chat", data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            res_json = json.loads(resp.read().decode("utf-8"))
        reply = res_json.get("message", {}).get("content", "").strip()
        if reply:
            history.append({"role": "assistant", "content": reply})
        return reply
    except Exception as e:
        print(f" [JARVIS-AI ERR]: {e}")
        return ""


DANGEROUS_SHELL = re.compile(
    # LLM nikad ne briše: svako rm/rmdir/unlink/find -delete/trash brisanje je blokirano (ne samo / i ~)
    r"\brm\b|\brmdir\b|\bunlink\b|\bshred\b|\btruncate\b|-delete\b|\bgio\s+(?:trash|remove)\b|\bgit\s+clean\b|"
    r"\bcrontab\s+-r\b|\bmkfs|\bdd\s+if=|\bwipefs\b|\bfdisk\b|\bparted\b|:\(\)\s*\{|"
    r">\s*/dev/(?:sd|nvme)|>\s*(?:~|\$HOME|/home/\w+)/\.|\bchmod\s+-R\b|\bchown\b|"
    r"(?:curl|wget)[^|;]*\|\s*(?:sudo\s+)?(?:ba|z|da)?sh\b|\b(?:ba|z)?sh\s+-c\s+[\"']?\$\(\s*(?:curl|wget)|"
    r"\bsudo\b|\bpkexec\b|\bsu\s|\bdoas\b|\bmv\s[^|;&]*\s/dev/null\b|-exec(?:dir)?\b|\bdelete\b"
)

# LLM sme da pokrene SAMO ove programe (plus instalirane aplikacije iz .desktop fajlova).
# Spisak zabranjenih komandi se uvek može zaobići (python -c, perl -e, mv...), dozvoljeni ne može.
BASH_ALLOWED = {
    "xdg-open", "gnome-terminal", "ptyxis", "kgx", "x-terminal-emulator", "nautilus", "gsettings", "playerctl",
    "pactl", "wpctl", "loginctl", "notify-send", "sleep", "cd", "true", "echo", "gtk-launch", "gnome-control-center",
    "bluetoothctl", "rfkill", "ddcutil", "wl-copy", "htop", "btop", "top", "nvtop", "uptime", "free", "df",
    "date", "cal", "fastfetch", "neofetch", "sensors", "ping",
}
# Programi koji su na spisku, ali bi sa nekim argumentima zaobišli spisak:
# gsettings custom-keybindings = prečica koja pokreće BILO ŠTA; bluetoothctl pair/trust = tuđi uređaj.
BASH_ARG_RULES = {
    "gsettings": re.compile(r"get\s+\S+\s+\S+|(?:set|reset)\s+org\.gnome\.(?:desktop\.(?:interface|background|"
                            r"notifications|sound)|settings-daemon\.plugins\.color)\s+\S+(?:\s+.+)?"),
    "bluetoothctl": re.compile(r"power\s+(?:on|off)|show|devices|info(?:\s+\S+)?|(?:dis)?connect\s+[0-9A-Fa-f:]{17}"),
}
_NOT_APPS = {"env", "sh", "bash", "zsh", "dash", "fish", "python", "python3", "perl", "ruby", "node", "java",
             "flatpak", "snap", "sudo", "pkexec", "xargs", "find", "mv", "cp", "dd", "busybox", "nohup", "setsid"}
_TERMINALS = {"gnome-terminal", "ptyxis", "kgx", "x-terminal-emulator"}


@functools.lru_cache(maxsize=1)
def _desktop_execs() -> frozenset:
    """Programi instaliranih aplikacija (Exec= iz .desktop), bez interpretera i omotača."""
    out = set()
    for e in desktop_index():
        try:
            toks = [t for t in shlex.split(e.get("exec", "")) if "=" not in t or t.startswith("-")]
        except ValueError:
            continue
        if toks:
            name = os.path.basename(toks[0])
            if name not in _NOT_APPS:
                out.add(name)
    return frozenset(out)


def native_terminal(cmd: str) -> str:
    """LLM piše "gnome-terminal ..." (tako je učio), a na Ubuntu 26.04 je terminal ptyxis -> prevedi."""
    m = re.match(r"\s*gnome-terminal\b(.*)$", cmd, re.S)
    if not m or shutil.which("gnome-terminal") or not shutil.which("ptyxis"):
        return cmd
    args = re.sub(r"--command[= ]|(?<!\S)-e(?=\s)", "-x ", m.group(1))
    return "ptyxis --new-window" + args


def bash_allowed(cmd: str) -> tuple:
    """(True, "") ako LLM komanda sme da se pokrene, inače (False, razlog)."""
    if DANGEROUS_SHELL.search(cmd):
        return False, "opasna komanda"
    if re.search(r"`|\$\(|<\(|>\(", cmd):
        return False, "skrivena komanda"
    rest = re.sub(r"\d?>\s*/dev/null|2>&1", " ", cmd)
    if ">" in rest:
        return False, "upis u fajl"
    # navodnici se skidaju da bi se video i program UNUTAR "bash -c '...'"
    for seg in re.split(r"&&|\|\||[;|&\n]", re.sub(r"[\"']", " ", rest)):
        words = seg.split()
        while words:
            w = os.path.basename(words[0])
            if "=" in w and not w.startswith("-"):          # PROMENLJIVA=vrednost program
                words = words[1:]
            elif w in ("bash", "sh", "zsh") and len(words) > 1 and words[1] == "-c":
                words = words[2:]                         # bash -c "program ..." -> proveri program
            elif w in _TERMINALS and any(a in ("--", "-e", "-x") for a in words[1:]):
                i = next(i for i, a in enumerate(words) if i and a in ("--", "-e", "-x"))
                words = words[i + 1:]                     # terminal -- program -> proveri program
            else:
                break
        if not words:
            continue
        prog = os.path.basename(words[0])
        if prog not in BASH_ALLOWED and prog not in _desktop_execs():
            return False, f"'{prog}' nije na spisku dozvoljenih"
        rule = BASH_ARG_RULES.get(prog)
        if rule and not rule.fullmatch(" ".join(words[1:])):
            return False, f"'{prog}' sme samo bezbedne argumente"
    return True, ""


_CLOSE_VERB = re.compile(r"\b(?:close|quit|exit|kill|shut)\b")


def _mentions_app(user_n: str, name: str) -> bool:
    key = resolve_app(name)
    names = {_norm(name)} | set(APPS.get(key, {}).get("names", [])) | ({key} if key else set())
    return any(nm and re.search(rf"\b{re.escape(nm)}\b", user_n) for nm in names)


def _word_overlap(user_n: str, q: str) -> bool:
    uw = [w for w in user_n.split() if len(w) >= 3]
    for w in _norm(q).split():
        if len(w) >= 3 and (w in uw or difflib.get_close_matches(w, uw, n=1, cutoff=0.7)):
            return True
    return False


_CMD_TOPICS = {
    r"\bbluetooth\b": r"\bbluetooth\b|\bblue tooth\b|headphone|earbud|airpod|speaker|wireless",
    r"\bbrightness\b|\bdarker\b|\bbrighter\b": r"bright|dark|\bdim|screen|monitor|display|\beyes?\b|\blight\b",
    r"\bnight light\b|\bdark mode\b|\blight mode\b": r"night|dark|light|\beyes?\b|theme|mode",
}


def llm_action_ok(tag: str, val: str, user_text: str, line: str) -> bool:
    """Mali model zna da izmisli akciju ili ponovi staru. Pustamo samo ono sto ima veze sa recenicom."""
    u = normalize(user_text)
    if tag == "CLOSE_APP":
        return bool(_CLOSE_VERB.search(u)) and _mentions_app(u, val)
    if tag in ("FOCUS_APP", "MAXIMIZE") and val:
        return _mentions_app(u, val)
    if tag == "MINIMIZE" and val:
        return bool(re.search(r"\b(?:all|everything)\b", u)) if val.lower() == "all" else _mentions_app(u, val)
    if tag == "CMD":
        v = normalize(val)
        if _CLOSE_VERB.search(v) and not _CLOSE_VERB.search(u):
            return False
        for topic, related in _CMD_TOPICS.items():  # sistemska komanda bez veze sa rečenicom -> izmišljena
            if re.search(topic, v) and not re.search(related, u):
                return False
        app = app_in_text(v)
        return app is None or _mentions_app(u, app) or app in BROWSERS and "video" in u
    if tag == "TIMER":
        return bool(re.search(r"\b(?:timer|alarm|remind|wake me|countdown)\b", u))
    if tag in ("SPOTIFY_PLAY", "YT_PLAY") and not re.search(r"\b(?:play|put on|listen|song|music|track)\b", u):
        return False
    if tag == "SEEK_CTL" and not re.search(r"\b(?:skip|forward|back|rewind|seek|jump|ahead)\b", u):
        return False
    if tag in ("SPOTIFY_PLAY", "YT_PLAY", "YT_SEARCH", "WEB_SEARCH"):
        if _word_overlap(u, val.replace("|", " ")):
            return True
        # bez preklapanja reci: odbij ako je samo ponovio nesto iz ranije
        return not any(line in m.get("content", "") for m in history[:-1] if m.get("role") == "assistant")
    if tag == "MEDIA_CTL" and "play" in val.lower() and re.search(r"\b(?:stop|pause)\b", u):
        return False
    return True


_LLM_TAGS = {"CMD", "FOCUS_APP", "APP", "CLOSE_APP", "MINIMIZE", "MAXIMIZE", "FULLSCREEN", "VOLUME", "TIMER",
             "OPEN_URL", "MEDIA_CTL", "SEEK_CTL", "SPOTIFY_PLAY", "YT_SEARCH", "YT_PLAY", "WEB_SEARCH", "BASH"}


def process_reply(raw_reply: str, user_text: str = "", allow_bash: bool = True) -> str:
    global last_yt_query
    spoken, blocked, executed, rejected = [], False, False, False
    done_lines = []
    _last_llm.update(actions=[], reply="", blocked=False, rejected=False)
    for line in [l.strip() for l in raw_reply.strip().splitlines() if l.strip()]:
        m = re.match(r"^([A-Z_]{3,})\s*:\s*(.*)$", line)
        tag, val = (m.group(1), m.group(2).strip()) if m else ("", "")

        if re.fullmatch(r"NONE\.?", line, re.I):
            continue
        bare = re.search(r"\b(EXIT_FULLSCREEN|FULLSCREEN|FOCUS_FIRST_TAB|FOCUS_LAST_TAB|CLOSE_LAST_TAB|CLOSE_TAB)\b", line)
        if (tag in _LLM_TAGS or bare) and user_text:
            u = normalize(user_text)
            ok = llm_action_ok(tag, val, user_text, line) if tag in _LLM_TAGS else True
            if bare and "TAB" in bare.group(1) and not re.search(r"\btabs?\b", u):
                ok = False
            if bare and "FULLSCREEN" in bare.group(1) and not re.search(r"full|screen|bigger|smaller|exit", u):
                ok = False
            if not ok:
                print(f" [ODBIJENO - LLM komanda nema veze sa recenicom]: {line}")
                rejected = True
                continue
        if tag in _LLM_TAGS or bare:
            executed = True
            done_lines.append(line)
        if tag == "CMD":                       # bilo koja lokalna komanda, npr. "CMD: focus brave and fullscreen"
            try_local_fast_path(val)
        elif tag == "FOCUS_APP":
            focus_window(val)
        elif tag == "APP":
            key = resolve_app(val) if re.fullmatch(r"[\w .-]+", val) else None
            if key:
                focus_window(key)
            elif not allow_bash or not ALLOW_LLM_BASH or not bash_allowed(val)[0]:
                print(f" [BLOKIRANO - APP nije poznata aplikacija]: {val}")  # APP ide kroz shell kao BASH
                blocked = True
            else:
                spawn(val)
        elif tag == "CLOSE_APP":
            close_app(val)
        elif tag == "MINIMIZE":
            v = val.lower()
            minimize("all" if v == "all" else (resolve_app(v) if v else None))
        elif tag == "MAXIMIZE":
            maximize(resolve_app(val) if val else None)
        elif tag == "FULLSCREEN":
            fullscreen(resolve_app(val) if val else None)
        elif tag == "VOLUME":
            set_volume(val if re.fullmatch(r"[+-]?\d{1,3}%", val) else f"{re.sub(r'[^0-9]', '', val) or 50}%")
        elif tag == "TIMER":
            sec = int(re.sub(r"[^0-9]", "", val) or 0)
            if sec:
                set_timer(sec, "Your timer is done")
        elif tag == "OPEN_URL":
            open_url(val)
        elif tag == "MEDIA_CTL":
            parts = val.lower().split()
            if parts:
                target, action = (parts[0], parts[1]) if len(parts) >= 2 else ("any", parts[0])
                control_media(target, action)
        elif tag == "SEEK_CTL":
            parts = val.lower().split()
            if parts:
                target, offset = (parts[0], parts[1]) if len(parts) >= 2 else ("any", parts[0])
                seek_media(target, offset)
        elif tag == "SPOTIFY_PLAY":
            play_spotify_track(val)
        elif tag == "YT_SEARCH":
            last_yt_query = val
            open_url(f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(val)}")
        elif tag == "YT_PLAY":
            query = val or last_yt_query
            if query:
                last_yt_query = query
                play_youtube_video(query)
        elif tag == "WEB_SEARCH":
            open_url(f"https://www.google.com/search?q={urllib.parse.quote_plus(val)}")
        elif tag == "BASH":
            val = native_terminal(val)
            if not allow_bash:
                print(f" [BASH ZABRANJEN SA TELEFONA]: {val}")
                blocked = True
            elif not ALLOW_LLM_BASH:
                print(f" [BASH ISKLJUČEN]: {val}")
            elif not (ok_why := bash_allowed(val))[0]:
                print(f" [BLOKIRANO - {ok_why[1]}]: {val}")
                blocked = True
            else:
                print(f" [BASH]: {val}")
                spawn(val)
        elif re.search(r"\bEXIT_FULLSCREEN\b", line):
            fullscreen(None, "exit")
        elif re.search(r"\bFULLSCREEN\b", line):
            fullscreen(None)
        elif re.search(r"\bFOCUS_FIRST_TAB\b", line):
            browser_keys(None, "alt+1", label="PRVI TAB")
        elif re.search(r"\bFOCUS_LAST_TAB\b", line):
            browser_keys(None, "alt+9", label="POSLEDNJI TAB")
        elif re.search(r"\bCLOSE_LAST_TAB\b", line):
            browser_keys(None, "alt+9", "ctrl+w", label="ZATVOREN POSLEDNJI")
        elif re.search(r"\bCLOSE_TAB\b", line):
            browser_keys(None, "ctrl+w", label="ZATVOREN TAB")
        else:
            spoken.append(line)
    said = " ".join(spoken)
    _last_llm.update(actions=done_lines, reply=said, blocked=blocked, rejected=rejected)
    if blocked:
        return "I blocked that command for safety."
    if rejected and not done_lines:
        return "Sorry, I didn't catch that."
    # mali model ume da kaže "Opening web" a da ništa ne uradi -> ne laži
    if not executed and re.match(r"(?:opening|opened|playing|closing|closed|minimiz|maximiz|focusing|focused|switch|"
                                 r"tab closed|volume set|searching|going full|resuming|paused|skipping|seeking|starting|"
                                 r"launching|brave is|firefox is|spotify is)", said.lower()):
        print(f" [LLM je rekao '{said}' bez komande -> ignorišem]")
        return "Sorry, I didn't catch that."
    return said


# =====================================================================
# WAKE WORD
# =====================================================================
# Whisper "Jarvis" piše na mnogo načina (zarves, zharves, darvish, jervis, javis...): pravilo po zvuku,
# ne spisak. Početak dž/ž/z/j/d/g + "arv/erv" + is/es/us(h). Ne hvata service, harvest, travis, jars.
_WAKE_RE = "|".join(WAKE_WORDS) + r"|(?:j|dj|dz|zh|z|d|g)[ae]rv[aeiouy]s{1,2}h?a?|jav[aeiouy]s{1,2}h?"


def media_playing() -> bool:
    """Da li išta svira (Spotify, YouTube u browseru... sve što se javlja preko MPRIS-a)."""
    r = run(["playerctl", "--all-players", "status"], timeout=2)
    return bool(r and "Playing" in r.stdout)


def is_media_control(text: str) -> bool:
    return re.match(r"(?:pause|stop|resume|play|next|previous|skip|volume|mute|unmute)\b", normalize(text)) is not None


def has_wake_word(text: str) -> bool:
    return re.search(rf"\b(?:{_WAKE_RE})\b", text.lower()) is not None


def strip_wake_word(text: str) -> str:
    t = re.sub(rf"^\W*(?:hey\s+|ok\s+|okay\s+)?(?:{_WAKE_RE})\b[\s,.!?]*", "", text, flags=re.I)
    t = re.sub(rf"[\s,]+(?:{_WAKE_RE})\W*$", "", t, flags=re.I)
    return t.strip()


# =====================================================================
# MAIN
# =====================================================================
# =====================================================================
# DALJINSKO UPRAVLJANJE (iPhone / Apple Watch preko Siri prečice ili web stranice)
# =====================================================================
REMOTE_ENABLED = True
REMOTE_PORT = 8765
REMOTE_TOKEN_FILE = os.path.join(BASE_DIR, "remote_token.txt")
REMOTE_SPEAK_ON_PC = False      # True = Jarvis odgovor kaže i na zvučnicima PC-ja
# Ko sme da se poveže: samo Tailscale (šifrovano) i sam PC. Kućni Wi-Fi je podrazumevano ISKLJUČEN,
# jer je veza tamo običan HTTP (neko na tvom Wi-Fi-ju bi mogao da vidi token).
REMOTE_ALLOW_LAN = False
REMOTE_ALLOWED_NETS = ["100.64.0.0/10", "fd7a:115c:a1e0::/48", "127.0.0.0/8", "::1/128"]
# "type ..." i "press ..." sa telefona = praktično pristup tastaturi (npr. kucanje u terminal). Podrazumevano isključeno.
REMOTE_ALLOW_TYPING = False
REMOTE_MAX_FAILS = 10           # posle 10 pogrešnih tokena...
REMOTE_BLOCK_MINUTES = 15       # ...ta adresa je blokirana 15 minuta
_req_ctx = threading.local()    # da li trenutna komanda dolazi sa telefona
_fail_lock = threading.Lock()
_fails: dict = {}
_blocked_until: dict = {}
_cmd_lock = threading.RLock()   # glas i telefon ne smeju da izvršavaju komande u isto vreme
REMOTE_TOKEN = ""


def _load_remote_token() -> str:
    try:
        with open(REMOTE_TOKEN_FILE) as f:
            tok = f.read().strip()
    except OSError:
        tok = ""
    if len(tok) < 16:
        tok = secrets.token_urlsafe(18)
        os.makedirs(BASE_DIR, exist_ok=True)
        fd = os.open(REMOTE_TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(tok + "\n")
    return tok


def handle_text(text: str, allow_bash: bool = True):
    """Ista logika kao za glas: prvo lokalno, pa LLM. Vraća (odgovor, izvor)."""
    with _cmd_lock:
        _executed[0] = False
        reply = try_local_fast_path(text)
        if reply == "":
            return ("Done", "local") if _executed[0] else ("", "ignored")
        if reply is not None:
            return reply, "local"
        raw = ask_jarvis_llm(text)
        if not raw:
            return "My AI brain is offline. Start Ollama on the PC.", "error"
        return process_reply(raw, text, allow_bash=allow_bash), "llm"


REMOTE_PAGE = """<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="Jarvis">
<title>Jarvis</title>
<style>
:root{color-scheme:dark}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;font:17px -apple-system,system-ui,sans-serif;background:#0b0d12;color:#e8eaf0;
     padding:calc(env(safe-area-inset-top) + 16px) 16px calc(env(safe-area-inset-bottom) + 16px)}
h1{font-size:22px;margin:0 0 4px;letter-spacing:.5px}
#st{font-size:13px;color:#8a90a0;margin-bottom:16px}
#st.ok{color:#5fd38d}#st.bad{color:#ff6b6b}
form{display:flex;gap:8px}
input{flex:1;font-size:18px;padding:14px;border-radius:14px;border:1px solid #2a2f3a;background:#151922;color:inherit}
button{font-size:16px;padding:14px 16px;border-radius:14px;border:0;background:#3b6cff;color:#fff;font-weight:600}
button:active{opacity:.7}
#reply{min-height:60px;margin:16px 0;padding:14px;border-radius:14px;background:#151922;white-space:pre-wrap}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}
.grid button{background:#1d2230;font-weight:500;padding:16px 6px;font-size:15px}
label{display:flex;align-items:center;gap:8px;margin-top:16px;font-size:14px;color:#8a90a0}
.hint{font-size:13px;color:#8a90a0;margin-top:14px;line-height:1.4}
</style></head><body>
<h1>Jarvis</h1><div id="st">Connecting...</div>
<form id="f"><input id="t" placeholder="Type or tap the mic on the keyboard" autocomplete="off" autocapitalize="off" enterkeyhint="send">
<button>Send</button></form>
<div id="reply"></div>
<div class="grid">
<button data-c="pause playback">Pause</button><button data-c="resume playback">Resume</button><button data-c="next song">Next</button>
<button data-c="volume down">Vol -</button><button data-c="volume up">Vol +</button><button data-c="toggle mute">Mute</button>
<button data-c="switch to speakers">Speakers</button><button data-c="switch to headphones">Headphones</button><button data-c="what song is this">Song?</button>
<button data-c="show desktop">Desktop</button><button data-c="system status">Status</button><button data-c="lock the screen">Lock</button>
</div>
<label><input type="checkbox" id="say" style="flex:0"> Speak replies on the phone</label>
<label><input type="checkbox" id="pc" style="flex:0"> Speak replies on the PC</label>
<div class="hint">Tip: Share &rarr; Add to Home Screen to use it like an app.</div>
<script>
const h=new URLSearchParams(location.hash.slice(1));
if(h.get('t')){localStorage.setItem('jt',h.get('t'));history.replaceState(null,'',location.pathname);}
let tok=localStorage.getItem('jt')||'';
const st=document.getElementById('st'),rp=document.getElementById('reply'),inp=document.getElementById('t');
const say=document.getElementById('say'),pc=document.getElementById('pc');
say.checked=localStorage.getItem('js')==='1';pc.checked=localStorage.getItem('jp')==='1';
say.onchange=()=>localStorage.setItem('js',say.checked?'1':'0');pc.onchange=()=>localStorage.setItem('jp',pc.checked?'1':'0');
function setSt(t,c){st.textContent=t;st.className=c||'';}
async function ping(){
  if(!tok){tok=prompt('Jarvis token (from the PC terminal):')||'';localStorage.setItem('jt',tok);}
  try{const r=await fetch('/api/ping',{headers:{Authorization:'Bearer '+tok}});
    if(r.ok)setSt('Connected to the PC','ok');else{setSt('Wrong token - reload to enter it again','bad');localStorage.removeItem('jt');tok='';}}
  catch(e){setSt('PC is not reachable','bad');}
}
async function send(text){
  if(!text.trim())return;rp.textContent='...';
  try{const r=await fetch('/api/command',{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+tok},
      body:JSON.stringify({text:text,speak_on_pc:pc.checked})});
    const d=await r.json();rp.textContent=d.reply||d.error||'Done';
    if(say.checked&&d.reply&&window.speechSynthesis){speechSynthesis.speak(new SpeechSynthesisUtterance(d.reply));}
  }catch(e){rp.textContent='PC is not reachable';setSt('PC is not reachable','bad');}
}
document.getElementById('f').onsubmit=e=>{e.preventDefault();send(inp.value);inp.value='';};
document.querySelectorAll('.grid button').forEach(b=>b.onclick=()=>send(b.dataset.c));
ping();
</script></body></html>"""


def _allowed_networks():
    nets = list(REMOTE_ALLOWED_NETS)
    if REMOTE_ALLOW_LAN:
        nets += ["192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12", "fe80::/10"]
    return [ipaddress.ip_network(n) for n in nets]


def _ip_allowed(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if getattr(addr, "ipv4_mapped", None):
        addr = addr.ipv4_mapped
    return any(addr.version == n.version and addr in n for n in _allowed_networks())


def _register_fail(ip: str):
    now = time.time()
    with _fail_lock:
        recent = [t for t in _fails.get(ip, []) if now - t < 600] + [now]
        _fails[ip] = recent
        if len(recent) >= REMOTE_MAX_FAILS:
            _blocked_until[ip] = now + REMOTE_BLOCK_MINUTES * 60
            _fails[ip] = []
            print(f" [TELEFON]: {ip} blokiran {REMOTE_BLOCK_MINUTES} min posle {REMOTE_MAX_FAILS} pogrešnih tokena")
            notify("Jarvis", f"Blokiran {ip}: previše pogrešnih tokena")


class _RemoteHandler(BaseHTTPRequestHandler):
    server_version = "Jarvis"
    sys_version = ""

    def log_message(self, *args):
        pass

    def _send(self, code: int, obj=None, html: Optional[str] = None):
        body = (html if html is not None else json.dumps(obj or {})).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8" if html is not None else "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _authed(self) -> bool:
        auth = self.headers.get("Authorization", "")
        tok = auth[7:] if auth.lower().startswith("bearer ") else self.headers.get("X-Jarvis-Token", "")
        ok = bool(REMOTE_TOKEN) and hmac.compare_digest(tok.strip().encode(), REMOTE_TOKEN.encode())
        if not ok:
            _register_fail(self.client_address[0])
        return ok

    def _gate(self) -> bool:
        """Dozvoljena adresa i nije blokirana? Ako ne, odgovori i vrati False."""
        ip = self.client_address[0]
        if not _ip_allowed(ip):
            print(f" [TELEFON]: odbijena veza sa {ip} (nije Tailscale)")
            self._send(403, {"error": "connect through Tailscale"})
            return False
        with _fail_lock:
            until = _blocked_until.get(ip, 0.0)
        if until > time.time():
            self._send(429, {"error": "too many wrong tokens, try again later"})
            return False
        return True

    def do_GET(self):
        if not self._gate():
            return
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._send(200, html=REMOTE_PAGE)
        elif path == "/api/ping":
            ok = self._authed()
            self._send(200 if ok else 401, {"ok": ok})
        elif path == "/api/status":
            if not self._authed():
                return self._send(401, {"error": "wrong token"})
            try:
                self._send(200, pc_status())
            except Exception as e:
                print(f" [STATUS ERR]: {e}")
                self._send(200, {"online": True})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._gate():
            return
        if self.path.split("?", 1)[0] != "/api/command":
            return self._send(404, {"error": "not found"})
        if not self._authed():
            print(f" [TELEFON]: odbijen zahtev bez dobrog tokena sa {self.client_address[0]}")
            time.sleep(0.5)  # usporava pogađanje tokena
            return self._send(401, {"error": "wrong token"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n > 4096:
            return self._send(413, {"error": "too long"})
        raw = self.rfile.read(n) if n else b""
        ctype = self.headers.get("Content-Type", "")
        text, speak_pc, confirm = "", REMOTE_SPEAK_ON_PC, False
        try:
            if "json" in ctype or raw.strip().startswith(b"{"):
                data = json.loads(raw or b"{}")
                text = str(data.get("text") or data.get("Text") or "")
                speak_pc = bool(data.get("speak_on_pc", speak_pc))
                confirm = bool(data.get("confirm", False))
            elif "form" in ctype:
                text = urllib.parse.parse_qs(raw.decode("utf-8", "ignore")).get("text", [""])[0]
            else:
                text = raw.decode("utf-8", "ignore")
        except (ValueError, AttributeError):
            return self._send(400, {"error": "bad request"})
        text = strip_wake_word(text.strip())[:300]
        if not text:
            return self._send(400, {"error": "empty command"})
        t0 = time.time()
        print(f"📱 Telefon: {text}")
        try:
            _req_ctx.remote = True
            with _cmd_lock:
                reply, src = handle_text(text, allow_bash=False)
                if confirm and _pending["fn"]:  # aplikacija je već pitala "jesi siguran?"
                    fn = _pending["fn"]
                    _pending.update(fn=None, desc="", until=0.0)
                    r = fn()
                    reply = r if isinstance(r, str) and r else "Okay"
        except Exception as e:
            print(f" [TELEFON ERR]: {e}")
            return self._send(500, {"error": "Jarvis error", "reply": "Something went wrong on the PC."})
        finally:
            _req_ctx.remote = False
        reply = reply or ("I didn't understand that." if src == "ignored" else "Done")
        print(f"AI [{src}] -> telefon ({time.time() - t0:.2f}s): {reply}\n")
        if speak_pc:
            speak(reply)
        self._send(200, {"reply": reply, "source": src})


def pc_status() -> dict:
    """Kratak status za iPhone/Watch aplikaciju."""
    st = {"online": True}
    r = run(["pactl", "get-sink-volume", "@DEFAULT_SINK@"])
    m = re.search(r"(\d+)%", r.stdout) if r else None
    st["volume"] = int(m.group(1)) if m else None
    r = run(["pactl", "get-sink-mute", "@DEFAULT_SINK@"])
    st["muted"] = bool(r and "yes" in r.stdout.lower())
    r = run(["pactl", "get-default-sink"])
    sink = (r.stdout.strip().lower() if r else "")
    st["output"] = "headphones" if re.search(r"usb|bluez|logitech|headset|headphone", sink) else ("speakers" if sink else None)
    song = now_playing()
    st["song"] = song[8:] if song.startswith("This is ") else None
    st["cpu_temp"] = _hwmon_temp(("k10temp", "zenpower", "coretemp"))
    return st


def _local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
            sk.connect(("1.1.1.1", 80))
            return sk.getsockname()[0]
    except OSError:
        return "127.0.0.1"


_instance_lock = None


def single_instance() -> bool:
    """Spreči da Jarvis radi dva puta (npr. autostart + ručno pokretanje)."""
    global _instance_lock
    os.makedirs(BASE_DIR, exist_ok=True)
    _instance_lock = open(os.path.join(BASE_DIR, ".jarvis.lock"), "w")
    try:
        fcntl.flock(_instance_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def start_remote_server():
    global REMOTE_TOKEN
    if not REMOTE_ENABLED:
        return
    REMOTE_TOKEN = _load_remote_token()
    try:
        srv = ThreadingHTTPServer(("0.0.0.0", REMOTE_PORT), _RemoteHandler)
    except OSError as e:
        print(f" [TELEFON]: server nije pokrenut ({e})")
        return
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    host = socket.gethostname()
    print(f" [TELEFON]: server radi na http://{host}.local:{REMOTE_PORT}  ili  http://{_local_ip()}:{REMOTE_PORT}")
    print(f" [TELEFON]: token je u {REMOTE_TOKEN_FILE}")
    print(f" [TELEFON]: dozvoljeno samo preko Tailscale-a{' i kućne mreže' if REMOTE_ALLOW_LAN else ''}; "
          f"kucanje sa telefona {'UKLJUČENO' if REMOTE_ALLOW_TYPING else 'isključeno'}")


_llm_down_warned = [False]


def init():
    global stt_model
    print(f"[1/3] Učitavam Faster-Whisper ({STT_MODEL})...")
    stt_model = WhisperModel(STT_MODEL, device=STT_DEVICE, compute_type=STT_COMPUTE, cpu_threads=STT_THREADS)
    segs, _ = stt_model.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32), language="en", beam_size=1)
    list(segs)  # zagrevanje

    print("[2/3] Zagrevam LLM i indeksiram aplikacije u pozadini...")
    threading.Thread(target=ollama_warmup, daemon=True).start()
    threading.Thread(target=desktop_index, daemon=True).start()
    threading.Thread(target=_tts_worker, daemon=True).start()
    self_check()
    start_remote_server()


def main():
    global sleeping
    if not single_instance():
        print("Jarvis već radi (verovatno se sam pokrenuo). Log:  tail -f ~/jarvis/jarvis.log")
        print("Restart:  pkill -f assistant.py && jarvis")
        return
    init()
    mic = Mic()
    mic.start()
    floor = mic.calibrate()
    print(f"[3/3] Sistem spreman (Lokalni {LLM_MODEL} + Fast-Path)! Prag glasa: {floor:.3f}\n")

    followup_until = 0.0
    while True:
        try:
            audio = mic.record_utterance()
            if audio is None:
                continue

            t0 = time.time()
            user_text = mic.early.result() if mic.early else transcribe(audio)
            t_stt = time.time() - t0
            if len(user_text) < 2:
                continue
            print(f"Ti: {user_text}")

            woke = has_wake_word(user_text) or "wake up" in user_text.lower()
            addressed = woke or time.time() <= followup_until
            if sleeping:
                if not woke:
                    continue
                sleeping = False
            if not woke and time.time() > followup_until:
                if WAKE_WORD_REQUIRED:
                    continue
                # dok svira muzika/video, mikrofon čuje i njih -> tada samo "Jarvis, ..." (zvučnik ne izdaje komande)
                # ali "pause"/"next"/"volume" baš tada treba; video koji kaže "pause" ne pravi štetu
                if WAKE_WHEN_MEDIA and not is_media_control(user_text) and media_playing():
                    print(f" [ignorisano - nešto svira, reci 'Jarvis ...']: {user_text}", flush=True)
                    continue

            text = strip_wake_word(user_text)
            if not re.sub(r"\W", "", text):
                print("AI: Yes? (čekam komandu)", flush=True)
                speak("Yes?")
                followup_until = time.time() + FOLLOWUP_SEC
                continue

            with _cmd_lock:
                _executed[0] = False
                spoken_reply = try_local_fast_path(text)
            if spoken_reply == "":
                if _executed[0]:
                    note_result(text, True, False)
                continue

            if spoken_reply is None and LLM_NEEDS_WAKE and not addressed:
                # parser ne razume, a niko nije rekao "Jarvis": to je razgovor u sobi / video, ne pitanje za AI
                print(f" [ignorisano - nije komanda, za AI reci 'Jarvis ...']: {user_text}", flush=True)
                continue
            if spoken_reply is None:
                print("Razmišljam...", flush=True)
                # ako LLM kasni, kratko "One moment" da se zna da je čuo (brzi odgovori ne dobijaju ništa)
                filler = threading.Timer(LLM_FILLER_SEC, lambda: speak(secrets.choice(LLM_FILLERS)))
                filler.daemon = True
                if LLM_FILLER_SEC > 0:
                    filler.start()
                try:
                    with _cmd_lock:
                        raw_reply = ask_jarvis_llm(text)
                finally:
                    filler.cancel()
                if not raw_reply:
                    if not _llm_down_warned[0]:
                        _llm_down_warned[0] = True
                        speak("My AI brain is offline. Start Ollama.")
                    continue
                _llm_down_warned[0] = False
                with _cmd_lock:
                    spoken_reply = process_reply(raw_reply, text)
                    learn_from_llm(text)
                    note_result(text, bool(_last_llm["actions"]), spoken_reply.startswith("Sorry"))
                print(f"AI [{LLM_MODEL}] (govor {t_stt:.2f}s + LLM {time.time() - t0 - t_stt:.2f}s): {spoken_reply}\n")
            else:
                note_result(text, True, False)
                print(f"AI [Lokalno] (govor {t_stt:.2f}s + komanda {time.time() - t0 - t_stt:.2f}s): {spoken_reply}\n")

            followup_until = time.time() + FOLLOWUP_SEC
            speak(spoken_reply)

        except KeyboardInterrupt:
            print("\nIsključujem asistenta.")
            break
        except Exception as e:
            print(f"\nGreška: {e}\n")
            time.sleep(0.5)


if __name__ == "__main__":
    main()
