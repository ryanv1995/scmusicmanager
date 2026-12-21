# SC Music Manager — V.0.3.0

Een lokale Windows desktop-/webapp in **Rekordbox-stijl** voor DJ's om SoundCloud-likes gestructureerd in te lezen, koop- en downloadlinks te verzamelen, downloads automatisch uit te pakken en je muziekcollectie met playlists, subitems en ID3-tags te beheren.

> **ARVEmedia 2027 | V.0.3.0**

---

## Belangrijkste functies

- **Strikt gescheiden accounts**
  - **Preview-account** (`data/chrome_profile_prive`): leest je SoundCloud-likes en koop-/downloadknoppen (`gate.sc`) in.
  - **Download-account** (`data/chrome_profile_zakelijk`): opent downloadpagina's in een aparte, gedempte Chrome-browser zodat accounts nooit door elkaar lopen.
- **Rekordbox-stijl Collection Interface**
  - Donkere pro-audio UI met **Audio Preview Deck** (Play/Pause/Stop, versleepbare tijdlijn, volume & spatiebalk-sneltoets).
  - **Import-lijst & eigen Playlists** met drag-and-drop die direct worden gespiegeld in `music/<Playlist>/`.
  - **Meerkeuze-filters** op Domein, Status en Linktype (worden automatisch onthouden).
  - **Kolominstellingen per playlist**: rechtermuisklik op kolomkoppen om kolommen aan/uit te zetten en kolombreedtes in te stellen of te slepen.
- **Slimme Download Watcher & Subitems**
  - Pakt `.zip`-pakketten direct plat uit in de muziekmap (inclusief ontdubbeling op voorkeursformaat zoals `.wav` boven `.mp3`) en onthoudt alle losse bestanden als uitklapbare **subitems**.
  - **Live actieve browser-downloads** voortgangsbalk + beveiliging tegen overlappende downloads.
  - **Bestanden herstellen & koppelen**-modal met filters (`Openstaand` / `Al gekoppeld` / `Alle bestanden`) en directe bestandskeuze op PC.
  - **Archiefmodus**: verwijderde tracks of losse subitems worden veilig bewaard in `archive/` en kunnen met één klik worden hersteld.
- **ID3 / Audiotag Editor & Verkenner-integratie**
  - Klik op de kolom **Artist** om tags (`Artiest`, `Titel`, `Album`, `Genre`, `BPM`, `Key`, `Jaar`, `Opmerking`) direct in `.wav`, `.mp3`, `.aiff`, `.flac`, `.m4a`, `.ogg` en `.opus` te bewerken en optioneel de bestandsnaam bij te werken.
  - Rechtermuisklik op elke regel om direct de **bestandslocatie in Windows Verkenner** te openen.
- **Companion Chrome-extensie (`chrome_extension_autofill/` v1.12.1)**
  - Vult je eigen naam, e-mailadres, comment-tekst en consent-checkbox automatisch voor in.
  - Dempt de Download-browser, sluit social-popups (Instagram/TikTok/enz.) automatisch na de ingestelde tijd, minimaliseert de browser zodra een download loopt, en toont kort `Download klaar` wanneer een download is afgerond.

---

## Installatie & Gebruik

### Optie 1 — Zelf draaien met Python (aanbevolen voor development)

**Vereisten:** Windows 10/11, Python 3.11+ en Google Chrome.

```powershell
# 1. Maak een virtual environment aan en activeer deze
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Installeer dependencies
pip install -r requirements.txt

# 3. Start de applicatie
.\start.bat
```

De applicatie opent automatisch op `http://127.0.0.1:8000` en draait met een icoon in het Windows-systeemvak.

### Optie 2 — Zelf een Windows `.exe` bouwen

```powershell
.\build.bat
```

De complete, zelfstandige Windows-build wordt aangemaakt in `dist/SCMusicManager_v0.3.0/SCMusicManager.exe` (met verborgen console en systeemvak-icoon).

### Chrome-extensie eenmalig koppelen (Download-browser)

1. Klik in SC Music Manager op **Download Login** om de Download-browser te openen.
2. Ga in die browser naar `chrome://extensions`.
3. Zet rechtsboven **Ontwikkelaarsmodus** aan.
4. Klik op **Uitgepakte extensie laden** en kies de map `chrome_extension_autofill/`.

---

## Projectstructuur

```text
├── app/
│   ├── __init__.py              # App-naam en versie (0.3.0)
│   ├── main.py                  # FastAPI backend & API-endpoints
│   ├── db.py                    # SQLite database (tracks, subitems, playlists, instellingen)
│   ├── scanner.py               # SoundCloud likes-scanner (Preview-account)
│   ├── business_browser.py      # Download-browser launcher (Download-account)
│   ├── watcher.py               # Downloads-watcher, zip-uitpakker, playlist-sync & archief
│   ├── tagger.py                # ID3 / audiotag reader & writer (Mutagen)
│   ├── url_parser.py            # gate.sc decoder, domein-classificatie & bestandsnamen
│   └── static/                  # Rekordbox-stijl frontend (index.html, style.css, app.js)
├── chrome_extension_autofill/   # Manifest V3 Chrome-extensie (autofill, tabbeheer, live progress)
├── tests/
│   └── test_core.py             # Geautomatiseerde test-suite
├── run.py                       # Startscript met systeemvak-icoon (pystray)
├── build_assets.py              # App-icoon & Windows version-info generator
├── build_exe.py                 # PyInstaller build-script
├── start.bat                    # Snelstart voor development
├── build.bat                    # Snelstart voor .exe build
└── requirements.txt             # Python dependencies
```

---

## Tests draaien

```powershell
$env:PYTHONPATH="."
.\.venv\Scripts\python.exe tests\test_core.py
```

---

## Licentie & Privacy

Lokale gebruikersdata (`data/`, `music/`, `archive/` en Chrome-profielen) zijn uitgesloten via `.gitignore` en worden nooit meegenomen bij uploads naar GitHub.
