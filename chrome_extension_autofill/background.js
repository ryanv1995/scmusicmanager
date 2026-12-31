const DEFAULT_CONFIG = {
  name: "DJ",
  email: "your@email.com",
  comment: "yeah!",
  enabled: true,
  auto_close_popup_tabs: true,
  auto_close_popup_seconds: 10,
  auto_close_download_tab: true,
  minimize_browser_on_download: true,
  mute_business_browser: true,
  highlight_buttons: true,
  focus_auth_tab: true,
  block_duplicate_downloads: true,
  human_speeder: true,
};

async function fetchConfig() {
  try {
    const res = await fetch("http://127.0.0.1:8000/api/autofill-config", {
      cache: "no-store",
    });
    if (res.ok) {
      const data = await res.json();
      if (data && typeof data === "object") {
        return {
          name: typeof data.name === "string" ? data.name.trim() : DEFAULT_CONFIG.name,
          email: typeof data.email === "string" ? data.email.trim() : DEFAULT_CONFIG.email,
          comment: typeof data.comment === "string" ? data.comment.trim() : DEFAULT_CONFIG.comment,
          enabled: data.enabled !== false,
          auto_close_popup_tabs: data.auto_close_popup_tabs !== false,
          auto_close_popup_seconds: Math.max(
            2,
            Number(data.auto_close_popup_seconds) || DEFAULT_CONFIG.auto_close_popup_seconds
          ),
          auto_close_download_tab: data.auto_close_download_tab !== false,
          minimize_browser_on_download: data.minimize_browser_on_download !== false,
          mute_business_browser: data.mute_business_browser !== false,
          highlight_buttons: data.highlight_buttons !== false,
          focus_auth_tab: data.focus_auth_tab !== false,
          block_duplicate_downloads: data.block_duplicate_downloads !== false,
          human_speeder: data.human_speeder !== false,
        };
      }
    }
  } catch (_err) {
    // Local app might not be running; fall back to defaults
  }
  return { ...DEFAULT_CONFIG };
}

const PAUSE_KEY = "sc_ext_pause_state";
const DEFAULT_PAUSE_STATE = {
  pausedAll: false,
  pauseAutofill: false,
  pauseHighlighter: false,
  pauseAutoCloseTabs: false,
  pauseAutoMinimize: false,
  pauseAutoMute: false,
};

let pauseState = { ...DEFAULT_PAUSE_STATE };

function updatePauseBadge() {
  const anyPaused =
    pauseState.pausedAll ||
    pauseState.pauseAutofill ||
    pauseState.pauseHighlighter ||
    pauseState.pauseAutoCloseTabs ||
    pauseState.pauseAutoMinimize ||
    pauseState.pauseAutoMute;
  try {
    if (pauseState.pausedAll) {
      chrome.action.setBadgeText({ text: "PAUZE" });
      chrome.action.setBadgeBackgroundColor({ color: "#d97706" });
    } else if (anyPaused) {
      chrome.action.setBadgeText({ text: "DEELS" });
      chrome.action.setBadgeBackgroundColor({ color: "#b45309" });
    } else {
      chrome.action.setBadgeText({ text: "" });
    }
  } catch (_err) {}
}

async function loadPauseState() {
  try {
    const raw = await chrome.storage.local.get(PAUSE_KEY);
    if (raw && raw[PAUSE_KEY] && typeof raw[PAUSE_KEY] === "object") {
      pauseState = { ...DEFAULT_PAUSE_STATE, ...raw[PAUSE_KEY] };
    }
  } catch (_err) {}
  updatePauseBadge();
  return pauseState;
}

function isPaused(flag) {
  return Boolean(pauseState.pausedAll || (flag && pauseState[flag]));
}

chrome.storage.onChanged.addListener((changes, area) => {
  if (area !== "local" || !changes[PAUSE_KEY]) return;
  const next = changes[PAUSE_KEY].newValue;
  pauseState = { ...DEFAULT_PAUSE_STATE, ...(next && typeof next === "object" ? next : {}) };
  updatePauseBadge();
  if (isPaused("pauseAutoCloseTabs")) {
    for (const tabId of Array.from(popupCloseTimers.keys())) {
      cancelPopupTimer(tabId);
    }
  }
});

loadPauseState();

// ---------- URL Loop Detector (> 4x achter elkaar dezelfde URL) ----------

const LOOP_MAX_COUNT = 4;
const LOOP_WINDOW_MS = 60 * 1000; // binnen 60 seconden
const loopHistory = []; // { urlKey, ts }

function normalizeUrlForLoopCheck(rawUrl) {
  if (!rawUrl || isBlankOrNewTabUrl(rawUrl) || isDonePageUrl(rawUrl)) return "";
  try {
    const u = new URL(rawUrl);
    if (!["http:", "https:"].includes(u.protocol)) return "";
    if (u.hostname === "127.0.0.1" || u.hostname === "localhost") return "";
    return `${u.origin}${u.pathname}`.toLowerCase().replace(/\/+$/, "");
  } catch (_err) {
    return "";
  }
}

