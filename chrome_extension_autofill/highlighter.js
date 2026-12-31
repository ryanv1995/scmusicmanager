// Visuele knop-highlighter voor download-gates en SoundCloud-autorisatie.
// Licht uitsluitend knoppen op zodat je direct ziet waar je moet klikken — klikt nooit zelf.
(() => {
  if (window.__SC_BTN_HIGHLIGHTER_INIT__) return;
  window.__SC_BTN_HIGHLIGHTER_INIT__ = true;

  const host = (window.location.hostname || "").toLowerCase();
  const path = (window.location.pathname || "").toLowerCase();

  const IS_SC_AUTH =
    host === "secure.soundcloud.com" && path.startsWith("/authorize");

  const IS_SC_MAIN =
    host === "soundcloud.com" || host === "www.soundcloud.com";

  const GATE_HOSTS = [
    "hypeddit.com",
    "droploud.com",
    "gaterush.com",
    "gaterush.me",
    "pumpyoursound.com",
    "toneden.io",
    "theartistunion.com",
    "click.dj",
    "hive.co",
    "fanlink.to",
    "show.co",
    "presave.io",
    "fangate.com",
    "soundplate.com",
    "bitchfloor.com",
  ];

  const IS_GATE_HOST = GATE_HOSTS.some(
    (d) => host === d || host.endsWith("." + d)
  );

  if (!IS_SC_AUTH && !IS_SC_MAIN && !IS_GATE_HOST) {
    return;
  }

  const STYLE_ID = "sc-btn-highlighter-style";
  const HL_CLASS = "sc-hl-btn";
  const PAUSE_KEY = "sc_ext_pause_state";
  let highlighterPaused = false;
  let highlighterEnabledByConfig = true;

  function clearAllHighlights() {
    for (const prev of document.querySelectorAll(`.${HL_CLASS}`)) {
      prev.classList.remove(HL_CLASS);
    }
  }

  function applyPauseObj(obj) {
    highlighterPaused = Boolean(obj && (obj.pausedAll || obj.pauseHighlighter));
    if (highlighterPaused || !highlighterEnabledByConfig) {
      clearAllHighlights();
    } else {
      scheduleUpdate();
    }
  }

  function refreshConfigEnabled() {
    if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.sendMessage) {
      try {
        chrome.runtime.sendMessage({ type: "GET_AUTOFILL_CONFIG" }, (resp) => {
          if (chrome.runtime.lastError || !resp) return;
          highlighterEnabledByConfig = resp.highlight_buttons !== false;
          if (!highlighterEnabledByConfig) {
            clearAllHighlights();
          } else {
            scheduleUpdate();
          }
        });
      } catch (_err) {}
    } else if (window.__SC_AUTOFILL_CONFIG__) {
      highlighterEnabledByConfig = window.__SC_AUTOFILL_CONFIG__.highlight_buttons !== false;
    }
  }

  refreshConfigEnabled();

  if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
    chrome.storage.local.get(PAUSE_KEY, (raw) => {
      if (raw && raw[PAUSE_KEY]) applyPauseObj(raw[PAUSE_KEY]);
    });
    chrome.storage.onChanged.addListener((changes, area) => {
      if (area === "local" && changes[PAUSE_KEY]) {
        applyPauseObj(changes[PAUSE_KEY].newValue);
      }
    });
  }

  function injectStyle() {
    if (document.getElementById(STYLE_ID)) return;
    const style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = `
      @keyframes scHlPulse {
        0% {
          box-shadow: 0 0 0 2px #ffffff, 0 0 0 5px #0b75ff, 0 0 18px 4px rgba(11, 117, 255, 0.85);
        }
        50% {
          box-shadow: 0 0 0 2px #ffffff, 0 0 0 8px #38b6ff, 0 0 28px 8px rgba(56, 182, 255, 0.95);
        }
        100% {
          box-shadow: 0 0 0 2px #ffffff, 0 0 0 5px #0b75ff, 0 0 18px 4px rgba(11, 117, 255, 0.85);
        }
      }
      .${HL_CLASS} {
        position: relative !important;
        outline: 2px solid #38b6ff !important;
        outline-offset: 2px !important;
        animation: scHlPulse 1.35s ease-in-out infinite !important;
        z-index: 9999 !important;
      }
    `;
    (document.head || document.documentElement).appendChild(style);
  }

  function isVisibleAndEnabled(el) {
    if (!el || el.disabled) return false;
    if (el.getAttribute("aria-disabled") === "true") return false;
    if (el.classList && (el.classList.contains("disabled") || el.classList.contains("is-disabled"))) {
      return false;
    }
    const style = window.getComputedStyle(el);
    if (
      style.display === "none" ||
      style.visibility === "hidden" ||
      parseFloat(style.opacity || "1") < 0.15 ||
      style.pointerEvents === "none"
    ) {
      return false;
    }
    const rect = el.getBoundingClientRect();
    return rect.width >= 20 && rect.height >= 16;
  }

  const ACTION_KEYWORDS = [
    "download",
    "free download",
    "get track",
    "unlock",
    "next",
    "continue",
    "proceed",
    "skip",
    "volgende",
    "ga verder",
    "follow",
    "like",
    "repost",
    "comment",
    "subscribe",
    "connect",
    "verify",
    "open",
    "open track",
    "toestaan",
    "allow",
    "submit",
    "confirm",
    "share email",
    "email address",
    "share e-mail",
    "i've done it",
    "done it",
    "i did it",
    "claim",
  ];

 const IGNORE_KEYWORDS = [
    "privacy",
    "terms",
    "cookie",
    "cancel",
    "annuleren",
    "close",
    "sluiten",
    "logout",
    "log out",
    "uitloggen",
    "report",
    "help",
    "faq",
    "contact",
    "about",
    "pricing",
    "upgrade",
    "sign up for free",
    "create gate",
    "profile",
    "profiel",
    "copy link",
    "share",
    "how to",
    "tutorial",
    "guide",
    "see all",
    "browse",
    "shop",
    "store",
    "top 100",
    "downloads chart",
  ];

  function getButtonText(el) {
    return (
      (el.innerText || "") +
      " " +
      (el.value || "") +
      " " +
      (el.getAttribute("aria-label") || "")
    )
      .replace(/\s+/g, " ")
      .trim()
      .toLowerCase();
  }

  function isIgnoredButton(el) {
    const raw = getButtonText(el);
    if (raw) {
      // Uitzondering voor gate-knoppen zoals "Share email address"
      const isEmailGateAction =
        raw.includes("share email") ||
        raw.includes("share e-mail") ||
        raw.includes("email address");
      if (!isEmailGateAction && IGNORE_KEYWORDS.some((kw) => raw.includes(kw))) {
        return true;
      }
    }
    const href = (el.getAttribute("href") || "").toLowerCase();
    if (
      href &&
      (href === "/shop" ||
        href.startsWith("/shop/") ||
        href.startsWith("/store") ||
        href === "/charts" ||
        href.startsWith("/charts/"))
    ) {
      return true;
    }
  }

  function matchesActionText(el) {
    const raw = getButtonText(el);
    if (!raw || raw.length > 80) return false;
    if (isIgnoredButton(el)) return false;
    return ACTION_KEYWORDS.some((kw) => raw.includes(kw));
  }

  function findTargets() {
    const targets = new Set();

    if (IS_SC_AUTH) {
      const approveBtn = document.getElementById("submit_approval");
      if (approveBtn && isVisibleAndEnabled(approveBtn)) {
        targets.add(approveBtn);
      }
      return targets;
    }

    if (IS_SC_MAIN) {
      // Alleen op trackpagina's (/<artiest>/<track>), niet op /you/likes, /feed, /discover, enz.
      const scPath = (window.location.pathname || "").toLowerCase().replace(/\/+$/, "");
      const segments = scPath.split("/").filter(Boolean);
      const nonTrackRoots = new Set([
        "you", "discover", "feed", "stream", "search", "upload", "pro",
        "settings", "messages", "notifications", "charts", "signin", "login",
      ]);
      if (segments.length >= 2 && !nonTrackRoots.has(segments[0])) {
        const repostSelectors = [
          'button[aria-label="Repost"]',
          'button[aria-label="Herplaatsen"]',
          'div[title="Repost"] > button',
          'div[title="Herplaatsen"] > button',
        ].join(", ");
        for (const el of document.querySelectorAll(repostSelectors)) {
          if (el.closest("header, nav, footer")) continue;
          if (el.getAttribute("aria-pressed") === "true") continue;
          if (el.dataset.scHlClicked === "1") continue;
          if (isVisibleAndEnabled(el)) {
            targets.add(el);
            break; // Alleen de hoofd-Repost knop van de track oplichten
          }
        }
      }
      return targets;
    }

    // 1. Exacte gate-ID's en attributen (altijd geldig, ook in een gate-footer)
    const exactIdSelectors = "#downloadProcess, #skip_button, #next_button, #email_to_downloads_next, button[data-honor-go]";
    for (const el of document.querySelectorAll(exactIdSelectors)) {
      if (el.closest("nav")) continue;
      if (wasAlreadyClickedWithSameText(el)) continue;
      if (isVisibleAndEnabled(el)) {
        targets.add(el);
      }
    }

    // 2. Bekende gate-knopklassen (alleen als de tekst ook echt een gate-actie is)
    const knownClassSelectors = [
      ".fangate-slider-content .hype-btn",
      ".fangate-slider-content button",
      "a.hype-btn",
      "button.hype-btn",
      "span.ds-honor-act button.ds-btn",
      "button.ds-btn.ds-solid",
      "a.ds-btn.ds-solid",
      "button.ds-btn",
    ].join(", ");

    for (const el of document.querySelectorAll(knownClassSelectors)) {
      if (targets.has(el)) continue;
      if (el.closest("header, nav")) continue;
      if (wasAlreadyClickedWithSameText(el)) continue;
      if (isIgnoredButton(el)) continue;
      if (isVisibleAndEnabled(el) && matchesActionText(el)) {
        targets.add(el);
      }
    }

    // 2. Generieke actieknoppen binnen de gate-inhoud
    const genericCandidates = document.querySelectorAll(
      'button, a[role="button"], input[type="submit"], a[class*="btn" i], a[class*="button" i]'
    );
    for (const el of genericCandidates) {
      if (targets.has(el)) continue;
      if (el.closest("header, nav, footer")) continue;
      if (wasAlreadyClickedWithSameText(el)) continue;
      if (!isVisibleAndEnabled(el)) continue;
      if (matchesActionText(el)) {
        targets.add(el);
      }
    }

    return targets;
  }

  let humanSpeederEnabled = true;
  let globalSpeederLockUntil = 0;

  // Config ophalen (via background.js of fallback config.js)
  const fallbackCfg = window.__SC_AUTOFILL_CONFIG__ || { human_speeder: true };
  humanSpeederEnabled = fallbackCfg.human_speeder !== false;

  if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.sendMessage) {
    try {
      chrome.runtime.sendMessage({ type: "GET_AUTOFILL_CONFIG" }, (resp) => {
        if (!chrome.runtime.lastError && resp && typeof resp === "object") {
          // Alleen uitzetten als de backend expliciet false teruggeeft
          humanSpeederEnabled = resp.human_speeder !== false;
        }
        console.log("[human_speeder] config geladen:", { humanSpeederEnabled, resp });
        scheduleUpdate();
      });
    } catch (_err) {
      humanSpeederEnabled = fallbackCfg.human_speeder !== false;
    }
  }

  function randomDelay(minMs, maxMs) {
    return Math.floor(minMs + Math.random() * (maxMs - minMs));
  }

