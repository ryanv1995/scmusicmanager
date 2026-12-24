const FILTER_STORAGE_KEY = "sc_manager_filters_v1";
const VOLUME_STORAGE_KEY = "sc_manager_volume_v1";
const COLUMN_LAYOUT_STORAGE_KEY = "sc_manager_col_layouts_v1";

const TABLE_COLUMNS = [
  { key: "select", label: "Selectie", defaultWidth: 30, minWidth: 26 },
  { key: "idx", label: "#", defaultWidth: 38, minWidth: 28 },
  { key: "play", label: "Afspelen", defaultWidth: 28, minWidth: 26 },
  { key: "art", label: "Artwork", defaultWidth: 34, minWidth: 30 },
  { key: "title", label: "Track Title", defaultWidth: 320, minWidth: 110, flex: true },
  { key: "artist", label: "Artist", defaultWidth: 180, minWidth: 65 },
  { key: "playlist", label: "Playlist", defaultWidth: 118, minWidth: 65 },
  { key: "import_date", label: "Import", defaultWidth: 86, minWidth: 60 },
  { key: "download_date", label: "Gedownload", defaultWidth: 86, minWidth: 60 },
  { key: "gate", label: "Gate", defaultWidth: 96, minWidth: 60 },
  { key: "status", label: "Status", defaultWidth: 118, minWidth: 70 },
  { key: "del", label: "Verwijderen", defaultWidth: 48, minWidth: 36 },
];

const state = {
  selectedPlaylistId: null, // null = Import (alle tracks), or playlist integer ID
  selectedDomains: [], // multi-select domains (empty = all)
  selectedStatuses: [], // multi-select statuses (empty = all)
  selectedLinkTypes: [], // multi-select link types (empty = all)
  selectedRowId: null,
  selectedTrackIds: new Set(),
  selectedFileIds: new Set(),
  lastSelectedTrackId: null,
  expandedTrackIds: new Set(),
  tracks: [],
  domains: [],
  playlists: [],
  activeTrackId: null,
  openTrackIds: [],
  openTracks: [],
  activeBrowserDownloads: [],
  settings: {},
  watcherInitialized: false,
  lastNoticeTs: 0,
  lastEventId: 0,
  scannerWasRunning: false,
  player: {
    key: null, // "track:<id>" or "file:<id>"
    url: null,
    title: "",
    artist: "",
    artwork: "",
    ext: "",
    isSeeking: false,
  },
  tagEditor: {
    targetType: null, // "track" or "file"
    targetId: null,
    trackId: null,
    hasFile: false,
    parsedArtist: "",
    parsedTitle: "",
  },
  recovery: {
    trackId: null,
    track: null,
    subfiles: [],
    candidates: [],
    filterMode: "open", // "open" | "linked" | "all"
    selectedPaths: new Set(),
  },
  columnLayouts: {}, // { "import": { hidden: [], widths: {} }, "pl_1": { hidden: [], widths: {} } }
};

const STATUS_OPTIONS = [
  { value: "nieuw", label: "Nieuw" },
  { value: "gedownload", label: "Gedownload" },
  { value: "betaald", label: "Betaald / Later" },
  { value: "overgeslagen", label: "Overgeslagen" },
  { value: "geen_link", label: "Geen link" },
  { value: "verwijderd", label: "Verwijderd / Archief" },
];

const LINK_TYPE_OPTIONS = [
  { value: "gate", label: "Download gate" },
  { value: "winkel", label: "Winkel" },
  { value: "filehost", label: "Filehost" },
  { value: "direct_audio", label: "Direct audio" },
  { value: "sc_direct", label: "SC direct" },
  { value: "overig", label: "Overig" },
];

const LINK_TYPE_LABELS = {
  gate: "Gate",
  winkel: "Winkel",
  filehost: "Filehost",
  direct_audio: "Direct",
  sc_direct: "SC Direct",
  overig: "Overig",
  geen_link: "-",
};

// ---------- Filter Persistence ----------

function saveFiltersToStorage() {
  try {
    const payload = {
      selectedPlaylistId: state.selectedPlaylistId,
      selectedDomains: state.selectedDomains,
      selectedStatuses: state.selectedStatuses,
      selectedLinkTypes: state.selectedLinkTypes,
      sortBy: document.getElementById("selectSort").value,
      search: document.getElementById("inputSearch").value,
      onlyWithLink: document.getElementById("chkOnlyWithLink").checked,
    };
    localStorage.setItem(FILTER_STORAGE_KEY, JSON.stringify(payload));
  } catch (_err) {}
}

function restoreFiltersFromStorage() {
  try {
    const raw = localStorage.getItem(FILTER_STORAGE_KEY);
    if (!raw) return;
    const saved = JSON.parse(raw);
    if (!saved || typeof saved !== "object") return;
    if (saved.selectedPlaylistId !== undefined && saved.selectedPlaylistId !== null) {
      const pid = Number(saved.selectedPlaylistId);
      state.selectedPlaylistId = Number.isFinite(pid) && pid > 0 ? pid : null;
    }
    if (Array.isArray(saved.selectedDomains)) {
      state.selectedDomains = saved.selectedDomains.filter(Boolean);
    } else if (saved.selectedDomain) {
      state.selectedDomains = [saved.selectedDomain];
    }
    if (Array.isArray(saved.selectedStatuses)) {
      state.selectedStatuses = saved.selectedStatuses.filter((v) => v && v !== "all");
    } else if (saved.status && saved.status !== "all") {
      state.selectedStatuses = [saved.status];
    }
    if (Array.isArray(saved.selectedLinkTypes)) {
      state.selectedLinkTypes = saved.selectedLinkTypes.filter((v) => v && v !== "all");
    } else if (saved.linkType && saved.linkType !== "all") {
      state.selectedLinkTypes = [saved.linkType];
    }
    if (saved.sortBy) document.getElementById("selectSort").value = saved.sortBy;
    if (typeof saved.search === "string") document.getElementById("inputSearch").value = saved.search;
    if (typeof saved.onlyWithLink === "boolean") {
      document.getElementById("chkOnlyWithLink").checked = saved.onlyWithLink;
    }
  } catch (_err) {}
}

function syncRailActiveState() {
  document.querySelectorAll(".rb-rail-btn").forEach((btn) => {
    const val = btn.dataset.railStatus;
    if (val === "all") {
      btn.classList.toggle("active", state.selectedStatuses.length === 0);
    } else {
      btn.classList.toggle("active", state.selectedStatuses.includes(val));
    }
  });
}

function updateResetFiltersVisibility() {
  syncRailActiveState();
  const btn = document.getElementById("btnResetFilters");
  if (!btn) return;
  const hasFilter =
    state.selectedDomains.length > 0 ||
    state.selectedStatuses.length > 0 ||
    state.selectedLinkTypes.length > 0 ||
    document.getElementById("inputSearch").value.trim() !== "" ||
    document.getElementById("chkOnlyWithLink").checked;
  btn.classList.toggle("hidden", !hasFilter);
}

function renderMultiSelect(btnId, menuId, prefix, options, selectedArr, onChange) {
  const btn = document.getElementById(btnId);
  const menu = document.getElementById(menuId);
  if (!btn || !menu) return;

  if (selectedArr.length === 0) {
    btn.textContent = `${prefix}: Alle`;
    btn.classList.remove("has-selection");
  } else if (selectedArr.length === 1) {
    const opt = options.find((o) => o.value === selectedArr[0]);
    btn.textContent = `${prefix}: ${opt ? opt.label : selectedArr[0]}`;
    btn.classList.add("has-selection");
  } else {
    btn.textContent = `${prefix}: ${selectedArr.length} gekozen`;
    btn.classList.add("has-selection");
  }

  const headerHtml = `
    <div class="rb-ms-header">
      <span>Meerkeuze (${selectedArr.length || "alle"})</span>
      ${selectedArr.length > 0 ? `<button type="button" class="rb-ms-clear">Wis</button>` : ""}
    </div>
  `;

  const optsHtml = options
    .map((o) => {
      const checked = selectedArr.includes(o.value) ? "checked" : "";
      const cnt = o.count !== undefined ? `<span class="rb-ms-option-cnt">${o.count}</span>` : "";
      return `
        <label class="rb-ms-option">
          <span class="rb-ms-option-left">
            <input type="checkbox" value="${escapeHtml(o.value)}" ${checked} />
            <span>${escapeHtml(o.label)}</span>
          </span>
          ${cnt}
        </label>
      `;
    })
    .join("");

  menu.innerHTML = headerHtml + (optsHtml || `<div class="rb-empty-small">Geen opties</div>`);

  const clearBtn = menu.querySelector(".rb-ms-clear");
  if (clearBtn) {
    clearBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      onChange([]);
    });
  }

  menu.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
    cb.addEventListener("change", () => {
      const next = Array.from(menu.querySelectorAll('input[type="checkbox"]:checked')).map(
        (el) => el.value
      );
      onChange(next);
    });
  });
}

function renderAllMultiSelects() {
  const domainOpts = state.domains.map((d) => ({
    value: d.domain,
    label: d.domain === "__none__" ? "(Geen link)" : d.domain,
    count: d.total,
  }));

  renderMultiSelect("btnMsDomain", "menuMsDomain", "Domein", domainOpts, state.selectedDomains, (vals) => {
    state.selectedDomains = vals;
    saveFiltersToStorage();
    updateResetFiltersVisibility();
    renderAllMultiSelects();
    loadTracks();
  });

  renderMultiSelect("btnMsStatus", "menuMsStatus", "Status", STATUS_OPTIONS, state.selectedStatuses, (vals) => {
    state.selectedStatuses = vals;
    saveFiltersToStorage();
    updateResetFiltersVisibility();
    renderAllMultiSelects();
    loadTracks();
  });

  renderMultiSelect("btnMsLinkType", "menuMsLinkType", "Type", LINK_TYPE_OPTIONS, state.selectedLinkTypes, (vals) => {
    state.selectedLinkTypes = vals;
    saveFiltersToStorage();
    updateResetFiltersVisibility();
    renderAllMultiSelects();
    loadTracks();
  });
}

// ---------- Helpers ----------

async function api(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `HTTP ${res.status}`);
  }
  return data;
}