async function triggerLoopProtection(urlKey, count, tabId) {
  // 1. Stop highlighter & human_speeder via de bestaande pause-state
  pauseState.pauseHighlighter = true;
  await chrome.storage.local.set({ [PAUSE_KEY]: pauseState });

  // 2. Zet een duidelijke badge op het extensie-icoontje
  try {
    chrome.action.setBadgeText({ text: "LOOP" });
    chrome.action.setBadgeBackgroundColor({ color: "#dc2626" });
  } catch (_err) {}

  // 3. Toon een directe melding in het actieve tabblad (zonder extra permissions nodig)
  const msg = `Loop gedetecteerd!\nDe URL is ${count}x achter elkaar geopend:\n${urlKey}\n\nAutomatisch klikken (human_speeder) is gepauzeerd.`;
  console.warn("[human_speeder]", msg);
  if (tabId) {
    try {
      await chrome.scripting.executeScript({
        target: { tabId },
        func: (text) => {
          window.alert(text);
        },
        args: [msg],
      });
    } catch (_err) {}
  }

  // Reset de geschiedenis zodat de gebruiker na hervatten opnieuw kan beginnen
  loopHistory.length = 0;
}

function recordOpenedUrl(rawUrl, tabId) {
  const urlKey = normalizeUrlForLoopCheck(rawUrl);
  if (!urlKey) return;

  const now = Date.now();
  // Verwijder oude entries buiten het tijdsvenster
  while (loopHistory.length > 0 && now - loopHistory[0].ts > LOOP_WINDOW_MS) {
    loopHistory.shift();
  }

  // Alleen tellen als het echt dezelfde URL achter elkaar is
  const last = loopHistory[loopHistory.length - 1];
  if (last && last.urlKey === urlKey) {
    // Negeer dubbele onUpdated-events binnen 1.5s voor dezelfde tab-lading
    if (now - last.ts < 1500) return;
    loopHistory.push({ urlKey, ts: now });
  } else {
    // Nieuwe URL: reeks opnieuw starten
    loopHistory.length = 0;
    loopHistory.push({ urlKey, ts: now });
  }

  if (loopHistory.length > LOOP_MAX_COUNT) {
    triggerLoopProtection(urlKey, loopHistory.length, tabId);
  }
}

// ---------- Auto-Mute All Tabs in Download Browser ----------

async function muteTabIfEnabled(tabId) {
  if (!tabId) return;
  await loadPauseState();
  if (isPaused("pauseAutoMute")) return;
  const cfg = await fetchConfig();
  if (!cfg.mute_business_browser) return;
  try {
    await chrome.tabs.update(tabId, { muted: true });
  } catch (_err) {
    // Ignore if tab closed
  }
}

async function muteAllTabsIfEnabled() {
  await loadPauseState();
  if (isPaused("pauseAutoMute")) return;
  const cfg = await fetchConfig();
  if (!cfg.mute_business_browser) return;
  try {
    const tabs = await chrome.tabs.query({});
    for (const tab of tabs) {
      if (tab.id && !(tab.mutedInfo && tab.mutedInfo.muted)) {
        chrome.tabs.update(tab.id, { muted: true }).catch(() => {});
      }
    }
  } catch (_err) {
    // Ignore
  }
}

muteAllTabsIfEnabled();
chrome.runtime.onInstalled.addListener(() => muteAllTabsIfEnabled());
chrome.runtime.onStartup.addListener(() => muteAllTabsIfEnabled());

// ---------- URL Safety Helpers ----------

function safeParseUrl(raw) {
  try {
    return new URL(raw);
  } catch (_err) {
    return null;
  }
}

function isSoundCloudAuthorizeUrl(rawUrl) {
  const u = safeParseUrl(rawUrl);
  if (!u) return false;
  return (
    u.hostname.toLowerCase() === "secure.soundcloud.com" &&
    u.pathname.toLowerCase().startsWith("/authorize")
  );
}

function isProtectedTabUrl(rawUrl) {
  if (!rawUrl) return true;
  const u = safeParseUrl(rawUrl);
  if (!u) return true;
  if (!["http:", "https:"].includes(u.protocol)) return true;

  const host = u.hostname.toLowerCase();
  const path = u.pathname.toLowerCase();

  // Never auto-close local dashboard or browser internal pages
  if (host === "127.0.0.1" || host === "localhost") return true;

  // Never auto-close OAuth / Sign-in / Checkout flows
  const protectedAuthHosts = [
    "accounts.google.com",
    "accounts.youtube.com",
    "accounts.spotify.com",
    "secure.soundcloud.com",
    "appleid.apple.com",
    "login.microsoftonline.com",
    "login.live.com",
    "checkout.stripe.com",
    "paypal.com",
    "www.paypal.com",
  ];
  if (protectedAuthHosts.includes(host)) return true;

  if (
    (host === "facebook.com" || host.endsWith(".facebook.com")) &&
    (path.includes("/login") || path.includes("/dialog/oauth") || path.includes("/oauth"))
  ) {
    return true;
  }

  if (
    (host === "soundcloud.com" || host.endsWith(".soundcloud.com")) &&
    (path.startsWith("/connect") || path.startsWith("/signin") || path.startsWith("/login"))
  ) {
    return true;
  }

  // Don't block Instagram/TikTok promo popups that redirect unauthenticated users to /accounts/login
  if (
    host === "instagram.com" ||
    host.endsWith(".instagram.com") ||
    host === "tiktok.com" ||
    host.endsWith(".tiktok.com")
  ) {
    return false;
  }

  const protectedPathSnippets = [
    "/oauth",
    "/authorize",
    "/signin",
    "/sign-in",
    "/login",
    "/log-in",
    "/auth/",
    "/checkout",
  ];
  if (protectedPathSnippets.some((snippet) => path.includes(snippet))) {
    return true;
  }

  return false;
}