function getNormalizedBtnText(el) {
    return (
      (el.innerText || "") +
      " " +
      (el.value || "") +
      " " +
      (el.getAttribute("aria-label") || "")
    )
      .replace(/\s+/g, " ")
      .trim()
      .toLowerCase();
  }

  function wasAlreadyClickedWithSameText(el) {
    if (el.dataset.scHlClicked !== "1") return false;
    const currentText = getNormalizedBtnText(el);
    // Alleen opnieuw vrijgeven als de tekst van de knop echt is veranderd
    // (bijv. van "Follow" naar "Download" of "Next")
    if (el.dataset.scHlClickedText && el.dataset.scHlClickedText !== currentText) {
      delete el.dataset.scHlClicked;
      delete el.dataset.scHlClickedText;
      return false;
    }
    return true;
  }

function triggerHumanSpeederAction(el) {
    if (highlighterPaused || !highlighterEnabledByConfig || !humanSpeederEnabled) return;
    if (!el || !el.isConnected || !isVisibleAndEnabled(el)) return;
    if (wasAlreadyClickedWithSameText(el)) return;

    // Markeer direct met de huidige tekst om loops te voorkomen
    el.dataset.scHlClicked = "1";
    el.dataset.scHlClickedText = getNormalizedBtnText(el);
    el.classList.remove(HL_CLASS);

    const rect = el.getBoundingClientRect();
    const clientX = rect.left + rect.width * (0.25 + Math.random() * 0.5);
    const clientY = rect.top + rect.height * (0.25 + Math.random() * 0.5);

    const eventOpts = {
      bubbles: true,
      cancelable: true,
      composed: true,
      view: window,
      clientX,
      clientY,
      button: 0,
    };

    console.log("[human_speeder] klikt nu op:", el.dataset.scHlClickedText, el);
    el.dispatchEvent(new PointerEvent("pointerover", eventOpts));
    el.dispatchEvent(new MouseEvent("mouseover", eventOpts));
    el.dispatchEvent(new PointerEvent("pointerdown", eventOpts));
    el.dispatchEvent(new MouseEvent("mousedown", eventOpts));
    el.dispatchEvent(new PointerEvent("pointerup", eventOpts));
    el.dispatchEvent(new MouseEvent("mouseup", eventOpts));
    el.click();
  }

