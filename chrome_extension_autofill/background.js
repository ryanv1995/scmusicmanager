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
        };
      }
    }
  } catch (_err) {
    // Local app might not be running; fall back to defaults
  }
  return { ...DEFAULT_CONFIG };
}

// ---------- Auto-Mute All Tabs in Business Browser ----------

async function muteTabIfEnabled(tabId) {
  if (!tabId) return;
  const cfg = await fetchConfig();
  if (!cfg.mute_business_browser) return;
  try {
    await chrome.tabs.update(tabId, { muted: true });
  } catch (_err) {
    // Ignore if tab closed
  }
}

async function muteAllTabsIfEnabled() {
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

function isNonGateOpener(rawUrl) {
  if (!rawUrl) return true;
  const u = safeParseUrl(rawUrl);
  if (!u || !["http:", "https:"].includes(u.protocol)) return true;
  const host = u.hostname.toLowerCase();
  return (
    host === "127.0.0.1" ||
    host === "localhost" ||
    host === "soundcloud.com" ||
    host === "www.soundcloud.com"
  );
}

// Only auto-close known social/promo popup domains opened from a gate tab.
// NEVER auto-close file hosts (MEGA, Google Drive, Dropbox, WeTransfer, MediaFire, etc.)
// or download pages after 10s!
// Dedicated social/promo hosts that should auto-close after N seconds in the Download-browser
// (even when opened with rel="noopener" where Chrome omits openerTabId).
// SoundCloud is intentionally EXCLUDED so clicking "Open track on SoundCloud" stays open
// while the user manually reposts/likes the track.
const ALWAYS_SOCIAL_POPUP_HOSTS = [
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

const SOCIAL_POPUP_HOSTS = [...ALWAYS_SOCIAL_POPUP_HOSTS];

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
      // Never close if a download is still running in Chrome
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

    // If this is a separate popup window (e.g. Instagram popup) while another browser window exists, close it cleanly
    if (otherTabs.length === 0) {
      const allWindows = await chrome.windows.getAll({});
      if (allowCloseSeparateWindow && allWindows.length > 1) {
        await chrome.tabs.remove(tabId);
        return true;
      }

      // Never kill the last Chrome Download-browser window while a download is still running
      const stillRunning = await chrome.downloads.search({ state: "in_progress" });
      if (stillRunning.length > 0) return false;
    }

    // Determine whether we should show the "Download klaar" page:
    // - Always when showDonePageIfNoGatesLeft is true and no other active download/gate tabs remain
    // - Also whenever removing tabId would otherwise close the last remaining window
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
        // Always create a clean done.html tab (and remove any leftover blank/newtab tabs)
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

  if (!isSocialPopupUrl(url)) {
    cancelPopupTimer(tabId);
    return;
  }

  // Already scheduled in memory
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

// Sweep all open tabs so social popups (Instagram, TikTok, etc.) ALWAYS get scheduled
// and closed even if the MV3 service worker went to sleep or missed onCreated.
async function sweepSocialPopupTabs() {
  try {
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

chrome.tabs.onCreated.addListener((tab) => {
  if (!tab || !tab.id) return;
  muteTabIfEnabled(tab.id);
  const initialUrl = tab.pendingUrl || tab.url || "";
  if (initialUrl && isClosableDownloadSourceTab(initialUrl)) {
    chrome.storage.session
      .set({ [`tabInit_${tab.id}`]: initialUrl, [`tabCur_${tab.id}`]: initialUrl })
      .catch(() => {});
  }
  if (tab.openerTabId) {
    popupOpenerMap.set(tab.id, tab.openerTabId);
  }
  if (initialUrl) {
    maybeSchedulePopupClose(tab.id, initialUrl);
  }
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (changeInfo.audible === true || (tab && tab.audible && !(tab.mutedInfo && tab.mutedInfo.muted))) {
    muteTabIfEnabled(tabId);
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
    // Check both opener-tracked tabs and rel="noopener" social tabs (Instagram, TikTok, etc.)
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

    // If a download from this exact tab is still running in the background, keep the track active!
    const stillRunning = await chrome.downloads.search({ state: "in_progress" });
    if (stillRunning.length > 0) {
      const dlKeys = stillRunning.map((d) => `dl_${d.id}`);
      const mapped = await chrome.storage.session.get(dlKeys);
      if (Object.values(mapped).some((m) => m && m.tabId === tabId)) {
        return;
      }
    }

    // Notify local SC Music Manager to remove the active open-download chip for this closed tab
    fetch("http://127.0.0.1:8000/api/watcher/tab-closed", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tab_url: curUrl, initial_url: initUrl }),
    }).catch(() => {});
  } catch (_err) {}
});

// ---------- Auto-Close Download Tab When Download Completes ----------
// Uses chrome.storage.session so tracking survives MV3 service-worker sleep
// during larger downloads (such as .zip packs taking >30 seconds).

function isClosableDownloadSourceTab(rawUrl) {
  if (!rawUrl) return false;
  if (isProtectedTabUrl(rawUrl)) return false;
  const u = safeParseUrl(rawUrl);
  if (!u) return false;
  const host = u.hostname.toLowerCase();
  // Keep main SoundCloud home/profile tabs open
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
  } catch (_err) {
    // Ignore storage issues
  }
}

