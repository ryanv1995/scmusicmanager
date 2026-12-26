from __future__ import annotations

import queue
import subprocess
import threading
import time
from collections import deque
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from app import db

LIKES_URL = "https://soundcloud.com/you/likes"
SOUNDCLOUD_HOME_URL = "https://soundcloud.com"

# JavaScript executed on a track page to locate the buy/download button
# Supports SoundCloud's new MUI UI (e.g. <a aria-label="Deze track kopen" href="https://gate.sc?url=...">)
# as well as English/classic SoundCloud UI variants.
TRACK_PAGE_EXTRACT_JS = """
() => {
    const result = {
        raw_buy_url: null,
        buy_label: null,
        has_native_download: false,
        title: '',
        artist: '',
        artwork_url: ''
    };

    // 0. Check SoundCloud's embedded __sc_hydration JSON (available immediately on SSR/initial HTML)
    try {
        if (Array.isArray(window.__sc_hydration)) {
            const soundEntry = window.__sc_hydration.find(
                item => item && item.hydratable === 'sound' && item.data
            );
            if (soundEntry && soundEntry.data) {
                const d = soundEntry.data;
                if (d.purchase_url) {
                    result.raw_buy_url = String(d.purchase_url).trim();
                }
                if (d.purchase_title) {
                    result.buy_label = String(d.purchase_title).trim();
                }
                if (d.downloadable) {
                    result.has_native_download = true;
                }
                if (d.title) {
                    result.title = String(d.title).trim();
                }
                if (d.user && d.user.username) {
                    result.artist = String(d.user.username).trim();
                }
                if (d.artwork_url || (d.user && d.user.avatar_url)) {
                    result.artwork_url = String(d.artwork_url || d.user.avatar_url).trim();
                }
            }
        }
    } catch (e) {}

    // 1. Direct aria-label / title / class matches for Buy / Download button in DOM
    const prioritySelectors = [
        'a[aria-label*="kopen" i]',
        'a[aria-label*="buy" i]',
        'a[aria-label*="download" i]',
        'a[aria-label*="gratis" i]',
        'a[aria-label*="free" i]',
        'a[title*="kopen" i]',
        'a[title*="buy" i]',
        'a[title*="download" i]',
        'a.sc-buylink',
        'a[class*="buylink" i]',
        'a[class*="purchase" i]'
    ];

    if (!result.raw_buy_url) {
        for (const sel of prioritySelectors) {
            const el = document.querySelector(sel);
            if (el && el.href) {
                result.raw_buy_url = el.href;
                result.buy_label = (
                    el.getAttribute('aria-label') ||
                    el.getAttribute('title') ||
                    el.innerText ||
                    ''
                ).trim();
                break;
            }
        }
    }

    // 2. Fallback: <a href*="gate.sc"> wrapping a <button> (common in new MUI SoundCloud UI)
    if (!result.raw_buy_url) {
        const gateLinks = Array.from(document.querySelectorAll('a[href*="gate.sc"]'));
        const buttonGate = gateLinks.find(a => a.querySelector('button') !== null);
        const chosen = buttonGate || gateLinks[0];
        if (chosen && chosen.href) {
            result.raw_buy_url = chosen.href;
            result.buy_label = (
                chosen.getAttribute('aria-label') ||
                chosen.getAttribute('title') ||
                chosen.innerText ||
                'gate.sc link'
            ).trim();
        }
    }

    // 3. Check for native SoundCloud direct "Download file" / "Bestand downloaden" button
    if (!result.has_native_download) {
        const downloadBtns = Array.from(document.querySelectorAll('button, a')).filter(el => {
            const txt = ((el.getAttribute('aria-label') || '') + ' ' + (el.innerText || '')).toLowerCase();
            return (
                txt.includes('bestand downloaden') ||
                txt.includes('download file') ||
                (txt.includes('download') && el.className && String(el.className).toLowerCase().includes('download'))
            );
        });
        if (downloadBtns.length > 0) {
            result.has_native_download = true;
        }
    }

    // 4. Extract title & artist fallback from DOM / meta tags
    if (!result.title) {
        const h1 = document.querySelector('h1');
        if (h1 && h1.innerText && h1.innerText.trim()) {
            result.title = h1.innerText.trim();
        } else {
            const ogTitle = document.querySelector('meta[property="og:title"]');
            if (ogTitle && ogTitle.content) result.title = ogTitle.content.trim();
        }
    }
    if (!result.artwork_url) {
        const ogImage = document.querySelector('meta[property="og:image"]');
        if (ogImage && ogImage.content) result.artwork_url = ogImage.content.trim();
    }
    if (!result.artist) {
        const artistEl = document.querySelector(
            'h2 a[href^="/"], a.soundTitle__username, [class*="username"] a[href^="/"]'
        );
        if (artistEl && artistEl.innerText) {
            result.artist = artistEl.innerText.trim();
        }
    }

    return result;
}
"""