function scheduleHumanSpeeder(el) {
    if (!humanSpeederEnabled || highlighterPaused || !highlighterEnabledByConfig) return;
    if (el.dataset.scHlSpeederScheduled === "1" || wasAlreadyClickedWithSameText(el)) return;

    const now = Date.now();
    if (now < globalSpeederLockUntil) return;

    // Random user timing tussen 300ms en 900ms
    const delay = randomDelay(300, 900);
    el.dataset.scHlSpeederScheduled = "1";
    globalSpeederLockUntil = now + delay + 600;

    console.log(`[human_speeder] ingepland over ${delay}ms:`, getNormalizedBtnText(el));

    setTimeout(() => {
      delete el.dataset.scHlSpeederScheduled;
      if (highlighterPaused || !highlighterEnabledByConfig) return;
      if (wasAlreadyClickedWithSameText(el)) return;
      triggerHumanSpeederAction(el);
    }, delay);
  }

  function updateHighlights() {
    if (highlighterPaused || !highlighterEnabledByConfig) {
      clearAllHighlights();
      return;
    }
    injectStyle();
    const rawTargets = Array.from(findTargets());

    // Filter knoppen weg die met dezelfde tekst al zijn aangeklikt
    const activeTargets = rawTargets.filter((el) => !wasAlreadyClickedWithSameText(el));

    // Sorteer strikt van boven naar beneden (en bij gelijke hoogte van links naar rechts)
    activeTargets.sort((a, b) => {
      const ra = a.getBoundingClientRect();
      const rb = b.getBoundingClientRect();
      if (Math.abs(ra.top - rb.top) > 10) return ra.top - rb.top;
      return ra.left - rb.left;
    });

    const activeSet = new Set(activeTargets);

    for (const prev of document.querySelectorAll(`.${HL_CLASS}`)) {
      if (!activeSet.has(prev)) {
        prev.classList.remove(HL_CLASS);
      }
    }

    for (const el of activeTargets) {
      el.classList.add(HL_CLASS);
      if (!el.dataset.scHlBound) {
        el.dataset.scHlBound = "1";
        el.addEventListener(
          "click",
          () => {
            el.classList.remove(HL_CLASS);
            el.dataset.scHlClicked = "1";
            el.dataset.scHlClickedText = getNormalizedBtnText(el);
          },
          { passive: true }
        );
      }
    }

    // Plan uitsluitend de bovenste nog niet aangeklikte knop in
    if (activeTargets.length > 0) {
      scheduleHumanSpeeder(activeTargets[0]);
    }
  }

  let debounceTimer = null;
  function scheduleUpdate() {
    if (debounceTimer) return;
    debounceTimer = setTimeout(() => {
      debounceTimer = null;
      updateHighlights();
    }, 180);
  }

  updateHighlights();

  const observer = new MutationObserver(() => {
    scheduleUpdate();
  });
  if (document.body) {
    observer.observe(document.body, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ["style", "class", "hidden", "disabled"],
    });
  }

  setInterval(updateHighlights, 1200);
})();