const SOCIAL_POPUP_HOSTS = [
  "instagram.com",
  "tiktok.com",
  "youtube.com",
  "youtu.be",
  "spotify.com",
  "x.com",
  "twitter.com",
  "facebook.com",
  "twitch.tv",
  "discord.com",
  "discord.gg",
  "snapchat.com",
  "threads.net",
];

function isSocialPopupUrl(rawUrl) {
  if (!rawUrl || isProtectedTabUrl(rawUrl)) return false;
  const u = safeParseUrl(rawUrl);
  if (!u) return false;
  const host = u.hostname.toLowerCase();
  return SOCIAL_POPUP_HOSTS.some((d) => host === d || host.endsWith("." + d));
}

// ---------- Auto-Close Social Popup Tabs (Instagram, TikTok, etc.) ----------

const popupOpenerMap = new Map(); // childTabId -> openerTabId (or -1 for noopener social tabs)
const popupCloseTimers = new Map(); // childTabId -> timeoutId
const DONE_PAGE_URL = chrome.runtime.getURL("done.html");

function isDonePageUrl(rawUrl) {
  return Boolean(rawUrl && rawUrl.startsWith(DONE_PAGE_URL));
}

function isBlankOrNewTabUrl(rawUrl) {
  if (!rawUrl) return true;
  const u = rawUrl.toLowerCase();
  return (
    u === "about:blank" ||
    u.startsWith("chrome://newtab") ||
    u.startsWith("chrome://new-tab-page") ||
    u.startsWith("chrome-untrusted://new-tab-page") ||
    u.startsWith("edge://newtab") ||
    u.startsWith("chrome-search://local-ntp")
  );
}

function cancelPopupTimer(tabId) {
  const existing = popupCloseTimers.get(tabId);
  if (existing) {
    clearTimeout(existing);
    popupCloseTimers.delete(tabId);
  }
  chrome.storage.session.remove(`popupDue_${tabId}`).catch(() => {});
}

function scheduleCloseDoneTab(doneTabId) {
  if (!doneTabId) return;
  setTimeout(async () => {
    try {
      const stillRunning = await chrome.downloads.search({ state: "in_progress" });
      if (stillRunning.length > 0) return;

      const t = await chrome.tabs.get(doneTabId);
      if (t && isDonePageUrl(t.url || t.pendingUrl || "")) {
        await chrome.tabs.remove(doneTabId);
      }
    } catch (_err) {
      // Tab already closed
    }
  }, 1000);
}

async function safeCloseTab(tabId, { showDonePageIfNoGatesLeft = false, allowCloseSeparateWindow = false } = {}) {
  try {
    const tab = await chrome.tabs.get(tabId);
    if (!tab) return false;
    const winTabs = await chrome.tabs.query({ windowId: tab.windowId });
    const otherTabs = winTabs.filter((t) => t.id !== tabId);

    if (otherTabs.length === 0) {
      const allWindows = await chrome.windows.getAll({});
      if (allowCloseSeparateWindow && allWindows.length > 1) {
        await chrome.tabs.remove(tabId);
        return true;
      }

      const stillRunning = await chrome.downloads.search({ state: "in_progress" });
      if (stillRunning.length > 0) return false;
    }

    const otherActiveGateTabs = otherTabs.filter((t) => {
      const u = t.url || t.pendingUrl || "";
      return isClosableDownloadSourceTab(u) && !isSocialPopupUrl(u);
    });

    const mustKeepWindow = otherTabs.length === 0;
    const shouldShowDone =
      (showDonePageIfNoGatesLeft && otherActiveGateTabs.length === 0) || mustKeepWindow;

    let doneTabIdToAutoClose = null;
    if (shouldShowDone) {
      const existingDone = otherTabs.find((t) => isDonePageUrl(t.url || t.pendingUrl || ""));
      if (existingDone && existingDone.id) {
        await chrome.tabs.update(existingDone.id, { active: true });
        doneTabIdToAutoClose = existingDone.id;
      } else {
        const created = await chrome.tabs.create({ windowId: tab.windowId, url: DONE_PAGE_URL, active: true });
        doneTabIdToAutoClose = created && created.id ? created.id : null;
        for (const bt of otherTabs) {
          if (bt.id && isBlankOrNewTabUrl(bt.url || bt.pendingUrl || "")) {
            chrome.tabs.remove(bt.id).catch(() => {});
          }
        }
      }
    }

    await chrome.tabs.remove(tabId);
    if (doneTabIdToAutoClose) {
      scheduleCloseDoneTab(doneTabIdToAutoClose);
    }
    return true;
  } catch (_err) {
    return false;
  }
}

async function closeSocialTabIfStillSocial(tabId) {
  popupCloseTimers.delete(tabId);
  popupOpenerMap.delete(tabId);
  chrome.storage.session.remove(`popupDue_${tabId}`).catch(() => {});
  await loadPauseState();
  if (isPaused("pauseAutoCloseTabs")) return;
  try {
    const currentTab = await chrome.tabs.get(tabId);
    const currentUrl = currentTab.url || currentTab.pendingUrl || "";
    if (!isSocialPopupUrl(currentUrl)) return;
    await safeCloseTab(tabId, { showDonePageIfNoGatesLeft: false, allowCloseSeparateWindow: true });
  } catch (_err) {
    // Tab already closed by user
  }
}