# JavaScript executed on /you/likes to scrape visible liked track cards from the DOM
LIKES_DOM_EXTRACT_JS = """
() => {
    const items = [];
    const seen = new Set();

    // Candidate track links on SoundCloud: /<artist>/<track-slug>
    const excludedFirstSegments = new Set([
        'you', 'discover', 'feed', 'stream', 'search', 'upload', 'pro',
        'settings', 'messages', 'notifications', 'charts', 'terms-of-use',
        'pages', 'imprint', 'mobile', 'jobs', 'people', 'popular', 'stations',
        'signin', 'logout', 'go', 'nextpro', 'getstarted', 'company',
        'artists', 'creators', 'about', 'blog', 'help', 'support', 'legal',
        'privacy', 'cookies', 'for-artists'
    ]);

    const anchors = Array.from(document.querySelectorAll('a[href]')).filter(
        a => !a.closest('footer, nav, header, aside')
    );
    for (const a of anchors) {
        let href = a.getAttribute('href') || '';
        if (!href) continue;
        if (href.startsWith('https://soundcloud.com/')) {
            href = href.replace('https://soundcloud.com', '');
        }
        if (!href.startsWith('/')) continue;

        const cleanPath = href.split('?')[0].split('#')[0].replace(/\\/+$/, '');
        const parts = cleanPath.split('/').filter(Boolean);
        if (parts.length !== 2) continue;
        if (excludedFirstSegments.has(parts[0].toLowerCase())) continue;
        if (['sets', 'likes', 'tracks', 'albums', 'reposts', 'followers', 'following', 'comments'].includes(parts[1].toLowerCase())) {
            continue;
        }

        const fullUrl = 'https://soundcloud.com/' + parts[0] + '/' + parts[1];
        if (seen.has(fullUrl)) continue;

        // Look up container card to find title/artist/buy link if present
        const card = a.closest('li, article, [class*="soundList__item"], [class*="badgeList__item"], [class*="playableTile"], [class*="trackItem"]') || a.parentElement;

        let title = (a.innerText || a.getAttribute('aria-label') || '').trim();
        let artist = '';
        let artwork = '';
        let rawBuyUrl = null;
        let buyLabel = null;

        if (card) {
            const artistLink = card.querySelector('a[href="/' + parts[0] + '"]');
            if (artistLink && artistLink.innerText) {
                artist = artistLink.innerText.trim();
            }
            const img = card.querySelector('img[src], span[style*="background-image"]');
            if (img) {
                if (img.tagName === 'IMG') {
                    artwork = img.src || '';
                } else {
                    const bg = img.style.backgroundImage || '';
                    const m = bg.match(/url\\(["']?([^"')]+)["']?\\)/);
                    if (m) artwork = m[1];
                }
            }
            const buyEl = card.querySelector(
                'a[aria-label*="kopen" i], a[aria-label*="buy" i], a[aria-label*="download" i], a.sc-buylink, a[href*="gate.sc"]'
            );
            if (buyEl && buyEl.href) {
                rawBuyUrl = buyEl.href;
                buyLabel = (buyEl.getAttribute('aria-label') || buyEl.innerText || '').trim();
            }
        }

        // Skip empty icon-only anchors unless they are the only reference and have a readable slug
        if (!title) {
            title = parts[1].replace(/-/g, ' ');
        }
        if (!artist) {
            artist = parts[0].replace(/-/g, ' ');
        }

        seen.add(fullUrl);
        items.push({
            track_url: fullUrl,
            artist: artist,
            title: title,
            artwork_url: artwork,
            raw_buy_url: rawBuyUrl,
            buy_label: buyLabel
        });
    }
    return items;
}
"""


def _normalize_sc_url(url: str) -> str:
    parsed = urlparse(url.strip())
    path = parsed.path.rstrip("/")
    return f"https://soundcloud.com{path}" if path.startswith("/") else url.strip()


