# Jarvis

Lokalni glasovni asistent (na engleskom) za Ubuntu na Wayland-u, u GNOME-u ili Hyprland-u. Ništa ne ide u cloud: sluh, mozak i glas rade na tvom računaru.

```
mikrofon ─▶ faster-whisper (small.en) ─▶ brzi regex parser ──▶ akcija (ydotool, gdbus, playerctl, pactl...)
                                              │ ne razume
                                              ▼
                                   Ollama: jarvis-ai3 (Qwen3 8B) ─▶ komande + odgovor ─▶ Piper TTS
```

## Šta ume

| Oblast | Primeri |
|---|---|
| Aplikacije i prozori | "open firefox", "close discord", "minimize spotify", "focus brave and fullscreen" |
| Muzika i video | "pause", "next song", "play Jala Brat", "skip thirty seconds", "search daft punk on spotify", "open youtube and play lofi" |
| Zvuk | "volume 30", "volume up up up" |
| Svetlo u sobi | "lights on", "turn off the lights" (preko [svetlo](https://github.com/chodaa7/svetlo) prekidača) |
| Sistem | "turn off bluetooth", "make the screen darker", "brightness 40", "dark mode", "night light" |
| Fajlovi i terminal | "open my downloads folder", "open a terminal in my jarvis folder", "run htop in the terminal" |
| Ostalo | "set a timer for five minutes", "take a note buy milk", "what's the weather in Belgrade", "search the web for ..." |
| Pitanja | "Jarvis, what is the capital of France?" (odgovara lokalni AI) |

Može više komandi u jednoj rečenici: "open brave, play lofi on youtube and turn the volume to 30".

### Spotify i Rustify
Ako je instaliran [Rustify](https://github.com/Davidonchik/rustify), sve komande za Spotify idu njemu ("spotify" i "rustify" znače isto). Bez njega sve ide zvaničnom Spotify-ju. Pesma se traži preko `rustify-cli`, sa prijavom iz Rustify-ja.
- Rustify nema način da mu se spolja zada pesma, pa ga "play X on spotify" zatvori i ponovo otvori na toj pesmi (oko 1 s). Red pesama se pritom gubi.
- "search X on spotify" kuca u Rustify prozor, pa ne radi sa telefona.

### Učenje
- "when I say 'movie time', open brave and volume 40": pravi tvoju komandu (`custom_commands.json`). Tako se prave i lične prečice, na primer školski sajt: "when I say 'school', go to www.moja-skola.rs on firefox".
- ono što AI uspešno uradi, Jarvis zapamti i sledeći put izvrši bez AI-a (`learned_commands.json`)
- "list my commands", "forget command X", "that was wrong", "forget everything you learned"

### Kada reaguje
- Komande koje parser zna rade i bez imena.
- Sve ostalo (pitanja, AI) ide samo uz "Jarvis, ..." ili u roku od 10 s posle prethodne komande. Tako razgovor u sobi ne pokreće AI.
- Dok nešto svira, komande traže "Jarvis, ...", da video ne bi izdavao komande. Izuzetak su pause, stop, play, next, previous, skip, volume i mute: one rade i bez imena.

## Instalacija

Potrebno: Ubuntu (GNOME, Wayland), Python 3, [Ollama](https://ollama.com), [Piper](https://github.com/rhasspy/piper) sa glasom `en_US-lessac-medium`, `ydotool`, `playerctl`, `pactl`, `wl-copy`, u GNOME-u ekstenzija **Window Calls** (u Hyprland-u ide preko `hyprctl`, plus `grim` za screenshot i `swaync` za do not disturb). Opciono `ddcutil` (osvetljenje monitora) i `ptyxis` (terminal).

```bash
cd $HOME && git clone https://github.com/chodaa7/jarvis.git && cd jarvis
python3 -m venv venv
venv/bin/pip install faster-whisper sounddevice numpy requests
ollama pull qwen3:8b
ollama create jarvis-ai3 -f Modelfile.ai3
```

Piper ide u `piper/` (`piper/piper` i `piper/en_US-lessac-medium.onnx`). ydotool treba `ydotoold` servis sa socket-om `/tmp/.ydotool_socket`.

## Pokretanje

```bash
# ručno (greške se vide u terminalu)
cd $HOME/jarvis && venv/bin/python assistant.py
# u pozadini, sa logom (isto radi autostart)
nohup $HOME/jarvis/start_jarvis.sh >/dev/null 2>&1 &
tail -f $HOME/jarvis/jarvis.log
# restart
# preko systemd-a: Jarvis pokrenut iz terminala neke aplikacije (npr. Claude) nasledi njen AppArmor profil,
# pa mu Spotify (snap) odbija komande
pkill -f "[p]ython -u assistant.py"; sleep 1; systemd-run --user --collect $HOME/jarvis/start_jarvis.sh
```

Može da radi samo jedan Jarvis odjednom (lock).

Ako se zaglavi: **Ctrl+Win+J** pokreće `popravi_jarvis.sh` (digne zvuk ako je pao i ponovo pokrene Jarvisa). U Hyprland-u se prečica dodaje u konfiguraciju:

```
bind = SUPER CTRL, J, exec, $HOME/jarvis/popravi_jarvis.sh
```

## Podešavanja (vrh `assistant.py`)

| Promenljiva | Podrazumevano | Značenje |
|---|---|---|
| `STT_MODEL`, `STT_BEAM` | `small.en`, 3 | Whisper model (izmereno na mom glasu kao najbolji odnos brzine i tačnosti) |
| `EARLY_STT_SEC` | `0.2` | posle ovoliko tišine Whisper kreće unapred, dok se još čeka kraj rečenice |
| `LLM_KEEP_ALIVE` | `10m` | posle ovoliko bez AI pitanja model oslobađa grafičku (~5 GB); prvo sledeće pitanje traje ~3,5 s duže |
| `LLM_MODEL` | `jarvis-ai3` | rezerva: `jarvis-ai2` iz `Modelfile` |
| `WAKE_WORD_REQUIRED` | `False` | `True` = uvek traži "Jarvis" |
| `LLM_NEEDS_WAKE` | `True` | AI samo uz "Jarvis" |
| `WAKE_WHEN_MEDIA` | `True` | dok nešto svira, traži "Jarvis" |
| `ALLOW_LLM_BASH` | `True` | AI sme da pokrene bezbedne shell komande (vidi Bezbednost) |
| `DEFAULT_BROWSER` | `firefox` | |
| `PREKIDAC_URL` | `http://127.0.0.1:8780/cmd/` | servis za svetlo |

## Telefon i sat (`app/`)

iOS i Apple Watch aplikacija (SwiftUI, Liquid Glass) i Android relay za paljenje PC-ja. Detaljno uputstvo je u [app/README.md](app/README.md).

| Folder | Šta je |
|---|---|
| `app/iOS/` | iPhone aplikacija: komande glasom (SFSpeechRecognizer), token u Keychain-u, Wake-on-LAN |
| `app/Watch/` | Apple Watch: komande idu preko telefona (WatchConnectivity) |
| `app/Shared/` | zajednički kod (klijent za Jarvis API, model, komande); ide u oba targeta |
| `app/Android/` | `jarvis_wake_relay.py` za stari Android telefon u Termux-u: prima zahtev preko Tailscale-a i šalje Wake-on-LAN PC-ju |

Stanje: kod još nije preveden u Xcode-u do kraja, a paljenje preko relay-a nije testirano. U aplikaciji se adresa, port, token i MAC upisuju ručno u Settings. Ništa od toga nije u kodu.

## Sistemski fajlovi (`system/`)

| Fajl | Gde ide | Šta radi |
|---|---|---|
| `jarvis.desktop` | `$HOME/.config/autostart/` | pokreće Jarvisa posle prijave (zameni `YOUR_USER`) |
| `ydotoold.service` | `/etc/systemd/system/` | ydotool daemon, socket za korisnika 1000 (`sudo systemctl enable --now ydotoold`) |
| `setup_pc.sh` | pokreni jednom | Wake-on-LAN, GRUB, Ollama i ydotoold servisi, auto-login, autostart; pre svake izmene pita |

## Šta nije u repou i kako se pravi

Ovi fajlovi su lični ili preveliki, pa ih git namerno ne vidi:

| Fajl | Kako nastaje |
|---|---|
| `remote_token.txt` | Jarvis ga sam napravi pri prvom pokretanju (nasumičan token, dozvole 600). Na telefon se prenosi ručno ili preko Taildrop-a. |
| `custom_commands.json` | tvoje komande, `{"okidač": "komanda"}`, na primer `{"movie time": "open brave and volume 40"}`. Pravi se glasom ("when I say ..."), a može i ručno. |
| `learned_commands.json` | ono što je AI uradio i Jarvis zapamtio: `{"rečenica": {"actions": ["CMD: ..."], "reply": "..."}}`, plus ispravke (`{"alias": "..."}`). Pravi se sam. |
| `tracks_cache.json`, `notes.txt`, `jarvis.log` | keš Spotify pesama, beleške ("take a note"), log |
| `venv/`, `piper/` | vidi Instalacija |
| `CLAUDE.md` | moje beleške za Claude Code sa adresama uređaja; opšti deo je prenet u ovaj README |

Svetlo u sobi traži i servis iz repoa [svetlo](https://github.com/chodaa7/svetlo) na `127.0.0.1:8780`. Jarvis mu šalje token iz `~/.config/prekidac_token` (pravi ga sam servis).

## Bezbednost

- **Shell iz AI-a:** dozvoljeni su samo programi sa liste (`BASH_ALLOWED` i instalirane aplikacije). Odbija se `rm`, `mv`, `sudo`, `curl | sh`, `$(...)`, preusmeravanje u fajlove, `bash -c` sa nečim van liste, interpreteri (`python -c`, `perl -e`) i slično (`bash_allowed()`, `DANGEROUS_SHELL`). Programi sa liste koji bi sa nekim argumentima zaobišli listu imaju i spisak dozvoljenih argumenata (`BASH_ARG_RULES`): `gsettings` sme samo izgled, pozadinu, obaveštenja, zvuk i noćno svetlo (ne prečice na tastaturi, koje mogu da pokrenu bilo šta), a `bluetoothctl` ne sme `pair`/`trust`/`discoverable`.
- **Daljinsko upravljanje** (port 8765, web strana za telefon):
  - pušta samo Tailscale i localhost (`REMOTE_ALLOW_LAN=False`)
  - token se šalje u header-u
  - posle 10 pogrešnih tokena ta adresa je blokirana 15 minuta
  - sa telefona nema kucanja, shell-a ni učenja novih komandi
- Token se nikad ne prikazuje kao QR kod niti prenosi linkom; upisuje se ručno.
- `remote_token.txt` se pravi sam pri prvom pokretanju i **nikad ne ide u git** (`.gitignore` pušta samo navedene fajlove).

## Testovi

```bash
cd $HOME/jarvis && venv/bin/python -m unittest -v tests.test_jarvis
```

Testovi ne koriste mikrofon i ništa ne izvršavaju. Proveravaju shell filter, prepoznavanje imena, Whisper filter i parser.

U Hyprland-u autostart ide preko `exec-once = systemd-run --user --collect $HOME/jarvis/start_jarvis.sh` u Hyprland konfiguraciji (Hyprland ne pokreće `.config/autostart`).

## Fajlovi

| Fajl | Šta je |
|---|---|
| `assistant.py` | ceo Jarvis |
| `Modelfile.ai3` | sistemski prompt za `jarvis-ai3` (Qwen3 8B) |
| `Modelfile` | stari `jarvis-ai2` (rezerva) |
| `nightlight.glsl` | "night light" u Hyprland-u (screen shader) |
| `start_jarvis.sh` | autostart skripta (piše u `jarvis.log`, posle greške pokušava ponovo) |
| `popravi_jarvis.sh` | popravka na Ctrl+Win+J |
| `tests/test_jarvis.py` | testovi |
| `app/` | iOS, Apple Watch i Android delovi |
| `system/` | autostart, ydotoold servis, skripta za podešavanje PC-ja |


## Izmene

- **Manje zauzete grafičke:** AI model se izbacuje iz memorije posle 10 minuta bez pitanja, umesto posle sat vremena. Kvalitet odgovora je isti.
- **Brži odgovor:** Whisper počinje da prepoznaje već u tišini na kraju rečenice, umesto tek posle nje. Ako nastaviš da pričaš, započeto se odbacuje i prepoznaje se cela rečenica.
- **Aplikacija pre sajta:** ako je instalirana aplikacija istog imena, "open instagram" otvara nju, a "open instagram on firefox" i dalje sajt.
- **Aplikacije ostaju otvorene:** ono što Jarvis otvori više se ne gasi kad se on restartuje (i na Ctrl+Win+J). Svaka aplikacija dobija svoj systemd scope.
- **Rustify:** sve Spotify komande (play, pause, next, seek, shuffle, repeat, pretraga, prozor) rade na Rustify-ju kad je instaliran.
- **Ne gasi se kad zvuk padne pri paljenju:** ako se PipeWire sruši dok se Jarvis pokreće, ponovno otvaranje mikrofona je i samo pucalo i Jarvis se gasio. Sada nastavlja da pokušava, a `start_jarvis.sh` ga posle greške pokrene ponovo.
- **Ctrl+Win+J popravlja Jarvisa:** digne zvuk i bas filter ako su pali i ponovo pokrene Jarvisa.
- **Hyprland:** prozori (open/focus, minimize, maximize, close, monitori, radni prostori) idu preko `hyprctl` umesto GNOME Window Calls. Minimize šalje prozor u `special:minimized`, kao Super+N. Screenshot preko `grim`, night light preko screen shader-a, do not disturb preko `swaync`, podešavanja preko `gnome-control-center`, log out preko `hyprctl dispatch exit`. U GNOME-u je sve isto kao pre.
- **Zvučnici + sub ostaju na zvučnicima:** "switch to headphones" je selio i izlaz bas filtera na slušalice, pa je posle i "Zvučnici + Subwoofer" svirao na slušalicama. Sada se taj izlaz nikad ne pomera, a "switch to speakers" bira "Zvučnici + Subwoofer".
- **Pause dok muzika svira:** dok nešto svira, Jarvis je ignorisao sve bez "Jarvis", pa i "pause". Sada kontrola muzike i zvuka radi i bez imena.
- **Restart preko systemd-a:** Jarvis restartovan iz terminala u Claude aplikaciji nasledi njen AppArmor profil, pa mu Spotify (snap) tiho odbija pause/play. `systemd-run --user` ga pokreće čistog, kao autostart.
- **Kratke komande se više ne gube:** "pause" Whisper čuje nesigurno ("puzzle"), pa ga je filter bacao. Sada nesiguran tekst prolazi ako ga parser prepozna kao komandu, a šum ("ciao vies", "kukukas") se i dalje baca.
- **Ime se više ne gubi:** Whisper je "Jarvis" čuo tačno, ali nesigurno (kratka reč), pa ga je filter halucinacija bacao i Jarvis se nije javljao. Sada deo sa imenom prolazi filter, osim ako Whisper kaže da tu uopšte nema govora.
- **Bezbednost shell-a i svetla:** `gsettings` i `bluetoothctl` iz AI-a samo sa bezbednim argumentima (prečica na tastaturi preko `gsettings` je mogla da pokrene bilo koju komandu). Prekidač za svetlo traži token, pa ga ne može pokrenuti svaki uređaj u Tailscale mreži.
- **Mikrofon pri paljenju:** ako PipeWire baš tada padne i ustane, Jarvis čeka i pokušava ponovo (do 60 s) umesto da se ugasi.
- **Bez QR koda:** izbačeni `--qr` (PC i Android relay) i uvoz podešavanja preko `jarvis://` linka u aplikaciji. Token se upisuje ručno (Taildrop), jer QR i link mogu da procure ili da ih neko podmetne.
- **Repo:** dodati telefon i sat (`app/`) i sistemski fajlovi (`system/`). Lične prečice (školski sajt) prešle su iz koda u lokalni `custom_commands.json`.
- **Svetlo u sobi:** "lights on/off" preko [svetlo](https://github.com/chodaa7/svetlo) servisa (BT05 → Arduino → servo).
- **AI samo uz "Jarvis":** razgovor u sobi i video više ne pokreću AI.
- **Prepoznavanje imena:** Whisper varijante "zarves", "Darvish", "Jervis"; dok nešto svira, traži se ime.
- **Parser:** YouTube posle "open youtube", "search the web for ...", "weather like ...". Dodati testovi.
- **Nove komande:** Bluetooth, osvetljenje oba monitora (DDC/CI), terminal (ptyxis), Qwen3 8B model.
- **Pouzdanost i bezbednost:** oporavak mikrofona, filter Whisper halucinacija, strožiji shell filter.