async function maybeSchedulePopupClose(tabId, url) {
  if (!url || url === "about:blank") return;
  await loadPauseState();
  if (isPaused("pauseAutoCloseTabs")) {
    cancelPopupTimer(tabId);
    return;
  }

  if (!isSocialPopupUrl(url)) {
    cancelPopupTimer(tabId);
    return;
  }

  if (popupCloseTimers.has(tabId)) return;

  const cfg = await fetchConfig();
  if (!cfg.auto_close_popup_tabs) return;
  if (popupCloseTimers.has(tabId)) return;

  if (!popupOpenerMap.has(tabId)) {
    popupOpenerMap.set(tabId, -1);
  }

  const dueKey = `popupDue_${tabId}`;
  const delayMs = Math.max(2, cfg.auto_close_popup_seconds) * 1000;
  let remainingMs = delayMs;
  try {
    const existing = await chrome.storage.session.get(dueKey);
    const saved = existing && existing[dueKey];
    if (saved && typeof saved.dueAt === "number") {
      remainingMs = Math.max(0, saved.dueAt - Date.now());
    } else {
      await chrome.storage.session.set({
        [dueKey]: { dueAt: Date.now() + delayMs },
      });
    }
  } catch (_err) {}

  if (remainingMs <= 0) {
    await closeSocialTabIfStillSocial(tabId);
    return;
  }

  const timerId = setTimeout(() => {
    closeSocialTabIfStillSocial(tabId);
  }, remainingMs);

  popupCloseTimers.set(tabId, timerId);
}

async function sweepSocialPopupTabs() {
  try {
    await loadPauseState();
    if (isPaused("pauseAutoCloseTabs")) return;
    const cfg = await fetchConfig();
    if (!cfg.auto_close_popup_tabs) return;
    const allTabs = await chrome.tabs.query({});
    const now = Date.now();
    for (const tab of allTabs) {
      if (!tab || !tab.id) continue;
      const u = tab.url || tab.pendingUrl || "";
      const dueKey = `popupDue_${tab.id}`;
      const stored = await chrome.storage.session.get(dueKey);
      const saved = stored && stored[dueKey];
      if (saved && typeof saved.dueAt === "number") {
        if (now >= saved.dueAt) {
          await closeSocialTabIfStillSocial(tab.id);
        } else if (!popupCloseTimers.has(tab.id)) {
          await maybeSchedulePopupClose(tab.id, u);
        }
      } else if (isSocialPopupUrl(u)) {
        await maybeSchedulePopupClose(tab.id, u);
      }
    }
  } catch (_err) {}
}

sweepSocialPopupTabs();
setInterval(sweepSocialPopupTabs, 2500);

async function focusAuthTab(tabId, windowId) {
  if (!tabId) return;
  await loadPauseState();
  if (pauseState.pausedAll) return;
  const cfg = await fetchConfig();
  if (!cfg.focus_auth_tab) return;
  try {
    await chrome.tabs.update(tabId, { active: true });
    if (windowId) {
      await chrome.windows.update(windowId, { focused: true });
    }
  } catch (_err) {}
}

chrome.tabs.onCreated.addListener((tab) => {
  if (!tab || !tab.id) return;
  muteTabIfEnabled(tab.id);
  const initialUrl = tab.pendingUrl || tab.url || "";
  if (initialUrl) {
    recordOpenedUrl(initialUrl, tab.id);
    if (isSoundCloudAuthorizeUrl(initialUrl)) {
      focusAuthTab(tab.id, tab.windowId);
    }
    if (isClosableDownloadSourceTab(initialUrl)) {
      chrome.storage.session
        .set({ [`tabInit_${tab.id}`]: initialUrl, [`tabCur_${tab.id}`]: initialUrl })
        .catch(() => {});
    }
    maybeSchedulePopupClose(tab.id, initialUrl);
  }
  if (tab.openerTabId) {
    popupOpenerMap.set(tab.id, tab.openerTabId);
  }
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (changeInfo.audible === true || (tab && tab.audible && !(tab.mutedInfo && tab.mutedInfo.muted))) {
    muteTabIfEnabled(tabId);
  }
  if (changeInfo.url) {
    recordOpenedUrl(changeInfo.url, tabId);
    if (isSoundCloudAuthorizeUrl(changeInfo.url)) {
      focusAuthTab(tabId, tab && tab.windowId);
    }
  }
  const candUrl = changeInfo.url || (tab && (tab.url || tab.pendingUrl)) || "";
  if (candUrl && isClosableDownloadSourceTab(candUrl)) {
    const initKey = `tabInit_${tabId}`;
    const curKey = `tabCur_${tabId}`;
    chrome.storage.session
      .get(initKey)
      .then((d) => {
        const updates = { [curKey]: candUrl };
        if (!d[initKey]) updates[initKey] = candUrl;
        chrome.storage.session.set(updates).catch(() => {});
      })
      .catch(() => {});
  }
  if (tab && tab.active && (changeInfo.url || changeInfo.status === "complete")) {
    rememberGateTab(tab);
  }
  if (candUrl) {
    if (popupOpenerMap.has(tabId) || isSocialPopupUrl(candUrl)) {
      maybeSchedulePopupClose(tabId, candUrl);
    }
  }
});