class ScannerManager:
    """Manages a persistent Playwright Chromium session in a dedicated worker thread."""

    def __init__(self) -> None:
        self._cmd_queue: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue()
        self._stop_event = threading.Event()
        self._state_lock = threading.Lock()
        self._state: dict[str, Any] = {
            "status": "idle",  # idle | opening | running | stopping | error
            "mode": None,
            "browser_open": False,
            "current": 0,
            "total": 0,
            "new_found": 0,
            "links_found": 0,
            "message": "Klaar om te starten.",
        }
        self._logs: deque[dict[str, str]] = deque(maxlen=120)
        self._login_proc: subprocess.Popen[Any] | None = None
        self._worker = threading.Thread(target=self._worker_loop, daemon=True, name="sc-scanner")
        self._worker.start()

    def _log(self, msg: str, level: str = "info") -> None:
        entry = {
            "time": datetime.now().strftime("%H:%M:%S"),
            "level": level,
            "message": msg,
        }
        with self._state_lock:
            self._logs.append(entry)
            self._state["message"] = msg

    def _update_state(self, **kwargs: Any) -> None:
        with self._state_lock:
            self._state.update(kwargs)

    def get_status(self) -> dict[str, Any]:
        with self._state_lock:
            return {
                **self._state,
                "logs": list(self._logs),
            }

    def is_busy(self) -> bool:
        with self._state_lock:
            return self._state["status"] in {"opening", "running", "stopping"}

    def open_login_browser(self) -> tuple[bool, str]:
        if self.is_busy():
            return False, "Scanner is momenteel bezig. Stop eerst de huidige taak."
        self._stop_event.clear()
        self._update_state(status="opening", mode="login")
        self._cmd_queue.put(("open_login", {}))
        return True, "Browser wordt geopend op SoundCloud Likes..."

    def start_likes_scan(
        self,
        *,
        max_likes: int = 50,
        open_track_pages: bool = True,
        rescan_existing: bool = False,
    ) -> tuple[bool, str]:
        if self.is_busy():
            return False, "Er loopt al een scan."
        self._stop_event.clear()
        self._update_state(
            status="running",
            mode="scan_likes",
            current=0,
            total=max_likes,
            new_found=0,
            links_found=0,
        )
        self._cmd_queue.put(
            (
                "scan_likes",
                {
                    "max_likes": max(1, min(max_likes, 5000)),
                    "open_track_pages": open_track_pages,
                    "rescan_existing": rescan_existing,
                },
            )
        )
        return True, f"Scan gestart voor maximaal {max_likes} likes."

    def start_detail_scan(
        self,
        *,
        batch_size: int = 25,
        rescan_existing: bool = False,
        only_no_link: bool = False,
    ) -> tuple[bool, str]:
        if self.is_busy():
            return False, "Er loopt al een scan."
        self._stop_event.clear()
        self._update_state(
            status="running",
            mode="scan_details",
            current=0,
            total=batch_size,
            new_found=0,
            links_found=0,
        )
        self._cmd_queue.put(
            (
                "scan_details",
                {
                    "batch_size": max(1, min(batch_size, 500)),
                    "rescan_existing": rescan_existing,
                    "only_no_link": only_no_link,
                },
            )
        )
        label = "'Geen link'-tracks" if only_no_link else f"batch van {batch_size}"
        return True, f"Trackpagina-scan gestart ({label})."

    def stop(self) -> None:
        self._stop_event.set()
        if self.is_busy():
            self._update_state(status="stopping")
            self._log("Stop-signaal ontvangen, huidige stap wordt netjes afgerond...", "warn")

    def close_browser(self) -> None:
        self._stop_event.set()
        self._cmd_queue.put(("close_browser", {}))

    def _worker_loop(self) -> None:
        playwright_inst = None
        context = None
        page = None

        def minimize_playwright_window(ctx: Any, pg: Any) -> None:
            try:
                cdp = ctx.new_cdp_session(pg)
                try:
                    win = cdp.send("Browser.getWindowForTarget")
                    if win and "windowId" in win:
                        cdp.send(
                            "Browser.setWindowBounds",
                            {
                                "windowId": win["windowId"],
                                "bounds": {"windowState": "minimized"},
                            },
                        )
                finally:
                    try:
                        cdp.detach()
                    except Exception:
                        pass
            except Exception:
                pass

        def ensure_browser(*, background: bool = False) -> Any:
            nonlocal playwright_inst, context, page
            from playwright.sync_api import sync_playwright

            # Check if existing context/page is still alive
            if context is not None:
                try:
                    pages = context.pages
                    if pages:
                        page = pages[0]
                    else:
                        page = context.new_page()
                    # Quick liveness check
                    _ = page.url
                    if background:
                        minimize_playwright_window(context, page)
                    self._update_state(browser_open=True)
                    return page
                except Exception:
                    try:
                        context.close()
                    except Exception:
                        pass
                    context = None
                    page = None

            if playwright_inst is None:
                playwright_inst = sync_playwright().start()

            # Check if the standalone native login browser is still holding the profile lock
            if self._login_proc is not None and self._login_proc.poll() is None:
                raise RuntimeError(
                    "Het Preview inlog-venster van Chrome/Edge staat nog open. "
                    "Sluit dat venster eerst nadat je bent ingelogd en klik daarna opnieuw op 'Scan Likes'."
                )
            lockfile = db.PROFILE_PREVIEW_DIR / "SingletonLock"
            if lockfile.exists():
                try:
                    lockfile.unlink()
                except OSError:
                    raise RuntimeError(
                        "Het Preview-profiel is nog in gebruik door een open Chrome/Edge venster. "
                        "Sluit dat venster eerst en klik daarna opnieuw op 'Scan Likes'."
                    )

            _, channel = db.find_system_browser()
            db.PROFILE_PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
            db.apply_quiet_chrome_prefs(db.PROFILE_PREVIEW_DIR)
            self._log(
                f"Preview-browser wordt op de achtergrond gestart ({channel or 'chromium'})..."
                if background
                else f"Preview-browser wordt gestart ({channel or 'chromium'}) met profiel data/chrome_profile_preview..."
            )
            args = list(db.QUIET_CHROME_FLAGS)
            if background:
                args.extend(["--start-minimized", "--mute-audio"])

            launch_kwargs: dict[str, Any] = {
                "user_data_dir": str(db.PROFILE_PREVIEW_DIR),
                "headless": False,
                "locale": "nl-NL",
                "args": args,
            }
            if background:
                # Fixed layout viewport guarantees SoundCloud infinite-scroll works while minimized
                launch_kwargs["viewport"] = {"width": 1280, "height": 900}
            else:
                launch_kwargs["no_viewport"] = True
            if channel:
                launch_kwargs["channel"] = channel

            context = playwright_inst.chromium.launch_persistent_context(**launch_kwargs)
            page = context.pages[0] if context.pages else context.new_page()
            if background:
                minimize_playwright_window(context, page)
            self._update_state(browser_open=True)
            return page

        def close_browser_now(*, preserve_message: bool = False, keep_status: bool = False) -> None:
            nonlocal playwright_inst, context, page
            if self._login_proc is not None and self._login_proc.poll() is None:
                try:
                    self._login_proc.terminate()
                except Exception:
                    pass
                self._login_proc = None
            if context is not None:
                try:
                    context.close()
                except Exception:
                    pass
                context = None
                page = None
            if playwright_inst is not None:
                try:
                    playwright_inst.stop()
                except Exception:
                    pass
                playwright_inst = None
            if keep_status:
                self._update_state(browser_open=False)
            else:
                self._update_state(browser_open=False, status="idle", mode=None)
            if not preserve_message:
                self._log("Preview-browser gesloten.")

        while True:
            cmd, payload = self._cmd_queue.get()
            try:
                if cmd == "close_browser":
                    close_browser_now()
                elif cmd == "open_login":
                    # Close any Playwright context first so real Chrome can open the profile cleanly
                    if context is not None:
                        close_browser_now()
                    exe, channel = db.find_system_browser()
                    if exe:
                        db.PROFILE_PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
                        db.apply_quiet_chrome_prefs(db.PROFILE_PREVIEW_DIR)
                        self._login_proc = subprocess.Popen(
                            [
                                exe,
                                f"--user-data-dir={db.PROFILE_PREVIEW_DIR}",
                                *db.QUIET_CHROME_FLAGS,
                                SOUNDCLOUD_HOME_URL,
                            ]
                        )
                        self._update_state(status="idle", mode=None, browser_open=True)
                        self._log(
                            f"Echte {channel}-browser geopend (Preview-profiel). "
                            "Log in op je PREVIEW SoundCloud-account (ook Google/Facebook werken hier normaal) "
                            "en sluit dit Chrome-venster daarna voordat je op '2. Scan Likes' klikt."
                        )
                    else:
                        p = ensure_browser()
                        p.goto(SOUNDCLOUD_HOME_URL, wait_until="domcontentloaded", timeout=45000)
                        self._update_state(status="idle", mode=None)
                        self._log("Preview-browser staat klaar. Log in op je preview-account en klik op '2. Scan Likes'.")
                elif cmd == "scan_likes":
                    had_error = False
                    try:
                        p = ensure_browser(background=True)
                        self._run_likes_scan(
                            p,
                            max_likes=payload["max_likes"],
                            open_track_pages=payload["open_track_pages"],
                            rescan_existing=payload["rescan_existing"],
                        )
                    except Exception:
                        had_error = True
                        raise
                    finally:
                        close_browser_now(preserve_message=True, keep_status=had_error)
                elif cmd == "scan_details":
                    had_error = False
                    try:
                        p = ensure_browser(background=True)
                        self._run_detail_scan(
                            p,
                            batch_size=payload["batch_size"],
                            rescan_existing=payload["rescan_existing"],
                            only_no_link=payload.get("only_no_link", False),
                        )
                    except Exception:
                        had_error = True
                        raise
                    finally:
                        close_browser_now(preserve_message=True, keep_status=had_error)
            except Exception as exc:
                self._log(f"Fout tijdens uitvoeren: {exc}", "error")
                self._update_state(status="error", mode=None)

    def _run_likes_scan(
        self,
        page: Any,
        *,
        max_likes: int,
        open_track_pages: bool,
        rescan_existing: bool,
    ) -> None:
        settings = db.get_settings()
        delay_sec = max(0.3, int(settings.get("scan_delay_ms", "1200")) / 1000.0)

        api_tracks: dict[str, dict[str, Any]] = {}
        api_order: list[str] = []

        def on_response(response: Any) -> None:
            try:
                url = response.url
                if "api-v2.soundcloud.com" not in url:
                    return
                if "/track_likes" not in url and "/likes" not in url:
                    return
                if response.status != 200:
                    return
                ctype = response.headers.get("content-type", "")
                if "json" not in ctype:
                    return
                data = response.json()
                collection = data.get("collection") if isinstance(data, dict) else None
                if not isinstance(collection, list):
                    return
                for item in collection:
                    track = item.get("track") if isinstance(item, dict) else None
                    if not isinstance(track, dict):
                        continue
                    permalink = track.get("permalink_url")
                    if not permalink:
                        continue
                    norm_url = _normalize_sc_url(permalink)
                    if norm_url not in api_tracks:
                        api_order.append(norm_url)
                    user_obj = track.get("user") or {}
                    api_tracks[norm_url] = {
                        "track_url": norm_url,
                        "artist": (user_obj.get("username") or "").strip(),
                        "title": (track.get("title") or "").strip(),
                        "artwork_url": (track.get("artwork_url") or user_obj.get("avatar_url") or "").strip(),
                        "raw_buy_url": track.get("purchase_url") or None,
                        "buy_label": track.get("purchase_title") or None,
                        "has_native_download": bool(track.get("downloadable")),
                    }
            except Exception:
                # Ignore non-matching or aborted responses
                pass

        page.on("response", on_response)
        try:
            self._log(f"Openen van {LIKES_URL}...")
            page.goto(LIKES_URL, wait_until="domcontentloaded", timeout=45000)
            time.sleep(2.5)

            # Check if user was redirected to sign-in
            cur_url = page.url.lower()
            if "signin" in cur_url or "login" in cur_url:
                self._log(
                    "Je bent nog niet ingelogd op SoundCloud. Klik eerst op 'Preview Login' om in te loggen, sluit dat venster en start de scan opnieuw.",
                    "warn",
                )
                self._update_state(status="idle", mode=None)
                return

            collected_urls: list[str] = []
            seen_urls: set[str] = set()
            stagnant_scrolls = 0

            self._log(f"Likes verzamelen (doel: {max_likes} tracks)...")
            while len(collected_urls) < max_likes and not self._stop_event.is_set():
                # Merge API intercepted tracks first (best metadata & purchase_url)
                added_this_round = 0
                for u in api_order:
                    if u not in seen_urls:
                        seen_urls.add(u)
                        collected_urls.append(u)
                        added_this_round += 1
                        if len(collected_urls) >= max_likes:
                            break

                # Also inspect DOM for rendered track cards (works even if API structure changes)
                if len(collected_urls) < max_likes:
                    try:
                        dom_items = page.evaluate(LIKES_DOM_EXTRACT_JS)
                    except Exception:
                        dom_items = []
                    for item in dom_items:
                        u = _normalize_sc_url(item["track_url"])
                        if u not in api_tracks:
                            api_tracks[u] = {
                                "track_url": u,
                                "artist": item.get("artist", ""),
                                "title": item.get("title", ""),
                                "artwork_url": item.get("artwork_url", ""),
                                "raw_buy_url": item.get("raw_buy_url"),
                                "buy_label": item.get("buy_label"),
                                "has_native_download": False,
                            }
                        if u not in seen_urls:
                            seen_urls.add(u)
                            collected_urls.append(u)
                            added_this_round += 1
                            if len(collected_urls) >= max_likes:
                                break

                self._update_state(current=len(collected_urls), total=max_likes)

                if len(collected_urls) >= max_likes:
                    break

                if added_this_round == 0:
                    stagnant_scrolls += 1
                    if stagnant_scrolls >= 5:
                        self._log("Einde van de likes-lijst bereikt (geen nieuwe tracks meer na scrollen).")
                        break
                else:
                    stagnant_scrolls = 0

                # Scroll down to load next page of likes
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                time.sleep(1.6)

            # Save all collected likes to SQLite
            saved_new = 0
            links_found = 0
            tracks_to_inspect: list[dict[str, Any]] = []

            for idx, u in enumerate(collected_urls, start=1):
                info = api_tracks.get(u, {"track_url": u})
                existing = db.get_track_by_url(u)
                if not existing:
                    saved_new += 1

                has_api_buy = bool(info.get("raw_buy_url") or info.get("has_native_download"))
                # If we got full API data with purchase_url already, mark scanned_detail when not forcing track pages
                row = db.upsert_track(
                    track_url=u,
                    like_index=idx,
                    artist=info.get("artist", ""),
                    title=info.get("title", ""),
                    artwork_url=info.get("artwork_url", ""),
                    raw_buy_url=info.get("raw_buy_url"),
                    buy_label=info.get("buy_label"),
                    has_native_download=bool(info.get("has_native_download")),
                    scanned_detail=bool(not open_track_pages and has_api_buy),
                )
                if row.get("decoded_url") or row.get("has_native_download"):
                    links_found += 1

                if open_track_pages:
                    if rescan_existing or not row.get("scanned_detail"):
                        tracks_to_inspect.append(row)

            self._update_state(new_found=saved_new, links_found=links_found)
            self._log(
                f"{len(collected_urls)} likes ingelezen ({saved_new} nieuw). "
                + (
                    f"Nu {len(tracks_to_inspect)} trackpagina's openen voor de koop/download-knop..."
                    if open_track_pages and tracks_to_inspect
                    else "Klaar!"
                )
            )

            # Step 1b: Open each track page individually to search for the buy/download button
            if open_track_pages and tracks_to_inspect and not self._stop_event.is_set():
                self._inspect_track_list(page, tracks_to_inspect, delay_sec=delay_sec)

            if self._stop_event.is_set():
                self._log("Scan gepauzeerd door gebruiker.", "warn")
            else:
                self._log("Scan afgerond! Bekijk het overzicht per domein in het dashboard.")
            self._update_state(status="idle", mode=None)
        finally:
            try:
                page.remove_listener("response", on_response)
            except Exception:
                pass

    def _run_detail_scan(
        self,
        page: Any,
        *,
        batch_size: int,
        rescan_existing: bool,
        only_no_link: bool = False,
    ) -> None:
        settings = db.get_settings()
        delay_sec = max(0.3, int(settings.get("scan_delay_ms", "1200")) / 1000.0)

        if only_no_link:
            targets = db.list_tracks(status="geen_link", sort_by="like_index")[:batch_size]
        else:
            all_tracks = db.list_tracks(sort_by="like_index")
            if rescan_existing:
                targets = all_tracks[:batch_size]
            else:
                targets = [t for t in all_tracks if not t.get("scanned_detail")][:batch_size]

        if not targets:
            self._log("Geen tracks gevonden om te scannen.")
            self._update_state(status="idle", mode=None)
            return

        self._inspect_track_list(page, targets, delay_sec=delay_sec)
        if self._stop_event.is_set():
            self._log("Trackpagina-scan gestopt door gebruiker.", "warn")
        else:
            self._log(f"Batch van {len(targets)} trackpagina's afgerond.")
        self._update_state(status="idle", mode=None)

    def _inspect_track_list(
        self, page: Any, tracks: list[dict[str, Any]], *, delay_sec: float
    ) -> None:
        total = len(tracks)
        links_found = 0
        self._update_state(current=0, total=total, links_found=0)

        for idx, track in enumerate(tracks, start=1):
            if self._stop_event.is_set():
                break

            url = track["track_url"]
            label = f"{track.get('artist') or '?'} - {track.get('title') or url}"
            self._update_state(current=idx, total=total)
            self._log(f"[{idx}/{total}] Trackpagina openen: {label}")

            # Also listen for SoundCloud's track resolve/detail API JSON on this page
            api_detail: dict[str, Any] = {}

            def on_track_resp(resp: Any) -> None:
                try:
                    if "api-v2.soundcloud.com" not in resp.url or resp.status != 200:
                        return
                    if "json" not in resp.headers.get("content-type", ""):
                        return
                    data = resp.json()
                    if isinstance(data, dict) and data.get("kind") == "track":
                        if data.get("purchase_url"):
                            api_detail["raw_buy_url"] = data["purchase_url"]
                        if data.get("purchase_title"):
                            api_detail["buy_label"] = data["purchase_title"]
                        if data.get("downloadable"):
                            api_detail["has_native_download"] = True
                        if data.get("title"):
                            api_detail["title"] = data["title"]
                        if isinstance(data.get("user"), dict) and data["user"].get("username"):
                            api_detail["artist"] = data["user"]["username"]
                        if data.get("artwork_url"):
                            api_detail["artwork_url"] = data["artwork_url"]
                except Exception:
                    pass

            page.on("response", on_track_resp)
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=35000)

                # First extraction pass: reads window.__sc_hydration immediately if present
                extracted = page.evaluate(TRACK_PAGE_EXTRACT_JS)

                # If hydration didn't have a link yet, wait specifically for the MUI buy/download button
                # (NOT h1, which renders earlier than the action bar!)
                if not extracted.get("raw_buy_url") and not extracted.get("has_native_download") and not api_detail.get("raw_buy_url"):
                    try:
                        page.wait_for_selector(
                            'a[aria-label*="kopen" i], a[aria-label*="buy" i], a[aria-label*="download" i], a[aria-label*="gratis" i], a[aria-label*="free" i], a.sc-buylink, a[href*="gate.sc"]',
                            timeout=3500,
                        )
                    except Exception:
                        pass
                    extracted = page.evaluate(TRACK_PAGE_EXTRACT_JS)

                raw_buy_url = extracted.get("raw_buy_url") or api_detail.get("raw_buy_url")
                buy_label = extracted.get("buy_label") or api_detail.get("buy_label")
                has_native = bool(
                    extracted.get("has_native_download") or api_detail.get("has_native_download")
                )
                title = api_detail.get("title") or extracted.get("title") or track.get("title", "")
                artist = api_detail.get("artist") or extracted.get("artist") or track.get("artist", "")
                artwork = api_detail.get("artwork_url") or extracted.get("artwork_url") or track.get("artwork_url", "")

                updated = db.upsert_track(
                    track_url=url,
                    artist=artist,
                    title=title,
                    artwork_url=artwork,
                    raw_buy_url=raw_buy_url,
                    buy_label=buy_label,
                    has_native_download=has_native,
                    scanned_detail=True,
                )

                if updated.get("decoded_url") or updated.get("has_native_download"):
                    links_found += 1
                    self._update_state(links_found=links_found)
                    self._log(
                        f"  -> Gevonden: [{updated.get('domain') or 'direct'}] {updated.get('decoded_url') or 'SoundCloud directe download'}"
                    )
                else:
                    self._log("  -> Geen koop/download-knop gevonden.")
            except Exception as exc:
                self._log(f"  -> Fout bij laden van {url}: {exc}", "warn")
            finally:
                try:
                    page.remove_listener("response", on_track_resp)
                except Exception:
                    pass

            if not self._stop_event.is_set():
                time.sleep(delay_sec)
