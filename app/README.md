# Jarvis za iPhone i Apple Watch

Aplikacija šalje komande Jarvisu na tvom PC-ju (Ubuntu): staklena dugmad (Liquid Glass), mikrofon,
status PC-ja (pesma, jačina zvuka, temperatura procesora) i **paljenje ugašenog PC-ja**.
Kad PC upališ sa telefona, sam podigne Ubuntu, sam se prijavi i pokrene Jarvisa.

```
JarvisApp/
  iOS/      -> samo iPhone aplikacija
  Watch/    -> samo Apple Watch aplikacija
  Shared/   -> zajedničko (ide u OBE aplikacije)
  PC/       -> assistant.py (nova verzija Jarvisa) + setup_pc.sh
  Android/  -> program za stari Xiaomi koji pali PC kad nisi kod kuće (deo F)
```

Šta ti treba: **Mac sa Xcode 26** (besplatan u App Store-u), **Apple ID** (besplatan je dovoljan),
kabl za iPhone. Liquid Glass izgled se vidi na iOS 26 / watchOS 26. Na starijim sistemima
(od iOS 17 / watchOS 10) aplikacija radi, ali sa običnim "zamućenim" izgledom.

---

## A. PC (Ubuntu), radi se jednom

1. Jarvis treba da radi (vidi glavni README).
2. Pokreni podešavanje. Skripta pre svake izmene pita i pravi rezervne kopije:
   ```bash
   bash system/setup_pc.sh
   ```
   Skripta podešava:
   - Wake-on-LAN,
   - da GRUB uvek podigne Ubuntu (Windows i dalje biraš ručno u meniju, imaš 5 s),
   - da se Ollama i ydotoold pale sami,
   - automatsku prijavu,
   - da se Jarvis sam pokreće.
3. **Ručno, jednom:**
   - **BIOS/UEFI:** uključi "Wake on LAN" (zove se još "Power On By PCI-E" ili "Resume by PCI-E Device")
     i **isključi** "ErP Ready" (ili "EuP"). Boot redosled: prvo Ubuntu (GRUB).
   - **Windows:** isključi *Fast startup* i u svojstvima mrežne kartice uključi *Wake on Magic Packet*.
     Inače PC koji si ugasio iz Windows-a neće reagovati na telefon.
   - PC mora biti povezan **kablom**, jer preko Wi-Fi-ja Wake-on-LAN skoro nikad ne radi.
4. Restartuj PC i proveri da li se Jarvis sam pokrenuo:
   ```bash
   tail -f ~/jarvis/jarvis.log
   ```

---

## B. Aplikacija u Xcode-u (na Mac-u)

1. Prebaci folder `JarvisApp` na Mac.
2. Xcode, pa **File → New → Project → watchOS → App → Next**:
   - Product Name: **Jarvis**
   - Team: tvoj Apple ID (**Add Account…** ako ga nema)
   - Organization Identifier: npr. `com.darko`
   - Watch App: **Watch App with New Companion iOS App**
   - Interface: **SwiftUI**, Language: **Swift**, pa **Create**
3. U levom panelu obriši (**Move to Trash**) `JarvisApp.swift` i `ContentView.swift`
   i iz grupe **Jarvis** i iz grupe **Jarvis Watch App**.
4. Prevuci fajlove iz Findera u Xcode. Pri svakom prevlačenju čekiraj **Copy items if needed**,
   i obrati pažnju na **Targets**:
   - `iOS/` (svi fajlovi): u grupu **Jarvis**, target samo **Jarvis**
   - `Watch/` (svi fajlovi): u grupu **Jarvis Watch App**, target samo **Jarvis Watch App**
   - `Shared/` (svi fajlovi): target **OBA** (Jarvis i Jarvis Watch App)
5. Klikni target **Jarvis**, pa tab **Info**, pa dodaj (+):
   - `Privacy - Microphone Usage Description`: *Jarvis listens to your voice commands.*
   - `Privacy - Speech Recognition Usage Description`: *Your speech becomes commands for Jarvis.*
   - `Privacy - Local Network Usage Description`: *Jarvis talks to your PC on the home network.*
   - `App Transport Security Settings`, pa u njemu `Allow Arbitrary Loads` = **YES**