chrome.tabs.onRemoved.addListener(async (tabId) => {
  cancelPopupTimer(tabId);
  popupOpenerMap.delete(tabId);

  const initKey = `tabInit_${tabId}`;
  const curKey = `tabCur_${tabId}`;
  try {
    const data = await chrome.storage.session.get([initKey, curKey]);
    await chrome.storage.session.remove([initKey, curKey]);
    const initUrl = data[initKey] || null;
    const curUrl = data[curKey] || null;
    if (!initUrl && !curUrl) return;

    const stillRunning = await chrome.downloads.search({ state: "in_progress" });
    if (stillRunning.length > 0) {
      const dlKeys = stillRunning.map((d) => `dl_${d.id}`);
      const mapped = await chrome.storage.session.get(dlKeys);
      if (Object.values(mapped).some((m) => m && m.tabId === tabId)) {
        return;
      }
    }

    fetch("http://127.0.0.1:8000/api/watcher/tab-closed", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tab_url: curUrl, initial_url: initUrl }),
    }).catch(() => {});
  } catch (_err) {}
});

// ---------- Auto-Close Download Tab When Download Completes ----------

function isClosableDownloadSourceTab(rawUrl) {
  if (!rawUrl) return false;
  if (isProtectedTabUrl(rawUrl)) return false;
  const u = safeParseUrl(rawUrl);
  if (!u) return false;
  const host = u.hostname.toLowerCase();
  if (host === "soundcloud.com" || host === "www.soundcloud.com") return false;
  return true;
}

async function rememberGateTab(tab) {
  if (!tab || !tab.id) return;
  const url = tab.url || tab.pendingUrl || "";
  if (!isClosableDownloadSourceTab(url)) return;
  try {
    await chrome.storage.session.set({
      lastGateTab: { tabId: tab.id, url, ts: Date.now() },
    });
  } catch (_err) {}
}

chrome.tabs.onActivated.addListener(async ({ tabId }) => {
  try {
    const tab = await chrome.tabs.get(tabId);
    await rememberGateTab(tab);
  } catch (_err) {}
});

const pendingDownloadSaves = new Map();
const recentCompletedDownloads = new Map(); // signature -> timestamp
const activeDownloadSignatures = new Map(); // downloadId -> { urls: string[], baseName: string }
const DUPLICATE_DOWNLOAD_WINDOW_MS = 30 * 1000;

function normalizeDownloadBaseName(rawName) {
  if (!rawName) return "";
  const base = String(rawName).replace(/^.*[\\/]/, "").trim();
  if (!base) return "";
  const dotIdx = base.lastIndexOf(".");
  if (dotIdx <= 0) return base.replace(/\s*\(\d+\)\s*$/, "").trim().toLowerCase();
  const stem = base.slice(0, dotIdx).replace(/\s*\(\d+\)\s*$/, "").trim().toLowerCase();
  const ext = base.slice(dotIdx).toLowerCase();
  return `${stem}${ext}`;
}

function normalizeDownloadUrlKey(rawUrl) {
  if (!rawUrl) return "";
  try {
    const u = new URL(rawUrl);
    return `${u.origin}${u.pathname}`.toLowerCase();
  } catch (_err) {
    return String(rawUrl).split("?")[0].trim().toLowerCase();
  }
}

function pruneRecentCompletedDownloads() {
  const now = Date.now();
  for (const [k, ts] of recentCompletedDownloads.entries()) {
    if (now - ts > DUPLICATE_DOWNLOAD_WINDOW_MS) {
      recentCompletedDownloads.delete(k);
    }
  }
}

function rememberCompletedDownload(dlItem) {
  if (!dlItem) return;
  pruneRecentCompletedDownloads();
  const now = Date.now();
  const baseName = normalizeDownloadBaseName(dlItem.filename || "");
  if (baseName) recentCompletedDownloads.set(`name:${baseName}`, now);
  for (const raw of [dlItem.finalUrl, dlItem.url]) {
    const uk = normalizeDownloadUrlKey(raw);
    if (uk) recentCompletedDownloads.set(`url:${uk}`, now);
  }
}

async function isDuplicateDownload(item) {
  if (!item || typeof item.id !== "number") return false;
  const cfg = await fetchConfig();
  if (!cfg.block_duplicate_downloads) return false;
  pruneRecentCompletedDownloads();
  const urlKeys = [item.finalUrl, item.url].map(normalizeDownloadUrlKey).filter(Boolean);
  const baseName = normalizeDownloadBaseName(item.filename || "");

  // 1. Check against downloads completed within the last 30 seconds
  if (baseName && recentCompletedDownloads.has(`name:${baseName}`)) return true;
  if (urlKeys.some((uk) => recentCompletedDownloads.has(`url:${uk}`))) return true;

  // 2. Check against currently in-progress downloads
  try {
    const running = await chrome.downloads.search({ state: "in_progress" });
    for (const other of running) {
      if (!other || other.id === item.id) continue;
      const otherUrls = [other.finalUrl, other.url].map(normalizeDownloadUrlKey).filter(Boolean);
      const otherName = normalizeDownloadBaseName(other.filename || "");
      if (baseName && otherName && baseName === otherName) return true;
      if (urlKeys.length > 0 && urlKeys.some((uk) => otherUrls.includes(uk))) return true;
    }
  } catch (_err) {}

  return false;
}