function escapeHtml(str) {
  return String(str || "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function formatDateShort(isoStr) {
  if (!isoStr) return { short: "—", full: "" };
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return { short: "—", full: "" };
  const dd = String(d.getDate()).padStart(2, "0");
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const yyyy = d.getFullYear();
  const hh = String(d.getHours()).padStart(2, "0");
  const min = String(d.getMinutes()).padStart(2, "0");
  return {
    short: `${dd}-${mm}-${yyyy}`,
    full: `${dd}-${mm}-${yyyy} ${hh}:${min}`,
  };
}

function showToast(message, type = "info") {
  const container = document.getElementById("toastContainer");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

function showBusyToast(message) {
  const container = document.getElementById("toastContainer");
  const el = document.createElement("div");
  el.className = "toast busy";
  const spinner = document.createElement("span");
  spinner.className = "rb-toast-spinner";
  const textEl = document.createElement("span");
  textEl.textContent = message;
  el.appendChild(spinner);
  el.appendChild(textEl);
  container.appendChild(el);
  return {
    update(newMsg) {
      textEl.textContent = newMsg;
    },
    close() {
      el.remove();
    },
  };
}

let activeDialogResolver = null;

function openAppDialog({
  title = "Bevestigen",
  message = "",
  confirmText = "Bevestigen",
  cancelText = "Annuleren",
  danger = false,
  mode = "confirm", // "confirm" | "prompt"
  defaultValue = "",
  placeholder = "",
}) {
  return new Promise((resolve) => {
    const modal = document.getElementById("appDialogModal");
    const titleEl = document.getElementById("appDialogTitle");
    const msgEl = document.getElementById("appDialogMessage");
    const inputWrap = document.getElementById("appDialogInputWrap");
    const inputEl = document.getElementById("appDialogInput");
    const btnCancel = document.getElementById("btnAppDialogCancel");
    const btnConfirm = document.getElementById("btnAppDialogConfirm");
    const btnClose = document.getElementById("btnCloseAppDialog");

    if (activeDialogResolver) {
      activeDialogResolver(mode === "prompt" ? null : false);
    }

    titleEl.textContent = title;
    msgEl.textContent = message;
    btnCancel.textContent = cancelText;
    btnConfirm.textContent = confirmText;
    btnConfirm.className = danger ? "rb-btn rb-btn-danger-solid" : "rb-btn rb-btn-blue";

    if (mode === "prompt") {
      inputWrap.classList.remove("hidden");
      inputEl.value = defaultValue;
      inputEl.placeholder = placeholder;
    } else {
      inputWrap.classList.add("hidden");
      inputEl.value = "";
    }

    const cleanup = () => {
      modal.classList.add("hidden");
      btnCancel.removeEventListener("click", onCancel);
      btnClose.removeEventListener("click", onCancel);
      btnConfirm.removeEventListener("click", onConfirm);
      modal.removeEventListener("click", onBackdrop);
      document.removeEventListener("keydown", onKeyDown, true);
      activeDialogResolver = null;
    };

    const onCancel = () => {
      cleanup();
      resolve(mode === "prompt" ? null : false);
    };

    const onConfirm = () => {
      const val = mode === "prompt" ? inputEl.value : true;
      cleanup();
      resolve(val);
    };

    const onBackdrop = (e) => {
      if (e.target === modal) onCancel();
    };

    const onKeyDown = (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        onCancel();
      } else if (e.key === "Enter" && (mode === "prompt" || document.activeElement !== btnCancel)) {
        e.preventDefault();
        e.stopPropagation();
        onConfirm();
      }
    };

    activeDialogResolver = resolve;
    btnCancel.addEventListener("click", onCancel);
    btnClose.addEventListener("click", onCancel);
    btnConfirm.addEventListener("click", onConfirm);
    modal.addEventListener("click", onBackdrop);
    document.addEventListener("keydown", onKeyDown, true);

    modal.classList.remove("hidden");
    if (mode === "prompt") {
      setTimeout(() => {
        inputEl.focus();
        inputEl.select();
      }, 20);
    } else {
      setTimeout(() => btnConfirm.focus(), 20);
    }
  });
}

function showConfirmModal(opts) {
  return openAppDialog({ ...opts, mode: "confirm" });
}

function showPromptModal(opts) {
  return openAppDialog({ ...opts, mode: "prompt" });
}

// ---------- Data Loading ----------

async function refreshAll() {
  await Promise.all([loadStatsAndDomains(), loadTracks()]);
}

async function loadStatsAndDomains() {
  try {
    const data = await api("/api/stats");
    const s = data.stats;
    state.domains = data.domains || [];
    state.playlists = data.playlists || [];

    // If selected playlist was deleted, fall back to Import
    if (
      state.selectedPlaylistId !== null &&
      !state.playlists.some((p) => p.id === state.selectedPlaylistId)
    ) {
      state.selectedPlaylistId = null;
      saveFiltersToStorage();
    }

    document.getElementById("statTotal").textContent = s.total;
    document.getElementById("statWithLink").textContent = s.with_link;
    document.getElementById("statNieuw").textContent = s.nieuw;
    document.getElementById("statGedownload").textContent = s.gedownload;
    document.getElementById("statBetaald").textContent = s.betaald;
    document.getElementById("statDomains").textContent = state.playlists.length;

    renderAllMultiSelects();
    renderPlaylistsSidebar(s);
  } catch (err) {
    console.error("Fout bij laden statistieken:", err);
  }
}

async function loadTracks() {
  const params = new URLSearchParams();
  if (state.selectedPlaylistId !== null) {
    params.set("playlist_id", String(state.selectedPlaylistId));
  }
  if (state.selectedDomains.length > 0) {
    params.set("domain", state.selectedDomains.join(","));
  }
  if (state.selectedStatuses.length > 0) {
    params.set("status", state.selectedStatuses.join(","));
  }
  if (state.selectedLinkTypes.length > 0) {
    params.set("link_type", state.selectedLinkTypes.join(","));
  }

  const sortVal = document.getElementById("selectSort").value;
  if (sortVal) params.set("sort_by", sortVal);

  const searchVal = document.getElementById("inputSearch").value.trim();
  if (searchVal) params.set("search", searchVal);

  if (document.getElementById("chkOnlyWithLink").checked) {
    params.set("only_with_link", "true");
  }

  try {
    const data = await api(`/api/tracks?${params.toString()}`);
    state.tracks = data.tracks || [];
    renderTracks();
  } catch (err) {
    showToast(`Fout bij laden tracks: ${err.message}`, "error");
  }
}

// ---------- Rendering ----------

function getMultiSelectionCount() {
  return state.selectedTrackIds.size + state.selectedFileIds.size;
}

function clearMultiSelection() {
  state.selectedTrackIds.clear();
  state.selectedFileIds.clear();
  state.lastSelectedTrackId = null;
  syncSelectionUI();
}

function syncSelectionUI() {
  const totalSel = getMultiSelectionCount();
  const bar = document.getElementById("selectionBar");
  const countEl = document.getElementById("selectionCountLabel");
  if (bar && countEl) {
    if (totalSel > 0) {
      countEl.textContent = `${totalSel} geselecteerd`;
      bar.classList.remove("hidden");
    } else {
      bar.classList.add("hidden");
    }
  }

  const selectableTracks = state.tracks.filter((t) => t.status !== "verwijderd");
  const selectedVisibleTracks = selectableTracks.filter((t) => state.selectedTrackIds.has(t.id));
  const btnAll = document.getElementById("btnSelectAllTracks");
  if (btnAll) {
    btnAll.classList.remove("is-checked", "is-indeterminate");
    if (selectableTracks.length > 0 && selectedVisibleTracks.length === selectableTracks.length) {
      btnAll.classList.add("is-checked");
    } else if (selectedVisibleTracks.length > 0 || state.selectedFileIds.size > 0) {
      btnAll.classList.add("is-indeterminate");
    }
  }

  const tbody = document.getElementById("tracksList");
  if (!tbody) return;
  tbody.querySelectorAll("tr[data-track-id]").forEach((tr) => {
    const tid = Number(tr.dataset.trackId);
    const checked = state.selectedTrackIds.has(tid);
    tr.classList.toggle("is-multi-selected", checked);
    const btn = tr.querySelector(".btn-select-track");
    if (btn) btn.classList.toggle("is-checked", checked);
  });
  tbody.querySelectorAll("tr[data-file-id]").forEach((tr) => {
    const fid = Number(tr.dataset.fileId);
    const checked = state.selectedFileIds.has(fid);
    tr.classList.toggle("is-multi-selected", checked);
    const btn = tr.querySelector(".btn-select-subfile");
    if (btn) btn.classList.toggle("is-checked", checked);
  });
}

function toggleTrackSelection(trackId, shiftKey = false) {
  const selectable = state.tracks.filter((t) => t.status !== "verwijderd");
  if (shiftKey && state.lastSelectedTrackId !== null) {
    const idxA = selectable.findIndex((t) => t.id === state.lastSelectedTrackId);
    const idxB = selectable.findIndex((t) => t.id === trackId);
    if (idxA !== -1 && idxB !== -1) {
      const [start, end] = idxA < idxB ? [idxA, idxB] : [idxB, idxA];
      const shouldSelect = !state.selectedTrackIds.has(trackId);
      for (let i = start; i <= end; i += 1) {
        if (shouldSelect) state.selectedTrackIds.add(selectable[i].id);
        else state.selectedTrackIds.delete(selectable[i].id);
      }
      state.lastSelectedTrackId = trackId;
      syncSelectionUI();
      return;
    }
  }
  if (state.selectedTrackIds.has(trackId)) {
    state.selectedTrackIds.delete(trackId);
  } else {
    state.selectedTrackIds.add(trackId);
  }
  state.lastSelectedTrackId = trackId;
  syncSelectionUI();
}

function toggleFileSelection(fileId) {
  if (state.selectedFileIds.has(fileId)) {
    state.selectedFileIds.delete(fileId);
  } else {
    state.selectedFileIds.add(fileId);
  }
  syncSelectionUI();
}

function toggleSelectAllVisible() {
  const selectable = state.tracks.filter((t) => t.status !== "verwijderd");
  const allSelected =
    selectable.length > 0 && selectable.every((t) => state.selectedTrackIds.has(t.id));
  if (allSelected) {
    state.selectedTrackIds.clear();
    state.selectedFileIds.clear();
    state.lastSelectedTrackId = null;
  } else {
    selectable.forEach((t) => state.selectedTrackIds.add(t.id));
  }
  syncSelectionUI();
}

function attachCustomDragGhost(e, label) {
  if (!e.dataTransfer || !e.dataTransfer.setDragImage) return;
  const ghost = document.createElement("div");
  ghost.className = "rb-drag-ghost";
  ghost.textContent = label;
  document.body.appendChild(ghost);
  e.dataTransfer.setDragImage(ghost, 14, 14);
  setTimeout(() => ghost.remove(), 0);
}

async function assignSelectionToPlaylist(trackIds, fileIds, playlistId) {
  const tids = Array.isArray(trackIds) ? trackIds : [];
  const fids = Array.isArray(fileIds) ? fileIds : [];
  if (!tids.length && !fids.length) return;
  const targetPlObj =
    playlistId !== null ? state.playlists.find((p) => p.id === playlistId) : null;
  const targetPlLabel = targetPlObj ? targetPlObj.name : "Import";
  const totalRequested = tids.length + fids.length;
  const busy = showBusyToast(
    `Bezig met verplaatsen van ${totalRequested} item(s) naar ${targetPlLabel}...`
  );
  try {
    let plName = targetPlLabel;
    let itemCount = 0;
    let movedFiles = 0;
    try {
      const res = await api("/api/tracks/playlist/bulk", {
        method: "POST",
        body: JSON.stringify({
          track_ids: tids,
          file_ids: fids,
          playlist_id: playlistId,
        }),
      });
      plName = res.playlist_name || targetPlLabel;
      itemCount = (res.moved_tracks || 0) + (res.moved_subfiles || 0);
      movedFiles = res.moved_files || 0;
    } catch (bulkErr) {
      // Fallback if backend process was not restarted yet after adding bulk endpoint
      if (!String(bulkErr.message || "").toLowerCase().includes("not found")) {
        throw bulkErr;
      }
      const trackIdSet = new Set(tids);
      let done = 0;
      for (const tid of tids) {
        done += 1;
        busy.update(`Bezig met verplaatsen (${done}/${totalRequested}) naar ${targetPlLabel}...`);
        const res = await api(`/api/tracks/${tid}`, {
          method: "PATCH",
          body: JSON.stringify({ playlist_id: playlistId }),
        });
        itemCount += 1;
        movedFiles += res.moved_files || 0;
      }
      for (const fid of fids) {
        done += 1;
        const owner = state.tracks.find((t) => (t.files || []).some((f) => f.id === fid));
        if (owner && trackIdSet.has(owner.id)) continue;
        busy.update(`Bezig met verplaatsen (${done}/${totalRequested}) naar ${targetPlLabel}...`);
        const res = await api(`/api/track-files/${fid}`, {
          method: "PATCH",
          body: JSON.stringify({ playlist_id: playlistId }),
        });
        itemCount += 1;
        if (res && res.moved) movedFiles += 1;
      }
    }
    const movedMsg =
      movedFiles > 0 ? ` (${movedFiles} bestand(en) verplaatst)` : "";
    showToast(`${itemCount} item(s) geplaatst in ${plName}${movedMsg}`, "success");
    clearMultiSelection();
    await refreshAll();
  } catch (err) {
    showToast(`Verplaatsen mislukt: ${err.message}`, "error");
  } finally {
    busy.close();
  }
}

function attachPlaylistDropHandlers(el, targetPlaylistId) {
  el.addEventListener("dragover", (e) => {
    e.preventDefault();
    el.classList.add("drag-over");
  });
  el.addEventListener("dragleave", () => {
    el.classList.remove("drag-over");
  });
  el.addEventListener("drop", async (e) => {
    e.preventDefault();
    el.classList.remove("drag-over");
    const raw = e.dataTransfer ? e.dataTransfer.getData("text/plain") : "";
    if (!raw) return;
    if (raw.startsWith("multi:")) {
      try {
        const parsed = JSON.parse(raw.slice(6));
        await assignSelectionToPlaylist(
          parsed.trackIds || [],
          parsed.fileIds || [],
          targetPlaylistId
        );
      } catch (_err) {}
      return;
    }
    if (raw.startsWith("file:")) {
      const fileId = Number(raw.slice(5));
      if (fileId) await assignSubfileToPlaylist(fileId, targetPlaylistId);
      return;
    }
    const trackId = Number(raw.startsWith("track:") ? raw.slice(6) : raw);
    if (trackId) await assignTrackToPlaylist(trackId, targetPlaylistId);
  });
}

async function assignSubfileToPlaylist(fileId, playlistId) {
  const targetPlObj =
    playlistId !== null ? state.playlists.find((p) => p.id === playlistId) : null;
  const targetPlLabel = targetPlObj ? targetPlObj.name : "Import";
  const busy = showBusyToast(`Bezig met verplaatsen van bestand naar ${targetPlLabel}...`);
  try {
    const res = await api(`/api/track-files/${fileId}`, {
      method: "PATCH",
      body: JSON.stringify({ playlist_id: playlistId }),
    });
    const plName = res.file && res.file.playlist_name ? res.file.playlist_name : "Import (music/)";
    showToast(
      `Bestand '${res.file ? res.file.filename : ""}' geplaatst in ${plName}`,
      "success"
    );
    await refreshAll();
  } catch (err) {
    showToast(`Bestand verplaatsen mislukt: ${err.message}`, "error");
  } finally {
    busy.close();
  }
}

async function assignTrackToPlaylist(trackId, playlistId) {
  const targetPlObj =
    playlistId !== null ? state.playlists.find((p) => p.id === playlistId) : null;
  const targetPlLabel = targetPlObj ? targetPlObj.name : "Import";
  const busy = showBusyToast(`Bezig met verplaatsen naar ${targetPlLabel}...`);
  try {
    const res = await api(`/api/tracks/${trackId}`, {
      method: "PATCH",
      body: JSON.stringify({ playlist_id: playlistId }),
    });
    const plName = res.track && res.track.playlist_name ? res.track.playlist_name : "Import";
    const movedMsg =
      res.moved_files > 0 ? ` (${res.moved_files} bestand(en) verplaatst)` : "";
    showToast(`Track geplaatst in ${plName}${movedMsg}`, "success");
    await refreshAll();
  } catch (err) {
    showToast(`Verplaatsen mislukt: ${err.message}`, "error");
  } finally {
    busy.close();
  }
}

function renderPlaylistsSidebar(stats) {
  const importBtn = document.getElementById("btnImportList");
  const importNew = document.getElementById("importNewCount");
  const importTot = document.getElementById("importTotalCount");
  if (importBtn) {
    importBtn.classList.toggle("active", state.selectedPlaylistId === null);
  }
  if (importNew) importNew.textContent = stats.nieuw > 0 ? String(stats.nieuw) : "";
  if (importTot) importTot.textContent = String(stats.total || 0);

  const container = document.getElementById("playlistsList");
  if (!state.playlists.length) {
    container.innerHTML = `<div class="rb-empty-small">Klik op + om een playlist te maken</div>`;
    return;
  }

  container.innerHTML = state.playlists
    .map((p) => {
      const active = state.selectedPlaylistId === p.id ? "active" : "";
      const nieuwPart =
        p.nieuw > 0 ? `<span class="domain-new-cnt" title="Nieuw">${p.nieuw}</span>` : "";
      return `
        <div class="domain-item playlist-row ${active}" data-playlist-id="${p.id}" role="button" tabindex="0">
          <span class="rb-tree-label">
            <svg class="ic" viewBox="0 0 16 16"><path fill="currentColor" d="M2 3.5h8.5V5H2V3.5Zm0 3.5h8.5v1.5H2V7Zm0 3.5h5.5V12H2v-1.5Zm9.5-3.5V12a2 2 0 1 1-1.2-1.83V5.5H14V7h-2.5Z"/></svg>
            <span class="domain-name" title="Map: music/${escapeHtml(p.folder_name)}">${escapeHtml(p.name)}</span>
          </span>
          <span class="domain-counts">
            ${nieuwPart}
            <span class="domain-tot-cnt">${p.total}</span>
            <span class="playlist-row-actions">
              <button type="button" class="playlist-mini-btn btn-rename-pl" data-id="${p.id}" data-name="${escapeHtml(p.name)}" title="Hernoemen">&#9998;</button>
              <button type="button" class="playlist-mini-btn btn-delete-pl" data-id="${p.id}" data-name="${escapeHtml(p.name)}" title="Verwijderen">&times;</button>
            </span>
          </span>
        </div>
      `;
    })
    .join("");

  container.querySelectorAll(".playlist-row").forEach((row) => {
    const pid = Number(row.dataset.playlistId);
    row.addEventListener("click", (e) => {
      if (e.target.closest(".playlist-mini-btn")) return;
      state.selectedPlaylistId = pid;
      saveFiltersToStorage();
      updateResetFiltersVisibility();
      applyColumnLayout();
      renderPlaylistsSidebar(stats);
      loadTracks();
    });
    attachPlaylistDropHandlers(row, pid);
  });

  container.querySelectorAll(".btn-rename-pl").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const pid = Number(btn.dataset.id);
      const oldName = btn.dataset.name || "";
      const newName = await showPromptModal({
        title: "Playlist hernoemen",
        message: "Voer een nieuwe naam in voor deze playlist (de mapnaam wordt automatisch bijgewerkt):",
        defaultValue: oldName,
        placeholder: "Playlistnaam...",
        confirmText: "Opslaan",
      });
      if (!newName || newName.trim() === oldName) return;
      const busy = showBusyToast(`Bezig met hernoemen van playlist '${oldName}'...`);
      try {
        await api(`/api/playlists/${pid}`, {
          method: "PATCH",
          body: JSON.stringify({ name: newName.trim() }),
        });
        showToast(`Playlist hernoemd naar '${newName.trim()}' (map bijgewerkt).`, "success");
        await refreshAll();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        busy.close();
      }
    });
  });

  container.querySelectorAll(".btn-delete-pl").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const pid = Number(btn.dataset.id);
      const name = btn.dataset.name || "";
      const ok = await showConfirmModal({
        title: "Playlist verwijderen",
        message: `Playlist '${name}' verwijderen? Alle bestanden uit deze map worden netjes teruggezet naar music/.`,
        confirmText: "Verwijderen",
        danger: true,
      });
      if (!ok) return;
      const busy = showBusyToast(`Bezig met terugzetten van bestanden uit '${name}'...`);
      try {
        await api(`/api/playlists/${pid}`, { method: "DELETE" });
        if (state.selectedPlaylistId === pid) {
          state.selectedPlaylistId = null;
          saveFiltersToStorage();
          applyColumnLayout();
        }
        showToast(`Playlist '${name}' verwijderd.`, "info");
        await refreshAll();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        busy.close();
      }
    });
  });
}