6. Target **Jarvis Watch App**, pa **Info**: `App Transport Security Settings`, pa `Allow Arbitrary Loads` = **YES**
7. **Signing & Capabilities**: za oba targeta izaberi svoj Team.
8. Na iPhone-u: **Settings → Privacy & Security → Developer Mode → ON** (traži restart).
   Isto uradi na satu.
9. Poveži iPhone kablom. Gore u Xcode-u izaberi šemu **Jarvis** i svoj iPhone, pa **▶**.
   Prvi put na iPhone-u: **Settings → General → VPN & Device Management → Trust**.
10. Za sat izaberi šemu **Jarvis Watch App** i svoj sat, pa **▶**. Sat treba da bude otključan i blizu.
11. Poveži aplikaciju sa PC-jem ručno, u **Settings** aplikacije (QR kod namerno ne postoji, jer bi token
    mogao da se slika ili skenira sa ekrana):
    - **Host:** Tailscale IP PC-ja (`tailscale ip -4` na PC-ju), **Port:** `8765`
    - **Token:** pošalji ga na iPhone preko Taildrop-a, pa ga nalepi:
      ```bash
      sudo tailscale file cp $HOME/jarvis/remote_token.txt <ime-iphone-a>:
      ```
      Posle toga obriši primljeni fajl sa iPhone-a.
    - **MAC:** ispiše ga `bash system/setup_pc.sh` (ili `ip link` na PC-ju)

    Sat podešavanja dobije automatski od telefona.

> Sa besplatnim Apple ID-jem aplikacija radi **7 dana**. Posle toga je ponovo pokreneš iz Xcode-a (▶).
> Sa plaćenim nalogom (99 $ godišnje) radi godinu dana.
>
> Ako Xcode prijavi grešku pri prevođenju, pošalji mi tekst greške.

---

## C. Paljenje PC-ja sa telefona i sata

- Dugme **Turn on PC**, ili u mikrofon reci *"turn on the PC"*. Sat traži od telefona da pošalje signal.
- Aplikacija čeka da se Ubuntu i Jarvis podignu (otprilike minut) i javi kad je PC spreman.
- **Ako se PC ne upali:** iOS ponekad ne dozvoljava aplikacijama bez posebne Apple dozvole
  da šalju broadcast pakete. Rešenje:
  1. Instaliraj besplatnu aplikaciju za Wake-on-LAN sa podrškom za Prečice (npr. *Wake Me Up*
     ili *RemoteBoot WOL*) i u njoj dodaj PC (MAC adresu ti ispiše `setup_pc.sh`).
  2. U aplikaciji **Prečice** napravi prečicu **Upali PC** sa akcijom te aplikacije.
  3. U Jarvis aplikaciji, **Settings → Backup shortcut name**, upiši `Upali PC`.

## D. Bezbednost

- Komande prihvata samo neko ko ima **token**. Token je u `~/jarvis/remote_token.txt` (dozvole 600).
  Novi token dobiješ tako što obrišeš taj fajl i restartuješ Jarvisa, pa ga ponovo upišeš u aplikaciju.
- Veza je običan HTTP unutar kućne mreže, pa zato treba `Allow Arbitrary Loads`.
  **Ne otvaraj port na ruteru.** Za upotrebu van kuće koristi Tailscale, jer on šifruje vezu.
- Komande sa telefona **ne mogu da pokreću shell (BASH)**. Gašenje, restart i spavanje traže potvrdu.
- Automatska prijava znači da je PC posle paljenja otključan. Zato setup nudi da Jarvis odmah zaključa
  ekran, a dugme **Unlock** u aplikaciji ga otključava. Ko ima token, može da otključa PC, pa ga čuvaj.
- Posle automatske prijave Brave ili Chrome mogu da traže lozinku za "keyring". To je normalno.

---

## E. Rad van kuće (mobilni podaci): Tailscale

Tailscale je besplatna, šifrovana privatna mreža između tvojih uređaja. Ne otvaraš nikakve portove na ruteru.