async function cancelDuplicateDownload(downloadId) {
  activeDownloadSignatures.delete(downloadId);
  try {
    await chrome.downloads.cancel(downloadId);
  } catch (_err) {}
  try {
    await chrome.downloads.erase({ id: downloadId });
  } catch (_err) {}
}

async function saveDownloadTabMapping(downloadId, info) {
  try {
    await chrome.storage.session.set({ [`dl_${downloadId}`]: info });
  } catch (_err) {}
}

async function popDownloadTabMapping(downloadId) {
  const pending = pendingDownloadSaves.get(downloadId);
  if (pending) {
    try {
      await pending;
    } catch (_err) {}
  }
  const key = `dl_${downloadId}`;
  try {
    const data = await chrome.storage.session.get(key);
    await chrome.storage.session.remove(key);
    return data[key] || null;
  } catch (_err) {
    return null;
  }
}

async function resolveDownloadSourceTab(referrer) {
  const allTabs = await chrome.tabs.query({});

  if (referrer) {
    const exact = allTabs.find(
      (t) => isClosableDownloadSourceTab(t.url || "") && t.url === referrer
    );
    if (exact) return exact;
  }

  if (referrer) {
    const refUrl = safeParseUrl(referrer);
    if (refUrl) {
      const sameHostTabs = allTabs.filter((t) => {
        const tUrl = t.url || "";
        if (!isClosableDownloadSourceTab(tUrl)) return false;
        const parsed = safeParseUrl(tUrl);
        return parsed && parsed.hostname === refUrl.hostname;
      });
      if (sameHostTabs.length === 1) {
        return sameHostTabs[0];
      }
      if (sameHostTabs.length > 1) {
        const activeSameHost = sameHostTabs.find((t) => t.active);
        if (activeSameHost) return activeSameHost;
        try {
          const stored = await chrome.storage.session.get("lastGateTab");
          const last = stored && stored.lastGateTab;
          if (last && last.tabId) {
            const lastSameHost = sameHostTabs.find((t) => t.id === last.tabId);
            if (lastSameHost) return lastSameHost;
          }
        } catch (_err) {}
      }
    }
  }

  const focusedActive = await chrome.tabs.query({
    active: true,
    lastFocusedWindow: true,
  });
  if (focusedActive.length > 0 && isClosableDownloadSourceTab(focusedActive[0].url || "")) {
    return focusedActive[0];
  }

  const anyActive = allTabs.find(
    (t) => t.active && isClosableDownloadSourceTab(t.url || "")
  );
  if (anyActive) return anyActive;

  try {
    const stored = await chrome.storage.session.get("lastGateTab");
    const last = stored && stored.lastGateTab;
    if (last && last.tabId && Date.now() - last.ts < 15 * 60 * 1000) {
      const found = allTabs.find(
        (t) => t.id === last.tabId && isClosableDownloadSourceTab(t.url || "")
      );
      if (found) return found;
    }
  } catch (_err) {}

  const closable = allTabs.filter((t) => isClosableDownloadSourceTab(t.url || ""));
  if (closable.length === 1) return closable[0];

  return null;
}

let activeDownloadsTimer = null;

async function reportActiveDownloads() {
  try {
    const running = await chrome.downloads.search({ state: "in_progress" });
    const payload = running.map((d) => {
      const rec = Number(d.bytesReceived) || 0;
      const tot = Number(d.totalBytes) || 0;
      return {
        id: d.id,
        filename: d.filename || d.finalUrl || d.url || "Download",
        bytes_received: rec,
        total_bytes: tot,
        percent: tot > 0 ? Math.min(100, Math.round((rec / tot) * 100)) : null,
        paused: Boolean(d.paused),
      };
    });
    fetch("http://127.0.0.1:8000/api/watcher/active-downloads", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ downloads: payload }),
    }).catch(() => {});

    if (running.length === 0 && activeDownloadsTimer) {
      clearInterval(activeDownloadsTimer);
      activeDownloadsTimer = null;
    }
  } catch (_err) {}
}

function startActiveDownloadsReporter() {
  reportActiveDownloads();
  if (!activeDownloadsTimer) {
    activeDownloadsTimer = setInterval(reportActiveDownloads, 1000);
  }
}

reportActiveDownloads();

async function maybeMinimizeBrowserOnActiveDownload(windowId) {
  if (!windowId) return;
  await loadPauseState();
  if (isPaused("pauseAutoMinimize")) return;
  try {
    const cfg = await fetchConfig();
    if (!cfg.minimize_browser_on_download) return;

    const running = await chrome.downloads.search({ state: "in_progress" });
    if (running.length === 0) return;

    const dlKeys = running.map((d) => `dl_${d.id}`);
    const mapped = await chrome.storage.session.get(dlKeys);
    const downloadingTabIds = new Set(
      Object.values(mapped)
        .filter((m) => m && m.tabId)
        .map((m) => m.tabId)
    );

    const winTabs = await chrome.tabs.query({ windowId });
    const hasIdleGateTab = winTabs.some((t) => {
      if (!t || !t.id || downloadingTabIds.has(t.id)) return false;
      const u = t.url || t.pendingUrl || "";
      return isClosableDownloadSourceTab(u) && !isSocialPopupUrl(u);
    });
    if (hasIdleGateTab) return;

    await chrome.windows.update(windowId, { state: "minimized" });
  } catch (_err) {}
}