function renderTracks() {
  const tbody = document.getElementById("tracksList");
  const countLabel = document.getElementById("tracksCountLabel");
  const filterLabel = document.getElementById("activeFilterLabel");

  const activePl =
    state.selectedPlaylistId !== null
      ? state.playlists.find((p) => p.id === state.selectedPlaylistId)
      : null;
  const viewName = activePl ? activePl.name : "Import";

  countLabel.textContent = `${viewName} (${state.tracks.length} Tracks)`;
  filterLabel.textContent =
    state.selectedDomains.length > 0
      ? `[${state.selectedDomains.map((d) => (d === "__none__" ? "Geen link" : d)).join(", ")}]`
      : "";

  if (!state.tracks.length) {
    state.selectedTrackIds.clear();
    state.selectedFileIds.clear();
    state.lastSelectedTrackId = null;
    syncSelectionUI();
    const visibleColCount = Math.max(1, TABLE_COLUMNS.length - getActiveColumnLayout().hidden.length);
    tbody.innerHTML = `
      <tr>
        <td colspan="${visibleColCount}" class="rb-empty-cell">Geen tracks gevonden in ${escapeHtml(viewName)}.</td>
      </tr>
    `;
    return;
  }

  // Prune selection to visible non-deleted items so hidden/filtered rows are never moved accidentally
  const validTrackIds = new Set(state.tracks.filter((t) => t.status !== "verwijderd").map((t) => t.id));
  const validFileIds = new Set();
  state.tracks.forEach((t) => {
    if (t.status === "verwijderd") return;
    (t.files || []).forEach((f) => {
      if (!f.is_deleted) validFileIds.add(f.id);
    });
  });
  for (const tid of Array.from(state.selectedTrackIds)) {
    if (!validTrackIds.has(tid)) state.selectedTrackIds.delete(tid);
  }
  for (const fid of Array.from(state.selectedFileIds)) {
    if (!validFileIds.has(fid)) state.selectedFileIds.delete(fid);
  }

  const audioEl = document.getElementById("audioPlayer");
  const isAudioPlaying = audioEl && !audioEl.paused && !audioEl.ended;
  const TRASH_SVG = `<svg viewBox="0 0 16 16"><path fill="currentColor" d="M5.5 2h5l.5 1H14v1.5H2V3h3l.5-1ZM3.5 5.5h9l-.7 8.5H4.2l-.7-8.5Z"/></svg>`;
  const RESTORE_SVG = `<svg viewBox="0 0 16 16"><path fill="currentColor" d="M8 2.5a5.5 5.5 0 1 1-5.18 7.33l1.42-.5A4 4 0 1 0 8 4v2L4.5 3.25 8 .5v2Z"/></svg>`;

  tbody.innerHTML = state.tracks
    .map((t) => {
      const isOpen = state.openTrackIds.includes(t.id);
      const isSelected = state.selectedRowId === t.id;
      const isDeleted = t.status === "verwijderd";
      const artHtml = t.artwork_url
        ? `<img class="rb-art-thumb" src="${escapeHtml(t.artwork_url)}" alt="" loading="lazy" />`
        : `<div class="rb-art-placeholder">SC</div>`;

      const targetUrl = t.decoded_url || (t.has_native_download ? t.track_url : "");
      const importDate = formatDateShort(t.created_at);
      const downloadDate = formatDateShort(t.downloaded_at);

      const files = Array.isArray(t.files) ? t.files : [];
      const activeSubs = files.filter((f) => !f.is_deleted);
      const missingSubsCount = activeSubs.filter((f) => !f.exists_on_disk).length;
      const isExpanded = state.expandedTrackIds.has(t.id);
      const firstPlayableFile = !isDeleted
        ? files.find((f) => !f.is_deleted && f.exists_on_disk) || null
        : null;
      const hasMissingFile =
        !isDeleted && (missingSubsCount > 0 || (t.status === "gedownload" && !firstPlayableFile));
      const hasLocalAudio = !isDeleted && Boolean(firstPlayableFile);
      const trackPlayKey = firstPlayableFile ? `file:${firstPlayableFile.id}` : `track:${t.id}`;
      const isThisPlaying = isAudioPlaying && state.player.key === trackPlayKey;

      const playCellHtml = hasLocalAudio
        ? `<button type="button" class="rb-row-play-btn ${isThisPlaying ? "is-playing" : ""} btn-play-track" data-track-id="${t.id}" data-file-id="${firstPlayableFile ? firstPlayableFile.id : ""}" title="${isThisPlaying ? "Pauzeren" : "Afspelen"}">${isThisPlaying ? "&#10074;&#10074;" : "&#9654;"}</button>`
        : "";

      let expandHtml = "";
      if (files.length > 1) {
        expandHtml = `<button type="button" class="rb-expand-btn ${isExpanded ? "is-expanded" : ""}" data-id="${t.id}" title="${files.length} gedownloade bestanden tonen/verbergen">${isExpanded ? "&#9662;" : "&#9656;"} ${files.length}</button>`;
      } else if (files.length === 1) {
        const extLbl = (files[0].ext || "FILE").toUpperCase();
        expandHtml = `<button type="button" class="rb-expand-btn ${isExpanded ? "is-expanded" : ""}" data-id="${t.id}" title="Bestand tonen: ${escapeHtml(files[0].filename)}">${isExpanded ? "&#9662;" : "&#9656;"} ${escapeHtml(extLbl)}</button>`;
      } else if (t.local_file_path && !isDeleted && !hasMissingFile) {
        expandHtml = `<span class="rb-file-ok" title="Opgeslagen: ${escapeHtml(t.local_file_path)}"></span>`;
      }

      const missingBadgeHtml = hasMissingFile
        ? `<button type="button" class="rb-missing-btn btn-recover-track" data-id="${t.id}" title="${missingSubsCount > 0 ? `${missingSubsCount} bestand(en) niet gevonden op schijf` : "Geen subitems gekoppeld aan deze gedownloade track"} — klik om te herstellen of bestanden te koppelen">! Herstel</button>`
        : "";

      const directBtn =
        !isDeleted && t.link_type === "direct_audio"
          ? `<button class="rb-btn rb-btn-green rb-btn-xs btn-direct-dl" data-id="${t.id}" title="Direct downloaden">DL</button>`
          : "";

      const gateTitle = (t.domain ? `${t.domain} — ` : "") + targetUrl;
      const gateBtn = targetUrl
        ? `<button class="rb-btn ${isOpen ? "rb-btn-blue" : ""} rb-btn-xs rb-gate-btn type-${escapeHtml(t.link_type)} btn-open-link" data-id="${t.id}" data-url="${escapeHtml(targetUrl)}" title="${escapeHtml(gateTitle)}" ${isDeleted ? "disabled" : ""}>Download</button>`
        : `<a class="rb-btn rb-btn-ghost rb-btn-xs" href="${escapeHtml(t.track_url)}" target="_blank" rel="noopener noreferrer" title="Open op SoundCloud">SC</a>`;

      const actionDelBtn = isDeleted
        ? `<span class="rb-del-actions"><button type="button" class="rb-restore-btn btn-restore-track" data-id="${t.id}" title="Track herstellen (zet archiefbestanden terug in music/)">${RESTORE_SVG}</button><button type="button" class="rb-del-btn rb-perm-del-btn btn-perm-delete-track" data-id="${t.id}" title="Definitief verwijderen (wist archiefbestanden én regel)">${TRASH_SVG}</button></span>`
        : `<button type="button" class="rb-del-btn btn-delete-track" data-id="${t.id}" title="Verwijderen (verplaatst naar archief indien ingeschakeld)">${TRASH_SVG}</button>`;

      const isMultiSelected = state.selectedTrackIds.has(t.id);
      const selectCellHtml = `<button type="button" class="rb-select-btn btn-select-track ${isMultiSelected ? "is-checked" : ""}" data-id="${t.id}" ${isDeleted ? "disabled" : ""} title="Track selecteren (Shift+klik voor bereik)" aria-label="Track selecteren"></button>`;

      const parentRowHtml = `
        <tr draggable="${!isDeleted}" class="${isSelected ? "is-selected" : ""} ${isMultiSelected ? "is-multi-selected" : ""} ${isOpen ? "is-open-row" : ""} ${isDeleted ? "is-deleted" : ""}" data-track-id="${t.id}">
          <td class="col-select" data-col="select">${selectCellHtml}</td>
          <td class="col-idx" data-col="idx">${t.like_index || t.id}</td>
          <td class="col-play" data-col="play">${playCellHtml}</td>
          <td class="col-art" data-col="art">${artHtml}</td>
          <td class="col-title" data-col="title" title="${escapeHtml(t.title || t.track_url)}">
            ${expandHtml}${missingBadgeHtml}<a class="rb-title-link" href="${escapeHtml(t.track_url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(t.title || t.track_url)}</a>
          </td>
          <td class="col-artist ${!isDeleted ? "artist-editable" : ""}" data-col="artist" data-tag-type="track" data-tag-id="${t.id}" title="${escapeHtml((t.artist ? t.artist + " — " : "") + "Klik om ID3-tags te bewerken")}">${escapeHtml(t.artist || "—")}</td>
          <td class="col-playlist ${t.playlist_name ? "has-playlist-name" : ""}" data-col="playlist" title="${escapeHtml(t.playlist_name || "Import")}">${escapeHtml(t.playlist_name || "—")}</td>
          <td class="col-date" data-col="import_date" title="${escapeHtml(importDate.full)}">${escapeHtml(importDate.short)}</td>
          <td class="col-date" data-col="download_date" title="${escapeHtml(downloadDate.full)}">${escapeHtml(downloadDate.short)}</td>
          <td class="col-gate" data-col="gate">${directBtn} ${gateBtn}</td>
          <td class="col-status" data-col="status">
            <select class="status-select status-${escapeHtml(t.status)}" data-id="${t.id}">
              <option value="nieuw" ${t.status === "nieuw" ? "selected" : ""}>Nieuw</option>
              <option value="gedownload" ${t.status === "gedownload" ? "selected" : ""}>Gedownload</option>
              <option value="betaald" ${t.status === "betaald" ? "selected" : ""}>Betaald</option>
              <option value="overgeslagen" ${t.status === "overgeslagen" ? "selected" : ""}>Overgeslagen</option>
              <option value="geen_link" ${t.status === "geen_link" ? "selected" : ""}>Geen link</option>
              <option value="verwijderd" ${t.status === "verwijderd" ? "selected" : ""}>Verwijderd</option>
            </select>
          </td>
          <td class="col-del" data-col="del">${actionDelBtn}</td>
        </tr>
      `;

      if (!isExpanded || !files.length) {
        return parentRowHtml;
      }

      const subRowsHtml = files
        .map((f) => {
          const subDeleted = Boolean(f.is_deleted || isDeleted);
          const ext = (f.ext || "").toLowerCase();
          const mb = f.size_bytes ? `${(f.size_bytes / (1024 * 1024)).toFixed(1)} MB` : "—";
          const subDate = formatDateShort(f.created_at);
          const zipLabel = f.source_zip ? f.source_zip : "Los bestand";
          const diskStatus = subDeleted
            ? `<span class="rb-sub-archived" title="${escapeHtml(f.file_path)}">${f.exists_on_disk ? "In archief" : "Verwijderd"}</span>`
            : f.exists_on_disk
            ? `<span class="rb-sub-ok" title="${escapeHtml(f.file_path)}">Op schijf</span>`
            : `<button type="button" class="rb-missing-btn btn-recover-track" data-id="${t.id}" title="Niet gevonden: ${escapeHtml(f.file_path)} — klik om te herstellen">Herstel</button>`;
          const subKey = `file:${f.id}`;
          const isSubPlaying = isAudioPlaying && state.player.key === subKey;
          const subPlayBtn =
            !subDeleted && f.exists_on_disk
              ? `<button type="button" class="rb-row-play-btn ${isSubPlaying ? "is-playing" : ""} btn-play-subfile" data-file-id="${f.id}" data-track-id="${t.id}" title="${isSubPlaying ? "Pauzeren" : "Afspelen"}">${isSubPlaying ? "&#10074;&#10074;" : "&#9654;"}</button>`
              : "";
          const subDelBtn = subDeleted
            ? `<span class="rb-del-actions"><button type="button" class="rb-restore-btn btn-restore-subfile" data-file-id="${f.id}" title="Bestand herstellen naar music/">${RESTORE_SVG}</button><button type="button" class="rb-del-btn rb-perm-del-btn btn-perm-delete-subfile" data-file-id="${f.id}" title="Definitief verwijderen (wist archiefbestand én subitem)">${TRASH_SVG}</button></span>`
            : `<button type="button" class="rb-del-btn btn-delete-subfile" data-file-id="${f.id}" title="Alleen dit bestand verwijderen/archiveren">${TRASH_SVG}</button>`;
          const isSubSelected = state.selectedFileIds.has(f.id);
          const subSelectHtml = `<button type="button" class="rb-select-btn btn-select-subfile ${isSubSelected ? "is-checked" : ""}" data-file-id="${f.id}" ${subDeleted ? "disabled" : ""} title="Subitem selecteren" aria-label="Subitem selecteren"></button>`;

          return `
            <tr draggable="${!subDeleted}" class="rb-subrow ${isSubSelected ? "is-multi-selected" : ""} ${subDeleted ? "is-deleted" : ""}" data-file-id="${f.id}" data-parent-track-id="${t.id}">
              <td class="col-select" data-col="select">${subSelectHtml}</td>
              <td class="col-idx rb-sub-tree" data-col="idx">&#9492;</td>
              <td class="col-play" data-col="play">${subPlayBtn}</td>
              <td class="col-art" data-col="art"><span class="rb-ext-badge ext-${escapeHtml(ext)}">${escapeHtml(ext || "?")}</span></td>
              <td class="col-title rb-sub-title" data-col="title" title="${escapeHtml(f.file_path)}">${escapeHtml(f.title || f.filename)}</td>
              <td class="col-artist ${!subDeleted ? "artist-editable" : ""}" data-col="artist" data-tag-type="file" data-tag-id="${f.id}" title="${escapeHtml((f.artist ? f.artist + " — " : "") + "Klik om ID3-tags van dit bestand te bewerken")}">${escapeHtml(f.artist || "—")}</td>
              <td class="col-playlist ${f.playlist_name ? "has-playlist-name" : ""}" data-col="playlist" title="${escapeHtml(f.playlist_name || "Import")}">${escapeHtml(f.playlist_name || "—")}</td>
              <td class="col-date" data-col="import_date">${escapeHtml(mb)}</td>
              <td class="col-date" data-col="download_date" title="${escapeHtml(subDate.full)}">${escapeHtml(subDate.short)}</td>
              <td class="col-gate rb-sub-zip" data-col="gate" title="${escapeHtml(zipLabel)}">${escapeHtml(zipLabel)}</td>
              <td class="col-status" data-col="status">${diskStatus}</td>
              <td class="col-del" data-col="del">${subDelBtn}</td>
            </tr>
          `;
        })
        .join("");

      return parentRowHtml + subRowsHtml;
    })
    .join("");

  // Delete & Restore handlers for tracks and individual subitems
  tbody.querySelectorAll(".btn-delete-track").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const tid = Number(btn.dataset.id);
      const useArchive = state.settings.archive_deleted_files !== "false";
      if (!useArchive) {
        const ok = await showConfirmModal({
          title: "Track definitief verwijderen",
          message: "Archief staat uit: audiobestanden van deze track worden definitief van schijf verwijderd. Doorgaan?",
          confirmText: "Definitief verwijderen",
          danger: true,
        });
        if (!ok) return;
      }
      if (state.player.key === `track:${tid}`) stopAudioPlayer();
      const busy = showBusyToast(useArchive ? "Bezig met archiveren..." : "Bezig met verwijderen...");
      try {
        const res = await api(`/api/tracks/${tid}/delete`, { method: "POST" });
        showToast(res.message || "Track verwijderd.", "info");
        await refreshAll();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        busy.close();
      }
    });
  });

  tbody.querySelectorAll(".btn-restore-track").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const tid = Number(btn.dataset.id);
      const busy = showBusyToast("Bezig met herstellen van bestanden naar music/...");
      try {
        const res = await api(`/api/tracks/${tid}/restore`, { method: "POST" });
        showToast(res.message || "Track hersteld.", "success");
        await refreshAll();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        busy.close();
      }
    });
  });

  tbody.querySelectorAll(".btn-perm-delete-track").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const tid = Number(btn.dataset.id);
      const ok = await showConfirmModal({
        title: "Definitief verwijderen",
        message: "Weet je zeker dat je deze gearchiveerde track en bijbehorende bestanden definitief wilt verwijderen? Dit kan niet ongedaan worden gemaakt.",
        confirmText: "Definitief verwijderen",
        danger: true,
      });
      if (!ok) return;
      if (state.player.key === `track:${tid}`) stopAudioPlayer();
      const busy = showBusyToast("Bezig met definitief verwijderen...");
      try {
        let res;
        try {
          res = await api(`/api/tracks/${tid}/permanent`, { method: "DELETE" });
        } catch (permErr) {
          if (!String(permErr.message || "").toLowerCase().includes("not found")) {
            throw permErr;
          }
          res = await api(`/api/tracks/${tid}`, { method: "DELETE" });
        }
        state.selectedTrackIds.delete(tid);
        showToast((res && res.message) || "Track definitief uit het overzicht verwijderd.", "info");
        await refreshAll();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        busy.close();
      }
    });
  });

  tbody.querySelectorAll(".btn-delete-subfile").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const fid = Number(btn.dataset.fileId);
      const useArchive = state.settings.archive_deleted_files !== "false";
      if (!useArchive) {
        const ok = await showConfirmModal({
          title: "Bestand definitief verwijderen",
          message: "Archief staat uit: dit audiobestand wordt definitief van schijf verwijderd. Doorgaan?",
          confirmText: "Definitief verwijderen",
          danger: true,
        });
        if (!ok) return;
      }
      if (state.player.key === `file:${fid}`) stopAudioPlayer();
      const busy = showBusyToast(useArchive ? "Bezig met archiveren..." : "Bezig met verwijderen...");
      try {
        const res = await api(`/api/track-files/${fid}/delete`, { method: "POST" });
        showToast(res.message || "Bestand verwijderd.", "info");
        await refreshAll();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        busy.close();
      }
    });
  });

  tbody.querySelectorAll(".btn-restore-subfile").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const fid = Number(btn.dataset.fileId);
      const busy = showBusyToast("Bezig met herstellen van bestand naar music/...");
      try {
        const res = await api(`/api/track-files/${fid}/restore`, { method: "POST" });
        showToast(res.message || "Bestand hersteld.", "success");
        await refreshAll();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        busy.close();
      }
    });
  });

  tbody.querySelectorAll(".btn-perm-delete-subfile").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const fid = Number(btn.dataset.fileId);
      const ok = await showConfirmModal({
        title: "Bestand definitief verwijderen",
        message: "Weet je zeker dat je dit gearchiveerde bestand definitief van schijf en uit het overzicht wilt verwijderen?",
        confirmText: "Definitief verwijderen",
        danger: true,
      });
      if (!ok) return;
      if (state.player.key === `file:${fid}`) stopAudioPlayer();
      const busy = showBusyToast("Bezig met definitief verwijderen...");
      try {
        let res;
        try {
          res = await api(`/api/track-files/${fid}/permanent`, { method: "DELETE" });
        } catch (permErr) {
          if (!String(permErr.message || "").toLowerCase().includes("not found")) {
            throw permErr;
          }
          res = await api(`/api/track-files/${fid}/unlink`, { method: "DELETE" });
        }
        state.selectedFileIds.delete(fid);
        showToast((res && res.message) || "Bestand definitief uit het overzicht verwijderd.", "info");
        await refreshAll();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        busy.close();
      }
    });
  });

  // Play buttons on parent rows and subitems
  tbody.querySelectorAll(".btn-play-track").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const tid = Number(btn.dataset.trackId);
      const fid = btn.dataset.fileId ? Number(btn.dataset.fileId) : null;
      const track = state.tracks.find((x) => x.id === tid);
      if (!track) return;
      if (fid) {
        const sub = (track.files || []).find((f) => f.id === fid);
        if (sub) {
          playAudioItem({
            key: `file:${sub.id}`,
            url: `/api/audio/file/${sub.id}`,
            title: sub.title || sub.filename,
            artist: sub.artist || track.artist || "",
            artwork: track.artwork_url || "",
            ext: sub.ext || "",
          });
          return;
        }
      }
      playAudioItem({
        key: `track:${track.id}`,
        url: `/api/audio/track/${track.id}`,
        title: track.title || track.track_url,
        artist: track.artist || "",
        artwork: track.artwork_url || "",
        ext: "",
      });
    });
  });

  tbody.querySelectorAll(".btn-play-subfile").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const fid = Number(btn.dataset.fileId);
      const tid = Number(btn.dataset.trackId);
      const track = state.tracks.find((x) => x.id === tid);
      const sub = track && (track.files || []).find((f) => f.id === fid);
      if (!sub) return;
      playAudioItem({
        key: `file:${sub.id}`,
        url: `/api/audio/file/${sub.id}`,
        title: sub.title || sub.filename,
        artist: sub.artist || (track ? track.artist : "") || "",
        artwork: track ? track.artwork_url || "" : "",
        ext: sub.ext || "",
      });
    });
  });

  // Missing file recovery button handler (parent row badge & subitem status)
  tbody.querySelectorAll(".btn-recover-track").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const tid = Number(btn.dataset.id);
      if (tid) openRecoveryModal(tid);
    });
  });

  // Click on Artist column -> open ID3 Tag Editor modal
  tbody.querySelectorAll("td.col-artist.artist-editable").forEach((cell) => {
    cell.addEventListener("click", (e) => {
      e.stopPropagation();
      const targetType = cell.dataset.tagType;
      const targetId = Number(cell.dataset.tagId);
      if (targetType && targetId) {
        openTagModal(targetType, targetId);
      }
    });
  });

  // Expand/collapse subitems toggle
  tbody.querySelectorAll(".rb-expand-btn").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const tid = Number(btn.dataset.id);
      if (state.expandedTrackIds.has(tid)) {
        state.expandedTrackIds.delete(tid);
      } else {
        state.expandedTrackIds.add(tid);
      }
      renderTracks();
    });
  });

  // Multi-select buttons on parent rows and subitems
  tbody.querySelectorAll(".btn-select-track").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const tid = Number(btn.dataset.id);
      if (tid) toggleTrackSelection(tid, e.shiftKey);
    });
  });

  tbody.querySelectorAll(".btn-select-subfile").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const fid = Number(btn.dataset.fileId);
      if (fid) toggleFileSelection(fid);
    });
  });

  // Row selection highlight + Ctrl/Shift multi-select + Double-click play + Drag-and-Drop onto Playlists
  tbody.querySelectorAll("tr[data-track-id]").forEach((tr) => {
    const tid = Number(tr.dataset.trackId);
    tr.addEventListener("click", (e) => {
      if (e.target.closest("button, select, a")) return;
      if (e.ctrlKey || e.metaKey || e.shiftKey) {
        if (!tr.classList.contains("is-deleted")) {
          toggleTrackSelection(tid, e.shiftKey);
        }
        return;
      }
      state.selectedRowId = tid;
      tbody.querySelectorAll("tr.is-selected").forEach((el) => el.classList.remove("is-selected"));
      tr.classList.add("is-selected");
    });
    tr.addEventListener("dblclick", (e) => {
      if (e.target.closest("button, select, a, .artist-editable")) return;
      const playBtn = tr.querySelector(".btn-play-track");
      if (playBtn) playBtn.click();
    });
    tr.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      state.selectedRowId = tid;
      tbody.querySelectorAll("tr.is-selected").forEach((el) => el.classList.remove("is-selected"));
      tr.classList.add("is-selected");
      openRowContextMenu(e.clientX, e.clientY, "track", tid, tr);
    });
    tr.addEventListener("dragstart", (e) => {
      tr.classList.add("is-dragging");
      if (e.dataTransfer) {
        const multiCount = getMultiSelectionCount();
        if (state.selectedTrackIds.has(tid) && multiCount > 1) {
          e.dataTransfer.setData(
            "text/plain",
            "multi:" +
              JSON.stringify({
                trackIds: Array.from(state.selectedTrackIds),
                fileIds: Array.from(state.selectedFileIds),
              })
          );
          attachCustomDragGhost(e, `${multiCount} items verplaatsen`);
        } else {
          e.dataTransfer.setData("text/plain", `track:${tid}`);
        }
        e.dataTransfer.effectAllowed = "move";
      }
    });
    tr.addEventListener("dragend", () => {
      tr.classList.remove("is-dragging");
    });
  });

  // Drag-and-Drop, double-click play & multi-select for individual subitem files
  tbody.querySelectorAll("tr[data-file-id]").forEach((tr) => {
    const fid = Number(tr.dataset.fileId);
    tr.addEventListener("click", (e) => {
      if (e.target.closest("button, select, a")) return;
      if ((e.ctrlKey || e.metaKey) && !tr.classList.contains("is-deleted")) {
        toggleFileSelection(fid);
      }
    });
    tr.addEventListener("dblclick", (e) => {
      if (e.target.closest("button, select, a, .artist-editable")) return;
      const playBtn = tr.querySelector(".btn-play-subfile");
      if (playBtn) playBtn.click();
    });
    tr.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      openRowContextMenu(e.clientX, e.clientY, "file", fid, tr);
    });
    tr.addEventListener("dragstart", (e) => {
      tr.classList.add("is-dragging");
      if (e.dataTransfer) {
        const multiCount = getMultiSelectionCount();
        if (state.selectedFileIds.has(fid) && multiCount > 1) {
          e.dataTransfer.setData(
            "text/plain",
            "multi:" +
              JSON.stringify({
                trackIds: Array.from(state.selectedTrackIds),
                fileIds: Array.from(state.selectedFileIds),
              })
          );
          attachCustomDragGhost(e, `${multiCount} items verplaatsen`);
        } else {
          e.dataTransfer.setData("text/plain", `file:${fid}`);
        }
        e.dataTransfer.effectAllowed = "move";
      }
    });
    tr.addEventListener("dragend", () => {
      tr.classList.remove("is-dragging");
    });
  });

  syncSelectionUI();

  tbody.querySelectorAll(".status-select").forEach((sel) => {
    sel.addEventListener("change", async () => {
      const id = Number(sel.dataset.id);
      const newStatus = sel.value;
      try {
        if (newStatus === "verwijderd") {
          const res = await api(`/api/tracks/${id}/delete`, { method: "POST" });
          showToast(res.message || "Track verwijderd.", "info");
        } else {
          await api(`/api/tracks/${id}`, {
            method: "PATCH",
            body: JSON.stringify({ status: newStatus }),
          });
        }
        await refreshAll();
      } catch (err) {
        showToast(`Status bijwerken mislukt: ${err.message}`, "error");
      }
    });
  });

  tbody.querySelectorAll(".btn-open-link").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.dataset.id);
      const url = btn.dataset.url;
      await activateAndOpenTrack(id, url);
    });
  });

  tbody.querySelectorAll(".btn-direct-dl").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (state.activeBrowserDownloads.length > 0) {
        const curName = state.activeBrowserDownloads[0].name || "een bestand";
        showToast(
          `Er loopt al een download (${curName}). Wacht even tot deze klaar is voordat je een nieuwe start.`,
          "error"
        );
        return;
      }
      const id = Number(btn.dataset.id);
      btn.disabled = true;
      btn.textContent = "...";
      try {
        const res = await api(`/api/tracks/${id}/direct-download`, { method: "POST" });
        showToast(res.message, "success");
        await refreshAll();
      } catch (err) {
        showToast(err.message, "error");
        btn.disabled = false;
        btn.textContent = "DL";
      }
    });
  });
}

