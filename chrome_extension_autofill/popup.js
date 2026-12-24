(() => {
  const PAUSE_KEY = "sc_ext_pause_state";
  const DEFAULT_PAUSE = {
    pausedAll: false,
    pauseAutofill: false,
    pauseHighlighter: false,
    pauseAutoCloseTabs: false,
    pauseAutoMinimize: false,
    pauseAutoMute: false,
  };

  let state = { ...DEFAULT_PAUSE };
  let activeTabId = null;

  const $ = (id) => document.getElementById(id);

  function render() {
    const anyPaused =
      state.pausedAll ||
      state.pauseAutofill ||
      state.pauseHighlighter ||
      state.pauseAutoCloseTabs ||
      state.pauseAutoMinimize ||
      state.pauseAutoMute;

    const pill = $("statusPill");
    if (state.pausedAll) {
      pill.textContent = "Gepauzeerd";
      pill.className = "status-pill paused";
    } else if (anyPaused) {
      pill.textContent = "Deels gepauzeerd";
      pill.className = "status-pill paused";
    } else {
      pill.textContent = "Actief";
      pill.className = "status-pill active";
    }

    const masterBtn = $("btnToggleMaster");
    masterBtn.classList.toggle("is-paused", state.pausedAll);
    $("masterIcon").innerHTML = state.pausedAll ? "&#9654;" : "&#10074;&#10074;";
    $("masterLabel").textContent = state.pausedAll
      ? "Alle JS-stappen hervatten"
      : "Alle JS-stappen pauzeren";

    $("chkAutofill").checked = !state.pauseAutofill;
    $("chkHighlighter").checked = !state.pauseHighlighter;
    $("chkAutoClose").checked = !state.pauseAutoCloseTabs;
    $("chkMinimize").checked = !state.pauseAutoMinimize;
    $("chkMute").checked = !state.pauseAutoMute;

    document.querySelectorAll("#togglesCard .toggle-row").forEach((row) => {
      row.classList.toggle("is-dimmed", state.pausedAll);
    });
    document.querySelectorAll("#togglesCard input[type='checkbox']").forEach((chk) => {
      chk.disabled = state.pausedAll;
    });
  }

  async function saveState() {
    await chrome.storage.local.set({ [PAUSE_KEY]: state });
    render();
  }

  async function init() {
    const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
    if (tabs && tabs[0] && tabs[0].id) {
      activeTabId = tabs[0].id;
    }

    const raw = await chrome.storage.local.get(PAUSE_KEY);
    if (raw && raw[PAUSE_KEY] && typeof raw[PAUSE_KEY] === "object") {
      state = { ...DEFAULT_PAUSE, ...raw[PAUSE_KEY] };
    }
    render();

    $("btnToggleMaster").addEventListener("click", async () => {
      state.pausedAll = !state.pausedAll;
      await saveState();
      $("popupMsg").textContent = state.pausedAll
        ? "Alle JS-stappen gepauzeerd — je kunt vrij bladeren."
        : "Alle JS-stappen weer actief.";
    });

    const bindToggle = (id, key) => {
      $(id).addEventListener("change", async (ev) => {
        state[key] = !ev.target.checked;
        await saveState();
      });
    };
    bindToggle("chkAutofill", "pauseAutofill");
    bindToggle("chkHighlighter", "pauseHighlighter");
    bindToggle("chkAutoClose", "pauseAutoCloseTabs");
    bindToggle("chkMinimize", "pauseAutoMinimize");
    bindToggle("chkMute", "pauseAutoMute");

    $("btnFillNow").addEventListener("click", () => {
      if (!activeTabId) return;
      chrome.runtime.sendMessage({ type: "TRIGGER_MANUAL_AUTOFILL", tabId: activeTabId }, (res) => {
        if (chrome.runtime.lastError) {
          $("popupMsg").textContent = "Niet beschikbaar op deze pagina.";
          return;
        }
        const count = res && typeof res.count === "number" ? res.count : 0;
        $("popupMsg").textContent =
          count > 0 ? `${count} veld(en) ingevuld.` : "Geen lege velden gevonden.";
      });
    });
  }

  init();
})();