1. **PC:**
   ```bash
   curl -fsSL https://tailscale.com/install.sh | sh
   sudo tailscale up
   ```
   Otvori link koji ispiše i prijavi se (Google, Apple ili Microsoft nalog).
   Tailscale se posle toga sam pali pri svakom startu PC-ja.
2. **iPhone:** instaliraj **Tailscale** iz App Store-a, prijavi se **istim nalogom** i uključi ga.
   U podešavanjima Tailscale aplikacije uključi da stalno bude povezan (VPN On Demand).
3. U aplikaciji, za Host upiši Tailscale adresu PC-ja (`100.x.x.x`, `tailscale ip -4`).
   Ona radi **i kod kuće i na mobilnim podacima**.
4. U admin panelu Tailscale-a (login.tailscale.com), kod PC-ja izaberi **Disable key expiry**,
   da ne moraš da se prijavljuješ ponovo na svakih 180 dana.
5. Ako ti je uključen firewall (`ufw`):
   ```bash
   sudo ufw allow in on tailscale0 to any port 8765 proto tcp
   ```

**Sat** komande šalje preko telefona, pa radi gde god je i telefon povezan.

**Paljenje ugašenog PC-ja van kuće** ne radi samo preko Tailscale-a, jer kad je PC ugašen, ugašen je i
Tailscale na njemu. Za to služi stari Xiaomi, vidi deo F.

---

## F. Paljenje PC-ja sa bilo kog mesta: stari Xiaomi kod kuće

Xiaomi stoji kod kuće **na punjaču i na Wi-Fi-ju**. Kad na iPhone-u ili satu pritisneš **Turn on PC**,
iPhone preko Tailscale-a javi Xiaomiju, a Xiaomi pošalje signal za paljenje PC-ju.
Radi i kad si na mobilnim podacima.

```
iPhone/Watch --(Tailscale, bilo gde)--> Xiaomi kod kuće --(Wi-Fi, magic packet)--> PC se pali
```

**Na Xiaomiju:**
1. Instaliraj sa **F-Droid-a** (f-droid.org): **Termux** i **Termux:Boot**.
   Termux iz Play Store-a je zastareo i ne radi kako treba.
2. Instaliraj **Tailscale** iz Play Store-a, prijavi se **istim nalogom** kao na PC-ju i uključi ga.
   Zatim **Settings → Connection & sharing → VPN → Tailscale → Always-on VPN**.
3. Prebaci `JarvisApp.zip` na Xiaomi, u Download folder. Zatim u Termux-u:
   ```bash
   termux-setup-storage
   pkg install -y unzip
   unzip -o ~/storage/downloads/JarvisApp.zip -d ~
   bash ~/JarvisApp/Android/setup_termux.sh
   ```
4. Otvori aplikaciju **Termux:Boot** jednom, da se registruje za pokretanje posle restarta.
5. Pokreni relay i pogledaj token:
   ```bash
   bash ~/.termux/boot/jarvis-wake-relay.sh &
   cat ~/.jarvis_wake_token
   ```
   U aplikaciji na iPhone-u, **Settings → Turn on PC from anywhere**, ručno upiši Tailscale IP Xiaomija
   sa portom (`100.x.x.x:8766`) i taj token.
6. **Da ga HyperOS ne gasi** (Xiaomi agresivno gasi aplikacije u pozadini). Za **Termux**, **Termux:Boot** i **Tailscale**:
   - Settings → Apps → Manage apps → (aplikacija) → **Autostart: ON**
   - (aplikacija) → **Battery saver → No restrictions**
   - U listi skorašnjih aplikacija drži prst na Termux-u i izaberi **katanac** (Lock).

**Na iPhone-u, za test:** isključi Wi-Fi, pa na mobilnim podacima pritisni **Turn on PC**.
Na Xiaomiju u logu (`tail -f ~/jarvis_wake_relay.log`) treba da piše `Wake-on-LAN -> ...`.

Ako ne radi:
- Proveri deo A3: BIOS, Windows Fast startup, i da je PC povezan **kablom**.
- Proveri da Xiaomi i PC budu na istoj kućnoj mreži.

Bezbednost: Xiaomi prima zahteve samo sa tokenom i jedino ume da pošalje signal za paljenje,
ništa drugo ne može da uradi na PC-ju.