async function activateAndOpenTrack(trackId, url) {
  if (state.activeBrowserDownloads.length > 0) {
    const curName = state.activeBrowserDownloads[0].name || "een bestand";
    showToast(
      `Er loopt al een download (${curName}). Wacht even tot deze klaar is voordat je een nieuwe start.`,
      "error"
    );
    return;
  }
  try {
    state.selectedRowId = trackId;
    const res = await api("/api/business-browser/open", {
      method: "POST",
      body: JSON.stringify({ track_id: trackId, url: url }),
    });
    state.activeTrackId = trackId;
    showToast(res.message || "Geopend in Download-browser.", "info");
    await pollWatcher();
    renderTracks();
  } catch (err) {
    showToast(err.message, "error");
  }
}

// ---------- Scanner Polling & Actions ----------

async function pollScanner() {
  try {
    const s = await api("/api/scanner/status");
    const pill = document.getElementById("scannerStatusPill");
    const btnStop = document.getElementById("btnStopScan");
    const progressWrap = document.getElementById("scanProgressWrap");
    const progressBar = document.getElementById("scanProgressBar");
    const progressText = document.getElementById("scanProgressText");
    const progressCounts = document.getElementById("scanProgressCounts");

    const isRunning = s.status === "running" || s.status === "opening" || s.status === "stopping";
    pill.textContent =
      s.status === "running"
        ? "Scannen..."
        : s.status === "opening"
        ? "Openen..."
        : s.status === "stopping"
        ? "Stoppen..."
        : s.status === "error"
        ? "Fout"
        : s.browser_open
        ? "Preview open"
        : "Klaar";

    pill.className = `rb-status-tag ${isRunning ? "running" : s.status === "error" ? "error" : ""}`;
    btnStop.classList.toggle("hidden", !isRunning);
    document.getElementById("btnCloseBrowser").classList.toggle("hidden", !s.browser_open);

    if (isRunning && s.total > 0) {
      progressWrap.classList.remove("hidden");
      const pct = Math.min(100, Math.round((s.current / s.total) * 100));
      progressBar.style.width = `${pct}%`;
      progressText.textContent = s.message || "";
      progressCounts.textContent = `${s.current}/${s.total}`;
    } else {
      progressWrap.classList.add("hidden");
    }

    document.getElementById("scannerLogLast").textContent = s.message || "Klaar";
    const logsBox = document.getElementById("scannerLogs");
    logsBox.innerHTML = (s.logs || [])
      .slice(-40)
      .reverse()
      .map(
        (l) =>
          `<div class="log-line ${escapeHtml(l.level)}"><span class="log-time">[${escapeHtml(l.time)}]</span>${escapeHtml(l.message)}</div>`
      )
      .join("");

    if (isRunning || state.scannerWasRunning) {
      await refreshAll();
    }
    state.scannerWasRunning = isRunning;
  } catch (err) {
    console.error("Scanner poll error:", err);
  }
}

// ---------- Watcher Polling ----------