chrome.downloads.onCreated.addListener((item) => {
  if (!item || typeof item.id !== "number") return;

  const saveTask = (async () => {
    try {
      if (await isDuplicateDownload(item)) {
        await cancelDuplicateDownload(item.id);
        return;
      }

      activeDownloadSignatures.set(item.id, {
        urls: [item.finalUrl, item.url].map(normalizeDownloadUrlKey).filter(Boolean),
        baseName: normalizeDownloadBaseName(item.filename || ""),
      });
      startActiveDownloadsReporter();

      const targetTab = await resolveDownloadSourceTab(item.referrer || "");
      if (targetTab && targetTab.id) {
        cancelPopupTimer(targetTab.id);
        popupOpenerMap.delete(targetTab.id);

        let initialUrl = targetTab.url || "";
        try {
          const initKey = `tabInit_${targetTab.id}`;
          const d = await chrome.storage.session.get(initKey);
          if (d && d[initKey]) initialUrl = d[initKey];
        } catch (_err) {}

        await saveDownloadTabMapping(item.id, {
          tabId: targetTab.id,
          url: targetTab.url || "",
          initialUrl,
          downloadUrl: item.finalUrl || item.url || "",
          confirmedAtStart: true,
        });

        if (targetTab.windowId) {
          setTimeout(() => maybeMinimizeBrowserOnActiveDownload(targetTab.windowId), 450);
        }
      }
    } catch (_err) {
      // Ignore tab lookup issues
    } finally {
      pendingDownloadSaves.delete(item.id);
    }
  })();

  pendingDownloadSaves.set(item.id, saveTask);
});

chrome.downloads.onChanged.addListener(async (delta) => {
  if (!delta || typeof delta.id !== "number") return;

  // Also catch duplicates once Chrome resolves the final filename
  if (delta.filename && delta.filename.current) {
    try {
      const items = await chrome.downloads.search({ id: delta.id });
      const dl = items && items[0];
      if (dl && dl.state === "in_progress" && (await isDuplicateDownload(dl))) {
        await cancelDuplicateDownload(delta.id);
        await popDownloadTabMapping(delta.id);
        reportActiveDownloads();
        return;
      }
    } catch (_err) {}
  }

  if (!delta.state) return;

  if (delta.state.current === "interrupted") {
    activeDownloadSignatures.delete(delta.id);
    await popDownloadTabMapping(delta.id);
    reportActiveDownloads();
    return;
  }

  if (delta.state.current === "complete") {
    activeDownloadSignatures.delete(delta.id);
    reportActiveDownloads();
    let info = await popDownloadTabMapping(delta.id);
    let dlItem = null;

    try {
      const items = await chrome.downloads.search({ id: delta.id });
      dlItem = items && items[0];
    } catch (_err) {}

    if (dlItem) {
      rememberCompletedDownload(dlItem);
    }

    if (!info || !info.tabId) {
      try {
        const ref = (dlItem && dlItem.referrer) || "";
        const fallbackTab = await resolveDownloadSourceTab(ref);
        if (fallbackTab && fallbackTab.id) {
          const refHost = (safeParseUrl(ref) && safeParseUrl(ref).hostname) || "";
          const tabHost =
            (safeParseUrl(fallbackTab.url || "") && safeParseUrl(fallbackTab.url || "").hostname) ||
            "";
          info = {
            tabId: fallbackTab.id,
            url: fallbackTab.url || "",
            initialUrl: fallbackTab.url || "",
            downloadUrl: (dlItem && (dlItem.finalUrl || dlItem.url)) || "",
            confirmedAtStart: Boolean(refHost && tabHost && refHost === tabHost),
          };
        }
      } catch (_err) {}
    }

    if (dlItem && dlItem.filename) {
      fetch("http://127.0.0.1:8000/api/watcher/download-completed", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          filename: dlItem.filename,
          tab_url: (info && info.url) || dlItem.referrer || null,
          initial_url: (info && info.initialUrl) || null,
          download_url: dlItem.finalUrl || dlItem.url || (info && info.downloadUrl) || null,
        }),
      }).catch(() => {});
    }

    if (!info || !info.tabId || !info.confirmedAtStart) return;

    await loadPauseState();
    if (isPaused("pauseAutoCloseTabs")) return;

    const cfg = await fetchConfig();
    if (!cfg.auto_close_download_tab) return;

    const tabIdToClose = info.tabId;
    const expectedHost =
      (safeParseUrl(info.url || "") && safeParseUrl(info.url || "").hostname) || "";

    setTimeout(async () => {
      try {
        const stillRunning = await chrome.downloads.search({ state: "in_progress" });
        if (stillRunning.length > 0) {
          const keys = stillRunning.map((d) => `dl_${d.id}`);
          const mapped = await chrome.storage.session.get(keys);
          const sameTabStillRunning = Object.values(mapped).some(
            (m) => m && m.tabId === tabIdToClose
          );
          if (sameTabStillRunning) return;
        }

        const tab = await chrome.tabs.get(tabIdToClose);
        if (!tab || !isClosableDownloadSourceTab(tab.url || "")) return;

        const currentHost =
          (safeParseUrl(tab.url || "") && safeParseUrl(tab.url || "").hostname) || "";
        if (expectedHost && currentHost && expectedHost !== currentHost) return;

        await safeCloseTab(tabIdToClose, { showDonePageIfNoGatesLeft: true, allowCloseSeparateWindow: false });
      } catch (_err) {
        // Tab was already closed
      }
    }, 1200);
  }
});

