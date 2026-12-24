(() => {
  const SKIP_HOST_SUFFIXES = [
    "soundcloud.com",
    "google.com",
    "facebook.com",
    "fb.com",
    "instagram.com",
    "apple.com",
    "microsoft.com",
    "live.com",
    "outlook.com",
    "hotmail.com",
    "github.com",
    "localhost",
    "127.0.0.1",
  ];

  const host = (window.location.hostname || "").toLowerCase();
  if (SKIP_HOST_SUFFIXES.some((s) => host === s || host.endsWith("." + s))) {
    return;
  }

  const NAME_SELECTORS = [
    "#nameInput",
    "#dltg-name",
    'input[autocomplete="name"]',
    'input[autocomplete="given-name"]',
    'input[name="name" i]',
    'input[name="first_name" i]',
    'input[name="firstname" i]',
    'input[aria-label="Name" i]',
    'input[aria-label="Naam" i]',
    'input[placeholder="Name" i]',
    'input[placeholder="Your name" i]',
    'input[placeholder="First name" i]',
    'input[placeholder="Naam" i]',
  ].join(", ");

  const EMAIL_SELECTORS = [
    "#dltg-email",
    'input[type="email"]',
    'input[inputmode="email"]',
    'input[autocomplete="email"]',
    'input[name="email" i]',
    'input[name*="email" i]',
    'input[id*="email" i]',
    'input[placeholder*="email" i]',
    'input[placeholder*="e-mail" i]',
  ].join(", ");

  const COMMENT_SELECTORS = [
    "#dltg-sc-comment",
    'input[name="comment" i]',
    'textarea[name="comment" i]',
    'input[id*="comment" i]',
    'textarea[id*="comment" i]',
    'input[name*="comment" i]',
    'textarea[name*="comment" i]',
    'input[placeholder*="comment" i]',
    'textarea[placeholder*="comment" i]',
    'input[placeholder*="reactie" i]',
    'textarea[placeholder*="reactie" i]',
  ].join(", ");

  const CONSENT_CHECKBOX_SELECTORS = [
    'input[type="checkbox"][name="consent" i]',
    'input[type="checkbox"][id*="consent" i]',
    'label.ds-check input[type="checkbox"]',
  ].join(", ");

  function collectMatching(root, selector, out) {
    if (!root || !root.querySelectorAll) return;
    for (const el of root.querySelectorAll(selector)) {
      if (el.tagName === "INPUT" || el.tagName === "TEXTAREA") {
        out.add(el);
      }
    }
    for (const el of root.querySelectorAll("*")) {
      if (el.shadowRoot) {
        collectMatching(el.shadowRoot, selector, out);
      }
    }
  }

  function isVisible(el) {
    if (!el || el.disabled || el.readOnly) return false;
    const type = (el.type || "").toLowerCase();
    if (["hidden", "checkbox", "radio", "submit", "button", "file", "password", "search"].includes(type)) {
      return false;
    }
    const style = window.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden") return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  }

  function setNativeValue(el, value) {
    const protoObj =
      el.tagName === "TEXTAREA"
        ? window.HTMLTextAreaElement.prototype
        : window.HTMLInputElement.prototype;
    const descriptor = Object.getOwnPropertyDescriptor(protoObj, "value");
    if (descriptor && typeof descriptor.set === "function") {
      descriptor.set.call(el, value);
    } else {
      el.value = value;
    }
    el.dispatchEvent(
      new InputEvent("input", {
        bubbles: true,
        composed: true,
        inputType: "insertText",
        data: value,
      })
    );
    el.dispatchEvent(new Event("change", { bubbles: true, composed: true }));
  }

  let activeName = "";
  let activeEmail = "";
  let activeComment = "";
  let mainWorldRequested = false;
  let autofillPaused = false;

  const PAUSE_KEY = "sc_ext_pause_state";
  function applyPauseObj(obj) {
    autofillPaused = Boolean(obj && (obj.pausedAll || obj.pauseAutofill));
  }
  if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
    chrome.storage.local.get(PAUSE_KEY, (raw) => {
      if (raw && raw[PAUSE_KEY]) applyPauseObj(raw[PAUSE_KEY]);
    });
    chrome.storage.onChanged.addListener((changes, area) => {
      if (area === "local" && changes[PAUSE_KEY]) {
        applyPauseObj(changes[PAUSE_KEY].newValue);
        if (!autofillPaused) triggerFill();
      }
    });
  }

  function isConsentCheckboxUsable(el) {
    if (!el || el.tagName !== "INPUT" || (el.type || "").toLowerCase() !== "checkbox") return false;
    if (el.disabled || el.readOnly) return false;
    const hostLower = (window.location.hostname || "").toLowerCase();
    if (["recaptcha", "hcaptcha", "turnstile", "cloudflare"].some((k) => hostLower.includes(k))) {
      return false;
    }
    const target = el.closest("label") || el;
    const style = window.getComputedStyle(target);
    if (style.display === "none" || style.visibility === "hidden") return false;
    const rect = target.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  }

  function hasEmptyVisibleTarget() {
    if (activeName) {
      const nameEls = new Set();
      collectMatching(document, NAME_SELECTORS, nameEls);
      for (const el of nameEls) {
        if (el.tagName === "INPUT" && el.dataset.scUserEdited !== "1" && isVisible(el) && (!el.value || el.value.trim() === "")) {
          return true;
        }
      }
    }
    if (activeEmail) {
      const emailEls = new Set();
      collectMatching(document, EMAIL_SELECTORS, emailEls);
      for (const el of emailEls) {
        if (el.tagName === "INPUT" && el.dataset.scUserEdited !== "1" && isVisible(el) && (!el.value || el.value.trim() === "")) {
          return true;
        }
      }
    }
    if (activeComment) {
      const commentEls = new Set();
      collectMatching(document, COMMENT_SELECTORS, commentEls);
      for (const el of commentEls) {
        if (el.dataset.scUserEdited !== "1" && isVisible(el) && (!el.value || el.value.trim() === "")) {
          return true;
        }
      }
    }
    const consentEls = new Set();
    collectMatching(document, CONSENT_CHECKBOX_SELECTORS, consentEls);
    for (const el of consentEls) {
      if (el.dataset.scUserToggled !== "1" && isConsentCheckboxUsable(el) && !el.checked) {
        return true;
      }
    }
    return false;
  }

  function fillFallbackList(selector, value, inputOnly) {
    if (!value) return;
    const els = new Set();
    collectMatching(document, selector, els);
    for (const el of els) {
      if (inputOnly && el.tagName !== "INPUT") continue;
      if (!isVisible(el)) continue;
      if (!el.dataset.scTracked) {
        el.dataset.scTracked = "1";
        el.addEventListener(
          "keydown",
          (ev) => {
            if (ev.isTrusted) el.dataset.scUserEdited = "1";
          },
          { passive: true }
        );
      }
      if (el.dataset.scUserEdited === "1") continue;
      if (!el.value || el.value.trim() === "") {
        setNativeValue(el, value);
      }
    }
  }

  function fillConsentCheckboxesFallback() {
    const els = new Set();
    collectMatching(document, CONSENT_CHECKBOX_SELECTORS, els);
    for (const el of els) {
      if (!isConsentCheckboxUsable(el)) continue;
      if (!el.dataset.scConsentTracked) {
        el.dataset.scConsentTracked = "1";
        const markToggled = (ev) => {
          if (ev.isTrusted) el.dataset.scUserToggled = "1";
        };
        el.addEventListener("click", markToggled, { passive: true });
        const lbl = el.closest("label");
        if (lbl) lbl.addEventListener("click", markToggled, { passive: true });
      }
      if (el.dataset.scUserToggled === "1" || el.checked) continue;
      el.click();
      if (!el.checked) {
        const desc = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "checked");
        if (desc && typeof desc.set === "function") {
          desc.set.call(el, true);
        } else {
          el.checked = true;
        }
        el.dispatchEvent(new Event("input", { bubbles: true, composed: true }));
        el.dispatchEvent(new Event("change", { bubbles: true, composed: true }));
      }
    }
  }

  function fillFallbackIsolated() {
    fillFallbackList(NAME_SELECTORS, activeName, true);
    fillFallbackList(EMAIL_SELECTORS, activeEmail, true);
    fillFallbackList(COMMENT_SELECTORS, activeComment, false);
    fillConsentCheckboxesFallback();
  }

  function triggerFill() {
    if (autofillPaused) return;
    if (!activeName && !activeEmail && !activeComment) return;
    if (!hasEmptyVisibleTarget()) return;

    // Ask background service worker to fill inside MAIN world (updates React _valueTracker)
    if (
      typeof chrome !== "undefined" &&
      chrome.runtime &&
      chrome.runtime.sendMessage &&
      !mainWorldRequested
    ) {
      mainWorldRequested = true;
      try {
        chrome.runtime.sendMessage({ type: "FILL_IN_MAIN_WORLD" }, () => {
          mainWorldRequested = false;
          if (chrome.runtime.lastError) {
            fillFallbackIsolated();
          } else if (hasEmptyVisibleTarget()) {
            fillFallbackIsolated();
          }
        });
        return;
      } catch (_err) {
        mainWorldRequested = false;
      }
    }

    fillFallbackIsolated();
  }


  function startWithConfig(cfg) {
    if (!cfg || !cfg.enabled) return;
    activeName = String(cfg.name || "").trim();
    activeEmail = String(cfg.email || "").trim();
    activeComment = String(cfg.comment || "").trim();
    if (!activeName && !activeEmail && !activeComment) return;

    triggerFill();

    let mutationTimer = null;
    const scheduleTriggerFill = () => {
      if (mutationTimer) return;
      mutationTimer = setTimeout(() => {
        mutationTimer = null;
        triggerFill();
      }, 180);
    };

    const observer = new MutationObserver(() => {
      scheduleTriggerFill();
    });
    if (document.body) {
      observer.observe(document.body, {
        childList: true,
        subtree: true,
        attributes: true,
        attributeFilter: ["style", "class", "hidden", "disabled"],
      });
    }

    // Catch inputs revealed after clicks or focus changes in SPA modals
    document.addEventListener("focusin", triggerFill, true);
    document.addEventListener("click", () => setTimeout(triggerFill, 200), true);
    setInterval(() => {
      triggerFill();
    }, 1000);
  }

  const fallbackConfig = window.__SC_AUTOFILL_CONFIG__ || {
    name: "DJ",
    email: "your@email.com",
    comment: "yeah!",
    enabled: true,
  };

  if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.sendMessage) {
    try {
      chrome.runtime.sendMessage({ type: "GET_AUTOFILL_CONFIG" }, (resp) => {
        if (chrome.runtime.lastError || !resp || (!resp.name && !resp.email && !resp.comment)) {
          startWithConfig(fallbackConfig);
        } else {
          startWithConfig(resp);
        }
      });
    } catch (_err) {
      startWithConfig(fallbackConfig);
    }
  } else {
    startWithConfig(fallbackConfig);
  }


})();