async function pollWatcher() {
  try {
    const w = await api("/api/watcher/status");
    const dot = document.getElementById("watcherDot");
    const dirLabel = document.getElementById("watcherDirLabel");
    const activeBox = document.getElementById("activeTrackDisplay");
    const btnClear = document.getElementById("btnClearActive");

    dot.className = `rb-led ${w.running ? "online" : ""}`;
    dirLabel.textContent = w.running ? w.watched_dir : "Uitgeschakeld";

    const prevOpenKey = state.openTrackIds.join(",");
    state.activeTrackId = w.active_track_id || null;
    state.openTrackIds = w.open_track_ids || [];
    state.openTracks = w.open_tracks || [];
    const newOpenKey = state.openTrackIds.join(",");

    if (state.openTracks.length > 0) {
      activeBox.innerHTML = state.openTracks
        .map((t) => {
          const reopenUrl = t.decoded_url || t.track_url || "";
          const fullLabel = `${t.artist ? `${t.artist} - ` : ""}${t.title || `#${t.id}`}`;
          return `
          <span class="rb-open-chip">
            <button type="button" class="rb-open-chip-link btn-reopen-open" data-id="${t.id}" data-url="${escapeHtml(reopenUrl)}" title="Klik om opnieuw te openen: ${escapeHtml(fullLabel)}">${escapeHtml(t.title || `#${t.id}`)}</button>
            <button type="button" class="btn-remove-open" data-id="${t.id}" title="Uit lijst halen">&times;</button>
          </span>
        `;
        })
        .join("");

      activeBox.querySelectorAll(".btn-reopen-open").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const tid = Number(btn.dataset.id);
          const url = btn.dataset.url || "";
          if (tid && url) {
            await activateAndOpenTrack(tid, url);
          }
        });
      });

      activeBox.querySelectorAll(".btn-remove-open").forEach((btn) => {
        btn.addEventListener("click", async (e) => {
          e.stopPropagation();
          const tid = Number(btn.dataset.id);
          await api(`/api/watcher/open-tracks/${tid}`, { method: "DELETE" });
          await pollWatcher();
          renderTracks();
        });
      });
      btnClear.classList.remove("hidden");
    } else {
      activeBox.innerHTML = `<span class="rb-subbar-muted">Geen open downloads</span>`;
      btnClear.classList.add("hidden");
    }

    const latestEventId =
      w.events && w.events.length > 0 ? Number(w.events[0].id || 0) : 0;
    const noticeTs = w.last_notice ? Number(w.last_notice.timestamp || 0) : 0;

    if (!state.watcherInitialized) {
      state.watcherInitialized = true;
      state.lastNoticeTs = noticeTs;
      state.lastEventId = latestEventId;
    } else {
      let needsRefresh = false;

      if (w.last_notice && noticeTs > state.lastNoticeTs) {
        state.lastNoticeTs = noticeTs;
        showToast(w.last_notice.message, w.last_notice.ok ? "success" : "error");
        needsRefresh = true;
      }

      if (latestEventId > state.lastEventId) {
        state.lastEventId = latestEventId;
        needsRefresh = true;
      }

      if (prevOpenKey !== newOpenKey) {
        needsRefresh = true;
      }

      if (needsRefresh) {
        await refreshAll();
      }
    }

    // Live Active Browser Downloads bar
    const activeDlWrap = document.getElementById("activeDownloadsWrap");
    const activeDlTitle = document.getElementById("activeDownloadsTitle");
    const activeDlList = document.getElementById("activeDownloadsList");
    const browserDls = Array.isArray(w.active_browser_downloads) ? w.active_browser_downloads : [];
    state.activeBrowserDownloads = browserDls;
    if (browserDls.length > 0) {
      activeDlWrap.classList.remove("hidden");
      activeDlTitle.textContent = `ACTIEVE DOWNLOADS IN BROWSER (${browserDls.length})`;
      activeDlList.innerHTML = browserDls
        .map((d) => {
          const recMb = ((Number(d.bytes_received) || 0) / (1024 * 1024)).toFixed(1);
          const hasTotal = Number(d.total_bytes) > 0;
          const totMb = hasTotal ? (Number(d.total_bytes) / (1024 * 1024)).toFixed(1) : "";
          const pct = hasTotal && typeof d.percent === "number" ? d.percent : null;
          const metaTxt = d.paused
            ? `${recMb} MB (gepauzeerd)`
            : hasTotal
            ? `${recMb} / ${totMb} MB (${pct}%)`
            : `${recMb} MB`;
          const fillClass = pct === null ? "rb-active-dl-fill is-indeterminate" : "rb-active-dl-fill";
          const fillStyle = pct !== null ? `style="width: ${pct}%"` : "";
          return `
            <div class="rb-active-dl-item">
              <span class="rb-active-dl-name" title="${escapeHtml(d.filename || d.name)}">${escapeHtml(d.name || "Download")}</span>
              <div class="rb-active-dl-track"><div class="${fillClass}" ${fillStyle}></div></div>
              <span class="rb-active-dl-meta">${escapeHtml(metaTxt)}</span>
            </div>
          `;
        })
        .join("");
    } else {
      activeDlWrap.classList.add("hidden");
      activeDlList.innerHTML = "";
    }

    // Unmatched files bar
    const unmatchedWrap = document.getElementById("unmatchedWrap");
    const unmatchedList = document.getElementById("unmatchedList");
    const files = w.unmatched_files || [];
    if (files.length > 0) {
      unmatchedWrap.classList.remove("hidden");
      const openOptionsHtml = state.openTracks
        .map(
          (t) =>
            `<option value="${t.id}">${escapeHtml(t.artist ? `${t.artist} - ` : "")}${escapeHtml(t.title || `#${t.id}`)}</option>`
        )
        .join("");

      unmatchedList.innerHTML = files
        .map(
          (f) => `
          <div class="unmatched-item">
            <span><strong>${escapeHtml(f.name)}</strong> (${f.size_mb} MB)</span>
            ${
              state.openTracks.length > 1
                ? `<select class="rb-select unmatched-track-select">${openOptionsHtml}</select>`
                : ""
            }
            <button class="rb-btn rb-btn-blue rb-btn-xs btn-link-unmatched" data-path="${escapeHtml(f.path)}">Koppel</button>
          </div>
        `
        )
        .join("");

      unmatchedList.querySelectorAll(".btn-link-unmatched").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const itemEl = btn.closest(".unmatched-item");
          const sel = itemEl ? itemEl.querySelector(".unmatched-track-select") : null;
          const targetTrackId = sel ? Number(sel.value) : state.activeTrackId;
          if (!targetTrackId) {
            showToast("Open eerst een track met 'Open'.", "error");
            return;
          }
          try {
            const res = await api("/api/watcher/link-file", {
              method: "POST",
              body: JSON.stringify({
                file_path: btn.dataset.path,
                track_id: targetTrackId,
              }),
            });
            showToast(res.message, "success");
            await refreshAll();
            await pollWatcher();
          } catch (err) {
            showToast(err.message, "error");
          }
        });
      });
    } else {
      unmatchedWrap.classList.add("hidden");
    }

    try {
      const biz = await api("/api/business-browser/status");
      document
        .getElementById("btnCloseBusinessBrowser")
        .classList.toggle("hidden", !biz.browser_open);
    } catch (_err) {}
  } catch (err) {
    console.error("Watcher poll error:", err);
  }
}

// ---------- Rekordbox Audio Player Deck ----------

function formatAudioTime(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return "00:00";
  const total = Math.floor(seconds);
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

function updateSeekFill(slider) {
  const pct = Number(slider.max) > 0 ? (Number(slider.value) / Number(slider.max)) * 100 : 0;
  slider.style.background = `linear-gradient(90deg, #0b75ff ${pct}%, #2b2b2b ${pct}%)`;
}

function syncPlayerUI() {
  const audio = document.getElementById("audioPlayer");
  const btnPlay = document.getElementById("btnPlayerPlay");
  const btnStop = document.getElementById("btnPlayerStop");
  const iconPlay = document.getElementById("iconPlay");
  const iconPause = document.getElementById("iconPause");
  const seek = document.getElementById("playerSeek");
  const hasTrack = Boolean(state.player.url);
  const playing = hasTrack && !audio.paused && !audio.ended;

  btnPlay.disabled = !hasTrack;
  btnStop.disabled = !hasTrack;
  seek.disabled = !hasTrack;
  btnPlay.classList.toggle("is-playing", playing);
  iconPlay.classList.toggle("hidden", playing);
  iconPause.classList.toggle("hidden", !playing);
}

function playAudioItem(item) {
  const audio = document.getElementById("audioPlayer");
  const seek = document.getElementById("playerSeek");

  // Clicking play on the currently loaded item toggles Play / Pause
  if (state.player.key === item.key && state.player.url === item.url) {
    if (audio.paused) {
      audio.play().catch((err) => showToast(`Afspelen mislukt: ${err.message}`, "error"));
    } else {
      audio.pause();
    }
    syncPlayerUI();
    renderTracks();
    return;
  }

  state.player.key = item.key;
  state.player.url = item.url;
  state.player.title = item.title || "";
  state.player.artist = item.artist || "";
  state.player.artwork = item.artwork || "";
  state.player.ext = (item.ext || "").toLowerCase();

  document.getElementById("playerTitle").textContent = state.player.title || "Track";
  document.getElementById("playerArtist").textContent = state.player.artist || "—";

  const artBox = document.getElementById("playerArt");
  artBox.innerHTML = state.player.artwork
    ? `<img src="${escapeHtml(state.player.artwork)}" alt="" />`
    : "SC";

  const extBadge = document.getElementById("playerExtBadge");
  if (state.player.ext) {
    extBadge.textContent = state.player.ext.toUpperCase();
    extBadge.className = `rb-ext-badge ext-${state.player.ext}`;
  } else {
    extBadge.className = "rb-ext-badge hidden";
  }

  document.getElementById("playerTimeCur").textContent = "00:00";
  document.getElementById("playerTimeTot").textContent = "00:00";
  seek.value = "0";
  updateSeekFill(seek);

  audio.src = item.url;
  audio.load();
  audio.play().catch((err) => showToast(`Kon audio niet afspelen: ${err.message}`, "error"));
  syncPlayerUI();
  renderTracks();
}

function stopAudioPlayer() {
  const audio = document.getElementById("audioPlayer");
  const seek = document.getElementById("playerSeek");
  audio.pause();
  try {
    audio.currentTime = 0;
  } catch (_err) {}
  seek.value = "0";
  updateSeekFill(seek);
  document.getElementById("playerTimeCur").textContent = "00:00";
  syncPlayerUI();
  renderTracks();
}

function initAudioPlayer() {
  const audio = document.getElementById("audioPlayer");
  const btnPlay = document.getElementById("btnPlayerPlay");
  const btnStop = document.getElementById("btnPlayerStop");
  const seek = document.getElementById("playerSeek");
  const volSlider = document.getElementById("playerVolume");
  const btnMute = document.getElementById("btnPlayerMute");
  const iconVolOn = document.getElementById("iconVolOn");
  const iconVolOff = document.getElementById("iconVolOff");

  let savedVol = 85;
  try {
    const v = Number(localStorage.getItem(VOLUME_STORAGE_KEY));
    if (Number.isFinite(v) && v >= 0 && v <= 100) savedVol = v;
  } catch (_err) {}
  volSlider.value = String(savedVol);
  audio.volume = savedVol / 100;
  updateSeekFill(volSlider);

  function syncVolIcons() {
    const muted = audio.muted || audio.volume === 0;
    iconVolOn.classList.toggle("hidden", muted);
    iconVolOff.classList.toggle("hidden", !muted);
  }
  syncVolIcons();

  btnPlay.addEventListener("click", () => {
    if (!state.player.url) return;
    if (audio.paused) {
      audio.play().catch((err) => showToast(`Afspelen mislukt: ${err.message}`, "error"));
    } else {
      audio.pause();
    }
  });

  btnStop.addEventListener("click", stopAudioPlayer);

  // Draggable timeline scrubbing
  seek.addEventListener("pointerdown", () => {
    state.player.isSeeking = true;
  });
  seek.addEventListener("mousedown", () => {
    state.player.isSeeking = true;
  });
  seek.addEventListener("input", () => {
    state.player.isSeeking = true;
    updateSeekFill(seek);
    if (Number.isFinite(audio.duration) && audio.duration > 0) {
      const targetTime = (Number(seek.value) / Number(seek.max)) * audio.duration;
      document.getElementById("playerTimeCur").textContent = formatAudioTime(targetTime);
    }
  });
  const commitSeek = () => {
    if (Number.isFinite(audio.duration) && audio.duration > 0) {
      const targetTime = (Number(seek.value) / Number(seek.max)) * audio.duration;
      audio.currentTime = targetTime;
    }
    state.player.isSeeking = false;
  };
  seek.addEventListener("change", commitSeek);
  seek.addEventListener("pointerup", commitSeek);
  seek.addEventListener("mouseup", commitSeek);

  volSlider.addEventListener("input", () => {
    const val = Number(volSlider.value);
    audio.muted = false;
    audio.volume = val / 100;
    updateSeekFill(volSlider);
    syncVolIcons();
    try {
      localStorage.setItem(VOLUME_STORAGE_KEY, String(val));
    } catch (_err) {}
  });

  btnMute.addEventListener("click", () => {
    audio.muted = !audio.muted;
    syncVolIcons();
  });

  audio.addEventListener("loadedmetadata", () => {
    document.getElementById("playerTimeTot").textContent = formatAudioTime(audio.duration);
    syncPlayerUI();
  });

  audio.addEventListener("timeupdate", () => {
    if (state.player.isSeeking) return;
    if (Number.isFinite(audio.duration) && audio.duration > 0) {
      const val = Math.round((audio.currentTime / audio.duration) * Number(seek.max));
      seek.value = String(val);
      updateSeekFill(seek);
      document.getElementById("playerTimeCur").textContent = formatAudioTime(audio.currentTime);
      document.getElementById("playerTimeTot").textContent = formatAudioTime(audio.duration);
    }
  });

  audio.addEventListener("play", () => {
    syncPlayerUI();
    renderTracks();
  });
  audio.addEventListener("pause", () => {
    syncPlayerUI();
    renderTracks();
  });
  audio.addEventListener("ended", () => {
    seek.value = "0";
    updateSeekFill(seek);
    document.getElementById("playerTimeCur").textContent = "00:00";
    syncPlayerUI();
    renderTracks();
  });
  audio.addEventListener("error", () => {
    showToast("Dit audiobestand kan niet door de browser worden afgespeeld.", "error");
    syncPlayerUI();
  });

  // Spacebar shortcut for Play/Pause when not typing in an input
  document.addEventListener("keydown", (e) => {
    if (e.code !== "Space" || !state.player.url) return;
    const tag = (document.activeElement && document.activeElement.tagName) || "";
    if (["INPUT", "TEXTAREA", "SELECT", "BUTTON"].includes(tag)) return;
    e.preventDefault();
    if (audio.paused) {
      audio.play().catch(() => {});
    } else {
      audio.pause();
    }
  });

  updateSeekFill(seek);
  syncPlayerUI();
}

// ---------- Preferences Modal (Rekordbox Tabs) ----------

async function loadSettingsCache() {
  try {
    state.settings = await api("/api/settings");
    const cfg = await api("/api/autofill-config");
    const extDir = document.getElementById("autofillExtDir");
    if (extDir && cfg.extension_dir) extDir.textContent = cfg.extension_dir;
    if (state.settings.check_updates_on_start !== "false") {
      checkForGithubUpdates(false);
    }
  } catch (_err) {}
}

async function checkForGithubUpdates(manual = false) {
  const badge = document.getElementById("btnUpdateBadge");
  const statusEl = document.getElementById("updateCheckStatus");
  const btn = document.getElementById("btnCheckUpdatesNow");
  if (manual && btn) btn.disabled = true;
  if (manual && statusEl) statusEl.textContent = "Controleren op GitHub...";

  try {
    const res = await api(`/api/updates/check${manual ? "?force=true" : ""}`);
    if (!res.ok) {
      if (manual && statusEl) statusEl.textContent = res.error || "Controle mislukt.";
      if (manual) showToast(res.error || "Kon niet op updates controleren.", "error");
      return;
    }

    if (res.update_available) {
      if (badge) {
        badge.href = res.release_url || `https://github.com/${res.repo}/releases`;
        badge.textContent = `Update v${res.latest_version}`;
        badge.title = `Nieuwe versie beschikbaar: ${res.release_name || "v" + res.latest_version} (jij draait v${res.current_version}) — klik om te openen op GitHub`;
        badge.classList.remove("hidden");
      }
      const msg = `Nieuwe versie beschikbaar op GitHub: v${res.latest_version} (huidige versie: v${res.current_version}).`;
      if (statusEl) statusEl.textContent = msg;
      showToast(msg, "success");
    } else {
      if (badge) badge.classList.add("hidden");
      const msg = `Je draait de nieuwste versie (v${res.current_version}).`;
      if (statusEl) statusEl.textContent = msg;
      if (manual) showToast(msg, "info");
    }
  } catch (err) {
    if (manual && statusEl) statusEl.textContent = `Fout: ${err.message}`;
    if (manual) showToast(`Update-controle mislukt: ${err.message}`, "error");
  } finally {
    if (manual && btn) btn.disabled = false;
  }
}

function switchPrefTab(tabName) {
  document.querySelectorAll(".rb-prefs-nav-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.prefTab === tabName);
  });
  document.querySelectorAll(".rb-pref-pane").forEach((pane) => {
    pane.classList.toggle("active", pane.dataset.prefPane === tabName);
  });
}

async function openSettingsModal() {
  try {
    const s = await api("/api/settings");
    state.settings = s;
    document.getElementById("setDownloadsDir").value = s.downloads_dir || "";
    document.getElementById("setMusicDir").value = s.music_dir || "";
    document.getElementById("setArchiveDeletedFiles").checked = s.archive_deleted_files !== "false";
    document.getElementById("setArchiveDir").value = s.archive_dir || "";
    document.getElementById("setWatcherEnabled").checked = s.watcher_enabled === "true";
    document.getElementById("setAutoOrganize").checked = s.auto_organize === "true";
    document.getElementById("setAutoExtractZips").checked = s.auto_extract_zips !== "false";
    document.getElementById("setFlattenMusicDir").checked = s.flatten_music_dir !== "false";
    document.getElementById("setPreferredFormat").value = s.preferred_audio_format || "wav";
    document.getElementById("setAutoTagAudio").checked = s.auto_tag_audio !== "false";

    document.getElementById("setAutofillName").value = s.autofill_name || "";
    document.getElementById("setAutofillEmail").value = s.autofill_email || "";
    document.getElementById("setAutofillComment").value = s.autofill_comment || "";
    document.getElementById("setAutofillEnabled").checked = s.autofill_enabled !== "false";
    document.getElementById("setMuteBusinessBrowser").checked = s.mute_business_browser !== "false";
    document.getElementById("setAutoClosePopupTabs").checked = s.auto_close_popup_tabs !== "false";
    document.getElementById("setAutoClosePopupSeconds").value = s.auto_close_popup_seconds || "10";
    document.getElementById("setAutoCloseDownloadTab").checked = s.auto_close_download_tab !== "false";
    document.getElementById("setMinimizeOnDownload").checked = s.minimize_browser_on_download !== "false";
    document.getElementById("setHighlightButtons").checked = s.highlight_buttons !== "false";
    document.getElementById("setFocusAuthTab").checked = s.focus_auth_tab !== "false";
    document.getElementById("setBlockDuplicateDownloads").checked = s.block_duplicate_downloads !== "false";

    document.getElementById("setScanOpenTrackPages").checked = s.scan_open_track_pages !== "false";
    document.getElementById("setDelayMs").value = s.scan_delay_ms || "1200";
    document.getElementById("setCheckUpdatesOnStart").checked = s.check_updates_on_start !== "false";
    document.getElementById("settingsModal").classList.remove("hidden");
  } catch (err) {
    showToast(`Instellingen laden mislukt: ${err.message}`, "error");
  }
}

function closeSettingsModal() {
  document.getElementById("settingsModal").classList.add("hidden");
}

// ---------- ID3 / Audio Tag Editor Modal ----------

async function openTagModal(targetType, targetId) {
  try {
    const endpoint =
      targetType === "file" ? `/api/tags/file/${targetId}` : `/api/tags/track/${targetId}`;
    const data = await api(endpoint);

    state.tagEditor = {
      targetType,
      targetId,
      trackId: data.track_id || (targetType === "track" ? targetId : null),
      hasFile: Boolean(data.has_file),
      parsedArtist: (data.parsed_from_filename && data.parsed_from_filename.artist) || "",
      parsedTitle: (data.parsed_from_filename && data.parsed_from_filename.title) || "",
    };

    const badge = document.getElementById("tagExtBadge");
    const filenameEl = document.getElementById("tagFilename");
    const noticeEl = document.getElementById("tagFileNotice");
    const metaGrid = document.getElementById("tagAudioMetaGrid");
    const renameRow = document.getElementById("tagRenameRow");
    const renameChk = document.getElementById("tagRenameFile");
    const formatHint = document.getElementById("tagFormatHint");

    const ext = (data.ext || "").toLowerCase();
    badge.className = `rb-ext-badge ${ext ? `ext-${ext}` : ""}`;
    badge.textContent = data.has_file && ext ? ext.toUpperCase() : "DB";

    noticeEl.classList.remove("is-warn");
    if (data.has_file) {
      filenameEl.textContent = data.filename || data.file_path || "Audiobestand";
      filenameEl.title = data.file_path || "";
      noticeEl.textContent = "Schrijft direct naar de ID3/audiotags in dit bestand en werkt het overzicht bij.";
      formatHint.textContent = `${ext.toUpperCase()} — directe tag-schrijver`;
    } else if (data.is_multi_file) {
      filenameEl.textContent = `Pakket (${data.file_count} audiobestanden)`;
      filenameEl.title = "";
      noticeEl.textContent =
        "Past hoofdtitel & artiest aan. Klap de track open en klik op de artiest van een subitem om per bestand ID3-tags te bewerken.";
      noticeEl.classList.add("is-warn");
      formatHint.textContent = "Alleen collectie-metadata";
    } else {
      filenameEl.textContent = "Nog geen lokaal audiobestand";
      filenameEl.title = "";
      noticeEl.textContent = "Werkt artiest en titel bij in je collectie (download eerst voor ID3-bestandstags).";
      formatHint.textContent = "Alleen collectie-metadata";
    }

    const tags = data.tags || {};
    document.getElementById("tagArtist").value = tags.artist || "";
    document.getElementById("tagTitle").value = tags.title || "";
    document.getElementById("tagAlbum").value = tags.album || "";
    document.getElementById("tagGenre").value = tags.genre || "";
    document.getElementById("tagBpm").value = tags.bpm || "";
    document.getElementById("tagKey").value = tags.key || "";
    document.getElementById("tagYear").value = tags.year || "";
    document.getElementById("tagComment").value = tags.comment || "";
    renameChk.checked = false;

    const audioInputs = ["tagAlbum", "tagGenre", "tagBpm", "tagKey", "tagYear", "tagComment"];
    audioInputs.forEach((id) => {
      document.getElementById(id).disabled = !data.has_file;
    });
    metaGrid.classList.toggle("is-disabled", !data.has_file);
    renameRow.classList.toggle("hidden", !data.has_file);

    const parseHint = document.getElementById("tagParseHint");
    const btnFromFile = document.getElementById("btnTagFromFilename");
    if (state.tagEditor.parsedArtist || state.tagEditor.parsedTitle) {
      parseHint.textContent = `${state.tagEditor.parsedArtist || "?"} — ${state.tagEditor.parsedTitle || "?"}`;
      parseHint.title = parseHint.textContent;
      btnFromFile.disabled = false;
    } else {
      parseHint.textContent = "";
      parseHint.title = "";
      btnFromFile.disabled = true;
    }

    document.getElementById("tagModal").classList.remove("hidden");
    const artistInput = document.getElementById("tagArtist");
    artistInput.focus();
    artistInput.select();
  } catch (err) {
    showToast(`Tags laden mislukt: ${err.message}`, "error");
  }
}

function closeTagModal() {
  document.getElementById("tagModal").classList.add("hidden");
}

// ---------- Row Right-Click Context Menu ----------

function closeRowContextMenu() {
  const menu = document.getElementById("rowContextMenu");
  if (menu) menu.classList.add("hidden");
}

// ---------- Per-Playlist Column Visibility & Resize ----------

function getActiveLayoutKey() {
  return state.selectedPlaylistId !== null ? `pl_${state.selectedPlaylistId}` : "import";
}

function getActiveViewDisplayName() {
  if (state.selectedPlaylistId === null) return "Import";
  const pl = state.playlists.find((p) => p.id === state.selectedPlaylistId);
  return pl ? pl.name : `Playlist #${state.selectedPlaylistId}`;
}

function loadColumnLayoutsFromStorage() {
  try {
    const raw = localStorage.getItem(COLUMN_LAYOUT_STORAGE_KEY);
    if (!raw) return;
    const parsed = JSON.parse(raw);
    if (parsed && typeof parsed === "object") {
      state.columnLayouts = parsed;
    }
  } catch (_err) {}
}

function saveColumnLayoutsToStorage() {
  try {
    localStorage.setItem(COLUMN_LAYOUT_STORAGE_KEY, JSON.stringify(state.columnLayouts));
  } catch (_err) {}
}

function getActiveColumnLayout() {
  const key = getActiveLayoutKey();
  if (!state.columnLayouts[key] || typeof state.columnLayouts[key] !== "object") {
    state.columnLayouts[key] = { hidden: [], widths: {} };
  }
  const entry = state.columnLayouts[key];
  const validKeys = new Set(TABLE_COLUMNS.map((c) => c.key));
  if (!Array.isArray(entry.hidden)) entry.hidden = [];
  else entry.hidden = entry.hidden.filter((k) => validKeys.has(k));
  if (!entry.widths || typeof entry.widths !== "object") entry.widths = {};
  return entry;
}

function applyColumnLayout() {
  const layout = getActiveColumnLayout();
  const hiddenSet = new Set(layout.hidden);

  // Keep at least 1 column visible
  if (hiddenSet.size >= TABLE_COLUMNS.length) {
    hiddenSet.delete("title");
    layout.hidden = Array.from(hiddenSet);
  }

  // Apply hidden CSS rules via a single dynamic <style> element so live table re-renders stay flicker-free
  let styleEl = document.querySelector("#dynamicColStyles");
  if (!styleEl) {
    styleEl = document.createElement("style");
    styleEl.id = "dynamicColStyles";
    document.head.appendChild(styleEl);
  }
  styleEl.textContent = Array.from(hiddenSet)
    .map((k) => `#tracksTable [data-col="${k}"] { display: none !important; }`)
    .join("\n");

  const table = document.getElementById("tracksTable");
  const colgroup = document.getElementById("tracksColGroup");
  if (!table || !colgroup) return;

  const hasCustomWidths = Object.keys(layout.widths).length > 0;
  let totalVisiblePx = 0;
  let visibleCount = 0;

  TABLE_COLUMNS.forEach((colDef) => {
    const colEl = colgroup.querySelector(`col[data-col="${colDef.key}"]`);
    if (!colEl) return;
    if (hiddenSet.has(colDef.key)) {
      colEl.style.width = "";
      return;
    }
    visibleCount += 1;
    const savedW = Number(layout.widths[colDef.key]);
    if (hasCustomWidths) {
      const w = Number.isFinite(savedW) && savedW >= colDef.minWidth ? Math.round(savedW) : colDef.defaultWidth;
      colEl.style.width = `${w}px`;
      totalVisiblePx += w;
    } else if (colDef.flex) {
      colEl.style.width = "";
    } else {
      colEl.style.width = `${colDef.defaultWidth}px`;
    }
  });

  if (hasCustomWidths && totalVisiblePx > 0) {
    table.style.width = `${totalVisiblePx}px`;
  } else {
    table.style.width = "100%";
  }

  const emptyCell = table.querySelector(".rb-empty-cell");
  if (emptyCell) {
    emptyCell.setAttribute("colspan", String(Math.max(1, visibleCount)));
  }
}

function snapshotCurrentColumnWidths(layout) {
  const thead = document.getElementById("tracksTableHead");
  if (!thead) return;
  const hiddenSet = new Set(layout.hidden);
  TABLE_COLUMNS.forEach((colDef) => {
    if (hiddenSet.has(colDef.key)) return;
    if (Number.isFinite(Number(layout.widths[colDef.key]))) return;
    const th = thead.querySelector(`th[data-col="${colDef.key}"]`);
    if (th) {
      const measured = Math.round(th.getBoundingClientRect().width);
      layout.widths[colDef.key] = Math.max(colDef.minWidth, measured || colDef.defaultWidth);
    } else {
      layout.widths[colDef.key] = colDef.defaultWidth;
    }
  });
}

function initColumnResizers() {
  const thead = document.getElementById("tracksTableHead");
  if (!thead) return;

  thead.querySelectorAll("th[data-col]").forEach((th) => {
    const colKey = th.dataset.col;
    const colDef = TABLE_COLUMNS.find((c) => c.key === colKey);
    if (!colDef) return;

    const handle = document.createElement("span");
    handle.className = "rb-col-resizer";
    handle.title = "Sleep om kolombreedte aan te passen (dubbelklik voor standaard)";
    th.appendChild(handle);

    handle.addEventListener("click", (e) => e.stopPropagation());
    handle.addEventListener("dblclick", (e) => {
      e.stopPropagation();
      const layout = getActiveColumnLayout();
      delete layout.widths[colKey];
      saveColumnLayoutsToStorage();
      applyColumnLayout();
    });

    handle.addEventListener("mousedown", (e) => {
      if (e.button !== 0) return;
      e.preventDefault();
      e.stopPropagation();
      closeColumnContextMenu();
      closeRowContextMenu();

      const layout = getActiveColumnLayout();
      snapshotCurrentColumnWidths(layout);

      const startX = e.clientX;
      const startW = Number(layout.widths[colKey]) || Math.round(th.getBoundingClientRect().width) || colDef.defaultWidth;

      document.body.classList.add("is-col-resizing");
      handle.classList.add("is-resizing");

      const onMove = (ev) => {
        const nextW = Math.max(colDef.minWidth, Math.min(900, Math.round(startW + (ev.clientX - startX))));
        layout.widths[colKey] = nextW;
        applyColumnLayout();
      };

      const onUp = () => {
        document.removeEventListener("mousemove", onMove);
        document.removeEventListener("mouseup", onUp);
        document.body.classList.remove("is-col-resizing");
        handle.classList.remove("is-resizing");
        saveColumnLayoutsToStorage();
      };

      document.addEventListener("mousemove", onMove);
      document.addEventListener("mouseup", onUp);
    });
  });

  thead.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    closeRowContextMenu();
    openColumnContextMenu(e.clientX, e.clientY);
  });
}

function closeColumnContextMenu() {
  const menu = document.getElementById("colContextMenu");
  if (menu) menu.classList.add("hidden");
}

function renderColumnContextMenuBody(menu) {
  const layout = getActiveColumnLayout();
  const hiddenSet = new Set(layout.hidden);
  const thead = document.getElementById("tracksTableHead");
  const visibleCount = TABLE_COLUMNS.length - hiddenSet.size;
  const viewName = getActiveViewDisplayName();

  menu.innerHTML = `<div class="rb-col-menu-header" title="${escapeHtml(viewName)}">Kolommen — ${escapeHtml(viewName)}</div>`;

  TABLE_COLUMNS.forEach((colDef) => {
    const isVisible = !hiddenSet.has(colDef.key);
    const th = thead ? thead.querySelector(`th[data-col="${colDef.key}"]`) : null;
    const savedW = Number(layout.widths[colDef.key]);
    const currentW =
      Number.isFinite(savedW) && savedW >= colDef.minWidth
        ? Math.round(savedW)
        : isVisible && th
        ? Math.round(th.getBoundingClientRect().width) || colDef.defaultWidth
        : colDef.defaultWidth;

    const row = document.createElement("div");
    row.className = "rb-col-menu-row";

    const chkLabel = document.createElement("label");
    chkLabel.className = "rb-col-menu-check";
    const chk = document.createElement("input");
    chk.type = "checkbox";
    chk.checked = isVisible;
    // Prevent hiding the very last visible column
    chk.disabled = isVisible && visibleCount <= 1;
    const textSpan = document.createElement("span");
    textSpan.textContent = colDef.label;
    chkLabel.appendChild(chk);
    chkLabel.appendChild(textSpan);

    const wWrap = document.createElement("div");
    wWrap.className = "rb-col-menu-width";
    const wInput = document.createElement("input");
    wInput.type = "number";
    wInput.min = String(colDef.minWidth);
    wInput.max = "900";
    wInput.value = String(currentW);
    wInput.disabled = !isVisible;
    wInput.title = `Breedte van '${colDef.label}' in pixels`;
    const pxSpan = document.createElement("span");
    pxSpan.textContent = "px";
    wWrap.appendChild(wInput);
    wWrap.appendChild(pxSpan);

    chk.addEventListener("change", () => {
      if (chk.checked) {
        layout.hidden = layout.hidden.filter((k) => k !== colDef.key);
      } else if (!layout.hidden.includes(colDef.key)) {
        layout.hidden.push(colDef.key);
      }
      saveColumnLayoutsToStorage();
      applyColumnLayout();
      renderColumnContextMenuBody(menu);
    });

    const applyTypedWidth = () => {
      const val = Number(wInput.value);
      if (!Number.isFinite(val)) return;
      snapshotCurrentColumnWidths(layout);
      layout.widths[colDef.key] = Math.max(colDef.minWidth, Math.min(900, Math.round(val)));
      wInput.value = String(layout.widths[colDef.key]);
      saveColumnLayoutsToStorage();
      applyColumnLayout();
    };
    wInput.addEventListener("change", applyTypedWidth);
    wInput.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        applyTypedWidth();
      }
    });

    row.appendChild(chkLabel);
    row.appendChild(wWrap);
    menu.appendChild(row);
  });

  const sep = document.createElement("div");
  sep.className = "rb-ctx-sep";
  menu.appendChild(sep);

  const btnReset = document.createElement("button");
  btnReset.type = "button";
  btnReset.className = "rb-ctx-item";
  btnReset.textContent = "Reset kolommen & breedtes (deze lijst)";
  btnReset.addEventListener("click", () => {
    state.columnLayouts[getActiveLayoutKey()] = { hidden: [], widths: {} };
    saveColumnLayoutsToStorage();
    applyColumnLayout();
    renderColumnContextMenuBody(menu);
    showToast(`Kolomindeling van '${viewName}' gereset.`, "info");
  });
  menu.appendChild(btnReset);

  const btnCopyAll = document.createElement("button");
  btnCopyAll.type = "button";
  btnCopyAll.className = "rb-ctx-item";
  btnCopyAll.textContent = "Kopieer indeling naar alle playlists";
  btnCopyAll.addEventListener("click", () => {
    const src = getActiveColumnLayout();
    const clone = () => ({ hidden: [...src.hidden], widths: { ...src.widths } });
    state.columnLayouts["import"] = clone();
    state.playlists.forEach((p) => {
      state.columnLayouts[`pl_${p.id}`] = clone();
    });
    saveColumnLayoutsToStorage();
    closeColumnContextMenu();
    showToast("Kolomindeling toegepast op Import en alle playlists.", "success");
  });
  menu.appendChild(btnCopyAll);
}