// ---------- MAIN World React-Safe Autofill (Name, Email & Comment) ----------

function mainWorldFillFields(name, email, comment, force) {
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
  if (!force && SKIP_HOST_SUFFIXES.some((s) => host === s || host.endsWith("." + s))) {
    return 0;
  }

  const NAME_SELECTOR = [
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

  const EMAIL_SELECTOR = [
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

  const COMMENT_SELECTOR = [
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

  const CONSENT_CHECKBOX_SELECTOR = [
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

  function isUsable(el) {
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

  function fillElement(el, value) {
    if (!value) return false;
    if (!isUsable(el)) return false;
    if (!force && el.dataset.scUserEdited === "1") return false;
    if (!force && el.value && el.value.trim() !== "") return false;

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

    const previousValue = el.value;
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

    if (el._valueTracker && typeof el._valueTracker.setValue === "function") {
      el._valueTracker.setValue(previousValue);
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
    return true;
  }

  function isConsentCheckboxUsable(el) {
    if (!el || el.tagName !== "INPUT" || (el.type || "").toLowerCase() !== "checkbox") return false;
    if (el.disabled || el.readOnly) return false;
    if (["recaptcha", "hcaptcha", "turnstile", "cloudflare"].some((k) => host.includes(k))) {
      return false;
    }
    const target = el.closest("label") || el;
    const style = window.getComputedStyle(target);
    if (style.display === "none" || style.visibility === "hidden") return false;
    const rect = target.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  }

  function checkConsentElement(el) {
    if (!isConsentCheckboxUsable(el)) return false;
    if (!el.dataset.scConsentTracked) {
      el.dataset.scConsentTracked = "1";
      const markToggled = (ev) => {
        if (ev.isTrusted) el.dataset.scUserToggled = "1";
      };
      el.addEventListener("click", markToggled, { passive: true });
      const lbl = el.closest("label");
      if (lbl) lbl.addEventListener("click", markToggled, { passive: true });
    }
    if (!force && el.dataset.scUserToggled === "1") return false;
    if (el.checked) return false;

    el.click();
    if (!el.checked) {
      const desc = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "checked");
      if (desc && typeof desc.set === "function") {
        desc.set.call(el, true);
      } else {
        el.checked = true;
      }
      if (el._valueTracker && typeof el._valueTracker.setValue === "function") {
        el._valueTracker.setValue("false");
      }
      el.dispatchEvent(new Event("input", { bubbles: true, composed: true }));
      el.dispatchEvent(new Event("change", { bubbles: true, composed: true }));
    }
    return Boolean(el.checked);
  }

  let filledCount = 0;

  if (name) {
    const nameInputs = new Set();
    collectMatching(document, NAME_SELECTOR, nameInputs);
    for (const el of nameInputs) {
      if (el.tagName === "INPUT" && fillElement(el, name)) {
        filledCount += 1;
      }
    }
  }

  if (email) {
    const emailInputs = new Set();
    collectMatching(document, EMAIL_SELECTOR, emailInputs);
    for (const el of emailInputs) {
      if (el.tagName === "INPUT" && fillElement(el, email)) {
        filledCount += 1;
      }
    }
  }

  if (comment) {
    const commentInputs = new Set();
    collectMatching(document, COMMENT_SELECTOR, commentInputs);
    for (const el of commentInputs) {
      if (fillElement(el, comment)) {
        filledCount += 1;
      }
    }
  }

  const consentBoxes = new Set();
  collectMatching(document, CONSENT_CHECKBOX_SELECTOR, consentBoxes);
  for (const el of consentBoxes) {
    if (checkConsentElement(el)) {
      filledCount += 1;
    }
  }

  return filledCount;
}

async function runMainWorldFill(tabId, force = false) {
  if (!force) {
    await loadPauseState();
    if (isPaused("pauseAutofill")) return 0;
  }
  const cfg = await fetchConfig();
  if (!cfg.enabled || (!cfg.name && !cfg.email && !cfg.comment)) return 0;
  try {
    const results = await chrome.scripting.executeScript({
      target: { tabId, allFrames: true },
      world: "MAIN",
      func: mainWorldFillFields,
      args: [cfg.name, cfg.email, cfg.comment, force],
    });
    return results.reduce((sum, r) => sum + (Number(r.result) || 0), 0);
  } catch (_err) {
    return 0;
  }
}

chrome.action.onClicked.addListener((tab) => {
  if (tab && tab.id) {
    runMainWorldFill(tab.id, true);
  }
});

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg) return false;

  if (msg.type === "GET_AUTOFILL_CONFIG") {
    fetchConfig().then((cfg) => sendResponse(cfg));
    return true;
  }

  if (msg.type === "FILL_IN_MAIN_WORLD" && sender.tab && sender.tab.id) {
    runMainWorldFill(sender.tab.id, false).then((count) =>
      sendResponse({ count })
    );
    return true;
  }

  if (msg.type === "TRIGGER_MANUAL_AUTOFILL" && msg.tabId) {
    runMainWorldFill(msg.tabId, true).then((count) =>
      sendResponse({ count })
    );
    return true;
  }

  return false;
});
