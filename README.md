# SC Music Manager — V.0.3.0

Een lokale Windows desktop-/webapp voor DJ's om SoundCloud-likes gestructureerd in te lezen, downloadlinks te verzamelen, downloads automatisch uit te pakken en je muziekcollectie met playlists, subitems en ID3-tags te beheren.

> **ARVEmedia 2027 | V.0.3.0**

---

## Belangrijkste functies

- **Strikt gescheiden accounts**
  - **Preview-account** (`data/chrome_profile_prive`): leest je SoundCloud-likes en koop-/downloadknoppen (`gate.sc`) in.
  - **Download-account** (`data/chrome_profile_zakelijk`): opent downloadpagina's in een aparte, gedempte Chrome-browser zodat accounts nooit door elkaar lopen.
- **Collection Interface**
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


### Chrome-extensie eenmalig koppelen (Download-browser)

1. Klik in SC Music Manager op **Download Login** om de Download-browser te openen.
2. Ga in die browser naar `chrome://extensions`.
3. Zet rechtsboven **Ontwikkelaarsmodus** aan.
4. Klik op **Uitgepakte extensie laden** en kies de map `chrome_extension_autofill/`.



---

## Licentie & Privacy

Lokale gebruikersdata (`data/`, `music/`, `archive/` en Chrome-profielen) zijn uitgesloten via `.gitignore` en worden nooit meegenomen bij uploads naar GitHub.