function openColumnContextMenu(clientX, clientY) {
  const menu = document.getElementById("colContextMenu");
  if (!menu) return;
  renderColumnContextMenuBody(menu);
  menu.classList.remove("hidden");

  const rect = menu.getBoundingClientRect();
  const maxX = window.innerWidth - rect.width - 8;
  const maxY = window.innerHeight - rect.height - 8;
  menu.style.left = `${Math.max(6, Math.min(clientX, maxX))}px`;
  menu.style.top = `${Math.max(6, Math.min(clientY, maxY))}px`;
}

async function revealInExplorer(targetType, targetId) {
  try {
    const endpoint =
      targetType === "file" ? `/api/reveal/file/${targetId}` : `/api/reveal/track/${targetId}`;
    await api(endpoint, { method: "POST" });
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function editTrackDownloadUrl(trackId) {
  const track = state.tracks.find((x) => x.id === trackId);
  if (!track) return;
  const currentUrl = track.decoded_url || track.raw_buy_url || "";
  const newUrl = await showPromptModal({
    title: "Download-URL bewerken",
    message:
      "Pas de URL van de Download-knop aan (bijv. Hypeddit, Droploud, Dropbox of gate.sc-link). Laat het veld leeg om de link te wissen:",
    defaultValue: currentUrl,
    placeholder: "https://...",
    confirmText: "Opslaan",
  });
  if (newUrl === null) return;
  const trimmed = newUrl.trim();
  if (trimmed === currentUrl.trim()) return;
  try {
    const res = await api(`/api/tracks/${trackId}`, {
      method: "PATCH",
      body: JSON.stringify({ download_url: trimmed }),
    });
    const dom = res.track && res.track.domain ? ` (${res.track.domain})` : "";
    showToast(
      trimmed ? `Download-URL bijgewerkt${dom}.` : "Download-URL gewist.",
      "success"
    );
    await refreshAll();
  } catch (err) {
    showToast(`URL bijwerken mislukt: ${err.message}`, "error");
  }
}

function openRowContextMenu(clientX, clientY, targetType, targetId, rowEl) {
  closeColumnContextMenu();
  const menu = document.getElementById("rowContextMenu");
  if (!menu) return;

  const IC_FOLDER = `<svg viewBox="0 0 16 16"><path fill="currentColor" d="M1.5 3h4.6l1.3 1.5h7.1V13h-13V3Zm1.5 3v5.5h10V6H3Z"/></svg>`;
  const IC_MOVE = `<svg viewBox="0 0 16 16"><path fill="currentColor" d="M2 3h4.2l1.2 1.4H14V13H2V3Zm1.4 2.8v5.8h9.2V5.8H3.4Zm4.2 1.1L10.3 9 7.6 11.1V9.7H5.2V8.3h2.4V6.9Z"/></svg>`;
  const IC_RECOVER = `<svg viewBox="0 0 16 16"><path fill="currentColor" d="M6.8 2a4.8 4.8 0 1 0 3.04 8.51l3.33 3.33 1.06-1.06-3.33-3.33A4.8 4.8 0 0 0 6.8 2Zm0 1.4a3.4 3.4 0 1 1 0 6.8 3.4 3.4 0 0 1 0-6.8Z"/></svg>`;
  const IC_TAG = `<svg viewBox="0 0 16 16"><path fill="currentColor" d="M2 2.5h5.2l6.5 6.5-4.7 4.7L2.5 7.2V2.5H2Zm3.3 2a1 1 0 1 0 0 2 1 1 0 0 0 0-2Z"/></svg>`;
  const IC_PLAY = `<svg viewBox="0 0 16 16"><path fill="currentColor" d="M4.2 2.5 13 8l-8.8 5.5v-11Z"/></svg>`;
  const IC_LINK = `<svg viewBox="0 0 16 16"><path fill="currentColor" d="M9.5 2H14v4.5h-1.5V4.6L7.3 9.8 6.2 8.7l5.2-5.2H9.5V2ZM3 4h4v1.5H4.5v6h6V9H12v4H3V4Z"/></svg>`;
  const IC_TRASH = `<svg viewBox="0 0 16 16"><path fill="currentColor" d="M5.5 2h5l.5 1H14v1.5H2V3h3l.5-1ZM3.5 5.5h9l-.7 8.5H4.2l-.7-8.5Z"/></svg>`;
  const IC_RESTORE = `<svg viewBox="0 0 16 16"><path fill="currentColor" d="M8 2.5a5.5 5.5 0 1 1-5.18 7.33l1.42-.5A4 4 0 1 0 8 4v2L4.5 3.25 8 .5v2Z"/></svg>`;

  let hasFile = false;
  let isDeleted = false;
  let currentPlaylistId = null;
  let ownerTrackId = null;
  let soundcloudUrl = "";
  let playBtn = null;
  let delBtn = null;
  let restoreBtn = null;
  let permDelBtn = null;

  if (targetType === "track") {
    const track = state.tracks.find((x) => x.id === targetId);
    if (!track) return;
    ownerTrackId = track.id;
    currentPlaylistId = track.playlist_id ?? null;
    isDeleted = track.status === "verwijderd";
    const files = Array.isArray(track.files) ? track.files : [];
    hasFile = files.some((f) => f.exists_on_disk) || Boolean(track.local_file_path);
    soundcloudUrl = track.track_url || "";
    playBtn = rowEl ? rowEl.querySelector(".btn-play-track") : null;
    delBtn = rowEl ? rowEl.querySelector(".btn-delete-track") : null;
    restoreBtn = rowEl ? rowEl.querySelector(".btn-restore-track") : null;
    permDelBtn = rowEl ? rowEl.querySelector(".btn-perm-delete-track") : null;
  } else {
    const parentId = rowEl ? Number(rowEl.dataset.parentTrackId) : null;
    const parentTrack = state.tracks.find((x) => x.id === parentId);
    const sub = parentTrack && (parentTrack.files || []).find((f) => f.id === targetId);
    if (!sub) return;
    ownerTrackId = parentId;
    currentPlaylistId = sub.playlist_id ?? null;
    isDeleted = Boolean(sub.is_deleted || (parentTrack && parentTrack.status === "verwijderd"));
    hasFile = Boolean(sub.exists_on_disk || sub.file_path);
    playBtn = rowEl ? rowEl.querySelector(".btn-play-subfile") : null;
    delBtn = rowEl ? rowEl.querySelector(".btn-delete-subfile") : null;
    restoreBtn = rowEl ? rowEl.querySelector(".btn-restore-subfile") : null;
    permDelBtn = rowEl ? rowEl.querySelector(".btn-perm-delete-subfile") : null;
  }

  const totalSelected = getMultiSelectionCount();
  const isPartOfMultiSelection =
    totalSelected > 1 &&
    ((targetType === "track" && state.selectedTrackIds.has(targetId)) ||
      (targetType === "file" && state.selectedFileIds.has(targetId)));

  const moveSubItems = [
    {
      label: "Import (geen playlist)",
      checked: !isPartOfMultiSelection && currentPlaylistId === null,
      onClick: () => {
        if (isPartOfMultiSelection) {
          assignSelectionToPlaylist(
            Array.from(state.selectedTrackIds),
            Array.from(state.selectedFileIds),
            null
          );
        } else if (targetType === "track") {
          assignTrackToPlaylist(targetId, null);
        } else {
          assignSubfileToPlaylist(targetId, null);
        }
      },
    },
    ...state.playlists.map((p) => ({
      label: p.name,
      checked: !isPartOfMultiSelection && currentPlaylistId === p.id,
      onClick: () => {
        if (isPartOfMultiSelection) {
          assignSelectionToPlaylist(
            Array.from(state.selectedTrackIds),
            Array.from(state.selectedFileIds),
            p.id
          );
        } else if (targetType === "track") {
          assignTrackToPlaylist(targetId, p.id);
        } else {
          assignSubfileToPlaylist(targetId, p.id);
        }
      },
    })),
  ];

  const items = [];
  items.push({
    icon: IC_MOVE,
    label: isPartOfMultiSelection ? `Verplaats ${totalSelected} items naar...` : "Verplaats naar...",
    disabled: isDeleted && !isPartOfMultiSelection,
    submenu: moveSubItems,
  });
  items.push({ sep: true });
  items.push({
    icon: IC_FOLDER,
    label: hasFile ? "Bestandslocatie openen" : "Bestandslocatie openen (geen bestand)",
    disabled: !hasFile,
    onClick: () => revealInExplorer(targetType, targetId),
  });
  if (ownerTrackId) {
    items.push({
      icon: IC_RECOVER,
      label: "Bestanden herstellen / koppelen...",
      disabled: false,
      onClick: () => openRecoveryModal(ownerTrackId),
    });
  }
  items.push({
    icon: IC_TAG,
    label: "ID3-tags bewerken...",
    disabled: isDeleted,
    onClick: () => openTagModal(targetType, targetId),
  });
  if (targetType === "track") {
    items.push({
      icon: IC_LINK,
      label: "Download-URL bewerken...",
      disabled: isDeleted,
      onClick: () => editTrackDownloadUrl(targetId),
    });
  }
  if (playBtn) {
    items.push({
      icon: IC_PLAY,
      label: playBtn.classList.contains("is-playing") ? "Pauzeren" : "Afspelen",
      disabled: false,
      onClick: () => playBtn.click(),
    });
  }

  items.push({ sep: true });

  if (soundcloudUrl) {
    items.push({
      icon: IC_LINK,
      label: "Open op SoundCloud",
      disabled: false,
      onClick: () => window.open(soundcloudUrl, "_blank", "noopener,noreferrer"),
    });
  }
  if (restoreBtn) {
    items.push({
      icon: IC_RESTORE,
      label: targetType === "file" ? "Bestand herstellen" : "Track herstellen",
      disabled: false,
      onClick: () => restoreBtn.click(),
    });
    if (permDelBtn) {
      items.push({
        icon: IC_TRASH,
        label: targetType === "file" ? "Bestand definitief verwijderen..." : "Definitief verwijderen...",
        danger: true,
        disabled: false,
        onClick: () => permDelBtn.click(),
      });
    }
  } else if (delBtn) {
    items.push({
      icon: IC_TRASH,
      label: targetType === "file" ? "Bestand verwijderen" : "Verwijderen",
      danger: true,
      disabled: false,
      onClick: () => delBtn.click(),
    });
  }

  menu.innerHTML = "";
  const submenuEls = [];
  items.forEach((item) => {
    if (item.sep) {
      const sep = document.createElement("div");
      sep.className = "rb-ctx-sep";
      menu.appendChild(sep);
      return;
    }
    if (Array.isArray(item.submenu)) {
      const wrap = document.createElement("div");
      wrap.className = "rb-ctx-subwrap";

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "rb-ctx-item has-submenu";
      btn.disabled = Boolean(item.disabled);
      btn.innerHTML = `<span class="rb-ctx-item-left">${item.icon}<span>${escapeHtml(item.label)}</span></span><span class="rb-ctx-arrow">&#9656;</span>`;
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        if (!btn.disabled) wrap.classList.toggle("is-open");
      });
      wrap.appendChild(btn);

      if (!item.disabled) {
        const sub = document.createElement("div");
        sub.className = "rb-ctx-submenu";
        item.submenu.forEach((subItem) => {
          const sbtn = document.createElement("button");
          sbtn.type = "button";
          sbtn.className = "rb-ctx-item";
          sbtn.innerHTML = `<span class="rb-ctx-check">${subItem.checked ? "&#10003;" : ""}</span><span>${escapeHtml(subItem.label)}</span>`;
          sbtn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            closeRowContextMenu();
            if (subItem.onClick) subItem.onClick();
          });
          sub.appendChild(sbtn);
        });
        wrap.appendChild(sub);
        submenuEls.push(sub);
      }

      menu.appendChild(wrap);
      return;
    }
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `rb-ctx-item ${item.danger ? "is-danger" : ""}`;
    btn.disabled = Boolean(item.disabled);
    btn.innerHTML = `${item.icon}<span>${escapeHtml(item.label)}</span>`;
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      closeRowContextMenu();
      if (!btn.disabled && item.onClick) item.onClick();
    });
    menu.appendChild(btn);
  });

  menu.classList.remove("hidden");
  // Clamp menu position inside viewport so it never clips off-screen
  const rect = menu.getBoundingClientRect();
  const maxX = window.innerWidth - rect.width - 8;
  const maxY = window.innerHeight - rect.height - 8;
  const finalLeft = Math.max(6, Math.min(clientX, maxX));
  menu.style.left = `${finalLeft}px`;
  menu.style.top = `${Math.max(6, Math.min(clientY, maxY))}px`;

  // Flip submenus to the left if not enough space on the right
  const openLeft = finalLeft + rect.width + 210 > window.innerWidth;
  submenuEls.forEach((sub) => sub.classList.toggle("open-left", openLeft));
}