chrome.tabs.onActivated.addListener(async ({ tabId }) => {
  try {
    const tab = await chrome.tabs.get(tabId);
    await rememberGateTab(tab);
  } catch (_err) {}
});

const pendingDownloadSaves = new Map(); // downloadId -> Promise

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

  // 1. Exact full URL match with referrer (when site sends full path)
  if (referrer) {
    const exact = allTabs.find(
      (t) => isClosableDownloadSourceTab(t.url || "") && t.url === referrer
    );
    if (exact) return exact;
  }

  // 2. Hostname match with referrer BEFORE blindly grabbing the active tab!
  //    Fixes switching tabs (e.g. hypeddit.com -> gaterush.me) while a download starts:
  //    if referrer is https://hypeddit.com/, prefer the hypeddit tab over the newly active gaterush tab!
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
        // Among multiple tabs on the same host (e.g. parallel droploud.com tabs), pick the active one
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

  // 3. Currently active tab in the focused window (when referrer is empty or CDN/S3)
  const focusedActive = await chrome.tabs.query({
    active: true,
    lastFocusedWindow: true,
  });
  if (focusedActive.length > 0 && isClosableDownloadSourceTab(focusedActive[0].url || "")) {
    return focusedActive[0];
  }

  // 4. Any active closable gate tab across windows (e.g. when user clicked back to dashboard)
  const anyActive = allTabs.find(
    (t) => t.active && isClosableDownloadSourceTab(t.url || "")
  );
  if (anyActive) return anyActive;

  // 5. Last remembered gate tab (within 15 minutes)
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

  // 6. Final fallback: if only one closable download/gate tab is open, use it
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
  try {
    const cfg = await fetchConfig();
    if (!cfg.minimize_browser_on_download) return;

    const running = await chrome.downloads.search({ state: "in_progress" });
    if (running.length === 0) return;

    // Collect tabIds that already have an active download running
    const dlKeys = running.map((d) => `dl_${d.id}`);
    const mapped = await chrome.storage.session.get(dlKeys);
    const downloadingTabIds = new Set(
      Object.values(mapped)
        .filter((m) => m && m.tabId)
        .map((m) => m.tabId)
    );

    // Only minimize if there are no other idle gate tabs waiting for user interaction in this window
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
  startActiveDownloadsReporter();

  // Record mapping IMMEDIATELY without waiting on fetchConfig() so fast downloads never race!
  const saveTask = (async () => {
    try {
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
  if (!delta.state) return;

  if (delta.state.current === "interrupted") {
    await popDownloadTabMapping(delta.id);
    reportActiveDownloads();
    return;
  }

  if (delta.state.current === "complete") {
    reportActiveDownloads();
    let info = await popDownloadTabMapping(delta.id);
    let dlItem = null;

    try {
      const items = await chrome.downloads.search({ id: delta.id });
      dlItem = items && items[0];
    } catch (_err) {}

    // Fallback if onCreated had not mapped a tab yet (e.g. extension reloaded mid-download)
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

    // Report exact filename + source tab URL to local Python app for exact parallel matching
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

    // Only auto-close if we confidently mapped the exact source tab (never guess & close a different active tab!)
    if (!info || !info.tabId || !info.confirmedAtStart) return;

    const cfg = await fetchConfig();
    if (!cfg.auto_close_download_tab) return;

    const tabIdToClose = info.tabId;
    const expectedHost =
      (safeParseUrl(info.url || "") && safeParseUrl(info.url || "").hostname) || "";

    // Short delay so the page finishes any post-download callback cleanly;
    // only skip closing if another in_progress download belongs to THIS EXACT tabId.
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

        // If user navigated this tab to a different site since the download started, keep it open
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

// ---------- MAIN World React-Safe Autofill (Email & Comment) ----------

/**
 * Executed in the page's MAIN world so React 16-19 controlled inputs
 * (_valueTracker) properly register the filled values without wiping them.
 * Strictly only fills empty email and comment inputs; never clicks or submits forms.
 */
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

    // Reset React's internal _valueTracker so React triggers onChange cleanly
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

  return false;
});

// Allow clicking the extension icon to fill immediately on the current tab
chrome.action.onClicked.addListener(async (tab) => {
  if (tab && tab.id) {
    await runMainWorldFill(tab.id, true);
  }
});