// ---------- Missing File Recovery & Subitem Linking Modal ----------

function updateRecoveryFilterTabsUI() {
  const cands = state.recovery.candidates || [];
  const openCnt = cands.filter((c) => c.is_open).length;
  const linkedCnt = cands.length - openCnt;
  document.getElementById("recCountOpen").textContent = String(openCnt);
  document.getElementById("recCountLinked").textContent = String(linkedCnt);
  document.getElementById("recCountAll").textContent = String(cands.length);

  const mode = state.recovery.filterMode || "open";
  document.querySelectorAll(".rb-rec-tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.recFilter === mode);
  });

  const searchInput = document.getElementById("recSearch");
  if (mode === "open") {
    searchInput.placeholder = "Zoek in openstaande (ongekoppelde) bestanden...";
  } else if (mode === "linked") {
    searchInput.placeholder = "Zoek in al gekoppelde bestanden of tracknaam...";
  } else {
    searchInput.placeholder = "Zoek in alle bestanden op schijf...";
  }
}

function getFilteredRecoveryCandidates() {
  const q = (document.getElementById("recSearch").value || "").trim().toLowerCase();
  const mode = state.recovery.filterMode || "open";
  return state.recovery.candidates.filter((c) => {
    const isChecked = state.recovery.selectedPaths.has(c.file_path);
    if (mode === "open" && !c.is_open && !isChecked) {
      return false;
    }
    if (mode === "linked" && c.is_open && !isChecked) {
      return false;
    }
    if (q) {
      const ownersStr = (c.linked_track_labels || []).join(" ");
      const hay = `${c.filename} ${c.location} ${ownersStr}`.toLowerCase();
      return q.split(/\s+/).every((part) => hay.includes(part));
    }
    return true;
  });
}

function updateRecoveryFooterCount() {
  const cnt = state.recovery.selectedPaths.size;
  const label = document.getElementById("recSelectedCount");
  const saveBtn = document.getElementById("btnSaveRecovery");
  const removeMissing = document.getElementById("recRemoveMissing").checked;
  const hasMissingSubs = state.recovery.subfiles.some((f) => !f.is_deleted && !f.exists_on_disk);
  label.textContent =
    cnt === 1 ? "1 bestand geselecteerd" : `${cnt} bestanden geselecteerd`;
  saveBtn.disabled = cnt === 0 && !(removeMissing && hasMissingSubs);
}

function renderRecoveryCurrentSubfiles() {
  const wrap = document.getElementById("recCurrentWrap");
  const list = document.getElementById("recCurrentList");
  const subs = state.recovery.subfiles || [];
  if (!subs.length) {
    wrap.classList.add("hidden");
    list.innerHTML = "";
    return;
  }
  wrap.classList.remove("hidden");
  list.innerHTML = subs
    .map((f) => {
      const statusBadge = f.is_deleted
        ? `<span class="rb-sub-archived">Archief</span>`
        : f.exists_on_disk
        ? `<span class="rb-sub-ok">Op schijf</span>`
        : `<span class="rb-sub-missing">Niet gevonden</span>`;
      return `
        <div class="rb-rec-current-item">
          <div class="rb-rec-current-left">
            <span class="rb-ext-badge ext-${escapeHtml(f.ext || "")}">${escapeHtml((f.ext || "?").toUpperCase())}</span>
            <span class="rb-rec-current-name" title="${escapeHtml(f.file_path)}">${escapeHtml(f.filename)}</span>
            ${statusBadge}
          </div>
          <button type="button" class="rb-btn rb-btn-xs rb-btn-ghost btn-rec-unlink" data-file-id="${f.id}" title="Verwijder alleen deze koppeling uit de database (bestand op schijf blijft intact)">Ontkoppel</button>
        </div>
      `;
    })
    .join("");

  list.querySelectorAll(".btn-rec-unlink").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const fid = Number(btn.dataset.fileId);
      try {
        await api(`/api/track-files/${fid}/unlink`, { method: "DELETE" });
        showToast("Koppeling verwijderd.", "info");
        await openRecoveryModal(state.recovery.trackId, true);
        await refreshAll();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

function renderRecoveryCandidates() {
  const list = document.getElementById("recCandidatesList");
  updateRecoveryFilterTabsUI();
  const visible = getFilteredRecoveryCandidates();

  if (!visible.length) {
    const hint =
      state.recovery.filterMode === "open"
        ? "Geen openstaande bestanden gevonden. Schakel naar <b>Alle bestanden</b> om ook al gekoppelde bestanden te zien, pas je zoekterm aan, of klik op <b>Bladeren op PC...</b>."
        : "Geen overeenkomende audiobestanden gevonden. Pas je zoekterm aan of klik op <b>Bladeren op PC...</b>.";
    list.innerHTML = `<div class="rb-empty-small">${hint}</div>`;
    updateRecoveryFooterCount();
    return;
  }

  list.innerHTML = visible
    .map((c) => {
      const isThis = Boolean(c.linked_to_this);
      const checked = isThis || state.recovery.selectedPaths.has(c.file_path);
      const mb = c.size_bytes ? `${(c.size_bytes / (1024 * 1024)).toFixed(1)} MB` : "—";
      const matchBadge = c.recommended
        ? `<span class="rb-rec-badge-match" title="Score: ${Math.round((c.score || 0) * 100)}%">Match</span>`
        : "";
      const thisBadge = isThis
        ? `<span class="rb-rec-badge-this" title="Al gekoppeld aan deze track">Deze track</span>`
        : "";
      const ownerLabels = c.linked_track_labels || [];
      const firstOwner = ownerLabels[0] || (c.other_track_id ? `Track #${c.other_track_id}` : "Andere track");
      const otherBadge = c.linked_to_other
        ? `<span class="rb-rec-badge-other" title="Al gekoppeld aan: ${escapeHtml(ownerLabels.join(", ") || firstOwner)}">${escapeHtml(firstOwner)}</span>`
        : "";
      return `
        <label class="rb-rec-row ${checked && !isThis ? "is-checked" : ""} ${isThis ? "is-linked-this" : ""}" data-path="${escapeHtml(c.file_path)}">
          <input type="checkbox" ${checked ? "checked" : ""} ${isThis ? "disabled" : ""} />
          <span class="rb-ext-badge ext-${escapeHtml(c.ext)}">${escapeHtml((c.ext || "?").toUpperCase())}</span>
          <span class="rb-rec-row-name" title="${escapeHtml(c.file_path)}">${escapeHtml(c.filename)}</span>
          ${matchBadge}
          ${thisBadge}
          ${otherBadge}
          <span class="rb-rec-badge-loc">${escapeHtml(c.location)}</span>
          <span class="rb-rec-size">${escapeHtml(mb)}</span>
        </label>
      `;
    })
    .join("");

  list.querySelectorAll(".rb-rec-row:not(.is-linked-this)").forEach((row) => {
    const filePath = row.dataset.path;
    const chk = row.querySelector("input[type='checkbox']");
    chk.addEventListener("change", () => {
      if (chk.checked) {
        state.recovery.selectedPaths.add(filePath);
      } else {
        state.recovery.selectedPaths.delete(filePath);
      }
      row.classList.toggle("is-checked", chk.checked);
      updateRecoveryFooterCount();
    });
  });

  updateRecoveryFooterCount();
}

async function openRecoveryModal(trackId, keepSelection = false) {
  try {
    const data = await api(`/api/recovery/track/${trackId}`);
    const prevSelected = keepSelection ? new Set(state.recovery.selectedPaths) : new Set();
    const prevMode = keepSelection ? state.recovery.filterMode : "open";

    state.recovery = {
      trackId,
      track: data.track,
      subfiles: data.subfiles || [],
      candidates: data.candidates || [],
      filterMode: prevMode,
      selectedPaths: prevSelected,
    };

    const t = data.track;
    document.getElementById("recTrackTitle").textContent =
      `${t.artist ? `${t.artist} — ` : ""}${t.title || t.track_url}`;

    const infoParts = [];
    if (data.missing_count > 0) {
      infoParts.push(`${data.missing_count} subitem(s) niet gevonden op schijf`);
    } else if (!data.subfiles.length) {
      infoParts.push("Nog geen subitems gekoppeld — selecteer hieronder een of meer openstaande bestanden");
    } else {
      infoParts.push(`${data.subfiles.length} gekoppeld(e) subitem(s) — voeg extra bestanden toe indien nodig`);
    }
    if (t.local_file_path) {
      infoParts.push(`Oud pad: ${t.local_file_path}`);
    }
    document.getElementById("recTrackInfo").textContent = infoParts.join(" · ");

    if (!keepSelection) {
      document.getElementById("recSearch").value = "";
      document.getElementById("recRemoveMissing").checked = true;
      document.getElementById("recMoveExternal").checked = true;
    }

    renderRecoveryCurrentSubfiles();
    renderRecoveryCandidates();
    document.getElementById("recoveryModal").classList.remove("hidden");
    document.getElementById("recSearch").focus();
  } catch (err) {
    showToast(`Herstelvenster laden mislukt: ${err.message}`, "error");
  }
}

function closeRecoveryModal() {
  document.getElementById("recoveryModal").classList.add("hidden");
}

// ---------- Event Bindings ----------

function initEvents() {
  document.getElementById("btnToggleLogs").addEventListener("click", () => {
    document.getElementById("scannerLogDrawer").classList.toggle("hidden");
  });

  // Left Icon Rail quick status filter (supports Ctrl/Shift multi-select or toggle)
  document.querySelectorAll(".rb-rail-btn").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      const val = btn.dataset.railStatus || "all";
      if (val === "all") {
        state.selectedStatuses = [];
      } else if (e.ctrlKey || e.shiftKey || e.metaKey) {
        if (state.selectedStatuses.includes(val)) {
          state.selectedStatuses = state.selectedStatuses.filter((s) => s !== val);
        } else {
          state.selectedStatuses = [...state.selectedStatuses, val];
        }
      } else {
        // Toggle off if already the sole selected status, else select it
        state.selectedStatuses =
          state.selectedStatuses.length === 1 && state.selectedStatuses[0] === val ? [] : [val];
      }
      saveFiltersToStorage();
      updateResetFiltersVisibility();
      renderAllMultiSelects();
      loadTracks();
    });
  });

  // Multi-select dropdown open/close handlers
  [
    ["btnMsDomain", "menuMsDomain"],
    ["btnMsStatus", "menuMsStatus"],
    ["btnMsLinkType", "menuMsLinkType"],
  ].forEach(([btnId, menuId]) => {
    document.getElementById(btnId).addEventListener("click", (e) => {
      e.stopPropagation();
      const menu = document.getElementById(menuId);
      const wasHidden = menu.classList.contains("hidden");
      document.querySelectorAll(".rb-ms-menu").forEach((m) => m.classList.add("hidden"));
      if (wasHidden) menu.classList.remove("hidden");
    });
    document.getElementById(menuId).addEventListener("click", (e) => e.stopPropagation());
  });
  document.addEventListener("click", () => {
    document.querySelectorAll(".rb-ms-menu").forEach((m) => m.classList.add("hidden"));
    closeRowContextMenu();
    closeColumnContextMenu();
  });
  document.getElementById("colContextMenu").addEventListener("click", (e) => e.stopPropagation());
  window.addEventListener("blur", () => {
    closeRowContextMenu();
    closeColumnContextMenu();
  });
  window.addEventListener("resize", () => {
    closeRowContextMenu();
    closeColumnContextMenu();
  });
  const tableWrap = document.querySelector(".rb-table-wrap");
  if (tableWrap) {
    tableWrap.addEventListener("scroll", closeRowContextMenu);
  }

  // Preferences left category navigation
  document.querySelectorAll(".rb-prefs-nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchPrefTab(btn.dataset.prefTab));
  });

  document.getElementById("btnOpenLogin").addEventListener("click", async () => {
    try {
      const res = await api("/api/scanner/login", { method: "POST" });
      showToast(res.message, "info");
      pollScanner();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  document.getElementById("btnScanLikes").addEventListener("click", async () => {
    const maxLikes = Number(document.getElementById("inputMaxLikes").value) || 50;
    const openTrackPages = state.settings.scan_open_track_pages !== "false";
    try {
      const res = await api("/api/scanner/scan-likes", {
        method: "POST",
        body: JSON.stringify({
          max_likes: maxLikes,
          open_track_pages: openTrackPages,
          rescan_existing: false,
        }),
      });
      showToast(res.message, "info");
      pollScanner();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  document.getElementById("btnRescanNoLink").addEventListener("click", async () => {
    try {
      const res = await api("/api/scanner/scan-details", {
        method: "POST",
        body: JSON.stringify({ batch_size: 200, only_no_link: true }),
      });
      closeSettingsModal();
      showToast(res.message, "info");
      pollScanner();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  document.getElementById("btnStopScan").addEventListener("click", async () => {
    await api("/api/scanner/stop", { method: "POST" });
    showToast("Stop-signaal verstuurd.", "info");
  });

  document.getElementById("btnCloseBrowser").addEventListener("click", async () => {
    await api("/api/scanner/close-browser", { method: "POST" });
    showToast("Preview-browser wordt gesloten.", "info");
    setTimeout(pollScanner, 800);
  });

  document.getElementById("btnOpenBusinessLogin").addEventListener("click", async () => {
    try {
      const res = await api("/api/business-browser/login", { method: "POST" });
      showToast(res.message, "info");
      setTimeout(pollWatcher, 600);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  document.getElementById("btnCloseBusinessBrowser").addEventListener("click", async () => {
    await api("/api/business-browser/close", { method: "POST" });
    showToast("Download-browser wordt gesloten.", "info");
    setTimeout(pollWatcher, 600);
  });

  document.getElementById("btnOpenNext").addEventListener("click", async () => {
    const nextTrack = state.tracks.find(
      (t) =>
        t.status === "nieuw" &&
        !state.openTrackIds.includes(t.id) &&
        (t.decoded_url || t.has_native_download)
    );
    if (!nextTrack) {
      showToast("Geen nieuwe tracks meer in deze weergave.", "info");
      return;
    }
    const url = nextTrack.decoded_url || nextTrack.track_url;
    await activateAndOpenTrack(nextTrack.id, url);
  });

  document.getElementById("btnClearActive").addEventListener("click", async () => {
    await api("/api/watcher/active-track", {
      method: "POST",
      body: JSON.stringify({ track_id: null }),
    });
    state.activeTrackId = null;
    state.openTrackIds = [];
    state.openTracks = [];
    pollWatcher();
    renderTracks();
  });

  document.getElementById("btnCheckUpdatesNow").addEventListener("click", () => {
    checkForGithubUpdates(true);
  });

  document.getElementById("btnCleanupMusic").addEventListener("click", async () => {
    try {
      const res = await api("/api/music/cleanup", { method: "POST" });
      showToast(
        `Opgeschoond: ${res.zips_unpacked} zip(s), ${res.files_moved_up} verplaatst, ${res.duplicates_removed || 0} dubbele weg, ${res.tags_updated || 0} tags aangevuld.`,
        "success"
      );
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  document.getElementById("btnOpenFolder").addEventListener("click", async () => {
    try {
      await api("/api/open-folder", { method: "POST" });
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  const btnOpenDownloads = document.getElementById("btnOpenDownloadsFolder");
  if (btnOpenDownloads) {
    btnOpenDownloads.addEventListener("click", async () => {
      try {
        await api("/api/open-downloads-folder", { method: "POST" });
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  }

  // Multi-select header toggle & clear selection button
  const btnSelectAll = document.getElementById("btnSelectAllTracks");
  if (btnSelectAll) {
    btnSelectAll.addEventListener("click", (e) => {
      e.stopPropagation();
      toggleSelectAllVisible();
    });
  }
  const btnClearSel = document.getElementById("btnClearSelection");
  if (btnClearSel) {
    btnClearSel.addEventListener("click", (e) => {
      e.stopPropagation();
      clearMultiSelection();
    });
  }

  // Import list click & drop target (unassigns playlist -> moves file back to music/ root)
  const importBtn = document.getElementById("btnImportList");
  importBtn.addEventListener("click", () => {
    state.selectedPlaylistId = null;
    saveFiltersToStorage();
    updateResetFiltersVisibility();
    applyColumnLayout();
    refreshAll();
  });
  attachPlaylistDropHandlers(importBtn, null);

  // Create new playlist inline form
  const newPlForm = document.getElementById("newPlaylistForm");
  const newPlInput = document.getElementById("inputNewPlaylistName");
  document.getElementById("btnNewPlaylist").addEventListener("click", () => {
    newPlForm.classList.toggle("hidden");
    if (!newPlForm.classList.contains("hidden")) {
      newPlInput.value = "";
      newPlInput.focus();
    }
  });
  newPlForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = newPlInput.value.trim();
    if (!name) return;
    try {
      const res = await api("/api/playlists", {
        method: "POST",
        body: JSON.stringify({ name }),
      });
      newPlInput.value = "";
      newPlForm.classList.add("hidden");
      showToast(`Playlist '${res.playlist.name}' aangemaakt (map: music/${res.playlist.folder_name}/).`, "success");
      await refreshAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Filters (saved automatically to localStorage)
  let searchTimer = null;
  document.getElementById("inputSearch").addEventListener("input", () => {
    saveFiltersToStorage();
    updateResetFiltersVisibility();
    clearTimeout(searchTimer);
    searchTimer = setTimeout(loadTracks, 220);
  });
  ["selectSort", "chkOnlyWithLink"].forEach((id) => {
    document.getElementById(id).addEventListener("change", () => {
      saveFiltersToStorage();
      updateResetFiltersVisibility();
      loadTracks();
    });
  });

  document.getElementById("btnResetFilters").addEventListener("click", () => {
    state.selectedDomains = [];
    state.selectedStatuses = [];
    state.selectedLinkTypes = [];
    document.getElementById("selectSort").value = "like_index";
    document.getElementById("inputSearch").value = "";
    document.getElementById("chkOnlyWithLink").checked = false;
    saveFiltersToStorage();
    updateResetFiltersVisibility();
    renderAllMultiSelects();
    refreshAll();
  });

  // Preferences modal
  document.getElementById("btnOpenSettings").addEventListener("click", openSettingsModal);
  document.getElementById("btnCloseSettings").addEventListener("click", closeSettingsModal);
  document.getElementById("btnCancelSettings").addEventListener("click", closeSettingsModal);
  document.getElementById("settingsModal").addEventListener("click", (e) => {
    if (e.target.id === "settingsModal") closeSettingsModal();
  });
  document.getElementById("settingsForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const saved = await api("/api/settings", {
        method: "PATCH",
        body: JSON.stringify({
          downloads_dir: document.getElementById("setDownloadsDir").value.trim(),
          music_dir: document.getElementById("setMusicDir").value.trim(),
          archive_deleted_files: document.getElementById("setArchiveDeletedFiles").checked,
          archive_dir: document.getElementById("setArchiveDir").value.trim(),
          watcher_enabled: document.getElementById("setWatcherEnabled").checked,
          auto_organize: document.getElementById("setAutoOrganize").checked,
          auto_extract_zips: document.getElementById("setAutoExtractZips").checked,
          flatten_music_dir: document.getElementById("setFlattenMusicDir").checked,
          preferred_audio_format: document.getElementById("setPreferredFormat").value,
          auto_tag_audio: document.getElementById("setAutoTagAudio").checked,
          autofill_name: document.getElementById("setAutofillName").value.trim(),
          autofill_email: document.getElementById("setAutofillEmail").value.trim(),
          autofill_comment: document.getElementById("setAutofillComment").value.trim(),
          autofill_enabled: document.getElementById("setAutofillEnabled").checked,
          mute_business_browser: document.getElementById("setMuteBusinessBrowser").checked,
          auto_close_popup_tabs: document.getElementById("setAutoClosePopupTabs").checked,
          auto_close_popup_seconds: Number(document.getElementById("setAutoClosePopupSeconds").value) || 10,
          auto_close_download_tab: document.getElementById("setAutoCloseDownloadTab").checked,
          minimize_browser_on_download: document.getElementById("setMinimizeOnDownload").checked,
          highlight_buttons: document.getElementById("setHighlightButtons").checked,
          focus_auth_tab: document.getElementById("setFocusAuthTab").checked,
          block_duplicate_downloads: document.getElementById("setBlockDuplicateDownloads").checked,
          scan_open_track_pages: document.getElementById("setScanOpenTrackPages").checked,
          scan_delay_ms: Number(document.getElementById("setDelayMs").value) || 1200,
          check_updates_on_start: document.getElementById("setCheckUpdatesOnStart").checked,
        }),
      });
      state.settings = saved;
      closeSettingsModal();
      showToast("Instellingen opgeslagen!", "success");
      pollWatcher();
    } catch (err) {
      showToast(`Opslaan mislukt: ${err.message}`, "error");
    }
  });

  // ID3 Tag Editor modal
  document.getElementById("btnCloseTagModal").addEventListener("click", closeTagModal);
  document.getElementById("btnCancelTagModal").addEventListener("click", closeTagModal);
  document.getElementById("tagModal").addEventListener("click", (e) => {
    if (e.target.id === "tagModal") closeTagModal();
  });
  document.getElementById("btnTagFromFilename").addEventListener("click", () => {
    if (state.tagEditor.parsedArtist) {
      document.getElementById("tagArtist").value = state.tagEditor.parsedArtist;
    }
    if (state.tagEditor.parsedTitle) {
      document.getElementById("tagTitle").value = state.tagEditor.parsedTitle;
    }
  });
  document.getElementById("btnTagSwap").addEventListener("click", () => {
    const aEl = document.getElementById("tagArtist");
    const tEl = document.getElementById("tagTitle");
    const tmp = aEl.value;
    aEl.value = tEl.value;
    tEl.value = tmp;
  });
  document.getElementById("tagForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const { targetType, targetId, trackId } = state.tagEditor;
    if (!targetType || !targetId) return;

    const renameFile = document.getElementById("tagRenameFile").checked;
    // Release audio handle before writing/renaming on Windows if this item is loaded in player
    const playingKey = state.player.key;
    if (playingKey) {
      const parentTrack = trackId ? state.tracks.find((x) => x.id === trackId) : null;
      const matchesSub =
        parentTrack &&
        Array.isArray(parentTrack.files) &&
        parentTrack.files.some((f) => playingKey === `file:${f.id}`);
      if (
        (targetType === "file" && playingKey === `file:${targetId}`) ||
        (targetType === "track" && (playingKey === `track:${targetId}` || matchesSub))
      ) {
        stopAudioPlayer();
      }
    }

    const saveBtn = document.getElementById("btnSaveTags");
    saveBtn.disabled = true;
    try {
      const endpoint =
        targetType === "file" ? `/api/tags/file/${targetId}` : `/api/tags/track/${targetId}`;
      const res = await api(endpoint, {
        method: "PUT",
        body: JSON.stringify({
          artist: document.getElementById("tagArtist").value.trim(),
          title: document.getElementById("tagTitle").value.trim(),
          album: document.getElementById("tagAlbum").value.trim(),
          genre: document.getElementById("tagGenre").value.trim(),
          bpm: document.getElementById("tagBpm").value.trim(),
          key: document.getElementById("tagKey").value.trim(),
          year: document.getElementById("tagYear").value.trim(),
          comment: document.getElementById("tagComment").value.trim(),
          rename_file: renameFile,
        }),
      });
      closeTagModal();
      if (res.warning) {
        showToast(res.warning, "info");
      } else if (res.written_to_file && res.renamed) {
        showToast(`ID3-tags opgeslagen & bestand hernoemd naar ${res.filename}.`, "success");
      } else if (res.written_to_file) {
        showToast("ID3-tags opgeslagen in audiobestand.", "success");
      } else {
        showToast("Artiest & titel bijgewerkt.", "success");
      }
      await refreshAll();
    } catch (err) {
      showToast(`Tags opslaan mislukt: ${err.message}`, "error");
    } finally {
      saveBtn.disabled = false;
    }
  });

  // Missing File Recovery & Subitem Linking modal
  document.getElementById("btnCloseRecoveryModal").addEventListener("click", closeRecoveryModal);
  document.getElementById("btnCancelRecoveryModal").addEventListener("click", closeRecoveryModal);
  document.getElementById("recoveryModal").addEventListener("click", (e) => {
    if (e.target.id === "recoveryModal") closeRecoveryModal();
  });
  document.getElementById("recSearch").addEventListener("input", renderRecoveryCandidates);
  document.querySelectorAll(".rb-rec-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.recovery.filterMode = btn.dataset.recFilter || "open";
      renderRecoveryCandidates();
    });
  });
  document.getElementById("recRemoveMissing").addEventListener("change", updateRecoveryFooterCount);
  document.getElementById("btnRecSelectVisible").addEventListener("click", () => {
    getFilteredRecoveryCandidates().forEach((c) => {
      if (!c.linked_to_this) state.recovery.selectedPaths.add(c.file_path);
    });
    renderRecoveryCandidates();
  });
  document.getElementById("btnRecClearSelection").addEventListener("click", () => {
    state.recovery.selectedPaths.clear();
    renderRecoveryCandidates();
  });
  document.getElementById("btnRecBrowse").addEventListener("click", async () => {
    const btn = document.getElementById("btnRecBrowse");
    btn.disabled = true;
    try {
      const res = await api("/api/recovery/browse", { method: "POST" });
      const paths = res.paths || [];
      if (!paths.length) return;
      const existingSet = new Set(state.recovery.candidates.map((c) => c.file_path.toLowerCase()));
      paths.forEach((fp) => {
        const name = fp.split(/[\\/]/).pop() || fp;
        const ext = (name.includes(".") ? name.split(".").pop() : "").toLowerCase();
        if (!existingSet.has(fp.toLowerCase())) {
          state.recovery.candidates.unshift({
            file_path: fp,
            filename: name,
            ext,
            size_bytes: 0,
            location: "Gekozen",
            is_open: true,
            linked_to_this: false,
            linked_to_other: false,
            other_track_id: null,
            linked_track_labels: [],
            score: 1.0,
            recommended: true,
          });
          existingSet.add(fp.toLowerCase());
        }
        state.recovery.selectedPaths.add(fp);
      });
      renderRecoveryCandidates();
      showToast(`${paths.length} bestand(en) toegevoegd aan selectie.`, "info");
    } catch (err) {
      showToast(`Bestanden kiezen mislukt: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
    }
  });
  document.getElementById("btnSaveRecovery").addEventListener("click", async () => {
    const trackId = state.recovery.trackId;
    if (!trackId) return;
    const filePaths = Array.from(state.recovery.selectedPaths);
    const removeMissing = document.getElementById("recRemoveMissing").checked;
    const moveExternal = document.getElementById("recMoveExternal").checked;

    const btn = document.getElementById("btnSaveRecovery");
    btn.disabled = true;
    try {
      const res = await api(`/api/recovery/track/${trackId}/link`, {
        method: "POST",
        body: JSON.stringify({
          file_paths: filePaths,
          remove_missing: removeMissing,
          mark_downloaded: true,
          move_external_to_music: moveExternal,
        }),
      });
      state.expandedTrackIds.add(trackId);
      closeRecoveryModal();
      const parts = [];
      if (res.linked_count > 0) parts.push(`${res.linked_count} bestand(en) gekoppeld als subitem`);
      if (res.removed_missing_count > 0) parts.push(`${res.removed_missing_count} ontbrekende verwijzing(en) opgeruimd`);
      showToast(parts.join(", ") || "Bijgewerkt.", "success");
      await refreshAll();
    } catch (err) {
      showToast(`Herstellen mislukt: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
    }
  });

  // Escape key closes open modals & context menus
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    closeRowContextMenu();
    closeColumnContextMenu();
    if (!document.getElementById("recoveryModal").classList.contains("hidden")) {
      closeRecoveryModal();
    } else if (!document.getElementById("tagModal").classList.contains("hidden")) {
      closeTagModal();
    } else if (!document.getElementById("settingsModal").classList.contains("hidden")) {
      closeSettingsModal();
    }
  });
}

// ---------- Boot ----------

restoreFiltersFromStorage();
loadColumnLayoutsFromStorage();
renderAllMultiSelects();
updateResetFiltersVisibility();
initColumnResizers();
applyColumnLayout();
initAudioPlayer();
initEvents();
refreshAll();
loadSettingsCache();
pollScanner();
pollWatcher();
setInterval(pollScanner, 2000);
setInterval(pollWatcher, 1500);
